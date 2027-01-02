"""Independent automatic-provider jobs and source-specific evidence lifetimes."""
from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
import logging

from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from . import auto_providers as ap
from .air_model import FIELDS, ModelEvidence, request_metadata, shared_response
from .const import AUTO_PROVIDER_STALE_MAX_AGE
from .polling import RequestPacer
from .warning_regions import coordinate_country

_LOGGER = logging.getLogger(__name__)
PERIODS = {"observations": 900.0, "forecast": 900.0, "air_model": 900.0,
           "air_stations": 900.0, "warnings": 300.0}


def _merge_weather_fields(previous, weather, now):
    """Keep station and model readings until their individual deadlines."""
    def valid(meta):
        fetched = ap._parse_dt(meta.get("fetched_at")) or previous.fetched_at
        observed = ap._parse_dt(meta.get("observation_at"))
        return ap._fresh(fetched, AUTO_PROVIDER_STALE_MAX_AGE, now) and (
            observed is None or ap._fresh(observed, ap._DWD_OBSERVATION_MAX_AGE, now)
        )

    def supersedes(incoming, old):
        stamp = ap._parse_dt(incoming.get("observation_at"))
        prior = ap._parse_dt(old.get("observation_at"))
        return not prior or bool(stamp and stamp >= prior)

    for key, old in previous.model_fallback.items():
        new = weather.model_fallback.get(key)
        if valid(old[1]) and (not new or (
            new[1].get("provider") == old[1].get("provider")
            and not supersedes(new[1], old[1])
        )):
            weather.model_fallback[key] = old

    # Only supplement an active station feed. Once its last observation
    # expires, a historical row must not displace a current model warning.
    station_active = any(meta.get("provider") == "dwd_station"
                         for meta in weather.measurement_sources.values())
    for key, attr in ap.WEATHER_FIELDS.items():
        stations = {}
        for data in (previous, weather) if station_active else (weather,):
            readings = list(data.station_fallback.get(key, ()))
            source = data.measurement_sources.get(key, {})
            if source.get("provider") == "dwd_station":
                readings.append((getattr(data, attr), source))
            for value, meta in readings:
                if value is None or (data is previous and not valid(meta)):
                    continue
                ident = meta.get("station_id")
                prior = stations.get(ident)
                if prior and key == "condition" and prior[0] in {"hail", "ice-pellets"}:
                    observed = ap._parse_dt(meta.get("observation_at"))
                    last = ap._parse_dt(prior[1].get("observation_at"))
                    if last and (not observed or observed <= last):
                        continue
                if prior is None or supersedes(meta, prior[1]):
                    stations[ident] = (value, meta)
        ranked = sorted(stations.values(), key=lambda x: x[1].get("distance_km", float("inf")))
        if key == "condition" and ranked:
            old_meta = previous.measurement_sources.get(key, {})
            old_id = old_meta.get("station_id")
            selected = source if source.get("provider") == "dwd_station" else old_meta
            first = ap._parse_dt(ranked[0][1].get("observation_at"))
            hazard = {"hail", "ice-pellets"}
            # Keep a confirmed reserve through repeated or older station reports.
            continuing = old_id and (
                previous.condition_reserve == old_id
                or (previous.condition in hazard and old_id != previous.station_id)
            )
            best = first
            choice = 0
            for index, (value, meta) in enumerate(ranked[1:], 1):
                station = meta.get("station_id")
                if not station or station not in (old_id, selected.get("station_id")):
                    continue
                stamp = ap._parse_dt(meta.get("observation_at"))
                if not stamp or not best or stamp <= best or not valid(meta):
                    continue
                if value in hazard or (continuing and station == old_id and ranked[0][0] not in hazard):
                    best, choice = stamp, index
            if choice:
                ranked.insert(0, ranked.pop(choice))
            value, meta = ranked[0]
            station = meta.get("station_id")
            if station and valid(meta) and (
                choice or (continuing and station == old_id)
                or (value in hazard and station != weather.station_id)
            ):
                weather.condition_reserve = station
        if len(ranked) > 1:
            weather.station_fallback[key] = ranked[1:]
        else:
            weather.station_fallback.pop(key, None)
        chosen = ranked[0] if ranked else weather.model_fallback.get(key)
        if chosen:
            setattr(weather, attr, chosen[0])
            weather.measurement_sources[key] = dict(chosen[1])
        elif not source and key in previous.measurement_sources:
            prior = previous.measurement_sources[key]
            if valid(prior) and prior.get("provider") != "dwd_station":
                setattr(weather, attr, getattr(previous, attr))
                weather.measurement_sources[key] = dict(prior)

    primary = min((m for m in weather.measurement_sources.values()
                   if m.get("provider") == "dwd_station"),
                  key=lambda m: m.get("distance_km", float("inf")), default=None)
    if primary:
        weather.provider_domain = "dwd_station+dwd_icon"
        weather.station_id = primary.get("station_id")
        weather.station_name = primary.get("station_name")
        weather.station_distance_km = primary.get("distance_km")


