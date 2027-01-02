"""Shared outside/weather/warning coordinator per local advisor."""
from __future__ import annotations

from collections.abc import Callable
import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import logging
import sqlite3

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_CORE_CONFIG_UPDATE
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_point_in_utc_time, async_track_state_change_event, async_track_time_interval,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .air_quality import get_air_quality_tracker
from .auto_providers import (
    auto_forecast_next_update, auto_warning_data, uses_auto_warning, uses_auto_weather,
)
from .const import (
    CONF_MANUAL_OUTDOOR,
    CONF_LOCATION_TRACKER,
    CONF_OUTDOOR_CO2,
    CONF_OUTDOOR_HUMIDITY,
    CONF_OUTDOOR_TEMP,
    CONF_OUTDOOR_WIND,
    CONF_OUTDOOR_GUST,
    CONF_OUTDOOR_RAIN,
    CONF_OUTDOOR_PM25,
    CONF_OUTDOOR_PM10,
    CONF_OUTDOOR_VOC,
    CONF_OUTDOOR_NO2,
    CONF_OUTDOOR_O3,
    CONF_RAIN_NOW,
    CONF_RAIN_SOON,
    CONF_WEATHER,
    CONF_WEATHER_DANGER,
    CONF_WARNING_SOURCE,
    CONF_WEATHER_REASON,
    CONF_NINA_STATUS,
    DATA_OUTSIDE_COORDINATORS,
    DOMAIN,
    FORECAST_REFRESH_INTERVAL,
)
from .location import (
    LOCATION_MOBILE_STALE_HOLD,
    EffectiveLocation,
    effective_location,
    materially_changed,
)
from .providers import (
    NINA_DETAILS_CACHE_MAX_AGE,
    WeatherAssessment,
    WarningAssessment,
    async_refresh_hourly_forecast,
    async_refresh_nina_details,
    weather_assessment,
    warning_assessment,
)
from .safety_state import async_apply_persistent_safety_state, async_check_nina_revisions

_LOGGER = logging.getLogger(__name__)
_MANUAL_TIMEOUT = 20
_RETRY_DELAY = timedelta(minutes=1)


@dataclass(slots=True)
class OutsideSnapshot:
    weather: WeatherAssessment
    warnings: WarningAssessment
    # The room reads local CO₂ directly. Include its effective value and
    # provenance in equality, even if the cached model itself did not change.
    selected_co2: tuple = ()
    sample_stamps: dict | None = None


