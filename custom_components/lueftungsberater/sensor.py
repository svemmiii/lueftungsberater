"""Sensor platform for Lüftungsassistent."""
from __future__ import annotations

import time
import logging

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.const import MATCH_ALL
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers import entity_registry as er

from .airing import get_tracker
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send

from .api import reason_signal, remote_access_info
from .const import (
    CONF_CLIMATE,
    CONF_DISPLAY_MODE,
    CONF_CO2,
    CONF_INDOOR_HUMIDITY,
    CONF_INDOOR_TEMP,
    CONF_INDOOR_PM25,
    CONF_INDOOR_PM10,
    CONF_INDOOR_VOC,
    CONF_INDOOR_NO2,
    CONF_INDOOR_FORMALDEHYDE,
    CONF_SURFACE_TEMP,
    CONF_NINA_STATUS,
    CONF_WEATHER_DANGER,
    CONF_WEATHER_REASON,
    CONF_WINDOWS,
    CONF_REMOTE_ROOM_SHARE,
    CONF_NIGHT_END_TIME,
    DEFAULT_NIGHT_END_TIME,
    DOMAIN,
    DEFAULT_DISPLAY_MODE,
    DISPLAY_MODE_ROOM_AIR,
    SUBENTRY_TYPE_ROOM,
)
from .coordinator import async_get_or_create_room_coordinator
from .entity import LueftungsberaterRoomEntity
from .engine import co2_status
from .history_support import (
    HISTORY_METRICS, current_value, current_unit, history_data,
    history_sensor_unique_id, async_enable_history,
)
from .localization import (
    duration_text,
    night_advice_text,
    night_args_with_requested_end,
    reason_text,
    recommendation_text,
)


_LOGGER = logging.getLogger(__name__)

RECOMMENDATION_STATES = [
    "open_now",
    "keep_open",
    "can_close",
    "short_observation",
    "optional",
    "better_close",
    "caution_keep_closed",
    "keep_closed",
    "close_now",
    "wait",
]


