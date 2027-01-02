"""Shared event-driven room coordinator for Lüftungsassistent."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_report_event,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import reason_rotation
from .air_sensors import classify_absolute
from .const import CONF_DISPLAY_MODE, DEFAULT_DISPLAY_MODE, MIN_CONFIRMED_AIRING
from .airing import get_tracker, tracker_signal
from .air_exchange import RoomAirPattern
from .window_colors import ShortAiringColorGuard
from .auto_providers import uses_auto_weather
from .co2 import co2_tracker_signal, get_co2_tracker
from .co2_hysteresis import (
    Co2HysteresisState,
    Co2MinimumAiringState,
)
from .reason_sessions import (
    HumiditySessionState,
    IndoorAirSessionState,
    EffectivenessSessionState,
)
from .engine import humidity_airing_can_improve, temperature_need_applicable
from .const import (
    CONF_CO2,
    CONF_INDOOR_HUMIDITY,
    CONF_PASSIVE_VENTILATION,
    CONF_NIGHT_START_HOUR,
    CONF_NIGHT_START_TIME,
    CONF_NIGHT_END_TIME,
    CONF_SURFACE_TEMP,
    CONF_WINDOWS,
    DATA_COORDINATORS,
    DECISION_MEMORY_TTL,
    DEFAULT_NIGHT_START_HOUR,
    DEFAULT_NIGHT_END_TIME,
    DOMAIN,
    MOLD_SAMPLE_INTERVAL,
    STORAGE_VERSION,
)
from .notifications import (
    _assistant_warning_fingerprint,
    async_handle_room_notification,
    clear_room_notification_state,
)
from .time_utils import clamp_not_future, timestamp_is_fresh, utc_timeline
from .outside import async_get_or_create_outside_coordinator, get_outside_coordinator
from .night import (
    NightAdvice,
    checked_night_advice,
    display_interval,
    night_temperature_need,
    stabilize_night_advice,
)
from .transition_guard import confirm
from .engine import high_co2_demand
from .runtime import RoomSnapshot, build_room_snapshot, room_co2_window_values, room_source_entities

_LOGGER = logging.getLogger(__name__)

_CO2_MINIMUM_GREEN_START_MODES = {
    "co2_kritisch",
    "co2_lueften",
    "co2_lueften_mit_nachteil",
}
_CO2_MINIMUM_CAUTION_START_MODES = {
    "co2_kritisch_vorsicht",
    "co2_abwaegung",
}


def _particulate_effectiveness_context(
    values: dict[str, Any], active_reasons: set[str] | list[str] | tuple[str, ...]
) -> tuple[bool, float | None, float, bool]:
    """Return PM effectiveness inputs using the runtime's canonical pollutant keys.

    The concentration remains observable while the PM reason is temporarily
    suppressed so a quiet phase can expire and a renewed deterioration can
    re-arm it before the timer ends.
    """
    pollutant = str(values.get("indoor_air_quality_pollutant") or "").lower()
    pm25 = pollutant in {"pm2_5", "pm25", "pm2.5"}
    particulate = pm25 or pollutant == "pm10"
    active = particulate and any(
        reason in {"indoor_air", "indoor_air_urgent"} for reason in active_reasons
    )
    raw_value = values.get("indoor_air_quality_value")
    metric = None
    if particulate and raw_value is not None:
        try:
            metric = float(raw_value)
        except (TypeError, ValueError):
            metric = None
    min_improvement = 2.0 if pm25 else 3.0
    urgent = (
        particulate
        and str(values.get("indoor_air_quality") or "unknown") == "very_poor"
    )
    return active, metric, min_improvement, urgent


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt_util.parse_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.UTC)
    return parsed


def _clock_from_value(value: Any, fallback: str) -> tuple[int, int]:
    if isinstance(value, str):
        parts = value.split(":")
        try:
            return max(0, min(23, int(parts[0]))), max(0, min(59, int(parts[1])))
        except (ValueError, IndexError):
            pass
    try:
        hour, minute = str(fallback).split(":", 1)
        return max(0, min(23, int(hour))), max(0, min(59, int(minute)))
    except (TypeError, ValueError):
        return 0, 0


def _night_clock(subentry: ConfigSubentry) -> tuple[int, int]:
    raw = subentry.data.get(CONF_NIGHT_START_TIME)
    if raw is not None:
        return _clock_from_value(raw, f"{DEFAULT_NIGHT_START_HOUR:02d}:00")
    try:
        hour = int(subentry.data.get(CONF_NIGHT_START_HOUR, DEFAULT_NIGHT_START_HOUR))
    except (TypeError, ValueError):
        hour = DEFAULT_NIGHT_START_HOUR
    return max(0, min(23, hour)), 0


def _night_end_clock(subentry: ConfigSubentry) -> tuple[int, int]:
    return _clock_from_value(
        subentry.data.get(CONF_NIGHT_END_TIME),
        DEFAULT_NIGHT_END_TIME,
    )


class LueftungsberaterRoomCoordinator(DataUpdateCoordinator[RoomSnapshot]):
    """Compute one shared room snapshot whenever one of its inputs changes."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{subentry.subentry_id}",
            update_interval=None,
            always_update=False,
        )
        self.entry = entry
        self.subentry = subentry
        self._unsubs: list[Callable[[], None]] = []
        self._confirmation = None
        self._report_unsub = None
        self._source_state_unsub: Callable[[], None] | None = None
        self._notification_tasks: set[asyncio.Task[Any]] = set()
        self._pending_notifications = {}
        # Initial room refreshes run before every room coordinator exists. Keep
        # assistant-wide warning notifications suspended until async_setup_entry
        # explicitly releases all rooms together; otherwise a later room with an
        # open contact can be mistaken for "all windows closed".
        self._notifications_enabled = False
        self._started = False
        self._previous_mode: str | None = None
        self._co2_high_band = False
        self._co2_band_source = None
        self._previous_decision_need: str | None = None
        self._previous_mode_at: datetime | None = None
        self._co2_hysteresis = Co2HysteresisState()
        self._co2_minimum_airing = Co2MinimumAiringState()
        self._co2_window_since: datetime | None = None
        self._humidity_session = HumiditySessionState()
        self._temperature_session = EffectivenessSessionState()
        self._reset_particles()
        self._indoor_air_session = IndoorAirSessionState()
        self._air_pattern = RoomAirPattern()
        self._color_guard = ShortAiringColorGuard()
        self._reason_memory = {}
        self._reason_unsub = None
        self._reason_due = None
        self._co2_hysteresis_unsub: Callable[[], None] | None = None
        self._humidity_session_unsub: Callable[[], None] | None = None
        self._effectiveness_session_unsub: Callable[[], None] | None = None
        self._indoor_air_session_unsub: Callable[[], None] | None = None
        self._air_observation_unsub: Callable[[], None] | None = None
        self._night_memory: NightAdvice | None = None
        self._night_memory_start: datetime | None = None
        self._night_memory_end: datetime | None = None
        self._memory_store_readonly = False
        self._memory_store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION,
            f"{DOMAIN}.decision.{entry.entry_id}.{subentry.subentry_id}",
        )

    def _create_background_task(self, target, name: str):
        # Home Assistant 2026.6+ provides lifecycle-bound task creation on
        # ConfigEntry. The integration's declared minimum already guarantees
        # this API, so do not fall back to hass.async_create_task (which could
        # outlive entry unload).
        return self.entry.async_create_background_task(self.hass, target, name)

    def _queue_notification(self, snapshot: RoomSnapshot) -> None:
        if not self._notifications_enabled:
            return
        pending = self._pending_notifications
        result = snapshot.result
        key = (
            result.mode if result else None, result.recommendation_key if result else None,
            result.safety_lock if result else None, snapshot.values.get("window_open"),
            snapshot.values.get("window_data_status"), snapshot.warnings.warning_notice_kind,
            _assistant_warning_fingerprint(snapshot, None),
        )
        if key in pending:
            pending[key] = snapshot
            return
        pending[key] = snapshot

        async def deliver():
            try:
                while (current := pending.get(key)) is not None:
                    pending[key] = None
                    await async_handle_room_notification(self.hass, self.entry, self.subentry, current)
            finally:
                pending.pop(key, None)

        task = self._create_background_task(
            deliver(),
            f"Lüftungsassistent notification check {self.subentry.subentry_id}",
        )
        if isinstance(task, asyncio.Task):
            self._notification_tasks.add(task)
            task.add_done_callback(self._notification_tasks.discard)

    def enable_notifications(self) -> None:
        """Release startup notification barrier once all room snapshots exist."""
        if self._notifications_enabled:
            return
        self._notifications_enabled = True
        if self.data is not None:
            self._queue_notification(self.data)

    async def _drain_notification_tasks(self) -> None:
        tasks = tuple(self._notification_tasks)
        if not tasks:
            return
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._notification_tasks.clear()
        getattr(self, "_pending_notifications", {}).clear()

    def _reset_particles(self):
        self._particles = {key: EffectivenessSessionState() for key in ("pm10", "pm2_5")}
        self._particulate_session = self._particles["pm10"]

    def _particle_state(self):
        return {key: session.as_dict() for key, session in self._particles.items()
                if session.session_active or session.exhausted}

    async def _restore_memory(self) -> None:
        try:
            loaded = await self._memory_store.async_load()
            if loaded is not None and not isinstance(loaded, dict):
                raise ValueError("invalid decision context storage root")
            stored = loaded or {}
            # A malformed nested persisted decision cannot safely be migrated.
            for field in ("co2_hysteresis", "co2_minimum_airing", "humidity_session",
                          "temperature_session", "particulate_session", "indoor_air_session", "night"):
                if field in stored and stored[field] is not None and not isinstance(stored[field], dict):
                    raise ValueError(f"invalid decision context field: {field}")
        except Exception:  # noqa: BLE001 - optional, potentially damaged Store
            _LOGGER.warning("Decision context cannot be restored; retaining its original Store read-only", exc_info=True)
            self._memory_store_readonly = True
            stored = {}
        self._reason_memory = reason_rotation.restore(stored["reason_rotation"]) if "reason_rotation" in stored else {}
        mode = stored.get("mode")
        need = stored.get("decision_need")
        if not isinstance(need, str) or not need:
            # v0.9.0 pre-release builds stored the UI-oriented primary_need
            # here. Read it once as a migration fallback, then persist the
            # decision-oriented value on the next save.
            need = stored.get("primary_need")
        stamp = _parse_dt(stored.get("updated_at"))
        now_utc = dt_util.utcnow()
        if isinstance(mode, str) and mode and timestamp_is_fresh(now_utc, stamp, DECISION_MEMORY_TTL):
            self._previous_mode = mode
            self._previous_decision_need = need if isinstance(need, str) and need else None
            source = stored.get("co2_band_source")
            if isinstance(source, dict):
                self._co2_band_source = source
            self._co2_high_band = stored.get(
                "co2_high_band", self._previous_decision_need in ("co2_high", "co2_critical")
            ) is True
            self._previous_mode_at = stamp

        co2_memory = stored.get("co2_hysteresis")
        if isinstance(co2_memory, dict):
            pending = clamp_not_future(
                now_utc, _parse_dt(co2_memory.get("pending_below_since"))
            )
            finish = clamp_not_future(
                now_utc, _parse_dt(co2_memory.get("finish_below_since"))
            )
            rearm_below = clamp_not_future(
                now_utc, _parse_dt(co2_memory.get("rearm_below_since"))
            )
            measurement_missing = clamp_not_future(
                now_utc, _parse_dt(co2_memory.get("measurement_missing_since"))
            )
            # These timers are only a few minutes long. Reuse them only while
            # the surrounding decision memory is still fresh; evaluate() will
            # immediately reset them if the live CO2 context no longer matches.
            memory_fresh = (
                timestamp_is_fresh(now_utc, stamp, DECISION_MEMORY_TTL)
            )
            self._co2_hysteresis.restore(
                pending_below_since=pending if memory_fresh else None,
                finish_below_since=finish if memory_fresh else None,
                session_active=(
                    bool(co2_memory.get("session_active")) if memory_fresh else False
                ),
                session_target_ppm=(
                    co2_memory.get("session_target_ppm") if memory_fresh else None
                ),
                session_origin_need=(
                    co2_memory.get("session_origin_need") if memory_fresh else None
                ),
                completed_for_open_window=(
                    bool(co2_memory.get("completed_for_open_window"))
                    if memory_fresh
                    else False
                ),
                # The post-airing re-trigger band is not a short timer. Keep it
                # across restarts until live CO₂ has genuinely proven a lower
                # band via the deadband below. The two-minute candidate timer is
                # only resumed while the surrounding memory is fresh.
                rearm_threshold_ppm=co2_memory.get("rearm_threshold_ppm"),
                rearm_below_since=rearm_below if memory_fresh else None,
                rearm_candidate_ppm=(
                    co2_memory.get("rearm_candidate_ppm") if memory_fresh else None
                ),
                measurement_missing_since=(
                    measurement_missing if memory_fresh else None
                ),
                measurement_timed_out_for_open_window=(
                    bool(co2_memory.get("measurement_timed_out_for_open_window"))
                    if memory_fresh
                    else False
                ),
                measurement_timeout_target_ppm=(
                    co2_memory.get("measurement_timeout_target_ppm")
                    if memory_fresh
                    else None
                ),
                last_completed_at=_parse_dt(co2_memory.get("last_completed_at")),
                last_completed_trigger_ppm=co2_memory.get("last_completed_trigger_ppm"),
                rebound_count=co2_memory.get("rebound_count", 0),
                rebound_counted_for_completion=bool(
                    co2_memory.get("rebound_counted_for_completion")
                ),
                high_load_until=_parse_dt(co2_memory.get("high_load_until")),
                trend_anchor_ppm=(
                    co2_memory.get("trend_anchor_ppm") if memory_fresh else None
                ),
                trend_anchor_at=(
                    _parse_dt(co2_memory.get("trend_anchor_at")) if memory_fresh else None
                ),
                trend_ppm_per_min=(
                    co2_memory.get("trend_ppm_per_min") if memory_fresh else None
                ),
                trend_positive_intervals=(
                    co2_memory.get("trend_positive_intervals", 0)
                    if memory_fresh
                    else 0
                ),
            )

        minimum_memory = stored.get("co2_minimum_airing")
        if isinstance(minimum_memory, dict):
            started_at = clamp_not_future(
                now_utc, _parse_dt(minimum_memory.get("started_at"))
            )
            self._co2_window_since = _parse_dt(stored.get("co2_window_since")) or started_at
            baseline_context = minimum_memory.get("baseline_context")
            if timestamp_is_fresh(now_utc, stamp, DECISION_MEMORY_TTL):
                self._co2_minimum_airing.restore(
                    started_at=started_at,
                    cautious=bool(minimum_memory.get("cautious")),
                    baseline_context=(
                        baseline_context if isinstance(baseline_context, dict) else {}
                    ),
                    completed_for_open_window=bool(
                        minimum_memory.get("completed_for_open_window")
                    ),
                )

        humidity_memory = stored.get("humidity_session")
        if isinstance(humidity_memory, dict):
            self._humidity_session.restore(humidity_memory, parse_dt=_parse_dt)

        temperature_memory = stored.get("temperature_session")
        if isinstance(temperature_memory, dict):
            self._temperature_session.restore(temperature_memory, parse_dt=_parse_dt)

        particulate_memory = stored.get("particulate_session")
        if isinstance(particulate_memory, dict):
            if "session_active" in particulate_memory:
                # The legacy format stored no pollutant identity.
                from .const import CONF_INDOOR_PM10, CONF_INDOOR_PM25
                selected = [k for k, field in (("pm10", CONF_INDOOR_PM10), ("pm2_5", CONF_INDOOR_PM25))
                            if self.subentry.data.get(field)]
                if len(selected) == 1:
                    particulate_memory = {selected[0]: particulate_memory}
            for kind, session in self._particles.items():
                if isinstance(particulate_memory.get(kind), dict):
                    session.restore(particulate_memory[kind], parse_dt=_parse_dt)
                    self._particulate_session = session

        indoor_air_memory = stored.get("indoor_air_session")
        if isinstance(indoor_air_memory, dict):
            self._indoor_air_session.restore(indoor_air_memory, parse_dt=_parse_dt)

        self._air_pattern.restore(stored.get("air_pattern"), now=now_utc)
        guard = stored.get("short_airing_color_guard")
        self._color_guard.restore(guard)
        if (isinstance(guard, dict) and guard.get("gap_reasons")
                and not timestamp_is_fresh(now_utc, stamp, DECISION_MEMORY_TTL)):
            self._color_guard.gap_reasons.clear()

        night = stored.get("night")
        if isinstance(night, dict):
            start = _parse_dt(night.get("interval_start"))
            end = _parse_dt(night.get("interval_end"))
            status = night.get("status")
            reason_key = night.get("reason_key")
            reason_args = night.get("reason_args")
            now_local = dt_util.now()
            if (
                start is not None
                and end is not None
                and utc_timeline(start) <= utc_timeline(now_local) < utc_timeline(end)
                and isinstance(status, str)
                and status in {"now", "later", "conditional", "short_only", "not_recommended", "blocked"}
                and isinstance(reason_key, str)
                and isinstance(reason_args, dict)
            ):
                self._night_memory = NightAdvice(
                    status=status,
                    reason_key=reason_key,
                    reason_args=dict(reason_args),
                )
                self._night_memory_start = start
                self._night_memory_end = end

    def _night_memory_payload(self) -> dict[str, Any] | None:
        if (
            self._night_memory is None
            or self._night_memory_start is None
            or self._night_memory_end is None
        ):
            return None
        return {
            "interval_start": self._night_memory_start.isoformat(),
            "interval_end": self._night_memory_end.isoformat(),
            "status": self._night_memory.status,
            "reason_key": self._night_memory.reason_key,
            "reason_args": dict(self._night_memory.reason_args),
        }

    def _memory_payload(self) -> dict[str, Any]:
        return {
            "mode": self._previous_mode,
            "co2_high_band": self._co2_high_band,
            "co2_band_source": self._co2_band_source,
            "decision_need": self._previous_decision_need,
            "updated_at": self._previous_mode_at.isoformat() if self._previous_mode_at else None,
            "co2_hysteresis": self._co2_hysteresis.as_dict(),
            "co2_minimum_airing": self._co2_minimum_airing.as_dict(),
            "co2_window_since": self._co2_window_since.isoformat() if self._co2_window_since else None,
            "humidity_session": self._humidity_session.as_dict(),
            "temperature_session": self._temperature_session.as_dict(),
            "particulate_session": self._particle_state(),
            "indoor_air_session": self._indoor_air_session.as_dict(),
            "air_pattern": self._air_pattern.as_dict(),
            "short_airing_color_guard": self._color_guard.as_dict(),
            "night": self._night_memory_payload(),
            "reason_rotation": reason_rotation.serialize(self._reason_memory),
        }

    def _queue_memory_save(self) -> None:
        if not getattr(self, "_memory_store_readonly", False):
            self._memory_store.async_delay_save(self._memory_payload, 5)

    def _clear_night_memory(self) -> None:
        if self._night_memory is None and self._night_memory_end is None:
            return
        self._night_memory = None
        self._night_memory_start = None
        self._night_memory_end = None
        self._queue_memory_save()

    def _night_interval(self, now: datetime) -> tuple[datetime, datetime] | None:
        start_hour, start_minute = _night_clock(self.subentry)
        end_hour, end_minute = _night_end_clock(self.subentry)
        return display_interval(
            now,
            start_hour * 60 + start_minute,
            end_hour * 60 + end_minute,
        )

    def _remember_night_advice(
        self,
        advice: NightAdvice,
        interval: tuple[datetime, datetime],
    ) -> None:
        start, end = interval
        if advice.status == "unavailable" or advice.safety_block:
            return
        if (
            self._night_memory is not None
            and self._night_memory_start == start
            and self._night_memory_end == end
            and self._night_memory.status == advice.status
            and self._night_memory.reason_key == advice.reason_key
            and self._night_memory.reason_args == advice.reason_args
        ):
            return
        self._night_memory = NightAdvice(
            advice.status, advice.reason_key, dict(advice.reason_args)
        )
        self._night_memory_start = start
        self._night_memory_end = end
        self._queue_memory_save()

    def _apply_night_memory(self, snapshot: RoomSnapshot) -> RoomSnapshot:
        """Keep the last trustworthy night plan stable near the configured end."""
        now = dt_util.now()
        interval = self._night_interval(now)
        if interval is None:
            self._clear_night_memory()
            return snapshot

        start, end = interval
        if self._night_memory_end is not None and self._night_memory_end != end:
            self._clear_night_memory()

        values = snapshot.values
        raw = NightAdvice(
            status=str(values.get("night_ventilation_status") or "unavailable"),
            reason_key=values.get("night_ventilation_key"),
            reason_args=dict(values.get("night_ventilation_args") or {}),
            safety_block=bool(values.get("_night_ventilation_safety_block")),
        )

        # If the actual reason for a long night opening is gone, do not preserve
        # an old plan merely for visual stability. CO2 alone intentionally does
        # not create the all-night hint, matching night.py.  The no-contact
        # temperature tolerance must be identical to the night planner's 4/3 K
        # rule rather than re-declared here.
        memory_valid = (
            self._night_memory is not None
            and self._night_memory_start == start
            and self._night_memory_end == end
        )
        previous = self._night_memory if memory_valid else None

        ti = values.get("temperature_inside")
        hi = values.get("humidity_inside")
        target = values.get("target_temperature")
        previous_thermal = bool(
            previous is not None and previous.reason_args.get("thermal_need")
        )
        thermal_need = bool(
            ti is not None
            and target is not None
            and night_temperature_need(
                indoor_temp=float(ti),
                target_temp=float(target),
                has_window_contacts=bool(values.get("has_window_contacts")),
                already_active=previous_thermal,
            )
        )
        planning_need = bool(
            ti is not None
            and hi is not None
            and target is not None
            and (thermal_need or float(hi) >= 60.0)
        )
        if not planning_need:
            self._clear_night_memory()
            return snapshot

        unavailable = (uses_auto_weather(self.entry)
                       and snapshot.weather.forecast_data_status == "unavailable")
        if unavailable:
            self._clear_night_memory()
        if snapshot.result is not None and snapshot.result.safety_lock and not raw.safety_block:
            raw = NightAdvice("blocked", "night_blocked", {}, safety_block=True)
        if raw.safety_block:
            values.update(night_ventilation_status=raw.status,
                          night_ventilation_key=raw.reason_key,
                          night_ventilation_args=raw.reason_args)
            return snapshot
        if unavailable:
            return snapshot

        # A late rejection cannot authorize a first positive overnight plan.
        if ((previous is None or previous.status in {"blocked", "not_recommended"})
                and now.astimezone(dt_util.UTC) - start.astimezone(dt_util.UTC) >= timedelta(hours=1)):
            if raw.status in {"now", "later"}:
                raw = NightAdvice()
            elif raw.status in {"conditional", "short_only"}:
                raw = NightAdvice("not_recommended", "night_not_recommended", raw.reason_args)
            values.update(night_ventilation_status=raw.status,
                          night_ventilation_key=raw.reason_key,
                          night_ventilation_args=raw.reason_args)
            return snapshot

        current_delta_ok = True
        chosen, remembered = stabilize_night_advice(
            now=now,
            interval_end=end,
            raw=raw,
            previous=previous,
            planning_need=planning_need,
            current_delta_ok=current_delta_ok,
        )
        if remembered is None:
            if memory_valid:
                self._clear_night_memory()
        elif (
            not memory_valid
            or remembered.status != self._night_memory.status
            or remembered.reason_key != self._night_memory.reason_key
            or remembered.reason_args != self._night_memory.reason_args
        ):
            self._remember_night_advice(remembered, interval)

        if (
            raw.status == "unavailable"
            and chosen.status in {"now", "later", "conditional", "short_only"}
            and any(key in values and values[key] is None
                    for key in ("temperature_outside", "humidity_outside"))
        ):
            chosen = NightAdvice()
        if snapshot.result is not None:
            chosen = checked_night_advice(
                chosen, held=chosen is not raw,
                recommendation=snapshot.result.recommendation_key,
                weather_reason=snapshot.weather.weather_reason_key,
                air_quality=values.get("air_quality_index"),
                indoor=ti, outdoor=values.get("temperature_outside"),
                target=target, thermal_need=thermal_need, humidity_need=float(hi) >= 60,
                rain_now=values.get("_night_rain_now", False),
            )
        values["night_ventilation_status"] = chosen.status
        values["night_ventilation_key"] = chosen.reason_key
        values["night_ventilation_args"] = dict(chosen.reason_args)
        return snapshot

    def _opening_sources(self) -> dict[str, str]:
        sources = {}
        for field, reasons in (
            (CONF_CO2, ("co2_elevated", "co2_high", "co2_critical")),
            (CONF_INDOOR_HUMIDITY, ("humidity", "humidity_urgent")),
        ):
            if entity := self.subentry.data.get(field):
                record = er.async_get(self.hass).async_get(entity)
                identity = f"{self.subentry.subentry_id}:{record.id if record else entity}"
                sources.update(dict.fromkeys(reasons, identity))
        return sources

    def _remember_snapshot(self, snapshot: RoomSnapshot) -> None:
        if snapshot.result is None:
            return
        mode = snapshot.result.mode
        need = snapshot.result.decision_need
        if mode == self._previous_mode and need == self._previous_decision_need:
            return
        self._previous_mode = mode
        self._previous_decision_need = need
        self._previous_mode_at = dt_util.utcnow()
        self._queue_memory_save()

    def _start_co2_minimum_airing_if_needed(
        self, snapshot: RoomSnapshot, now_utc: datetime
    ) -> bool:
        """Start the five-minute hold only after a real CO₂ airing decision."""
        if self._co2_minimum_airing.started_at is not None:
            return False
        if self._co2_minimum_airing.completed_for_open_window:
            return False
        if self._co2_hysteresis.completed_for_open_window:
            return False
        if snapshot.result is None or not bool(snapshot.values.get("window_open")):
            return False
        if snapshot.result.safety_lock:
            return False

        source = snapshot
        previous = self.data
        # When the window has just been opened, the decision immediately before
        # that action is the cleanest proof that the user followed the advisor.
        if (
            previous is not None
            and previous.result is not None
            and not bool(previous.values.get("window_open"))
        ):
            source = previous

        result = source.result
        if (
            result is None
            or result.co2_session_need is None
            or result.co2_session_target is None
        ):
            # ``None`` is an intentional engine decision: there is no explicit
            # reachable CO₂ finish target for this opening opportunity. Never
            # recreate a generic 850/1250/1850 ppm target here.
            return False

        mode = result.mode
        cautious = mode in _CO2_MINIMUM_CAUTION_START_MODES
        eligible = (
            mode in _CO2_MINIMUM_GREEN_START_MODES
            or mode in _CO2_MINIMUM_CAUTION_START_MODES
            # A different indoor reason may be the visible green reason while
            # the independently evaluated CO₂ need benefits from the same air
            # exchange. The engine only exposes a CO₂ session target when that
            # CO₂ candidate itself is actionable.
            or (result.color == "green" and result.co2_session_target is not None)
            # If the window was already open when CO₂ became the new reason,
            # the normal engine rewrites a green mode to weiter_lueften.
            or (mode == "weiter_lueften" and source is snapshot)
        )
        if not eligible:
            return False

        baseline = source.values.get("_co2_outdoor_context")
        if not isinstance(baseline, dict):
            baseline = snapshot.values.get("_co2_outdoor_context")
        if not isinstance(baseline, dict):
            baseline = {}

        # The five-minute hold and the longer CO₂ finish hysteresis belong to
        # the same user action.  Start an explicit session now so later mode
        # changes (for example 1400 -> 1399 ppm) cannot forget the CO₂ goal.
        target_ppm = result.co2_session_target
        self._co2_hysteresis.start_airing_session(
            target_ppm=target_ppm,
            origin_need=result.co2_session_need,
        )

        tracker = get_tracker(self.hass, self.entry, self.subentry)
        started_at = (
            tracker.open_since
            if tracker is not None and tracker.open_since is not None
            else now_utc
        )
        return self._co2_minimum_airing.start(
            started_at=started_at,
            cautious=cautious,
            baseline_context=baseline,
        )

    def _schedule_co2_hysteresis_check(self, seconds: float | None) -> None:
        """Schedule the exact point where a stable CO₂ threshold can release."""
        if self._co2_hysteresis_unsub is not None:
            self._co2_hysteresis_unsub()
            self._co2_hysteresis_unsub = None
        if seconds is None or seconds <= 0:
            return

        @callback
        def _refresh(_now) -> None:
            self._co2_hysteresis_unsub = None
            self._handle_tracker_change()

        self._co2_hysteresis_unsub = async_call_later(
            self.hass,
            seconds + 0.05,
            _refresh,
        )

    def _schedule_humidity_session_check(self, seconds: float | None) -> None:
        """Re-evaluate exact humidity progress/re-arm deadlines."""
        if self._humidity_session_unsub is not None:
            self._humidity_session_unsub()
            self._humidity_session_unsub = None
        if seconds is None or seconds <= 0:
            return

        @callback
        def _refresh(_now) -> None:
            self._humidity_session_unsub = None
            self._handle_tracker_change()

        self._humidity_session_unsub = async_call_later(
            self.hass, seconds + 0.05, _refresh
        )

    def _schedule_effectiveness_session_check(self, seconds: float | None) -> None:
        if self._effectiveness_session_unsub is not None:
            self._effectiveness_session_unsub()
            self._effectiveness_session_unsub = None
        if seconds is None or seconds <= 0:
            return

        @callback
        def _refresh(_now) -> None:
            self._effectiveness_session_unsub = None
            self._handle_tracker_change()

        self._effectiveness_session_unsub = async_call_later(
            self.hass, seconds + 0.05, _refresh
        )

    def _schedule_indoor_air_session_check(self, seconds: float | None) -> None:
        if self._indoor_air_session_unsub is not None:
            self._indoor_air_session_unsub()
            self._indoor_air_session_unsub = None
        if seconds is None or seconds <= 0:
            return

        @callback
        def _refresh(_now) -> None:
            self._indoor_air_session_unsub = None
            self._handle_tracker_change()

        self._indoor_air_session_unsub = async_call_later(
            self.hass, max(1.0, float(seconds)), _refresh
        )

    def _schedule_air_observation_check(self, seconds: float | None) -> None:
        """Refresh a room once when its air-exchange observation gets stale.

        Sensor changes already trigger new evaluations. This adds at most one
        bounded one-shot timer per room and never polls any external source.
        """
        if self._air_observation_unsub is not None:
            self._air_observation_unsub()
            self._air_observation_unsub = None
        if seconds is None or seconds < 0:
            return

        @callback
        def _refresh(_now) -> None:
            self._air_observation_unsub = None
            self._handle_tracker_change()

        self._air_observation_unsub = async_call_later(
            self.hass, max(0.05, seconds + 0.05), _refresh
        )

    def _build_snapshot(self) -> RoomSnapshot:
        outside_coordinator = get_outside_coordinator(self.hass, self.entry)
        weather = outside_coordinator.data.weather if outside_coordinator is not None and outside_coordinator.data is not None else None
        warnings = outside_coordinator.data.warnings if outside_coordinator is not None and outside_coordinator.data is not None else None
        previous_mode = (
            self.data.result.mode
            if self.data is not None and self.data.result is not None
            else self._previous_mode
        )
        previous_need = (
            self.data.result.decision_need
            if self.data is not None and self.data.result is not None
            else self._previous_decision_need
        )
        now_utc = dt_util.utcnow()
        co2, window_open = room_co2_window_values(self.hass, self.entry, self.subentry)
        co2_tracker = get_co2_tracker(self.hass, self.entry, self.subentry)
        source = {
            "entity": self.subentry.data.get(CONF_CO2),
            "registry": getattr(co2_tracker, "registry_id", None),
        }
        prior = self._co2_band_source
        if prior and source != prior:
            identity = "registry" if source["registry"] and prior.get("registry") else "entity"
            if prior.get(identity) != source[identity]:
                self._co2_hysteresis.reset_trend()
                self._co2_high_band = False
                self._queue_memory_save()
            elif source["registry"] is None:
                source["registry"] = prior.get("registry")
        self._co2_band_source = source
        # A concurrent safety lock or stronger need must not erase the band.
        if co2 is not None:
            demand = high_co2_demand(co2, self._co2_high_band)
            if demand != self._co2_high_band:
                self._co2_high_band = demand
                self._queue_memory_save()
        if window_open and self.subentry.data.get(CONF_WINDOWS):
            if self._air_pattern.invalidate_for_open_window():
                self._queue_memory_save()

        tracker = get_tracker(self.hass, self.entry, self.subentry)
        observed = None
        if tracker is not None and window_open:
            # Unknown grace is display continuity, never additional airing time.
            observed = timedelta(minutes=tracker.current_open_minutes or 0)
            if tracker.current_airing_qualified:
                observed = max(observed, MIN_CONFIRMED_AIRING)
            previous_start = self._co2_window_since
            if (previous_start is None and self._co2_minimum_airing.completed_for_open_window
                    and not tracker.current_airing_qualified):
                # Old decision stores could persist a completion without any
                # session key. Do not assign it to a new unqualified opening.
                self._co2_minimum_airing.reset()
                self._co2_hysteresis.end_airing_session(keep_completed=False)
            if previous_start is not None and tracker.open_since != previous_start:
                if tracker.resumed_from == previous_start:
                    if self._co2_minimum_airing.started_at is not None:
                        self._co2_minimum_airing.started_at = tracker.open_since
                else:
                    self._co2_minimum_airing.reset()
                    self._co2_hysteresis.end_airing_session(keep_completed=False)
            self._co2_window_since = tracker.open_since
        elif not window_open:
            if (tracker is not None and self._co2_hysteresis.session_active
                    and (tracker.last_session_was_aborted is not False
                         or tracker.last_session_closed_at is None
                         or (tracker.last_session_duration_minutes or 0) < 5)):
                self._co2_hysteresis.end_airing_session(keep_completed=False)
            self._co2_window_since = None

        co2_before = self._co2_hysteresis.as_dict()
        co2_hysteresis = self._co2_hysteresis.evaluate(
            now=now_utc,
            co2=co2,
            window_open=window_open,
            previous_mode=previous_mode,
            previous_need=previous_need,
        )

        # Only a remembered, still-current night plan can use the 3 K
        # continuation threshold. A fresh plan always needs the original 4 K.
        night_interval = (
            self._night_interval(dt_util.now()) if self._night_memory is not None else None
        )
        night_thermal_active = bool(
            night_interval is not None
            and self._night_memory is not None
            and self._night_memory_start == night_interval[0]
            and self._night_memory_end == night_interval[1]
            and self._night_memory.reason_args.get("thermal_need")
        )

        passive_hint = bool(self.subentry.data.get(CONF_PASSIVE_VENTILATION, False))
        co2_entity = self.subentry.data.get(CONF_CO2)
        co2_state = self.hass.states.get(co2_entity) if co2_entity else None
        co2_reported = (
            getattr(co2_state, "last_reported", None)
            or getattr(co2_state, "last_updated", None)
        )
        co2_fresh = bool(
            co2_reported is not None and co2_reported.tzinfo is not None
            and timedelta(0) <= now_utc - co2_reported <= timedelta(hours=1)
        )
        if (co2_fresh and co2 is not None and self._previous_mode_at is not None
                and co2_reported > self._previous_mode_at):
            # Persist a bounded heartbeat only on a real CO₂ report.
            save = co2_reported - self._previous_mode_at >= DECISION_MEMORY_TTL / 4
            if save:
                self._previous_mode_at = co2_reported
                self._queue_memory_save()
        routine_suppressed = self._air_pattern.stable_good(
            now=now_utc, passive_hint=passive_hint, co2_fresh=co2_fresh
        )

        # Inputs external to the sessions stay fixed during this synchronous
        # refresh. Only the exact arguments passed to the engine distinguish
        # evaluations here. Never reuse a snapshot across refreshes.
        snapshot_cache: dict[tuple[Any, ...], RoomSnapshot] = {}

        def _snapshot_for_co2_state(
            *,
            minimum_active: bool = False,
            minimum_cautious: bool = False,
            humidity_optional_opportunity: bool = False,
        ) -> RoomSnapshot:
            flags = dict(
                co2_high_band=self._co2_high_band,
                co2_pending_hold=co2_hysteresis.pending_hold,
                co2_airing_active=co2_hysteresis.airing_active,
                co2_session_strong_origin=(
                    self._co2_hysteresis.session_origin_need
                    in {"co2_high", "co2_critical"}
                ),
                co2_finish_ready=co2_hysteresis.finish_ready,
                co2_finish_target=co2_hysteresis.finish_target_ppm,
                co2_near_target=co2_hysteresis.near_target_ppm,
                co2_rearm_threshold=co2_hysteresis.rearm_threshold_ppm,
                co2_measurement_timed_out=co2_hysteresis.measurement_timed_out,
                co2_minimum_airing_active=minimum_active,
                co2_minimum_airing_cautious=minimum_cautious,
                humidity_session_active=self._humidity_session.session_active,
                humidity_session_exhausted=self._humidity_session.exhausted,
                humidity_disarmed=self._humidity_session.disarmed,
                humidity_optional_opportunity=humidity_optional_opportunity,
                humidity_peak_recovery=self._humidity_session.peak_recovery,
                temperature_session_exhausted=self._temperature_session.exhausted,
                paused_particles=tuple(k for k, s in self._particles.items() if s.exhausted),
                indoor_air_disarmed=self._indoor_air_session.disarmed,
                co2_high_load=self._co2_hysteresis.high_load_active(now_utc),
                co2_trend_ppm_per_min=self._co2_hysteresis.trend_ppm_per_min,
                # Use the hysteresis decision's *confirmed* prediction.
                # Recomputing from the raw smoothed slope here would bypass the
                # two-consecutive-rise guard and reintroduce one-sample alarms.
                co2_minutes_to_2000=co2_hysteresis.minutes_to_2000,
                night_temperature_already_active=night_thermal_active,
                routine_suppressed=routine_suppressed,
            )
            # Fixed keyword order, all values are scalar. Persistence keeps
            # the full session state, including history, separately.
            key = tuple(flags.values())
            if key in snapshot_cache:
                return snapshot_cache[key]
            room_snapshot = build_room_snapshot(
                self.hass,
                self.entry,
                self.subentry,
                previous_mode=previous_mode,
                previous_need=previous_need,
                weather=weather,
                warnings=warnings,
                **flags,
            )
            room_snapshot.values["routine_suppressed_by_good_air"] = routine_suppressed
            snapshot_cache[key] = room_snapshot
            return room_snapshot

        # First calculate the untouched normal decision. The minimum-airing
        # layer may then preserve an already accepted CO₂ session, but it never
        # decides whether the user should have started airing in the first place.
        base_snapshot = _snapshot_for_co2_state()
        # Use whichever configured room sensor updated most recently. A room
        # with humidity/temperature/PM but no CO2 must still be observable.
        source_stamps = [
            state.last_updated
            for entity in room_source_entities(self.hass, self.entry, self.subentry)
            if (state := self.hass.states.get(entity)) is not None
            and getattr(state, "last_updated", None) is not None
        ]
        source_stamp = max(source_stamps) if source_stamps else None
        fresh_sample = self._air_pattern.observe(
            now=now_utc,
            source_stamp=source_stamp,
            co2=base_snapshot.values.get("co2_ppm"),
            humidity=base_snapshot.values.get("humidity_inside"),
            temperature=base_snapshot.values.get("temperature_inside"),
            window_open=window_open,
            pollutants=base_snapshot.values.get("indoor_air_quality_values"),
        )
        if fresh_sample:
            self._queue_memory_save()
        self._schedule_air_observation_check(
            self._air_pattern.next_observation_check(now=now_utc)
        )
        # observe() changes the measurement series only on a fresh sample.
        # The initial check above always runs, including time-only expiries.
        if fresh_sample:
            new_suppressed = self._air_pattern.stable_good(
                now=now_utc, passive_hint=passive_hint, co2_fresh=co2_fresh
            )
            if new_suppressed != routine_suppressed:
                routine_suppressed = new_suppressed
                base_snapshot = _snapshot_for_co2_state()

        minimum_before = self._co2_minimum_airing.as_dict()
        minimum = self._co2_minimum_airing.evaluate(
            observed=observed,
            now=now_utc,
            window_open=window_open,
            current_context=(
                base_snapshot.values.get("_co2_outdoor_context")
                if isinstance(base_snapshot.values.get("_co2_outdoor_context"), dict)
                else None
            ),
            safety_lock=bool(
                base_snapshot.result is not None and base_snapshot.result.safety_lock
            ),
        )

        # A hard lock or a genuinely new outdoor deterioration is allowed to
        # cancel the user session immediately. Mark it completed for the still
        # open window so the previous CO₂ mode cannot auto-restart it a moment
        # later. Closing the window clears that marker.
        abort_session = bool(
            base_snapshot.result is not None and base_snapshot.result.safety_lock
        ) or minimum.aborted_for_outdoor_worsening
        if abort_session and self._co2_hysteresis.session_active:
            self._co2_hysteresis.end_airing_session(keep_completed=True)
            co2_hysteresis = self._co2_hysteresis.evaluate(
                now=now_utc,
                co2=co2,
                window_open=window_open,
                previous_mode=previous_mode,
                previous_need=previous_need,
            )
            base_snapshot = _snapshot_for_co2_state()

        if not minimum.active and self._start_co2_minimum_airing_if_needed(
            base_snapshot, now_utc
        ):
            # Starting the five-minute hold also starts the explicit CO₂ session.
            # Re-evaluate once so the very same snapshot already carries the
            # correct dynamic target and cannot lose its CO₂ context.
            co2_hysteresis = self._co2_hysteresis.evaluate(
                now=now_utc,
                co2=co2,
                window_open=window_open,
                previous_mode=previous_mode,
                previous_need=previous_need,
            )
            base_snapshot = _snapshot_for_co2_state()
            minimum = self._co2_minimum_airing.evaluate(
                observed=observed,
                now=now_utc,
                window_open=window_open,
                current_context=(
                    base_snapshot.values.get("_co2_outdoor_context")
                    if isinstance(base_snapshot.values.get("_co2_outdoor_context"), dict)
                    else None
                ),
                safety_lock=bool(
                    base_snapshot.result is not None and base_snapshot.result.safety_lock
                ),
            )

        hysteresis_changed = self._co2_hysteresis.as_dict() != co2_before
        minimum_changed = self._co2_minimum_airing.as_dict() != minimum_before

        checks = [
            seconds
            for seconds in (
                co2_hysteresis.next_check_seconds,
                minimum.next_check_seconds,
            )
            if seconds is not None and seconds > 0
        ]
        self._schedule_co2_hysteresis_check(min(checks) if checks else None)

        snapshot = _snapshot_for_co2_state(
            minimum_active=minimum.active,
            minimum_cautious=minimum.cautious,
        )

        # Humidity owns its own session/re-arm state. This layer observes the
        # normal engine result, then rebuilds once if the progress/quiet-state
        # changed. It never suppresses CO2, pollutants, mould or safety.
        humidity_before = self._humidity_session.as_dict()
        result = snapshot.result
        humidity_decision = None
        humidity_changed = False
        if (
            result is not None
            and result.indoor_absolute_humidity is not None
            and result.outdoor_absolute_humidity is not None
            and snapshot.values.get("temperature_inside") is not None
            and snapshot.values.get("humidity_inside") is not None
        ):
            humidity_need = any(
                reason in {"humidity", "humidity_urgent"}
                for reason in result.active_reasons
            )
            humidity_actionable = humidity_airing_can_improve(
                humidity_need,
                float(result.indoor_absolute_humidity),
                float(result.outdoor_absolute_humidity),
            )
            humidity_decision = self._humidity_session.evaluate(
                now=now_utc,
                indoor_temp=float(snapshot.values["temperature_inside"]),
                indoor_rh=float(snapshot.values["humidity_inside"]),
                indoor_ah=float(result.indoor_absolute_humidity),
                outdoor_ah=float(result.outdoor_absolute_humidity),
                window_open=bool(snapshot.values.get("window_open")),
                humidity_actionable=humidity_actionable,
                humidity_still_needed=humidity_need,
                safety_lock=result.safety_lock,
                mold_risk=bool(result.mold_risk or result.mold_persistent),
                airing_minutes=(
                    snapshot.values.get("open_minutes")
                    if snapshot.values.get("window_open") else
                    (
                        tracker.last_session_duration_minutes
                        if (tracker := get_tracker(self.hass, self.entry, self.subentry))
                        is not None and tracker.last_session_closed_at is not None
                        and (now_utc - tracker.last_session_closed_at).total_seconds() < 30
                        else 0.0  # unobserved close cannot prove five minutes
                    )
                ),
            )
            self._schedule_humidity_session_check(
                humidity_decision.next_check_seconds
            )
            humidity_changed = self._humidity_session.as_dict() != humidity_before
            if humidity_changed or humidity_decision.optional_opportunity:
                snapshot = _snapshot_for_co2_state(
                    minimum_active=minimum.active,
                    minimum_cautious=minimum.cautious,
                    humidity_optional_opportunity=humidity_decision.optional_opportunity,
                )
        else:
            self._schedule_humidity_session_check(None)

        # Temperature and particulate matter get the same practical
        # "still worth airing?" treatment as humidity, but with reason-specific
        # metrics. A stalled reason is retired for this attempt; unrelated
        # reasons remain untouched.
        temperature_before = self._temperature_session.as_dict()
        particulate_before = self._particle_state()
        temperature_changed = particulate_changed = False
        effectiveness_checks: list[float] = []
        if snapshot.result is not None:
            active_reasons = set(snapshot.result.active_reasons)
            ti = snapshot.values.get("temperature_inside")
            target = snapshot.values.get("target_temperature")
            temp_metric = (
                abs(float(ti) - float(target))
                if ti is not None and target is not None
                else None
            )
            ta = snapshot.values.get("temperature_outside")
            temp_context = None
            if ti is not None and target is not None and ta is not None:
                ti_f, target_f, ta_f = float(ti), float(target), float(ta)
                if ti_f > target_f and ta_f < ti_f:
                    temp_context = ti_f - ta_f
                elif ti_f < target_f and ta_f > ti_f:
                    temp_context = ta_f - ti_f
                else:
                    temp_context = 0.0
            temperature_still_applicable = bool(
                ti is not None
                and target is not None
                and ta is not None
                and temperature_need_applicable(
                    ti=float(ti),
                    ta=float(ta),
                    target=float(target),
                    previous_mode=previous_mode,
                    previous_need=previous_need,
                    has_window_contacts=bool(
                        snapshot.values.get("has_window_contacts")
                    ),
                )
            )
            temp_decision = self._temperature_session.evaluate(
                now=now_utc,
                window_open=bool(snapshot.values.get("window_open")),
                active="temperature" in active_reasons,
                still_applicable=temperature_still_applicable,
                metric=temp_metric,
                min_improvement=0.3,
                rearm_worsening=0.8,
                urgent=False,
                safety_lock=bool(snapshot.result.safety_lock),
                context_metric=temp_context,
                rearm_context_improvement=1.0,
                hold_after_quiet_if_active=True,
                max_suppression=timedelta(hours=2),
            )
            if temp_decision.next_check_seconds:
                effectiveness_checks.append(temp_decision.next_check_seconds)

            selected = snapshot.values.get("indoor_air_quality_pollutant")
            raw = snapshot.values.get("indoor_air_quality_values") or {}
            for kind, session in self._particles.items():
                if selected == kind:
                    self._particulate_session = session
                    active, metric, drop, urgent = _particulate_effectiveness_context(
                        snapshot.values, active_reasons
                    )
                elif session.session_active or session.exhausted:
                    active, metric, urgent = False, raw.get(kind), False
                    drop = 2.0 if kind == "pm2_5" else 3.0
                else:
                    continue
                decision = session.evaluate(
                    now=now_utc, window_open=bool(snapshot.values.get("window_open")),
                    active=active, metric=metric, min_improvement=drop,
                    rearm_worsening=max(3.0, drop * 2.0), urgent=urgent,
                    safety_lock=bool(snapshot.result.safety_lock),
                )
                if decision.next_check_seconds:
                    effectiveness_checks.append(decision.next_check_seconds)

            temperature_changed = self._temperature_session.as_dict() != temperature_before
            particulate_changed = self._particle_state() != particulate_before
            if temperature_changed or particulate_changed:
                snapshot = _snapshot_for_co2_state(
                    minimum_active=minimum.active,
                    minimum_cautious=minimum.cautious,
                    humidity_optional_opportunity=(
                        humidity_decision.optional_opportunity
                        if humidity_decision is not None
                        else False
                    ),
                )
        self._schedule_effectiveness_session_check(
            min(effectiveness_checks) if effectiveness_checks else None
        )

        # Measured indoor pollutants own a short aftercare state. It only keeps
        # a lingering moderate value from reopening the same task immediately;
        # poor/very-poor or a renewed rising/unusual trend always re-arms.
        indoor_air_changed = False
        if snapshot.result is not None:
            indoor_air_before = self._indoor_air_session.as_dict()
            indoor_air_decision = self._indoor_air_session.evaluate(
                now=now_utc,
                window_open=bool(snapshot.values.get("window_open")),
                quality=str(snapshot.values.get("indoor_air_quality") or "unknown"),
                trend=str(snapshot.values.get("indoor_air_quality_trend") or "unknown"),
                unusual=bool(snapshot.values.get("indoor_air_quality_unusual")),
                safety_lock=bool(snapshot.result.safety_lock),
            )
            self._schedule_indoor_air_session_check(
                indoor_air_decision.next_check_seconds
            )
            indoor_air_changed = self._indoor_air_session.as_dict() != indoor_air_before
            if indoor_air_changed:
                snapshot = _snapshot_for_co2_state(
                    minimum_active=minimum.active,
                    minimum_cautious=minimum.cautious,
                    humidity_optional_opportunity=(
                        humidity_decision.optional_opportunity
                        if humidity_decision is not None
                        else False
                    ),
                )
        else:
            self._schedule_indoor_air_session_check(None)

        if (
            hysteresis_changed
            or minimum_changed
            or humidity_changed
            or temperature_changed
            or particulate_changed
            or indoor_air_changed
        ):
            self._queue_memory_save()

        previous = self.data
        was_open = bool(previous.values.get("window_open")) if previous is not None else False
        now_open = bool(snapshot.values.get("window_open"))
        tracker = get_tracker(self.hass, self.entry, self.subentry)
        short_close = bool(
            previous is not None and was_open and not now_open and tracker is not None
            and tracker.last_session_closed_at is not None
            and tracker.last_session_was_aborted is True
            and 0 <= (now_utc - tracker.last_session_closed_at).total_seconds() < 30
            or (
                previous is not None and was_open and not now_open
                and previous.values.get("open_minutes") is not None
                and 0 <= previous.values["open_minutes"] < 5
                and (tracker is None or tracker.last_session_was_aborted is not False)
            )
        )
        guard_before = self._color_guard.as_dict()
        self._color_guard.apply(
            previous, snapshot, opening=(not was_open and now_open),
            sources=self._opening_sources() if (
                self._color_guard.gap_reasons or
                (snapshot.result is None and previous and previous.result and not now_open)
            ) else None,
            closing=(was_open and not now_open), short_close=short_close,
            unresolved_humidity_close=bool(
                was_open and not now_open and self._humidity_session.unresolved_close
                and not short_close
            ),
            unresolved_humidity_active=self._humidity_session.unresolved_close,
        )
        if self._color_guard.as_dict() != guard_before:
            self._queue_memory_save()
        previous_entity = self._confirmation.entities if self._confirmation else None
        self._confirmation = confirm(self.hass, self.subentry, previous, snapshot, self._confirmation)
        snapshot = self._apply_night_memory(snapshot)
        entity = self._confirmation.entities if self._confirmation else None
        if previous_entity != entity:
            if self._report_unsub:
                self._report_unsub()
                self._report_unsub = None
            if entity and self._started:
                # A repeat value from a new report has no state_changed event.
                self._report_unsub = async_track_state_report_event(
                    self.hass, list(entity), self._repeat_report
                )
        # The event may have been recognised during observe(), *after* the
        # initial snapshot. Publish the latest observation in this very tick.
        snapshot.values["air_exchange_observation"] = self._air_pattern.summary(
            now=now_utc, contact_open=now_open and bool(snapshot.values.get("has_window_contacts")),
            passive_hint=passive_hint, co2_fresh=co2_fresh,
            stable_good_air=routine_suppressed,
        )
        if tracker is not None and tracker.is_open and snapshot.result is None:
            if (snapshot.recovery_contradicted or snapshot.air_triggers
                    or not self._color_guard.pollutants.issubset(snapshot.air_recovered)):
                tracker.update_success(False)
        elif tracker is not None and tracker.is_open:
            tracker.update_success(
                not snapshot.result.safety_lock
                and not snapshot.result.active_reasons
                and self._color_guard.pollutants.issubset(snapshot.air_recovered)
                and not self._humidity_session.session_active
                and not self._humidity_session.unresolved_close
                and not self._humidity_session.exhausted
                and not (self._temperature_session.exhausted and temperature_still_applicable)
                and not any(
                    s.exhausted and (k not in raw or classify_absolute(k, raw[k]) not in {"very_good", "good"})
                    for k, s in self._particles.items()
                )
                and (not self._co2_hysteresis.session_active or co2_hysteresis.finish_ready)
                and self._color_guard.baseline is None
            )
        self._present(snapshot, now_utc)
        return snapshot

    def _present(self, snapshot, now):
        view = self.entry.data.get(CONF_DISPLAY_MODE, DEFAULT_DISPLAY_MODE)
        # Selection equality describes the queue. An immutable replacement
        # can retain that queue while correcting only the displayed text.
        previous = self._reason_memory.get(view)
        count = len(self._reason_memory)
        _, due = reason_rotation.present_with_deadline(
            snapshot, view, self._reason_memory, now.timestamp()
        )
        if previous is not self._reason_memory.get(view) or len(self._reason_memory) != count:
            self._queue_memory_save()
        # A quiet room may produce no sensor events for hours. Only arm a
        # one-shot display deadline if there is actually something to change.
        if due == self._reason_due:
            return
        self._cancel_reason_deadline()
        if due is not None and self._started:
            self._reason_due = due
            self._reason_unsub = async_call_later(
                self.hass, max(0, due - now.timestamp()), self._reason_elapsed
            )

    def _cancel_reason_deadline(self):
        if getattr(self, "_reason_unsub", None):
            self._reason_unsub()
        self._reason_unsub = self._reason_due = None

    @callback
    def _reason_elapsed(self, _now):
        self._reason_unsub = self._reason_due = None
        if not self._started or self.data is None:
            return
        # Reuse the last complete local assessment without running the engine,
        # provider jobs, session trackers or notification handlers again.
        snapshot = replace(self.data, values=dict(self.data.values))
        self._present(snapshot, dt_util.utcnow())
        if snapshot.values != self.data.values:
            self.async_set_updated_data(snapshot)

    async def _async_update_data(self) -> RoomSnapshot:
        snapshot = self._build_snapshot()
        self._remember_snapshot(snapshot)
        # The first coordinator refresh happens while the entry is still
        # constructing the remaining rooms. Do not let that path bypass the
        # assistant-wide startup barrier: notifications are replayed once from
        # enable_notifications() after every room owns a first snapshot.
        if self._notifications_enabled:
            await async_handle_room_notification(
                self.hass, self.entry, self.subentry, snapshot
            )
        return snapshot

    async def async_start(self) -> None:
        if self._started:
            return
        self._started = True
        try:
            try:
                await self._restore_memory()
            except Exception:  # noqa: BLE001 - damaged optional context is not a setup error
                _LOGGER.warning("Decision context restore failed; preserving its Store read-only", exc_info=True)
                self._memory_store_readonly = True
                self._previous_mode = None
                self._co2_high_band = False
                self._previous_decision_need = None
                self._previous_mode_at = None
                self._co2_hysteresis = Co2HysteresisState()
                self._co2_minimum_airing = Co2MinimumAiringState()
                self._humidity_session = HumiditySessionState()
                self._temperature_session = EffectivenessSessionState()
                self._reset_particles()
                self._indoor_air_session = IndoorAirSessionState()
                self._air_pattern = RoomAirPattern()
                self._color_guard = ShortAiringColorGuard()
                self._night_memory = None
                self._night_memory_start = None
                self._night_memory_end = None
            outside = await async_get_or_create_outside_coordinator(self.hass, self.entry)
            await self.async_config_entry_first_refresh()
        except (Exception, asyncio.CancelledError):
            self._started = False
            self._cancel_reason_deadline()
            while self._unsubs:
                self._unsubs.pop()()
            raise

        self._refresh_source_listeners()

        @callback
        def refresh_tracker_on_timer(_now: datetime) -> None:
            """Run interval-driven coordinator updates on HA's event loop."""
            self._handle_tracker_change()

        self._unsubs.append(outside.async_add_listener(self._handle_tracker_change))

        if self.subentry.data.get(CONF_WINDOWS):
            self._unsubs.append(
                async_dispatcher_connect(
                    self.hass,
                    tracker_signal(self.entry.entry_id, self.subentry.subentry_id),
                    self._handle_tracker_change,
                )
            )
            # Keep open_minutes fresh for very long sessions without needing a
            # changing sensor or weather update. Never create a new airing or
            # modify its persisted completion timestamp from this timer.
            @callback
            def refresh_open_airing(_now: datetime) -> None:
                tracker = get_tracker(self.hass, self.entry, self.subentry)
                if tracker is not None and tracker.is_open:
                    self._handle_tracker_change()

            self._unsubs.append(
                async_track_time_interval(self.hass, refresh_open_airing, timedelta(minutes=1))
            )

        if self.subentry.data.get(CONF_CO2):
            self._unsubs.append(
                async_dispatcher_connect(
                    self.hass,
                    co2_tracker_signal(self.entry.entry_id, self.subentry.subentry_id),
                    self._handle_tracker_change,
                )
            )

        if self.subentry.data.get(CONF_SURFACE_TEMP):
            self._unsubs.append(
                async_track_time_interval(
                    self.hass,
                    refresh_tracker_on_timer,
                    MOLD_SAMPLE_INTERVAL,
                )
            )

        # Re-evaluate exactly when this room's night hint becomes visible. The
        # shared outside coordinator handles the actual forecast refreshes.
        night_hour, night_minute = _night_clock(self.subentry)
        self._unsubs.append(
            async_track_time_change(
                self.hass,
                self._handle_night_start,
                hour=night_hour,
                minute=night_minute,
                second=0,
            )
        )
        night_end_hour, night_end_minute = _night_end_clock(self.subentry)
        self._unsubs.append(
            async_track_time_change(
                self.hass,
                self._handle_night_end,
                hour=night_end_hour,
                minute=night_end_minute,
                second=0,
            )
        )

    def _publish_snapshot(self, snapshot: RoomSnapshot) -> None:
        if not self._started:
            return
        self._remember_snapshot(snapshot)
        self.async_set_updated_data(snapshot)
        self._queue_notification(snapshot)

    @callback
    def _handle_night_start(self, _now: datetime) -> None:
        """Refresh the shared forecast exactly when this room starts showing it."""
        outside = get_outside_coordinator(self.hass, self.entry)
        if outside is None:
            self._handle_tracker_change()
            return
        self._create_background_task(
            outside.async_request_refresh(),
            f"Lüftungsassistent night forecast {self.subentry.subentry_id}",
        )

    @callback
    def _handle_night_end(self, _now: datetime) -> None:
        """Re-evaluate exactly when this room's night display window ends."""
        self._handle_tracker_change()

    @callback
    def _handle_source_change(self, _event: Event) -> None:
        self._publish_snapshot(self._build_snapshot())


    @callback
    def _refresh_source_listeners(self) -> None:
        """Track the room's current source ids and survive live registry renames."""
        if self._source_state_unsub is not None:
            self._source_state_unsub()
            self._source_state_unsub = None

        entities = room_source_entities(self.hass, self.entry, self.subentry)
        tracker = get_co2_tracker(self.hass, self.entry, self.subentry)
        if tracker is not None and getattr(tracker, "_unsub_state", None):
            entities.discard(self.subentry.data.get(CONF_CO2))
        if not entities:
            return
        self._source_state_unsub = async_track_state_change_event(
            self.hass, entities, self._handle_source_change
        )


    @callback
    def _repeat_report(self, event):
        if self._started and self._confirmation and event.data["entity_id"] in self._confirmation.entities:
            self._handle_tracker_change()

    @callback
    def _handle_tracker_change(self) -> None:
        self._publish_snapshot(self._build_snapshot())

    async def async_shutdown(self) -> None:
        # Flip the lifecycle flag before yielding so any already-queued event
        # callback becomes a no-op while shutdown drains outstanding jobs.
        if self._report_unsub:
            self._report_unsub()
            self._report_unsub = None
        self._confirmation = None
        self._started = False
        self._cancel_reason_deadline()
        if self._source_state_unsub is not None:
            self._source_state_unsub()
            self._source_state_unsub = None
        if self._co2_hysteresis_unsub is not None:
            self._co2_hysteresis_unsub()
            self._co2_hysteresis_unsub = None
        if self._humidity_session_unsub is not None:
            self._humidity_session_unsub()
            self._humidity_session_unsub = None
        if self._effectiveness_session_unsub is not None:
            self._effectiveness_session_unsub()
            self._effectiveness_session_unsub = None
        if self._indoor_air_session_unsub is not None:
            self._indoor_air_session_unsub()
            self._indoor_air_session_unsub = None
        if self._air_observation_unsub is not None:
            self._air_observation_unsub()
            self._air_observation_unsub = None
        while self._unsubs:
            self._unsubs.pop()()
        # Event-triggered notification jobs can otherwise outlive our own
        # coordinator cleanup until ConfigEntry unload processing runs.
        await self._drain_notification_tasks()
        clear_room_notification_state(self.hass, self.entry.entry_id, self.subentry.subentry_id)
        # A clean Home Assistant restart should not discard a long-stable
        # hysteresis mode merely because the last mode *change* happened more
        # than DECISION_MEMORY_TTL ago. Refresh the tiny memory timestamp only
        # on clean shutdown; after an unclean stop the existing TTL still keeps
        # stale decisions from being resurrected.
        if self.data is not None and self.data.result is not None:
            self._previous_mode = self.data.result.mode
            self._previous_decision_need = self.data.result.decision_need
            self._previous_mode_at = dt_util.utcnow()
        try:
            if not getattr(self, "_memory_store_readonly", False):
                await self._memory_store.async_save(self._memory_payload())
        except Exception:  # noqa: BLE001 - optional context must not block unload
            _LOGGER.warning("Decision context save failed", exc_info=True)
        finally:
            await super().async_shutdown()