def _uses_home_assistant_nina(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    source = entry.data.get(CONF_WARNING_SOURCE)
    if not isinstance(source, str) or not source:
        return False
    source_entry = hass.config_entries.async_get_entry(source)
    return source_entry is not None and source_entry.domain == "nina"


def _configured_outside_entities(entry: ConfigEntry) -> set[str]:
    entities: set[str] = set()
    manual = entry.data.get(CONF_MANUAL_OUTDOOR)
    if isinstance(manual, dict):
        for key in (
            CONF_OUTDOOR_TEMP, CONF_OUTDOOR_HUMIDITY, CONF_OUTDOOR_CO2,
            CONF_OUTDOOR_WIND, CONF_OUTDOOR_GUST, CONF_OUTDOOR_RAIN,
            CONF_OUTDOOR_PM25, CONF_OUTDOOR_PM10, CONF_OUTDOOR_VOC,
            CONF_OUTDOOR_NO2, CONF_OUTDOOR_O3,
        ):
            value = manual.get(key)
            if isinstance(value, str) and value:
                entities.add(value)
    for key in (
        CONF_OUTDOOR_TEMP,
    CONF_OUTDOOR_WIND,
    CONF_OUTDOOR_GUST,
    CONF_OUTDOOR_RAIN,
    CONF_OUTDOOR_PM25,
    CONF_OUTDOOR_PM10,
    CONF_OUTDOOR_VOC,
    CONF_OUTDOOR_NO2,
    CONF_OUTDOOR_O3,
        CONF_OUTDOOR_HUMIDITY,
        CONF_OUTDOOR_CO2,
        CONF_WEATHER_DANGER,
        CONF_WEATHER_REASON,
        CONF_NINA_STATUS,
        CONF_RAIN_NOW,
        CONF_RAIN_SOON,
    ):
        value = entry.data.get(key)
        if isinstance(value, str) and value:
            entities.add(value)
    tracker = entry.data.get(CONF_LOCATION_TRACKER)
    if isinstance(tracker, str) and tracker:
        entities.add(tracker)
    return entities


class LueftungsberaterOutsideCoordinator(DataUpdateCoordinator[OutsideSnapshot]):
    """Normalize outside information once and fan it out to every room."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}_outside",
            update_interval=None,
            always_update=False,
        )
        self.entry = entry
        self._unsubs: list[Callable[[], None]] = []
        self._source_unsub: Callable[[], None] | None = None
        self._source_entities: set[str] = set()
        self._registry_refresh_pending = False
        self._started = False
        self._forecast_retry_unsub: Callable[[], None] | None = None
        self._forecast_retry_at: datetime | None = None
        self._forecast_task: asyncio.Task | None = None
        self._accepted_location: EffectiveLocation | None = None
        self._last_valid_mobile_location: EffectiveLocation | None = None
        self._automatic = None
        self._location_task = None
        self._location_generation = 0
        self._location_retry_at: datetime | None = None
        self._manual_retries: dict[str, datetime] = {}
        self._check_initial_details = False
        self._warning_transition_unsub = None
        self._warning_transition_at = None
        self._nina_retry = False
        self._nina_flush: asyncio.Handle | None = None
        self._nina_event = False
        self._startup_nina_wake: asyncio.Event | None = None
        self._manual_starting = False
        self._manual_pending = False
        self._manual_task = None
        self._initial_refresh_completed = False
        self._awaiting_automatic = False
        self._awaiting_manual = False

    def _candidate_location(self) -> EffectiveLocation:
        """Return the throttled source candidate without jumping home on GPS loss."""
        current = effective_location(self.hass, self.entry)
        tracker = str(self.entry.data.get(CONF_LOCATION_TRACKER) or "").strip()
        if not tracker or tracker.startswith("zone."):
            # An unavailable static zone is not a mobile GPS outage. Never
            # replace it with a cached fix or silently fall back to Home.
            self._last_valid_mobile_location = None
            return current
        if (self._last_valid_mobile_location is not None
                and self._last_valid_mobile_location.source != tracker):
            self._last_valid_mobile_location = None
        previous = self._last_valid_mobile_location
        now = dt_util.utcnow()
        if current.source == tracker and current.position_valid:
            age = now - current.updated_at
            if (timedelta(0) <= age <= LOCATION_MOBILE_STALE_HOLD
                    and (previous is None or current.updated_at > previous.updated_at)):
                # Store held startup fixes, too. Never renew a fix by reading it.
                previous = self._last_valid_mobile_location = replace(current, available=True)
            elif age > LOCATION_MOBILE_STALE_HOLD:
                state = self.hass.states.get(tracker)
                if state and not {"gps_timestamp", "location_updated_at"}.intersection(state.attributes):
                    # With no GPS time, a backwards jump of the HA report clock
                    # past the hold limit invalidates the implicit time base.
                    previous = self._last_valid_mobile_location = None
        if previous is not None and timedelta(0) <= now - previous.updated_at <= LOCATION_MOBILE_STALE_HOLD:
            return previous
        return replace(previous or current, available=False)

    async def _async_update_data(self) -> OutsideSnapshot:
        starting = self.hass.state in (CoreState.not_running, CoreState.starting)
        candidate_location = self._candidate_location()
        changed = materially_changed(self._accepted_location, candidate_location)
        previous = self._accepted_location
        # A newer stationary GPS fix renews freshness, without invalidating the
        # location-specific cache or starting another provider request.
        if (previous is not None and candidate_location.source.startswith("device_tracker.")
                and candidate_location.updated_at > previous.updated_at
                and all(getattr(previous, key) == getattr(candidate_location, key) for key in
                        ("source", "available", "latitude", "longitude", "elevation", "position_valid"))):
            self._accepted_location = candidate_location
            changed = False
        if changed:
            self._accepted_location = candidate_location
        if self._automatic is None and (uses_auto_weather(self.entry) or uses_auto_warning(self.entry)):
            from .auto_polling import AutomaticPolling
            self._automatic = AutomaticPolling(self.hass, self.entry, self.async_request_refresh)
            location = self._accepted_location or candidate_location
            if starting:
                self._queue_automatic_start(location)
            else:
                await self._start_automatic(location, self._location_generation)
        elif changed and self._automatic is not None:
            # Only real moves or loss of location reach this path. Old-area
            # warnings must never be treated as current-area evidence while a
            # new location is being bootstrapped in the background.
            from .auto_providers import _state, _clear_forecast
            state = _state(self.hass, self.entry)
            state.weather = None
            state.weather_available = False
            state.warning = None
            _clear_forecast(state)
            self._queue_automatic_start(candidate_location)
        elif (self._started and self._location_retry_at is not None
                and dt_util.utcnow() >= self._location_retry_at
                and (self._location_task is None or self._location_task.done())):
            self._queue_automatic_start(self._accepted_location or candidate_location)
        self._schedule_forecast_retry()
        if not self._initial_refresh_completed:
            self._awaiting_manual = (
                (not uses_auto_weather(self.entry) and bool(self.entry.data.get(CONF_WEATHER))
                 and self.hass.services.has_service("weather", "get_forecasts"))
                or (_uses_home_assistant_nina(self.hass, self.entry)
                    and self.hass.services.has_service("nina", "get_details"))
            )
            if not self._awaiting_manual:
                self._check_initial_details = _uses_home_assistant_nina(self.hass, self.entry)
                # Without a detail service this only reconciles the local slot cache.
                _, self._nina_retry = await async_refresh_nina_details(self.hass, self.entry)
            self._initial_refresh_completed = True
        weather = weather_assessment(self.hass, self.entry)
        await async_check_nina_revisions(self.hass, self.entry, self._accepted_location)
        warnings = warning_assessment(self.hass, self.entry)
        # A previously confirmed hard safety lock must survive a temporary
        # provider outage, an integration reload and a Home Assistant restart.
        # Only normalized hard-safety state is persisted; explicit provider
        # clears still win immediately.
        await async_apply_persistent_safety_state(
            self.hass, self.entry, weather, warnings
        )
        if self._check_initial_details:
            self._check_initial_details = False
            if warnings.nina_details_missing:
                self._manual_retries["nina"] = dt_util.utcnow() + _RETRY_DELAY
        if self._location_retry_at is not None:
            if uses_auto_warning(self.entry):
                warnings.provider_error = "country_unresolved"
            if uses_auto_weather(self.entry):
                weather.forecast_error = "country_unresolved"
        if "weather" in self._manual_retries:
            weather.forecast_error = "manual_forecast_unavailable"
            weather.forecast_data_status = "unavailable"
        if "nina" in self._manual_retries:
            warnings.provider_error = "nina_details_unavailable"
        if self._awaiting_automatic or self._awaiting_manual or self._manual_retries:
            weather.startup_pending = True
            waiting_for_warnings = (
                self._awaiting_automatic and uses_auto_warning(self.entry)
                and auto_warning_data(self.hass, self.entry) is None
            ) or (
                self._awaiting_manual and _uses_home_assistant_nina(self.hass, self.entry)
                and warnings.provider_availability.get(self.entry.data[CONF_WARNING_SOURCE]) is False
            )
            if waiting_for_warnings and not warnings.provider_error:
                warnings.provider_error = "startup_pending"
        self._schedule_warning_transition(warnings)
        tracker = get_air_quality_tracker(self.hass, self.entry)
        if tracker is not None and weather.air_quality_values:
            tracker.observe(weather.air_quality_values)
        from .runtime import outdoor_co2_reading

        # A physical measurement can advance while its value stays equal.
        # Avoid treating unrelated attributes (e.g. battery) as measurements.
        stamps = {}
        for source in _configured_outside_entities(self.entry) | weather.source_entities:
            state = self.hass.states.get(source)
            if state is not None:
                for key in ("observation_at", "observation_time", "measurement_timestamp"):
                    if key in state.attributes:
                        stamps[source] = state.attributes[key]
                        break
        return OutsideSnapshot(
            weather, warnings, outdoor_co2_reading(self.hass, self.entry, weather), stamps
        )

    async def async_start(self) -> None:
        if self._started:
            return
        self._started = True
        try:
            await self.async_config_entry_first_refresh()
            self._replace_source_listener()
        except (Exception, asyncio.CancelledError):
            # A retry must create/start a fresh runtime, not reuse an object that
            # still claims it started successfully. Any listener installed before
            # the failure is local to this temporary object and can be removed now.
            self._started = False
            self._cancel_forecast_retry()
            if self._source_unsub is not None:
                self._source_unsub()
                self._source_unsub = None
            while self._unsubs:
                self._unsubs.pop()()
            raise

        # Provider integrations can add/rename/remove entities after this
        # coordinator has started. Re-discover sources on registry changes so a
        # newly created NINA/weather entity becomes event-driven without a
        # Lüftungsassistent reload. Registry changes are rare and are collapsed
        # while one refresh is already pending.
        self._unsubs.append(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED,
                self._handle_registry_change,
            )
        )
        # Home location changes are already an HA core event. No polling and no
        # copied coordinates are required for normal house installations.
        self._unsubs.append(
            self.hass.bus.async_listen(
                EVENT_CORE_CONFIG_UPDATE,
                self._handle_home_location_change,
            )
        )

        # Local time/expiry reevaluation performs no automatic-provider I/O.
        self._unsubs.append(async_track_time_interval(
            self.hass, self._handle_local_tick, timedelta(minutes=1)))
        if not uses_auto_weather(self.entry):
            self._unsubs.append(async_track_time_interval(
                self.hass, self._handle_forecast_tick, FORECAST_REFRESH_INTERVAL))
        if _uses_home_assistant_nina(self.hass, self.entry):
            self._unsubs.append(async_track_time_interval(
                self.hass, self._handle_nina_detail_tick, NINA_DETAILS_CACHE_MAX_AGE))

        if self._awaiting_manual:
            self._queue_manual_refresh()

    @callback
    def _queue_automatic_start(self, location):
        self._location_generation += 1
        self._location_retry_at = None
        self._awaiting_automatic = True
        self._automatic.initial_warning_ready = self.async_refresh
        if self._location_task is not None:
            self._location_task.cancel()
        self._location_task = self._create_background_task(
            self._restart_automatic(location, self._location_generation),
            f"Lüftungsassistent location bootstrap {self.entry.entry_id}",
        )

    async def _start_automatic(self, location, generation):
        try:
            await self._automatic.start(location)
        except (sqlite3.Error, OSError) as exc:
            if self._started and generation == self._location_generation:
                self._awaiting_automatic = True
                self._location_retry_at = dt_util.utcnow() + _RETRY_DELAY
                _LOGGER.warning("Automatic provider setup failed (%s), retry scheduled", type(exc).__name__)

    async def _restart_automatic(self, location, generation):
        await self._start_automatic(location, generation)
        if self._started and generation == self._location_generation:
            if self._location_retry_at is None:
                self._automatic.initial_warning_ready = None
                self._awaiting_automatic = False
            await self.async_refresh()

    async def _manual_call(self, source, refresh, **kwargs):
        """Bound each service independently. Keep failed sources pending until recovery."""
        retries = getattr(self, "_manual_retries", {})
        deferred = retries.get(source)
        if deferred and dt_util.utcnow() < deferred and not kwargs.get("retry_new"):
            return False, False
        try:
            async with asyncio.timeout(_MANUAL_TIMEOUT):
                result = await refresh(self.hass, self.entry, **kwargs)
        except TimeoutError:
            _LOGGER.warning("Manual %s retrieval timed out, retry scheduled", source)
        else:
            if source == "nina" and (deferred or self._awaiting_manual):
                self._check_initial_details = _uses_home_assistant_nina(self.hass, self.entry)
            if result is not False and not (source == "weather" and deferred and result is None):
                retries.pop(source, None)
                return result
        self._manual_retries[source] = dt_util.utcnow() + _RETRY_DELAY
        return False, False

    async def _initial_manual_sources(self) -> tuple[bool, bool]:
        """Process new NINA slots while the first forecast is in flight."""
        wake = self._startup_nina_wake = asyncio.Event()
        forecast_ready = False

        def forecast_finished(_task):
            nonlocal forecast_ready
            forecast_ready = True
            wake.set()

        first = True
        changed = mismatch = False
        try:
            async with asyncio.TaskGroup() as group:
                forecast = group.create_task(self._manual_call("weather", async_refresh_hourly_forecast))
                forecast.add_done_callback(forecast_finished)
                while self._started:
                    wake.clear()
                    if self._nina_flush is not None:
                        # Wait for the complete batch of slots before releasing startup.
                        await wake.wait()
                    elif first or self._nina_event:
                        first = False
                        retry_new = self._nina_event
                        self._nina_event = False
                        changed, mismatch = await self._manual_call(
                            "nina", async_refresh_nina_details, retry_new=retry_new
                        )
                        if self._started and changed and not forecast.done():
                            await self.async_refresh()
                    elif forecast_ready:
                        break
                    else:
                        await wake.wait()
        finally:
            self._startup_nina_wake = None
        return changed, mismatch

    async def _refresh_manual(self, *, retry: bool = False) -> None:
        while self._started:
            self._manual_pending = False
            initial = self._awaiting_manual
            failed = set(getattr(self, "_manual_retries", ()))
            if initial or ("weather" in failed and not retry):
                # A recovering warning service must not wait behind a stalled forecast.
                self._awaiting_manual = True
                changed, mismatch = await self._initial_manual_sources()
            else:
                if not retry:
                    await self._manual_call("weather", async_refresh_hourly_forecast)
                if not self._started:
                    return
                if getattr(self, "_nina_event", False):
                    self._nina_event = False
                    changed, mismatch = await self._manual_call("nina", async_refresh_nina_details, retry_new=True)
                else:
                    changed, mismatch = await self._manual_call("nina", async_refresh_nina_details)
            if not self._started:
                return
            self._awaiting_manual = False
            self._nina_retry = mismatch and not retry
            if changed or initial or failed != set(getattr(self, "_manual_retries", ())):
                # The slot event may already have used the debounce interval.
                await self.async_refresh()
            else:
                await self.async_request_refresh()
            if not self._manual_pending:
                return
            retry = False

    @callback
    def _manual_finished(self, task) -> None:
        if self._manual_task is not task:
            return
        self._manual_task = None
        if self._started and self._manual_pending and not task.cancelled():
            self._queue_manual_refresh()

    @callback
    def _queue_manual_refresh(self, *, retry: bool = False) -> None:
        if not self._started:
            return
        if self._manual_starting or (self._manual_task is not None and not self._manual_task.done()):
            self._manual_pending = True
            return
        self._manual_pending = False
        self._manual_starting = True
        try:
            # HA can run the coroutine to completion before returning its task.
            task = self._create_background_task(
                self._refresh_manual(retry=retry), f"Lüftungsassistent manual providers {self.entry.entry_id}")
        finally:
            self._manual_starting = False
        self._manual_task = task
        if task.done():
            self._manual_finished(task)
        else:
            task.add_done_callback(self._manual_finished)

    @callback
    def _handle_local_tick(self, _now):
        if self._started:
            due = {key for key, when in getattr(self, "_manual_retries", {}).items()
                   if when <= dt_util.utcnow()}
            if self._nina_retry or due:
                # Reuse the minute tick for mismatched IDs and failed services.
                self._nina_retry = False
                self._queue_manual_refresh(retry="weather" not in due)
            self._create_background_task(self.async_request_refresh(),
                f"Lüftungsassistent cache expiry {self.entry.entry_id}")

    @callback
    def _schedule_warning_transition(self, warnings):
        due = getattr(warnings, "next_transition_at", None)
        if due == self._warning_transition_at:
            return
        if self._warning_transition_unsub is not None:
            self._warning_transition_unsub()
            self._warning_transition_unsub = None
        self._warning_transition_at = due
        if due is not None and self._started:
            self._warning_transition_unsub = async_track_point_in_utc_time(
                self.hass, self._handle_warning_transition, due)

    @callback
    def _handle_warning_transition(self, now):
        self._warning_transition_unsub = None
        self._warning_transition_at = None
        if self._started:
            self._create_background_task(self.async_refresh(),
                f"Lüftungsassistent warning time {self.entry.entry_id}")


    @callback
    def _create_background_task(self, target, name: str):
        # Home Assistant 2026.6+ provides lifecycle-bound task creation on
        # ConfigEntry. The integration's declared minimum already guarantees
        # this API, so do not fall back to hass.async_create_task (which could
        # outlive entry unload).
        return self.entry.async_create_background_task(self.hass, target, name)

    def _replace_source_listener(self) -> None:
        """Subscribe to the currently discovered outside/provider entities."""
        sources = _configured_outside_entities(self.entry)
        if self.data is not None:
            sources.update(self.data.weather.source_entities)
            sources.update(self.data.warnings.source_entities)
        sources.discard("")

        if sources == self._source_entities:
            return
        if self._source_unsub is not None:
            self._source_unsub()
            self._source_unsub = None
        self._source_entities = sources
        if sources:
            self._source_unsub = async_track_state_change_event(
                self.hass,
                sources,
                self._handle_source_change,
            )

    async def _async_refresh_after_registry_change(self) -> None:
        try:
            await self.async_request_refresh()
            # Unload may have happened while the refresh awaited provider I/O.
            # Never recreate listeners after shutdown.
            if self._started:
                self._replace_source_listener()
        finally:
            self._registry_refresh_pending = False

    @callback
    def _handle_registry_change(self, event: Event) -> None:
        if self._registry_refresh_pending or not self._started:
            return
        entity_id = str(event.data.get("entity_id") or "")
        registry_entry = er.async_get(self.hass).async_get(entity_id) if entity_id else None
        # Our own room/result entities are not provider sources and are created
        # during setup, so ignore those registry events to avoid a refresh loop.
        if registry_entry is not None and registry_entry.config_entry_id == self.entry.entry_id:
            return
        self._registry_refresh_pending = True
        self._create_background_task(
            self._async_refresh_after_registry_change(),
            f"Lüftungsassistent provider discovery {self.entry.entry_id}",
        )

    @callback
    def _cancel_forecast_retry(self) -> None:
        if self._forecast_retry_unsub is not None:
            self._forecast_retry_unsub()
            self._forecast_retry_unsub = None
        self._forecast_retry_at = None

    @callback
    def _schedule_forecast_retry(self) -> None:
        if not self._started or (self._forecast_task and not self._forecast_task.done()):
            return
        due = auto_forecast_next_update(self.hass, self.entry)
        if due == self._forecast_retry_at:
            return
        self._cancel_forecast_retry()
        if due is not None:
            self._forecast_retry_at = due
            self._forecast_retry_unsub = async_track_point_in_utc_time(
                self.hass, self._handle_forecast_retry, due,
            )

    @callback
    def _handle_forecast_retry(self, _now) -> None:
        self._forecast_retry_unsub = None
        self._forecast_retry_at = None
        if self._started and (self._forecast_task is None or self._forecast_task.done()):
            # A simultaneous expiry tick can see the same overdue retry before
            # the provider publishes. Keep a single owner until it has finished.
            self._forecast_task = self._create_background_task(
                self._automatic.refresh_forecast() if self._automatic is not None
                else self.async_request_refresh(),
                f"Lüftungsassistent forecast retry {self.entry.entry_id}",
            )
            self._forecast_task.add_done_callback(self._forecast_finished)

    @callback
    def _forecast_finished(self, task: asyncio.Task) -> None:
        if self._forecast_task is task:
            self._forecast_task = None
            if self._started and not task.cancelled() and task.exception() is None:
                self._schedule_forecast_retry()

    @callback
    def _handle_forecast_tick(self, _now) -> None:
        self._queue_manual_refresh()

    @callback
    def _handle_nina_detail_tick(self, _now) -> None:
        self._queue_manual_refresh()

    @callback
    def _handle_auto_warning_tick(self, _now) -> None:
        if self._started and self._automatic is not None:
            self._create_background_task(self._automatic.refresh_warning(),
                f"Lüftungsassistent warnings {self.entry.entry_id}")

    @callback
    def _handle_source_change(self, event: Event) -> None:
        if not self._started:
            return
        entity_id = event.data.get("entity_id")
        if (self.data is not None and entity_id in self.data.warnings.source_entities
                and _uses_home_assistant_nina(self.hass, self.entry)):
            # NINA publishes the slots of one update synchronously, one by one.
            if self._nina_flush is None:
                self._nina_flush = self.hass.loop.call_soon(self._flush_nina_changes)
            return
        self._refresh_changed_source(event)

    @callback
    def _flush_nina_changes(self) -> None:
        self._nina_flush = None
        if self._started:
            self._nina_event = True
            self._refresh_changed_source(None)

    @callback
    def _refresh_changed_source(self, event: Event | None) -> None:
        if event is None and (wake := getattr(self, "_startup_nina_wake", None)) is not None:
            wake.set()
        else:
            self._queue_manual_refresh()
        tracker = str(self.entry.data.get(CONF_LOCATION_TRACKER) or "")
        if tracker and event is not None and event.data.get("entity_id") == tracker:
            current = self._candidate_location()
            if not materially_changed(self._accepted_location, current):
                return
        self._create_background_task(
            self.async_request_refresh(),
            f"Lüftungsassistent outside update {self.entry.entry_id}",
        )

    @callback
    def _handle_home_location_change(self, _event: Event) -> None:
        if not self._started or self.entry.data.get(CONF_LOCATION_TRACKER):
            return
        current = self._candidate_location()
        if not materially_changed(self._accepted_location, current):
            return
        self._create_background_task(
            self.async_request_refresh(),
            f"Lüftungsassistent Home location update {self.entry.entry_id}",
        )

    async def async_shutdown(self) -> None:
        # Prevent already-queued callbacks from scheduling fresh work while the
        # coordinator tears down its listeners.
        self._started = False
        self._location_generation += 1
        self._location_retry_at = None
        self._nina_retry = False
        self._manual_pending = False
        self._nina_event = False
        if self._nina_flush is not None:
            self._nina_flush.cancel()
            self._nina_flush = None
        self._cancel_forecast_retry()
        if self._warning_transition_unsub is not None:
            self._warning_transition_unsub()
            self._warning_transition_unsub = None
        pending = [task for task in (self._location_task, self._manual_task, self._forecast_task) if task is not None]
        for task in pending:
            if task is not None:
                task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if self._automatic is not None:
            await self._automatic.close()
        if self._source_unsub is not None:
            self._source_unsub()
            self._source_unsub = None
        self._source_entities.clear()
        while self._unsubs:
            self._unsubs.pop()()
        self._registry_refresh_pending = False
        await super().async_shutdown()


async def async_get_or_create_outside_coordinator(
    hass: HomeAssistant, entry: ConfigEntry
) -> LueftungsberaterOutsideCoordinator:
    store = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_OUTSIDE_COORDINATORS, {})
    coordinator = store.get(entry.entry_id)
    if coordinator is not None:
        return coordinator
    coordinator = LueftungsberaterOutsideCoordinator(hass, entry)
    try:
        await coordinator.async_start()
    except (Exception, asyncio.CancelledError):
        try:
            await coordinator.async_shutdown()
        except Exception:  # noqa: BLE001 - preserve the original setup error
            _LOGGER.debug("Unable to clean up failed outside coordinator setup", exc_info=True)
        raise
    store[entry.entry_id] = coordinator
    return coordinator


def get_outside_coordinator(
    hass: HomeAssistant, entry: ConfigEntry
) -> LueftungsberaterOutsideCoordinator | None:
    return hass.data.get(DOMAIN, {}).get(DATA_OUTSIDE_COORDINATORS, {}).get(entry.entry_id)


async def async_stop_outside_coordinator(hass: HomeAssistant, entry: ConfigEntry) -> None:
    coordinator = hass.data.get(DOMAIN, {}).get(DATA_OUTSIDE_COORDINATORS, {}).pop(entry.entry_id, None)
    if coordinator is not None:
        await coordinator.async_shutdown()