class AutomaticPolling:
    """Run network work outside the local room/coordinator update path."""

    def __init__(self, hass, entry, publish):
        self.hass, self.entry, self.publish = hass, entry, publish
        self.initial_warning_ready = None
        self.pacer = RequestPacer(async_get_clientsession(hass))
        self.location = None
        self.tasks = {}
        self.stopping = False
        self.ready = False
        self.generation = 0
        self._watched_store = None
        self._region_context = None
        self.locks = {name: asyncio.Lock() for name in PERIODS}
        self.start_lock = asyncio.Lock()
        self._forecast_waiting = None

    async def start(self, location):
        self.generation += 1
        async with self.start_lock:
            await self._start(location)

    async def _start(self, location):
        generation = self.generation
        await self._cancel_jobs()
        if self.pacer.requests or self.pacer.active or self.pacer.queue:
            await self.pacer.close()
            self.pacer = RequestPacer(async_get_clientsession(self.hass))
        self.ready = False
        self.location = location
        state = ap._state(self.hass, self.entry)
        state.location_key = ap._location_key(location)
        state.weather = None
        state.weather_available = False
        state.warning = None
        state.part_data.clear()
        state.part_updated_at.clear()
        state.part_attempted_at.clear()
        state.part_errors.clear()
        state.air_model = ModelEvidence()
        state.polling_diagnostics = {}
        ap._clear_forecast(state)
        country = await self.hass.async_add_executor_job(
            coordinate_country, location.latitude, location.longitude)
        if generation != self.generation:
            return
        self.location = replace(location, country=country)
        if not location.available:
            self.ready = True
            return
        names = []
        if ap.uses_auto_weather(self.entry):
            names.extend(("forecast", "air_model"))
            if country == "DE":
                names.extend(("observations", "air_stations"))
        if ap.uses_auto_warning(self.entry):
            names.insert(0, "warnings")
        # Successful startup is assembled from validated results, not from the
        # fact that one request was sent. Failed jobs get bounded early retries.
        await asyncio.gather(*(self._job(name, bootstrap=True) for name in names))
        if generation != self.generation:
            return
        self.ready = True
        for name in names:
            self.tasks[name] = self.entry.async_create_background_task(
                self.hass, self._loop(name), f"Lüftungsassistent {name} {self.entry.entry_id}")

    async def _cancel_jobs(self):
        if self._watched_store is not None:
            self._watched_store.listeners.discard(self._region_changed)
            self._watched_store = None
            self._region_context = None
        tasks = list(self.tasks.values())
        self.tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _loop(self, name):
        period = PERIODS[name]
        deadline = self.pacer.clock() + period
        failures = 0
        forecast_release = None
        state = ap._state(self.hass, self.entry)
        bootstrap_failed = name in state.part_errors and state.part_errors[name] != "partial_response"
        if name == "air_model":
            await self._retry_partial(state)
        if name != "forecast" and bootstrap_failed:
            if name == "air_model":
                state.air_model.next_poll = dt_util.utcnow() + timedelta(seconds=60)
            await asyncio.sleep(60)
            await self._job(name, deadline=self.pacer.clock() + 30)
            failures = 1
            deadline = self.pacer.clock() + period
        while not self.stopping:
            weight = self.pacer.weights.get(name, (1.0, period))[0]
            # Release early enough to pace the complete job within its existing
            # interval; deadlines are fixed anchors, not completion+interval.
            lead = min(period * 0.9, max(weight * (self.pacer.gap + 20), period * 0.75))
            release = forecast_release if forecast_release is not None else deadline - lead
            delay = max(0, release - self.pacer.clock())
            if name == "air_model":
                state.air_model.next_poll = dt_util.utcnow() + timedelta(seconds=delay)
            await asyncio.sleep(delay)
            ok = await self._job(name, deadline=deadline)
            if not ok and failures < 3 and name != "forecast":
                failures += 1
                retry_delay = (60, 120, 300)[failures - 1]
                if name == "air_model":
                    state.air_model.next_poll = dt_util.utcnow() + timedelta(seconds=retry_delay)
                await asyncio.sleep(retry_delay)
                # Recovery must not monopolize the normal refresh slots.
                await self._job(name, deadline=min(deadline, self.pacer.clock() + 30))
            elif ok:
                failures = 0
                if name == "air_model":
                    await self._retry_partial(state)
            deadline += period
            if deadline <= self.pacer.clock():
                deadline = self.pacer.clock() + period
            forecast_release = None
            if name == "forecast" and ok:
                # After the initial phase distribution, the *actual* preceding
                # success sets this single-request job's freshness deadline.
                # A fixed cycle anchor could otherwise allow a busy warning
                # queue to turn an early previous result stale before its turn.
                updated = ap._state(self.hass, self.entry).forecast_updated_at
                if updated is not None:
                    remaining = (updated + timedelta(seconds=period) - dt_util.utcnow()).total_seconds()
                    deadline = self.pacer.clock() + max(0.0, remaining)
                    forecast_release = deadline - 20.0

    async def _retry_partial(self, state):
        """One grouped retry of the missing fields per continuous partial outage."""
        evidence = state.air_model
        keys = evidence.missing
        if not keys or len(keys) == len(FIELDS) or evidence.retried_partial:
            return
        evidence.retried_partial = True
        evidence.retry_at = dt_util.utcnow() + timedelta(seconds=60)
        try:
            await asyncio.sleep(60)
            await self._job("air_model", keys=keys, deadline=self.pacer.clock() + 30)
        finally:
            evidence.retry_at = None

    async def refresh_warning(self):
        if self.ready and not self.stopping and self.location.available:
            await self._job("warnings", deadline=self.pacer.clock() + 30)

    async def refresh_forecast(self):
        if self.ready and not self.stopping and self.location.available:
            await self._job("forecast", deadline=self.pacer.clock() + 30)

    def _watch_regions(self):
        """One listener per active location, including later offline installs."""
        self._region_context = (self.generation, self.location)
        store = self.hass.data.get(ap.REGION_STORE_KEY)
        if store is not self._watched_store:
            if self._watched_store is not None:
                self._watched_store.listeners.discard(self._region_changed)
            self._watched_store = store
            if store is not None:
                store.listeners.add(self._region_changed)
        self._region_changed()

    def _region_changed(self):
        store = self._watched_store
        state = ap._state(self.hass, self.entry)
        result = state.warning
        if self._region_context != (self.generation, self.location):
            return
        generation, location = self._region_context
        if (self.stopping or not result or not result.pending_feed or not store
                or not store.snapshot or store.snapshot == result.pending_feed[2]):
            return

        def current():
            return (not self.stopping and generation == self.generation and self.location == location
                    and state.warning is result and self._watched_store is store)

        async def recheck():
            async with self.locks["warnings"]:
                if not current():
                    return
                try:
                    updated = await ap.recheck_after_install(self.hass, location, state, result)
                except (OSError, ValueError, TypeError) as exc:
                    _LOGGER.debug("Region refresh unavailable: %s", type(exc).__name__)
                    return
                if updated is None or not current():
                    return
                state.warning = updated
                if updated.available:
                    state.part_updated_at["warnings"] = updated.fetched_at
                    state.part_errors.pop("warnings", None)
                elif updated.error:
                    state.part_errors["warnings"] = updated.error
                if self.ready:
                    await self.publish()

        self.tasks["region_recheck"] = self.entry.async_create_background_task(
            self.hass, recheck(), "Lüftungsassistent local warning check",
        )

    async def _job(self, name, *, bootstrap=False, deadline=None, keys=tuple(FIELDS)):
        if self.locks[name].locked():
            if name == "forecast" and bootstrap:
                self._forecast_waiting = self.generation
                return False
            return True
        generation = self.generation
        try:
            return await self._locked_job(name, bootstrap, deadline, keys)
        finally:
            if (name == "forecast" and self._forecast_waiting == self.generation
                    and not self.stopping and generation != self.generation):
                self._forecast_waiting = None
                await self._job("forecast", bootstrap=True)

    async def _locked_job(self, name, bootstrap, deadline, keys):
        generation = self.generation
        async with self.locks[name]:
            budget = 120.0 if bootstrap else max(20.0, (deadline or self.pacer.clock() + PERIODS[name]) - self.pacer.clock())
            try:
                async with asyncio.timeout(budget):
                    return await self._run_job(name, bootstrap=bootstrap, deadline=deadline, keys=keys)
            except TimeoutError:
                if generation != self.generation or self.stopping:
                    return False
                state = ap._state(self.hass, self.entry)
                state.part_errors[name] = "refresh_budget_exhausted"
                if name == "air_model":
                    state.air_model.failed(keys, state.part_attempted_at[name])
                if name == "forecast":
                    ap._record_forecast_result(state, [], dt_util.utcnow(), "refresh_budget_exhausted", self.entry.title)
                if name == "warnings" and state.warning is not None:
                    state.warning = replace(state.warning, available=False, feed_outage=True,
                        error="refresh_budget_exhausted",
                        source_availability={key: False for key in state.warning.source_availability})
                    if state.warning.pending_feed:
                        self._region_changed()
                if self.ready and not self.stopping:
                    await self.publish()
                return False

    async def _run_job(self, name, *, bootstrap=False, deadline=None, keys=tuple(FIELDS)):
        generation = self.generation
        location = self.location
        state = ap._state(self.hass, self.entry)
        started = dt_util.utcnow()
        state.part_attempted_at[name] = started
        if name == "forecast" and state.forecast_retry_at and state.forecast_retry_at <= started:
            # Claim the expired deadline under the job lock before yielding.
            # Success, failure and timeout all install their own next deadline.
            state.forecast_retry_at = None
        session = self.pacer.job(name, PERIODS[name], deadline or self.pacer.clock() + PERIODS[name],
                                 bootstrap=bootstrap, urgent=name == "warnings")
        ok = False
        last_condition = None

        def current():
            return not self.stopping and generation == self.generation and location == self.location

        async def publish_result():
            nonlocal last_condition
            if not current():
                return
            if self.ready:
                await self.publish()
            elif self.initial_warning_ready is not None:
                # A station can report hail before the remaining fields arrive.
                # The outside coordinator keeps the startup barrier in place.
                condition = state.weather.condition if state.weather else None
                if name == "warnings" or (
                    name in ("observations", "forecast") and condition != last_condition
                ):
                    await self.initial_warning_ready()
                    last_condition = condition

        async def progress(part_result):
            if not current():
                return
            state.part_data[name] = part_result
            state.part_updated_at[name] = started
            await self._compose(state)
            await publish_result()
        try:
            if name == "warnings":
                result = await ap._fetch_auto_warning(self.hass, session, location, location.country, state)
                if generation != self.generation:
                    return False
                state.warning_attempted_at = started
                # An incomplete feed is an outage, never an all-clear.
                previous = state.warning
                if not result.available and previous is not None:
                    if (not result.pending_feed and previous.pending_feed
                            and result.source_availability.get("meteoalarm_auto") is False):
                        result.pending_feed = previous.pending_feed
                        result.feed_outage = True
                    present = {ap._warning_identity(w) for w in result.warnings} | result.retired
                    for old in previous.warnings:
                        if ((result.source_availability.get(old.provider_domain) is False
                             or not result.source_availability)
                                and ap._warning_identity(old) not in present
                                and (not old.expires or old.expires > dt_util.utcnow())
                                and ap._fresh(old.evidence_at or previous.fetched_at, timedelta(hours=1), dt_util.utcnow())):
                            result.warnings.append(old)
                state.warning = result
                if result.pending_feed:
                    self._watch_regions()
                ok = result.available
                if ok:
                    state.part_updated_at[name] = result.fetched_at
            elif name == "observations":
                result = await ap._fetch_dwd_observations(session, location, state, on_progress=progress)
                if not result[1]:
                    raise ValueError("no_valid_station_observations")
            elif name == "air_stations":
                result = await ap._fetch_uba_air_quality(session, location, state, on_progress=progress)
                if not result[0]:
                    raise ValueError("no_valid_air_station_observations")
            elif name == "air_model":
                request_metadata(self.hass, ap._get_json)
                response = await shared_response(
                    self.hass, location, keys,
                    lambda: ap._fetch_coordinate_air_quality(session, location, keys),
                )
                if generation != self.generation:
                    return False
                state.air_model.record(keys, response, started, dt_util.utcnow())
                result = state.air_model.result(dt_util.utcnow())
                # Keep valid peers even if every newly requested field failed.
                valid_response = bool(response[0]) or response[2] is not None
            else:
                result = await ap._get_json(session,
                    ap._OPEN_METEO_DWD if location.country == "DE" else ap._OPEN_METEO_FORECAST,
                    params={"latitude": location.latitude, "longitude": location.longitude,
                        "current": "temperature_2m,relative_humidity_2m,precipitation,weather_code,wind_speed_10m,wind_gusts_10m",
                        "hourly": "temperature_2m,relative_humidity_2m,precipitation_probability,precipitation,weather_code,wind_speed_10m,wind_gusts_10m",
                        "forecast_hours": 36, "timezone": "auto", "timeformat": "unixtime",
                        "wind_speed_unit": "kmh",
                        **({"elevation": location.elevation} if location.elevation is not None else {})})
                if not isinstance(result, dict):
                    raise ValueError("invalid_forecast_response")
                zone = await ap._async_forecast_timezone(result.get("timezone"))
                if generation != self.generation or self.stopping:
                    return False
                points = ap._normalize_open_meteo_hourly(result, zone=zone)
                if not ap._usable_forecast(points, dt_util.utcnow(), dt_util.utcnow()):
                    raise ValueError("incomplete_forecast_response")
                ap._record_forecast_result(state, points, dt_util.utcnow(), None, self.entry.title)
            if not current():
                return False
            if name != "warnings":
                state.part_data[name] = result
                ok = name != "air_model" or valid_response
                if ok:
                    state.part_updated_at[name] = dt_util.utcnow()
                await self._compose(state)
                if not current():
                    return False
            if name == "air_model" and 0 < len(state.air_model.missing) < len(FIELDS):
                state.part_errors[name] = "partial_response"
            elif ok:
                state.part_errors.pop(name, None)
            else:
                state.part_errors[name] = getattr(result, "error", None) or "provider_unavailable"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not current():
                return False
            if name == "air_model":
                state.air_model.failed(keys, started)
            state.part_errors[name] = ap._forecast_error_text(exc)
            _LOGGER.debug("Automatic %s failed for %s: %s", name, self.entry.title, exc)
            if name == "forecast":
                ap._record_forecast_result(state, [], dt_util.utcnow(), str(exc), self.entry.title)
            if name == "warnings":
                previous = state.warning
                state.warning = ap.AutoWarningData(
                    provider_domain=previous.provider_domain if previous else "auto_warning",
                    fetched_at=previous.fetched_at if previous else started,
                    available=False, country=location.country,
                    safety_source_key=ap._safety_location_key("warning", location),
                    warnings=list(previous.warnings) if previous else [], error=str(exc),
                    coverage=previous.coverage if previous else "none",
                    pending_feed=previous.pending_feed if previous else None, feed_outage=True,
                    source_availability={domain: False for domain in previous.source_availability} if previous else {})
                if state.warning.pending_feed:
                    self._region_changed()
        finally:
            session.finish()
            if generation == self.generation:
                state.polling_diagnostics = {**self.pacer.diagnostics(), "sources": {
                    key: {"last_attempt": value.isoformat(),
                          "last_success": state.part_updated_at[key].isoformat() if key in state.part_updated_at else None,
                          "error": state.part_errors.get(key)}
                    for key, value in state.part_attempted_at.items()}}
        await publish_result()
        return ok

    async def _compose(self, state):
        generation = self.generation
        now = dt_util.utcnow()
        def data(name, empty, age=AUTO_PROVIDER_STALE_MAX_AGE):
            return state.part_data.get(name, empty) if ap._fresh(state.part_updated_at.get(name), age, now) else empty
        candidates, observations = data("observations", ([], []))
        weather = await ap._compose_weather(self.location, state, candidates, observations,
            data("forecast", {}), data("air_model", ({}, {}, None), timedelta(hours=3)),
            data("air_stations", ({}, {}), timedelta(hours=3)))
        if generation != self.generation or self.stopping:
            return
        for backups in weather.station_fallback.values():
            for _, meta in backups:
                meta["fetched_at"] = state.part_updated_at["observations"].isoformat()
        for _, meta in weather.model_fallback.values():
            meta["fetched_at"] = state.part_updated_at["forecast"].isoformat()
        for key, source in weather.measurement_sources.items():
            part = "observations" if source.get("provider") == "dwd_station" else "forecast"
            source = dict(source)
            source["fetched_at"] = state.part_updated_at[part].isoformat()
            weather.measurement_sources[key] = source
        weather.fetched_at = max((state.part_updated_at[n] for n in ("observations", "forecast")
                                  if n in state.part_updated_at), default=now)
        # Publish source-specific ages, never the completion time of another job.
        weather.air_quality_updated_at = {
            kind: state.part_updated_at["air_stations" if source.startswith("uba_station:") else "air_model"]
            for kind, source in weather.air_quality_sources.items()}
        for part in ("air_model", "air_stations"):
            result = state.part_data.get(part)
            if result:
                for kind, stamp in getattr(result[0], "fetched_at", {}).items():
                    if kind in weather.air_quality_values:
                        selected_station = weather.air_quality_sources.get(kind, "").startswith("uba_station:")
                        if selected_station == (part == "air_stations"):
                            weather.air_quality_updated_at[kind] = stamp
        if weather.outdoor_co2_ppm is not None and weather.outdoor_co2_updated_at is None:
            weather.outdoor_co2_updated_at = state.part_updated_at.get("air_model")
        previous = state.weather
        if previous is not None and previous.safety_source_key == weather.safety_source_key:
            _merge_weather_fields(previous, weather, now)
            for kind, value in previous.air_quality_values.items():
                old_stamp = previous.air_quality_updated_at.get(kind, previous.fetched_at)
                if (kind not in weather.air_quality_values and ap._fresh(old_stamp, timedelta(hours=3), now)
                        and (kind not in previous.air_quality_observed_at or ap._fresh(
                            previous.air_quality_observed_at[kind], timedelta(hours=3), now))):
                    weather.air_quality_values[kind] = value
                    weather.air_quality_sources[kind] = previous.air_quality_sources.get(kind, "")
                    weather.air_quality_updated_at[kind] = old_stamp
                    if kind in previous.air_quality_observed_at:
                        weather.air_quality_observed_at[kind] = previous.air_quality_observed_at[kind]
            old_co2_stamp = previous.outdoor_co2_updated_at or previous.fetched_at
            if (weather.outdoor_co2_ppm is None and previous.outdoor_co2_ppm is not None
                    and ap._fresh(old_co2_stamp, timedelta(hours=3), now)
                    and (previous.outdoor_co2_observed_at is None or ap._fresh(
                        previous.outdoor_co2_observed_at, timedelta(hours=3), now))):
                weather.outdoor_co2_ppm = previous.outdoor_co2_ppm
                weather.outdoor_co2_source = previous.outdoor_co2_source
                weather.outdoor_co2_updated_at = old_co2_stamp
                weather.outdoor_co2_observed_at = previous.outdoor_co2_observed_at
        weather.available = bool(weather.measurement_sources)
        state.weather = weather
        state.weather_available = weather.available

    async def close(self):
        self.stopping = True
        self.generation += 1
        await self._cancel_jobs()
        await self.pacer.close()