def _coordinator_key(entry: ConfigEntry, subentry: ConfigSubentry) -> str:
    return f"{entry.entry_id}:{subentry.subentry_id}"


async def async_get_or_create_room_coordinator(hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry) -> LueftungsberaterRoomCoordinator:
    store = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_COORDINATORS, {})
    key = _coordinator_key(entry, subentry)
    coordinator = store.get(key)
    if coordinator is not None:
        return coordinator
    coordinator = LueftungsberaterRoomCoordinator(hass, entry, subentry)
    try:
        await coordinator.async_start()
    except (Exception, asyncio.CancelledError):
        try:
            await coordinator.async_shutdown()
        except Exception:  # noqa: BLE001 - preserve the original setup error
            _LOGGER.debug("Unable to clean up failed room coordinator setup", exc_info=True)
        raise
    store[key] = coordinator
    return coordinator


def get_room_coordinator(hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry) -> LueftungsberaterRoomCoordinator | None:
    return hass.data.get(DOMAIN, {}).get(DATA_COORDINATORS, {}).get(_coordinator_key(entry, subentry))


async def async_stop_entry_coordinators(hass: HomeAssistant, entry: ConfigEntry) -> None:
    store = hass.data.get(DOMAIN, {}).get(DATA_COORDINATORS, {})
    prefix = f"{entry.entry_id}:"
    for key in [item for item in store if item.startswith(prefix)]:
        coordinator = store.pop(key, None)
        if coordinator is not None:
            await coordinator.async_shutdown()