def _display_duration_key(display_mode: str, recommendation_key: str, raw_duration_key: str) -> str:
    """Use duration belonging to the visible perspective, not the action engine.

    The advisor state intentionally remains the stable automation action.
    In the room-air perspective, a duration belongs only to a visible opening
    or keep-ventilating instruction.  Observation and closing are not timed
    ventilation recommendations, even if the separate action engine has one.
    """
    if display_mode == DISPLAY_MODE_ROOM_AIR and recommendation_key not in {
        "open_now",
        "room_need",
        "room_urgent",
        "keep_open",
        "room_keep_brief",
    }:
        return "not_needed"
    return raw_duration_key


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up room sensors and explicitly enabled history helpers."""
    # A legacy helper may exist even though a user never saved the preview.
    # Do not publish a sample during startup until dashboard usage is known.
    hass.data.setdefault(DOMAIN, {}).setdefault("history_plan", {})[entry.entry_id] = {}
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_TYPE_ROOM:
            continue

        coordinator = await async_get_or_create_room_coordinator(
            hass, entry, subentry
        )

        # Register the derived humidity sensors before the advisor so the advisor
        # can expose their entity IDs as clickable source attributes immediately.
        entities: list[SensorEntity] = [
            RoomAbsoluteHumiditySensor(entry, subentry, coordinator),
            RoomOutdoorAbsoluteHumiditySensor(entry, subentry, coordinator),
            RoomAbsoluteHumidityDifferenceSensor(entry, subentry, coordinator),
            RoomAdvisorSensor(entry, subentry, coordinator),
        ]

        if subentry.data.get(CONF_CO2):
            entities.append(RoomCo2StatusSensor(entry, subentry, coordinator))

        if subentry.data.get(CONF_WINDOWS):
            entities.extend(
                [
                    RoomAiringStatusSensor(entry, subentry, coordinator),
                    RoomLastAiringSensor(entry, subentry, coordinator),
                    RoomHoursSinceAiringSensor(entry, subentry, coordinator),
                ]
            )

        enabled = history_data(hass, entry.entry_id).get(subentry.subentry_id, [])
        entities.extend(HistoryRoomSensor(entry, subentry, coordinator, key) for key in enabled)
        async_add_entities(entities, config_subentry_id=subentry.subentry_id)
        # Registered here by the platform's initial setup, not by a history
        # WebSocket request. Prevent later requests from adding duplicates.
        hass.data.setdefault(DOMAIN, {}).setdefault("history_added", {}).setdefault(
            entry.entry_id, {}
        ).setdefault(subentry.subentry_id, set()).update(enabled)
        hass.data[DOMAIN].setdefault("history_pending", {}).setdefault(
            entry.entry_id, {}
        ).setdefault(subentry.subentry_id, {}).update(
            {key: time.monotonic() for key in enabled}
        )

    # The websocket opt-in can create sensors while HA is running. A missing
    # frontend/card is irrelevant once the persisted opt-in has been made.
    repair_unsub = None
    repair_tries = 0
    repair_active = True
    repairing = False
    repair_task = None
    repair_failures = hass.data.setdefault(DOMAIN, {}).setdefault("history_repair_failed", {})
    repair_failures.pop(entry.entry_id, None)

    def add_history(room_id: str, keys: list[str]) -> list[str]:
        nonlocal repair_tries
        room = entry.subentries.get(room_id)
        if room is None or room.subentry_type != SUBENTRY_TYPE_ROOM:
            return []
        coordinator = hass.data.get(DOMAIN, {}).get("coordinators", {}).get((entry.entry_id, room_id))
        if coordinator is None:
            # Coordinators are held in the runtime cache, not assumed to live
            # under a stable public hass.data key.
            from .coordinator import get_room_coordinator
            coordinator = get_room_coordinator(hass, entry, room)
        if coordinator is None or not keys:
            return []
        async_add_entities(
            [HistoryRoomSensor(entry, room, coordinator, key) for key in keys],
            config_subentry_id=room_id,
        )
        # An accepted submission may fail later in HA's entity platform.
        # A new admin activation starts a fresh bounded repair window, even
        # if the integration has been running for days. A background retry
        # must not restart its own budget indefinitely.
        if not repairing:
            repair_tries = 0
            repair_failures.pop(entry.entry_id, None)
        schedule_history_repair()
        return keys

    def missing_history_helpers() -> dict[str, list[str]]:
        """Compare durable opt-ins with live HA entities; respect disabled rows."""
        if entry.entry_id in hass.data.get(DOMAIN, {}).get("history_load_errors", {}):
            return {}
        registry = er.async_get(hass)
        missing: dict[str, list[str]] = {}
        for room_id, keys in history_data(hass, entry.entry_id).items():
            for key in keys:
                entity_id = registry.async_get_entity_id(
                    "sensor", DOMAIN, history_sensor_unique_id(room_id, key)
                )
                record = registry.async_get(entity_id) if entity_id else None
                if record is not None and record.disabled_by is not None:
                    continue
                if not entity_id or hass.states.get(entity_id) is None:
                    missing.setdefault(room_id, []).append(key)
        return missing

    def repair_needed() -> bool:
        return bool(missing_history_helpers())

    def report_exhausted_repair() -> None:
        """Expose a bounded-retry failure instead of losing it in HA logs."""
        try:
            missing = missing_history_helpers()
            reason = "helpers_missing"
        except Exception:
            _LOGGER.exception("Could not inspect history registry after retry exhaustion for %s", entry.entry_id)
            # Registry itself may be down. Don't claim helpers are absent, but
            # make the unresolved check visible for all opted-in rooms.
            missing = {room: list(keys) for room, keys in history_data(hass, entry.entry_id).items() if keys}
            reason = "registry_unavailable"
        if missing:
            repair_failures[entry.entry_id] = {"rooms": missing, "reason": reason}
            _LOGGER.warning(
                "History helpers for %s remain unverified after %d retries (%s): %s; "
                "manual retry or config-entry reload is available",
                entry.entry_id, repair_tries, reason, missing,
            )
        else:
            repair_failures.pop(entry.entry_id, None)

    def schedule_history_repair() -> None:
        """At most three one-shot checks; never poll or require a card."""
        nonlocal repair_unsub, repair_tries
        if not repair_active or repair_unsub is not None or repair_tries >= 3:
            return
        if not any(history_data(hass, entry.entry_id).values()):
            return
        repair_tries += 1

        @callback
        def check(_now) -> None:
            nonlocal repair_unsub, repair_task
            repair_unsub = None
            if not repair_active or repairing:
                return
            # Config-entry-owned work is canceled on unload/reload by HA.
            # We also cancel explicitly in remove_history_adder for a task
            # already running when the last timer is removed.
            repair_task = entry.async_create_background_task(
                hass, reconcile_history(), f"{DOMAIN} history repair {entry.entry_id}",
            )

        # The existing registration grace period is 90 seconds. Use an extra
        # margin so the first check cannot race the pending registration.
        repair_unsub = async_call_later(hass, 95, check)

    async def reconcile_history() -> None:
        nonlocal repairing
        if not repair_active or repairing:
            return
        repairing = True
        need_retry = False
        try:
            if repair_needed():
                for room_id, keys in list(history_data(hass, entry.entry_id).items()):
                    if not repair_active:
                        return
                    if keys:
                        await async_enable_history(hass, entry, room_id, list(keys))
                if repair_active:
                    need_retry = repair_needed()
        except Exception:
            # Registry inspection failed: it is unknown whether a helper is
            # missing. Keep the bounded recovery alive without immediately
            # invoking the same broken lookup again in finally.
            _LOGGER.exception("History entity reconciliation failed for %s", entry.entry_id)
            need_retry = True
        finally:
            repairing = False
            if repair_active:
                if need_retry:
                    if repair_tries < 3:
                        schedule_history_repair()
                    else:
                        report_exhausted_repair()
                else:
                    repair_failures.pop(entry.entry_id, None)

    def retry_history_repair() -> None:
        """Explicit admin recovery, never triggered by ordinary dashboard reads."""
        nonlocal repair_tries, repair_unsub
        if not repair_active or repairing:
            return
        repair_failures.pop(entry.entry_id, None)
        repair_tries = 0
        if repair_unsub is not None:
            repair_unsub()
            repair_unsub = None
        schedule_history_repair()

    domain_runtime = hass.data.setdefault(DOMAIN, {})
    domain_runtime.setdefault("history_adders", {})[entry.entry_id] = add_history
    domain_runtime.setdefault("history_retry_adders", {})[entry.entry_id] = retry_history_repair
    schedule_history_repair()

    @callback
    def remove_history_adder() -> None:
        """Unregister the adder and cancel any pending one-shot repair."""
        nonlocal repair_active, repair_unsub, repair_task
        repair_active = False
        if repair_task is not None and not repair_task.done():
            repair_task.cancel()
        repair_task = None
        repair_failures.pop(entry.entry_id, None)
        if repair_unsub is not None:
            repair_unsub()
            repair_unsub = None
        adders = hass.data.get(DOMAIN, {}).get("history_adders", {})
        retries = hass.data.get(DOMAIN, {}).get("history_retry_adders", {})
        if retries.get(entry.entry_id) is retry_history_repair:
            retries.pop(entry.entry_id, None)
        if adders.get(entry.entry_id) is add_history:
            adders.pop(entry.entry_id, None)
            for key in ("history_added", "history_pending", "history_enable_locks"):
                hass.data.get(DOMAIN, {}).get(key, {}).pop(entry.entry_id, None)

    entry.async_on_unload(remove_history_adder)


def _record_mirror(hass, entry, room, metric, snapshot):
    """Apply the current Recorder policy even for old, already loaded mirrors."""
    from .api import _external_history
    from homeassistant.helpers import entity_registry as er

    plans = hass.data.get(DOMAIN, {}).get("history_plan", {})
    wanted, hours = plans.get(entry.entry_id, {}).get(room.subentry_id, (set(), 24))
    if entry.entry_id in plans and metric not in wanted:
        return False
    if metric == "decision":
        return True
    if snapshot is None:
        return False
    registry = er.async_get(hass)
    if metric.startswith("absolute_"):
        suffix = {"absolute_in": "absolute_humidity", "absolute_out": "absolute_humidity_outside",
                  "absolute_delta": "absolute_humidity_difference"}[metric]
        source = registry.async_get_entity_id("sensor", DOMAIN, f"{room.subentry_id}_{suffix}")
    elif metric.endswith("_in") or metric in {"target_temp", "surface_temp"}:
        name = {"co2_in": "co2_entity", "temp_in": "indoor_temperature",
                "humidity_in": "indoor_humidity", "target_temp": "climate_entity",
                "surface_temp": "surface_temperature", "hcho_in": "indoor_formaldehyde"}.get(
                    metric, "indoor_" + metric.removesuffix("_in"))
        source = room.data.get(name)
    elif metric.endswith("_out"):
        weather = getattr(snapshot, "weather", None)
        name = metric.removesuffix("_out")
        manual = entry.data.get("manual_outdoor")
        manual = manual if isinstance(manual, dict) else entry.data
        if name == "co2":
            source = snapshot.values.get("source_outdoor_co2") or manual.get("outdoor_co2")
        elif name in {"temp", "humidity", "wind", "gust"}:
            field = {"temp": "temperature", "wind": "wind_speed", "gust": "wind_gust"}.get(name, name)
            source = (getattr(weather, "source_" + ("temperature" if name == "temp" else name), None)
                      or manual.get("outdoor_" + field) or entry.data.get("weather_entity"))
        else:
            sources = getattr(weather, "air_quality_sources", {}) or {}
            key = "pm2_5" if name == "pm25" else name
            from .history_support import preferred_air_quality_variant
            variant = preferred_air_quality_variant(weather, (key, key+"_parts", key+"_index"))
            source = sources.get(variant) if variant else manual.get("outdoor_" + name)
    else:
        return True
    period = hours.get(metric, 24) if isinstance(hours, dict) else hours
    return not _external_history(hass, registry, source, period)


class HistoryRoomSensor(LueftungsberaterRoomEntity, SensorEntity):
    """Opt-in Recorder sensor, only created when a history card needs it."""

    _attr_entity_registry_visible_default = False

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, entry, subentry, coordinator, metric):
        super().__init__(entry, subentry, coordinator)
        self.metric = metric
        self._attr_unique_id = history_sensor_unique_id(subentry.subentry_id, metric)
        self._attr_translation_key = f"history_{metric}"
        if metric == "decision":
            self._attr_state_class = None
        else:
            # These helpers can switch between incomparable physical and
            # ordinal scales. Recorder retains every raw state; disabling
            # long-term statistics prevents Index from mixing with µg/m³.
            if metric.startswith(("voc_", "no2_", "o3_")):
                self._attr_state_class = None
            # For variant pollutants, an outage must not turn an index/ppb
            # helper into a mass-concentration sensor. Learn its true scale
            # from the first valid coordinator sample, then keep it on gaps.
            self._history_last_unit = (
                None if metric.startswith(("voc_", "no2_", "o3_"))
                else HISTORY_METRICS[metric][1]
            )
            self._attr_native_unit_of_measurement = self._history_last_unit

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, f"{DOMAIN}_history_plan_{self.entry.entry_id}", self._plan_changed
        ))

    @callback
    def _plan_changed(self, previous, current):
        # Reflect pause/resume immediately even if the source is constant.
        sid = self.subentry.subentry_id
        old, hours = previous.get(sid, (set(), 24))
        new, new_hours = current.get(sid, (set(), 24))
        if (self.metric in old) != (self.metric in new) or (
                self.metric == "absolute_in" and hours != new_hours):
            self.async_write_ha_state()

    @property
    def native_unit_of_measurement(self):
        if self.metric == "decision":
            return None
        unit = current_unit(self.snapshot, self.metric)
        if unit:
            self._history_last_unit = unit
        return getattr(self, "_history_last_unit", None) if not unit else unit

    @property
    def native_value(self):
        if self.hass and not _record_mirror(self.hass, self.entry, self.subentry, self.metric, self.snapshot):
            return None
        if self.metric != "decision":
            # Using the same snapshot as the current recommendation prevents an
            # old source_* attribute from recording the previous sensor after
            # a room sensor change. An unavailable snapshot records no value.
            value = current_value(self.snapshot, self.metric)
            if value is not None and self.metric.startswith(("voc_", "no2_", "o3_")):
                # A pollutant with an unknown scale is not a recordable value.
                if not current_unit(self.snapshot, self.metric):
                    return None
            return value
        result = self.snapshot.result if self.snapshot else None
        if result is None:
            return None
        display = self.entry.data.get(CONF_DISPLAY_MODE, DEFAULT_DISPLAY_MODE)
        return (
            result.room_recommendation_key
            if display == DISPLAY_MODE_ROOM_AIR and not result.safety_lock
            else result.recommendation_key
        )

    @property
    def extra_state_attributes(self):
        if self.hass and self.metric == "decision" and not _record_mirror(
                self.hass, self.entry, self.subentry, self.metric, self.snapshot):
            return {"history_metric": "decision", "history_room": self.subentry.subentry_id}
        if self.metric != "decision":
            result = {"history_metric": self.metric, "history_room": self.subentry.subentry_id}
            if self.metric == "surface_humidity":
                result["history_revision"] = 2
            elif self.metric.endswith("_out") and self.metric != "absolute_out":
                # Direct observations live in their own Recorder series.
                result["history_source"] = "room_helper"
            return result
        result = self.snapshot.result if self.snapshot else None
        if result is None:
            return {"history_metric": "decision", "history_room": self.subentry.subentry_id}
        return {
            "history_metric": "decision", "history_room": self.subentry.subentry_id,
            "room_status": result.room_status_color,
            "ventilation_status": result.color,
            "room_recommendation_key": result.room_recommendation_key,
            "ventilation_recommendation_key": result.recommendation_key,
            "native_ventilation_recommendation_key": result.recommendation_key,
            "ventilation_suitability_status": result.color,
            "perspective_semantics_version": 2,
            "safety_lock": result.safety_lock,
            "display_mode": self.entry.data.get(CONF_DISPLAY_MODE, DEFAULT_DISPLAY_MODE),
        }


def _window_count(tracker) -> int | None:
    """Count resolved contacts once. Partial outages give a lower bound."""
    if tracker is None or not getattr(tracker, "windows", ()) or not hasattr(tracker, "contact"):
        return None
    contacts = [tracker.contact(key) for key in dict.fromkeys(tracker.windows)]
    return contacts.count(True) or (None if None in contacts else 0)


def _tradeoff(result):
    if result is None or result.safety_lock:
        return None
    if result.mode in ("schimmel_lueften", "schimmel_langzeit_lueften", "feuchte_lueften") and (
        result.absolute_humidity_difference or 0
    ) > 0:
        return "dry"
    args = result.reason_args
    if (result.duration_key == "brief_observation" and args.get("caution") == "temperature"
            and args.get("ti") is not None and args.get("ta") is not None
            and args["ti"] > args["ta"]):
        return "cold"
    return {"kuehlen": "cool", "erwaermen": "warm"}.get(result.mode)


def _decision_metrics(result, values, room_view, weather=None) -> list[str]:
    """Project actual reasons to cards. Never infer relevance from a colour."""
    if result is None or result.safety_lock:
        return []
    reasons = {result.decision_need}
    if room_view:
        reasons.update(result.active_reasons)
    elif result.color == "green":
        reasons.update(result.helpful_needs)
    if result.reason_key == "humidity_exhausted" or result.room_reason_key == "humidity_stalled":
        reasons.add("humidity")
    fields = set()
    for reason in reasons - {None}:
        if reason.startswith("co2_"):
            fields.add("co2_in")
        if reason.startswith(("humid", "mold")):
            fields.add("humidity_in")
            if result.absolute_humidity_difference is not None:
                fields.add("humidity_delta")
        if reason.startswith("mold"):
            fields.update(("surface_temp", "surface_humidity", "mold_risk"))
        if reason == "routine":
            fields.add("last_airing")
        if reason in ("heat", "humid_heat", "temperature"):
            fields.update(("temp_in", "temp_out", "target"))
        if reason.startswith("indoor_air"):
            key = values.get("indoor_air_quality_pollutant")
            if key:
                fields.add(key.removesuffix("_parts").removesuffix("_index").replace("pm2_5", "pm25") + "_in")
    if result.reason_args.get("caution") == "temperature" or result.mode in ("aussen_zu_kalt", "aussen_zu_warm"):
        fields.update(("temp_in", "temp_out"))
    caution = result.reason_args.get("caution") or result.room_reason_args.get("caution")
    if result.mode == "aussen_co2_hoeher" or caution == "outdoor_co2":
        fields.update(("co2_in", "co2_out", "co2_delta"))
    if result.mode in ("aussen_deutlich_feuchter", "innen_zu_trocken") or caution == "humidity":
        fields.update(("humidity_in", "humidity_delta"))
    if result.mode in ("regen", "regen_bald") or caution == "rain":
        fields.add("rain")
    if result.mode == "aussen_stark_unpassend":
        fields.update(("temp_in", "temp_out"))
    if (result.mode.startswith("luftqualitaet_") or caution == "air_quality") and result.air_quality_pollutant:
        pollutant = result.air_quality_pollutant.removesuffix("_parts").removesuffix("_index")
        fields.add(pollutant.replace("pm2_5", "pm25") + "_out")
    display = values.get("_display_reason") or {}
    category = display.get("category")
    if category == "outside_humidity":
        fields.update(("humidity_out", "humidity_delta"))
    if category == "outside_co2":
        fields.update(("co2_in", "co2_out", "co2_delta"))
    pending_metrics = {"wind_speed_kmh":"wind","wind_gust_kmh":"gust",
                       "co2":"co2_in","indoor_humidity":"humidity_in","outdoor_humidity":"humidity_out",
                       "outdoor_co2":"co2_out","outdoor_temp":"temp_out","indoor_temp":"temp_in"}
    pending = values.get("_confirming_fields", ())
    fields.update(pending_metrics[k] for k in pending if k in pending_metrics)
    for field, pollutant, side in (
        ("air_quality_value", getattr(weather, "air_quality_pollutant", None) or result.air_quality_pollutant, "_out"),
        ("indoor_air_quality_value", values.get("indoor_air_quality_pollutant"), "_in"),
    ):
        if field in pending and pollutant:
            name = pollutant.removesuffix("_parts").removesuffix("_index")
            fields.add(name.replace("pm2_5", "pm25") + side)
    key = result.reason_key
    if key not in {"weather_wind_caution", "weather_wind_danger"}:
        key = result.room_reason_args.get("weather_reason_key") or getattr(weather, "weather_reason_key", None)
    if key in {"weather_wind_danger", "weather_wind_caution"}:
        from .providers import WIND_DANGER_KMH, GUST_DANGER_KMH, WIND_CAUTION_KMH, GUST_CAUTION_KMH
        danger = key == "weather_wind_danger"
        wind = getattr(weather, "wind_speed_kmh", None)
        gust = getattr(weather, "wind_gust_kmh", None)
        if (wind is not None and wind >= (WIND_DANGER_KMH if danger else WIND_CAUTION_KMH)
                or values.get("_confirming") == "wind_speed_kmh"):
            fields.add("wind")
        if (gust is not None and gust >= (GUST_DANGER_KMH if danger else GUST_CAUTION_KMH)
                or values.get("_confirming") == "wind_gust_kmh"):
            fields.add("gust")
    return sorted(fields)


class RoomAdvisorSensor(LueftungsberaterRoomEntity, SensorEntity):
    """Main recommendation for one room."""

    _attr_translation_key = "advisor"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = RECOMMENDATION_STATES
    # The recommendation state itself is worth keeping in Recorder history.
    # The large dynamic attribute bundle exists for the custom card and would
    # otherwise create a recorder row whenever a presentation-only value changes.
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_advisor"
        self._attr_name = None
        self._display_override = None

    @callback
    def _handle_coordinator_update(self) -> None:
        # MATCH_ALL omits attribute payloads but HA still records a state row
        # on each changed attribute. Send pure text updates to live cards only.
        state = self.hass.states.get(self.entity_id)
        display = self.snapshot.values.get("_display_reason") if self.snapshot else None
        if (display and self.available and state and state.state == self.native_value
                and state.attributes.get("display_reason_args")
                and (display != state.attributes["display_reason_args"] or self._display_override)):
            ignored = {"reason", "display_reason_key", "display_reason_args", "reason_category"}
            attrs = self.extra_state_attributes
            optional = {
                "remote_access_active", "remote_access_clients", "remote_access_count",
                "original_warning_text", "warning_notice_kind", "warning_notice_text",
                "warning_notices", "warning_next_transition_at", "official_close_instruction",
            }
            if (not (optional & state.attributes.keys() - attrs.keys())
                    and all(state.attributes.get(k) == v for k, v in attrs.items() if k not in ignored)):
                if display != self._display_override:
                    self._display_override = display
                    async_dispatcher_send(self.hass, reason_signal(self.entity_id))
                return
        self._display_override = None
        super()._handle_coordinator_update()

    @property
    def native_value(self):
        result = self.snapshot.result if self.snapshot else None
        if result is None:
            return None
        # Keep the entity state as the stable action/automation interface. The
        # selected traffic-light perspective only changes the card attributes
        # (colour, short recommendation and reason), so existing automations do
        # not change semantics when a user switches the visual mode.
        return result.recommendation_key

    @property
    def icon(self) -> str:
        result = self.snapshot.result if self.snapshot else None
        if result is None:
            return "mdi:window-closed-variant"
        if result.safety_lock:
            return "mdi:lock"
        display_mode = self.entry.data.get(CONF_DISPLAY_MODE, DEFAULT_DISPLAY_MODE)
        if display_mode == DISPLAY_MODE_ROOM_AIR:
            return "mdi:air-filter"
        if result.color == "green":
            return "mdi:window-open-variant"
        if result.color in {"orange", "red"}:
            return "mdi:window-closed-variant"
        return "mdi:window-open"


    @property
    def extra_state_attributes(self):
        snapshot = self.snapshot
        if not snapshot:
            return {}

        r = snapshot.result
        values = snapshot.values
        weather = snapshot.weather
        warnings = snapshot.warnings
        from .history_support import preferred_air_quality_variant

        # The card and history must select the same physical measurement.
        # Keep every number for existing automations and for a concurrent
        # model warning. The variant names themselves contain no entity IDs.
        variants = {}
        for gas in ("o3", "no2", "voc"):
            selected = preferred_air_quality_variant(weather, (gas, gas + "_parts", gas + "_index"))
            if selected:
                variants[gas] = selected
        last_airing = values["last_confirmed_airing"]
        airing_tracker = get_tracker(self.hass, self.entry, self.subentry)

        registry = er.async_get(self.hass)
        source_temperature_inside = self.subentry.data.get(CONF_INDOOR_TEMP)
        source_humidity_inside = self.subentry.data.get(CONF_INDOOR_HUMIDITY)
        source_co2 = self.subentry.data.get(CONF_CO2)
        unique_ids = {
            "airing": f"{self.subentry.subentry_id}_airing_status",
            "last_airing": f"{self.subentry.subentry_id}_last_airing",
            "absolute_humidity": f"{self.subentry.subentry_id}_absolute_humidity",
            "absolute_humidity_outside": f"{self.subentry.subentry_id}_absolute_humidity_outside",
            "absolute_humidity_difference": f"{self.subentry.subentry_id}_absolute_humidity_difference",
            "co2_status": f"{self.subentry.subentry_id}_co2_status",
        }
        def _enabled_derived_entity_id(unique_id: str) -> str | None:
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
            if entity_id is None:
                return None
            registry_entry = registry.async_get(entity_id)
            if registry_entry is None or registry_entry.disabled_by is not None:
                return None
            return entity_id

        # Diagnostic/helper siblings are disabled by default for new installs.
        # Only expose a clickable More-Info target when the sibling entity is
        # actually enabled; the card still receives the live derived value from
        # this advisor's unrecorded attributes either way.
        derived_entities = {
            key: _enabled_derived_entity_id(unique_id)
            for key, unique_id in unique_ids.items()
        }
        airing_entity = derived_entities["airing"]
        last_airing_entity = derived_entities["last_airing"]
        absolute_humidity_entity = derived_entities["absolute_humidity"]
        outdoor_absolute_humidity_entity = derived_entities["absolute_humidity_outside"]
        absolute_humidity_difference_entity = derived_entities["absolute_humidity_difference"]
        co2_status_entity = derived_entities["co2_status"]

        language = self.hass.config.language
        temperature_unit = str(self.hass.config.units.temperature_unit)
        display_mode = self.entry.data.get(CONF_DISPLAY_MODE, DEFAULT_DISPLAY_MODE)

        room_view = False
        if r is None:
            recommendation_key = "unknown"
            reason_key = "incomplete_data"
            reason_args: dict = {}
            duration_key = "incomplete_data"
            status = "yellow"
            mode = "incomplete_data"
            original_reason = None
            indoor_absolute_humidity = None
            outdoor_absolute_humidity = None
            absolute_humidity_difference = None
            current_co2_status = co2_status(values.get("co2_ppm"))
        else:
            display_mode = self.entry.data.get(CONF_DISPLAY_MODE, DEFAULT_DISPLAY_MODE)
            # Only the selected perspective changes the card presentation.
            # The advisor's native value remains the stable automation API.
            room_view = display_mode == DISPLAY_MODE_ROOM_AIR and not r.safety_lock
            recommendation_key = r.room_recommendation_key if room_view else r.recommendation_key
            reason_key = r.room_reason_key if room_view else r.reason_key
            reason_args = dict(r.room_reason_args if room_view else r.reason_args)
            duration_key = _display_duration_key(
                display_mode, recommendation_key, r.duration_key
            )
            status = (
                "locked"
                if r.safety_lock
                else (r.room_status_color if room_view else r.color)
            )
            mode = r.mode
            original_reason = r.original_reason
            indoor_absolute_humidity = r.indoor_absolute_humidity
            outdoor_absolute_humidity = r.outdoor_absolute_humidity
            absolute_humidity_difference = r.absolute_humidity_difference
            current_co2_status = r.co2_status

        display_reason = values.get("_display_reason") if r and not r.safety_lock else None
        if values.get("_confirming"):
            display_reason = None
        display_key = "hourly_reason" if display_reason else reason_key
        display_args = display_reason or reason_args
        night_key = values.get("night_ventilation_key")
        night_args = dict(values.get("night_ventilation_args") or {})
        # Display-only context: the configured end of the sleeping period.
        # No decision in the planner is changed by this metadata.
        night_args["requested_night_end"] = self.subentry.data.get(
            CONF_NIGHT_END_TIME, DEFAULT_NIGHT_END_TIME
        )
        # The text-only CO₂ hint needs the same confirmed short-term estimate
        # exposed on the room entity. Do not calculate a new trend or change
        # the night planner, its memory, or the current recommendation.
        confirmed_co2_minutes = getattr(getattr(snapshot, "inputs", None), "co2_minutes_to_2000", None)
        if confirmed_co2_minutes is not None:
            night_args["co2_minutes_to_2000"] = confirmed_co2_minutes
        # Compare the end of the user's night as a local wall clock on DST days.
        night_args["local_timezone"] = self.hass.config.time_zone
        night_args = night_args_with_requested_end(night_args)
        remote_active, remote_clients = remote_access_info(
            self.hass, self.entry.entry_id, self.subentry.subentry_id
        )

        attrs = {
            "instance_id": self.entry.entry_id,
            "instance_name": self.entry.title,
            "room_name": self.subentry.title,
            "remote_shared": bool(self.subentry.data.get(CONF_REMOTE_ROOM_SHARE, True)),
            "status": status,
            "display_mode": display_mode,
            "safety_lock": bool(r.safety_lock) if r is not None else False,
            # Preserve the original HA attribute contracts for automations,
            # templates, remote peers and pre-v0.12.0 dashboards.
            "ventilation_status": r.color if r is not None else "yellow",
            "room_status": r.room_status_color if r is not None else "yellow",
            "ventilation_suitability_status": r.color if r is not None else "yellow",
            "native_ventilation_recommendation_key": r.recommendation_key if r is not None else "unknown",
            "room_recommendation_key": r.room_recommendation_key if r is not None else "unknown",
            "ventilation_recommendation_key": r.recommendation_key if r is not None else "unknown",
            "perspective_semantics_version": 2,
            "recommendation": recommendation_text(recommendation_key, language),
            "recommendation_key": recommendation_key,
            "mode": mode,
            "reason": reason_text(
                display_key, display_args, language, temperature_unit
            ),
            # Keep the existing engine keys for templates and older clients.
            "display_reason_key": display_key,
            "display_reason_args": display_reason,
            "reason_category": display_reason["category"] if display_reason else reason_key,
            "reason_key": reason_key,
            "reason_args": reason_args,
            "duration": duration_text(duration_key, language),
            "duration_key": duration_key,
            "ventilation_duration_key": r.duration_key if r is not None else "incomplete_data",
            "co2_status": current_co2_status,
            "co2_data_status": values.get("co2_data_status", "not_configured"),
            "co2_minutes_to_2000": confirmed_co2_minutes,
            "air_exchange_observation": values.get("air_exchange_observation", {"mode": "observation", "status": "none"}),
            "routine_suppressed_by_good_air": bool(values.get("routine_suppressed_by_good_air")),
            "co2_ppm": values.get("co2_ppm"),
            "outdoor_co2_ppm": values.get("outdoor_co2_ppm"),
            "co2_difference": (r.co2_difference if r is not None else None),
            "temperature_inside": values["temperature_inside"],
            "temperature_outside": values["temperature_outside"],
            "target_temperature": values["target_temperature"],
            "temperature_display_unit": temperature_unit,
            "humidity_inside": values["humidity_inside"],
            "humidity_outside": values["humidity_outside"],
            "absolute_humidity_inside": indoor_absolute_humidity,
            "absolute_humidity_outside": outdoor_absolute_humidity,
            "absolute_humidity_difference": absolute_humidity_difference,
            "surface_temperature": values.get("surface_temperature"),
            "surface_relative_humidity": (
                r.surface_relative_humidity if r is not None else None
            ),
            "mold_risk": bool(r.mold_risk) if r is not None else False,
            "mold_persistent": bool(r.mold_persistent) if r is not None else False,
            "mold_current_critical_minutes": (
                r.mold_current_critical_minutes if r is not None else None
            ),
            "mold_critical_minutes_24h": (
                r.mold_critical_minutes_24h if r is not None else None
            ),
            "air_quality": r.air_quality if r is not None else weather.air_quality_index,
            "air_quality_pollutant": (
                r.air_quality_pollutant if r is not None else weather.air_quality_pollutant
            ),
            "air_quality_value": (
                r.air_quality_value if r is not None else weather.air_quality_value
            ),
            "air_quality_unit": (
                r.air_quality_unit if r is not None else weather.air_quality_unit
            ),
            "air_quality_measurement_type": (
                r.air_quality_measurement_type
                if r is not None
                else weather.air_quality_measurement_type
            ),
            "air_quality_variants": variants,
            "air_quality_background": {
                gas: "uba" if origin.startswith("uba_station:") else "cams"
                for gas, variant in variants.items()
                if variant != gas and isinstance(origin := weather.air_quality_sources.get(gas), str)
                and (origin.startswith("uba_station:") or origin == "cams_air_quality_model")
            },
            "air_quality_values": {
                **dict(weather.air_quality_values),
                **dict(weather.local_station_values),
            },
            "air_quality_baseline_value": values.get("air_quality_baseline_value"),
            "air_quality_typical": values.get("air_quality_typical"),
            "air_quality_unusual": values.get("air_quality_unusual", False),
            "air_quality_unusually_low": values.get("air_quality_unusually_low", False),
            "air_quality_low_pollutants": values.get("air_quality_low_pollutants", []),
            "air_quality_trend": values.get("air_quality_trend", "unknown"),
            "air_quality_history_samples": values.get("air_quality_history_samples", 0),
            "indoor_air_quality": values.get("indoor_air_quality", "unknown"),
            "indoor_air_quality_pollutant": values.get("indoor_air_quality_pollutant"),
            "indoor_air_quality_value": values.get("indoor_air_quality_value"),
            "indoor_air_quality_unit": values.get("indoor_air_quality_unit"),
            "indoor_air_quality_measurement_type": values.get(
                "indoor_air_quality_measurement_type"
            ),
            "indoor_air_quality_values": dict(
                values.get("indoor_air_quality_values") or {}
            ),
            "indoor_air_quality_units": dict(
                values.get("indoor_air_quality_units") or {}
            ),
            "indoor_air_quality_measurement_types": dict(
                values.get("indoor_air_quality_measurement_types") or {}
            ),
            "indoor_air_quality_baseline_value": values.get("indoor_air_quality_baseline_value"),
            "indoor_air_quality_typical": values.get("indoor_air_quality_typical"),
            "indoor_air_quality_unusual": values.get("indoor_air_quality_unusual", False),
            "indoor_air_quality_trend": values.get("indoor_air_quality_trend", "unknown"),
            "indoor_air_quality_history_samples": values.get("indoor_air_quality_history_samples", 0),
            "wind_speed_kmh": weather.wind_speed_kmh,
            "wind_gust_kmh": weather.wind_gust_kmh,
            "rain_minutes_until": weather.rain_minutes_until,
            "short_term_weather_change": weather.short_term_change,
            "short_term_weather_kind": weather.short_term_kind,
            "short_term_weather_minutes": (
                round(weather.short_term_minutes, 1)
                if weather.short_term_minutes is not None
                else None
            ),
            "forecast_data_status": weather.forecast_data_status,
            "forecast_using_cached_data": bool(
                weather.forecast_data_status == "stale" and weather.hourly_forecast
            ),
            "forecast_updated_at": (
                weather.hourly_forecast_updated.isoformat()
                if weather.hourly_forecast_updated is not None else None
            ),
            "forecast_last_attempt_at": (
                weather.forecast_last_attempt.isoformat()
                if weather.forecast_last_attempt is not None else None
            ),
            "forecast_error": weather.forecast_error,
            "forecast_next_retry_at": (
                weather.forecast_next_retry.isoformat()
                if weather.forecast_next_retry is not None else None
            ),
            "night_ventilation_status": values.get("night_ventilation_status", "unavailable"),
            "night_ventilation_key": night_key,
            "night_ventilation_args": night_args,
            "night_ventilation": night_advice_text(
                night_key, night_args, language, temperature_unit
            ),
            "has_co2": values["has_co2"],
            "has_window_contacts": values["has_window_contacts"],
            "window_open_count": _window_count(airing_tracker),
            "co2_high_demand": bool(
                r and r.decision_need == "co2_high" and getattr(getattr(snapshot, "inputs", None), "co2_high_band", False)
                and not getattr(snapshot.inputs, "co2_high_load", False)
            ),
            "decision_tradeoff": _tradeoff(r),
            "decision_metrics": _decision_metrics(r, values, room_view, snapshot.weather),
            "decision_need": r.decision_need if r else None,
            "window_open": values["window_open"],
            "window_data_status": values.get("window_data_status", "not_configured"),
            "open_minutes": (
                round(values["open_minutes"], 1)
                if values["open_minutes"] is not None
                else None
            ),
            "current_airing_qualified": bool(
                values.get("current_airing_qualified")
            ),
            "current_airing_minimum_reached_at": (
                values["current_airing_minimum_reached_at"].isoformat()
                if values.get("current_airing_minimum_reached_at") is not None
                else None
            ),
            "last_confirmed_airing": (
                last_airing.isoformat()
                if last_airing is not None
                else None
            ),
            "last_qualified_airing_seen_at": (
                values["last_qualified_airing_seen_at"].isoformat()
                if values.get("last_qualified_airing_seen_at") is not None
                else None
            ),
            "hours_since_last_airing": (
                round(values["hours_since_last_airing"], 2)
                if values["hours_since_last_airing"] is not None
                else None
            ),

            # Source entities for clickable dashboard values.
            # These are UI metadata only and are not used by engine.py.
            "source_temperature_inside": source_temperature_inside,
            "source_temperature_outside": weather.source_temperature,
            "source_target_temperature": values.get("source_target_temperature"),
            "source_humidity_inside": source_humidity_inside,
            "source_humidity_outside": weather.source_humidity,
            "outdoor_temperature_source": weather.temperature_source_kind,
            "outdoor_humidity_source": weather.humidity_source_kind,
            "source_absolute_humidity_inside": absolute_humidity_entity,
            "source_absolute_humidity_outside": outdoor_absolute_humidity_entity,
            "source_absolute_humidity_difference": absolute_humidity_difference_entity,
            "source_co2": source_co2,
            "source_pm25_inside": self.subentry.data.get(CONF_INDOOR_PM25),
            "source_pm10_inside": self.subentry.data.get(CONF_INDOOR_PM10),
            "source_voc_inside": self.subentry.data.get(CONF_INDOOR_VOC),
            "source_no2_inside": self.subentry.data.get(CONF_INDOOR_NO2),
            "source_formaldehyde_inside": self.subentry.data.get(CONF_INDOOR_FORMALDEHYDE),
            "source_outdoor_co2": values.get("source_outdoor_co2"),
            "source_pm25_outside": weather.air_quality_sources.get("pm2_5"),
            "source_pm10_outside": weather.air_quality_sources.get("pm10"),
            "source_voc_outside": weather.air_quality_sources.get(variants.get("voc", "voc")),
            "source_no2_outside": weather.air_quality_sources.get(variants.get("no2", "no2")),
            "source_o3_outside": weather.air_quality_sources.get(variants.get("o3", "o3")),
            "source_surface_temperature": self.subentry.data.get(CONF_SURFACE_TEMP),
            "source_co2_status": co2_status_entity,
            "source_airing": airing_entity,
            "source_last_airing": last_airing_entity,
            "source_window_entities": list(
                airing_tracker.windows
                if airing_tracker is not None
                else (self.subentry.data.get(CONF_WINDOWS, []) or [])
            ),
            "source_weather_reason": (
                warnings.source_weather_entity
                or self.entry.data.get(CONF_WEATHER_REASON)
            ),
            "source_weather_danger": (
                warnings.source_weather_entity
                or self.entry.data.get(CONF_WEATHER_DANGER)
            ),
            "source_nina_status": (
                warnings.source_nina_entity
                or self.entry.data.get(CONF_NINA_STATUS)
            ),
            "weather_provider": weather.provider_domain,
            "weather_station_id": weather.provider_station_id,
            "weather_station_name": weather.provider_station_name,
            "weather_station_distance_km": (
                round(weather.provider_station_distance_km, 1)
                if weather.provider_station_distance_km is not None
                else None
            ),
            "weather_measurement_sources": dict(weather.measurement_sources),
            "warning_provider": warnings.provider_domain,
            "warning_provider_coverage": warnings.provider_coverage,
            "warning_provider_error": warnings.provider_error,
            "warning_region_ars": warnings.provider_region_ars,
            "warning_active_sources": list(warnings.provider_active_sources),
            "radar_current_entity": weather.radar_current_entity,
            "radar_next_entity": weather.radar_next_entity,
            "source_wind_outside": weather.source_wind,
            "source_gust_outside": weather.source_gust,
            "source_rain_outside": weather.source_rain,
        }
        if values.get("outside_fallback"):
            attrs["outside_fallback"] = values["outside_fallback"]
        # Source IDs describe actual substitutions first. An unavailable
        # manual field must remain selectable even before its first value.
        manual = self.entry.data.get("manual_outdoor") or {}
        for metric, option in (
            ("wind", "wind_speed"), ("gust", "wind_gust"),
            ("pm25", "pm25"), ("pm10", "pm10"), ("voc", "voc"),
            ("no2", "no2"), ("o3", "o3"), ("co2", "co2"),
        ):
            key = "source_outdoor_co2" if metric == "co2" else f"source_{metric}_outside"
            field = f"outdoor_{option}"
            configured = manual.get(field) or self.entry.data.get(field)
            if not configured:
                continue
            origin = attrs.get(key)
            if not origin:
                attrs[key] = configured
            elif metric in ("o3", "no2", "pm25", "pm10") and isinstance(origin, str):
                if origin == "cams_air_quality_model" or origin.startswith("uba_station:"):
                    attrs.setdefault("air_quality_fallback", {})[metric] = (
                        "cams" if origin == "cams_air_quality_model" else "uba"
                    )
        local_rain_id = manual.get("outdoor_rain") or self.entry.data.get("outdoor_rain")
        if local_rain_id:
            attrs["source_rain_local"] = local_rain_id
            attrs["rain_local"] = weather.local_rain
        if weather.rain_now_source:
            attrs["rain_now"] = weather.rain_now
            attrs["rain_now_source"] = weather.rain_now_source
            if weather.rain_now_source == "weather":
                attrs["source_rain_outside"] = weather.rain_weather_entity
        if weather.rain_forecast_source:
            attrs["rain_forecast_source"] = weather.rain_forecast_source
            if weather.rain_forecast_source == "dwd_radar":
                attrs["source_rain_forecast"] = weather.radar_next_entity
        if airing_tracker and getattr(airing_tracker, "partial_outage", False):
            attrs["window_partial_outage"] = True
        # Keep rarely used transient metadata out of the normal attribute list.
        # The custom card treats missing values as false/empty, so nothing visible
        # is lost while the state inspector stays significantly smaller.
        if remote_active:
            attrs["remote_access_active"] = True
            attrs["remote_access_count"] = len(remote_clients)
            attrs["remote_access_clients"] = remote_clients
        if self.subentry.data.get(CONF_CLIMATE) and not values.get("source_target_temperature"):
            attrs["target_temperature_fallback"] = True
        if original_reason:
            attrs["original_warning_text"] = original_reason
        if warnings.warning_notice_kind:
            attrs["warning_notice_kind"] = warnings.warning_notice_kind
        if warnings.warning_notice_text:
            attrs["warning_notice_text"] = warnings.warning_notice_text
        if warnings.warning_notices:
            attrs["warning_notices"] = [dict(item) for item in warnings.warning_notices]
        # A wholly unresolved CAP area has no location-verified warning record.
        # Use the existing card format, without feeding display data into safety
        # decisions, notification matching or the persistent warning store.
        if warnings.provider_error:
            errors = {error.rsplit(":", 1)[-1] for error in warnings.provider_error.split(";")}
            if "unsupported_country" in errors:
                attrs["warning_source_status"] = "unsupported"
            elif "country_unresolved" in errors:
                attrs["warning_source_status"] = "country"
            elif "nina_partial_failure" in errors:
                attrs["warning_source_status"] = "partial"
            elif errors - {"unresolved_warning_areas"}:
                attrs["warning_source_status"] = "unavailable"
        if warnings.provider_error and any(
            error in {"unresolved_warning_areas", "meteoalarm_auto:unresolved_warning_areas"}
            for error in warnings.provider_error.split(";")
        ):
            attrs.setdefault("warning_notices", []).append({
                "provider": "meteoalarm_auto", "area_verified": False,
                "safety_impact": "uncertain", "hard_lock": False,
            })
        if warnings.next_transition_at is not None:
            attrs["warning_next_transition_at"] = warnings.next_transition_at.isoformat()
        if warnings.official_close_instruction:
            attrs["official_close_instruction"] = True
        return attrs


class RoomAbsoluteHumiditySensor(LueftungsberaterRoomEntity, SensorEntity):
    """Absolute indoor humidity."""

    _attr_entity_registry_visible_default = False

    _unrecorded_attributes = frozenset({"outside", "difference"})

    _attr_icon = "mdi:water-percent"
    _attr_native_unit_of_measurement = "g/m³"
    _attr_suggested_display_precision = 1
    _attr_translation_key = "absolute_humidity"

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_absolute_humidity"

    @property
    def native_value(self):
        result = self.snapshot.result if self.snapshot else None
        return result.indoor_absolute_humidity if result else None

    @property
    def extra_state_attributes(self):
        result = self.snapshot.result if self.snapshot else None
        if not result:
            return {}
        return {
            "outside": result.outdoor_absolute_humidity,
            "difference": result.absolute_humidity_difference,
        }


class RoomOutdoorAbsoluteHumiditySensor(LueftungsberaterRoomEntity, SensorEntity):
    """Live absolute outdoor humidity helper (disabled by default)."""

    _attr_entity_registry_enabled_default = False

    _attr_icon = "mdi:water-outline"
    _attr_native_unit_of_measurement = "g/m³"
    _attr_suggested_display_precision = 1
    _attr_translation_key = "absolute_humidity_outside"

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_absolute_humidity_outside"

    @property
    def native_value(self):
        result = self.snapshot.result if self.snapshot else None
        return result.outdoor_absolute_humidity if result else None


class RoomAbsoluteHumidityDifferenceSensor(LueftungsberaterRoomEntity, SensorEntity):
    """Absolute humidity difference between indoor and outdoor air."""

    _attr_entity_registry_enabled_default = False

    _attr_icon = "mdi:water-sync"
    _attr_native_unit_of_measurement = "g/m³"
    _attr_suggested_display_precision = 1
    _attr_translation_key = "absolute_humidity_difference"

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_absolute_humidity_difference"

    @property
    def native_value(self):
        result = self.snapshot.result if self.snapshot else None
        return result.absolute_humidity_difference if result else None


class RoomCo2StatusSensor(LueftungsberaterRoomEntity, SensorEntity):
    """Human-readable CO2 assessment for a configured CO2 sensor."""

    _attr_entity_registry_enabled_default = False

    _unrecorded_attributes = frozenset({"ppm", "data_status"})

    _attr_icon = "mdi:molecule-co2"
    _attr_translation_key = "co2_status"

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_co2_status"

    @property
    def native_value(self):
        result = self.snapshot.result if self.snapshot else None
        return result.co2_status if result else None

    @property
    def extra_state_attributes(self):
        values = self.snapshot.values if self.snapshot else {}
        ppm = values.get("co2_ppm")
        return {
            "ppm": round(ppm) if ppm is not None else None,
            "data_status": values.get("co2_data_status", "unavailable"),
        }


class RoomAiringStatusSensor(LueftungsberaterRoomEntity, SensorEntity):
    """Current airing/window state."""

    _attr_entity_registry_enabled_default = False

    _unrecorded_attributes = frozenset({MATCH_ALL})

    _attr_translation_key = "airing_status"

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_airing_status"

    @property
    def native_value(self):
        tracker = get_tracker(self.hass, self.entry, self.subentry)
        if tracker is None:
            return None
        if tracker.data_status == "unavailable":
            return None
        return "airing" if tracker.is_open else "closed"

    @property
    def icon(self) -> str:
        return (
            "mdi:window-open-variant"
            if self.native_value == "airing"
            else "mdi:window-closed-variant"
        )

    @property
    def extra_state_attributes(self):
        tracker = get_tracker(self.hass, self.entry, self.subentry)
        if tracker is None:
            return {}

        open_windows = [
            entity_id
            for entity_id in tracker.windows
            if tracker.contact(entity_id) is True
        ]
        return {
            "open_contacts": open_windows,
            "configured_contacts": len(tracker.windows),
            "open_since": (
                tracker.open_since.isoformat() if tracker.open_since else None
            ),
            "open_minutes": (
                round(tracker.current_open_minutes, 1)
                if tracker.current_open_minutes is not None
                else None
            ),
            "current_airing_qualified": tracker.current_airing_qualified,
            "current_airing_successful": tracker.session_successful,
            "last_successful_airing": tracker.last_successful_airing.isoformat() if tracker.last_successful_airing else None,
            "minimum_reached_at": (
                tracker.minimum_reached_at.isoformat()
                if tracker.minimum_reached_at
                else None
            ),
            "last_confirmed_airing": (
                tracker.last_confirmed_airing.isoformat()
                if tracker.last_confirmed_airing
                else None
            ),
            "last_qualified_airing_seen_at": (
                tracker.last_qualified_airing_seen_at.isoformat()
                if tracker.last_qualified_airing_seen_at
                else None
            ),
            "hours_since_routine_anchor": (
                round(tracker.hours_since_routine_anchor, 2)
                if tracker.hours_since_routine_anchor is not None
                else None
            ),
            "hours_since_last_airing": (
                round(tracker.hours_since_last_airing, 2)
                if tracker.hours_since_last_airing is not None
                else None
            ),
            "confirmation_minutes": 5,
        }


class RoomLastAiringSensor(LueftungsberaterRoomEntity, SensorEntity):
    """Timestamp of the last confirmed airing."""

    _attr_entity_registry_visible_default = False

    _attr_translation_key = "last_airing"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:history"

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_last_airing"

    @property
    def native_value(self):
        tracker = get_tracker(self.hass, self.entry, self.subentry)
        return tracker.last_confirmed_airing if tracker else None


class RoomHoursSinceAiringSensor(LueftungsberaterRoomEntity, SensorEntity):
    """Hours elapsed since the last confirmed airing."""

    _attr_entity_registry_enabled_default = False

    _attr_translation_key = "hours_since_airing"
    _attr_native_unit_of_measurement = "h"
    _attr_suggested_display_precision = 1
    _attr_icon = "mdi:timer-sand"

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_hours_since_airing"

    @property
    def native_value(self):
        tracker = get_tracker(self.hass, self.entry, self.subentry)
        if tracker is None or tracker.hours_since_last_airing is None:
            return None
        # The UI already displays one decimal place. Recording hundredths of an
        # hour would create a new Recorder state roughly every 36 seconds without
        # adding useful historical precision.
        return round(tracker.hours_since_last_airing, 1)
