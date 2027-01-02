"""Runtime helpers for mapping Home Assistant entities to the pure engine."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from .air_sensors import (
    compatible_gas,
    QUALITY_RANK as LOCAL_AQ_RANK,
    classify_absolute,
    classify_relative_context,
    concentration_ugm3,
    formaldehyde_mgm3,
    pollutant_reading,
    state_number,
    worst_quality,
)
from .airing import contact_value, get_tracker
from .air_quality import get_air_quality_tracker
from .co2 import get_co2_tracker
from .const import (
    CONF_CLIMATE,
    CONF_CO2,
    CONF_INDOOR_HUMIDITY,
    CONF_INDOOR_TEMP,
    CONF_INDOOR_PM25,
    CONF_INDOOR_PM10,
    CONF_INDOOR_VOC,
    CONF_INDOOR_NO2,
    CONF_INDOOR_FORMALDEHYDE,
    CONF_MANUAL_OUTDOOR,
    CONF_NIGHT_END_TIME,
    CONF_NIGHT_START_HOUR,
    CONF_NIGHT_START_TIME,
    CONF_NINA_STATUS,
    CONF_OUTDOOR_CO2,
    CONF_RAIN_NOW,
    CONF_RAIN_SOON,
    CONF_SURFACE_TEMP,
    CONF_TARGET_TEMP,
    CONF_WARNING_SOURCE,
    CONF_WARNING_SOURCE_MODE,
    WARNING_SOURCE_AUTO,
    WARNING_SOURCE_AUTO_PLUS_MANUAL,
    CONF_WEATHER_DANGER,
    CONF_WEATHER_REASON,
    CONF_WINDOWS,
    DEFAULT_NIGHT_END_TIME,
    DEFAULT_NIGHT_START_HOUR,
    DEFAULT_TARGET_TEMP,
    WARNING_SOURCE_NONE,
)
from .engine import (
    CO2_GOOD_UPPER_PPM, RH_GOOD_LOWER, RH_GOOD_UPPER,
    co2_outdoor_context, co2_status, evaluate_room, indoor_air_need, surface_relative_humidity,
    surface_mold_risk, temperature_need_applicable,
)
from .models import RoomInput, VentilationResult
from .mold import get_mold_tracker
from .night import evaluate_night_ventilation
from .providers import (
    WeatherAssessment,
    WarningAssessment,
    weather_assessment,
    warning_assessment,
)


@dataclass(slots=True)
class RoomSnapshot:
    """One consistent calculation snapshot shared by all entities of a room."""

    result: VentilationResult | None
    values: dict[str, Any]
    weather: WeatherAssessment
    warnings: WarningAssessment
    inputs: RoomInput | None = field(default=None, compare=False, repr=False)
    evidence: dict = field(default_factory=dict, compare=False, repr=False)
    reversals: dict = field(default_factory=dict, compare=False, repr=False)
    air_triggers: tuple[str, ...] = field(default=(), compare=False, repr=False)
    air_recovered: tuple[str, ...] = field(default=(), compare=False, repr=False)
    recovery_contradicted: bool = field(default=False, compare=False, repr=False)


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _plausible_temperature(value: Any) -> float | None:
    """Keep any Earth/room-plausible temperature; reject only absurd data."""
    number = _finite_number(value)
    if number is None or not -100.0 <= number <= 100.0:
        return None
    return number


def _plausible_humidity(value: Any) -> float | None:
    """Allow small supersaturation but reject clearly broken RH scaling."""
    number = _finite_number(value)
    if number is None or not 0.0 <= number <= 110.0:
        return None
    return number


def _plausible_co2(value: Any) -> float | None:
    """Return a room-plausible CO2 value and reject common numeric fault codes.

    Real occupied/outdoor air cannot contain 0 ppm CO2. Several sensors emit
    0 during boot or fault states instead of ``unavailable``; treating that as
    real data would incorrectly satisfy an airing target and bypass the CO2
    grace logic. Keep the upper bound permissive so genuinely dangerous values
    are never hidden.
    """
    number = _finite_number(value)
    if number is None or not 250.0 <= number <= 1_000_000.0:
        return None
    return number


def _manual_outdoor_entity(entry: ConfigEntry, key: str) -> str | None:
    section = entry.data.get(CONF_MANUAL_OUTDOOR)
    if isinstance(section, dict):
        value = section.get(key)
        if isinstance(value, str) and value:
            return value
    legacy = entry.data.get(key)
    return legacy if isinstance(legacy, str) and legacy else None


def _number(hass: HomeAssistant, entity_id: str | None) -> float | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in {"unknown", "unavailable", "none", ""}:
        return None
    try:
        return _finite_number(state.state)
    except (TypeError, ValueError):
        return None


def _to_celsius(value: Any, unit: str | None) -> float | None:
    """Convert a temperature value to Celsius for the decision engine."""
    number = _finite_number(value)
    if number is None:
        return None

    if not unit or unit == UnitOfTemperature.CELSIUS:
        return number

    try:
        return TemperatureConverter.convert(
            number,
            unit,
            UnitOfTemperature.CELSIUS,
        )
    except (HomeAssistantError, TypeError, ValueError):
        # A foreign/invalid unit is not evidence that the raw number is Celsius.
        return None


def _temperature_state_celsius(
    hass: HomeAssistant,
    entity_id: str | None,
) -> float | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in {"unknown", "unavailable", "none", ""}:
        return None
    return _plausible_temperature(
        _to_celsius(
            state.state,
            state.attributes.get("unit_of_measurement"),
        )
    )


def weather_temperature_celsius(
    hass: HomeAssistant,
    weather: WeatherAssessment,
) -> float | None:
    """Normalize the selected/fallback weather temperature to Celsius."""
    if weather.temperature is None:
        return None

    source = weather.source_temperature
    state = hass.states.get(source) if source else None

    if state is None:
        return _plausible_temperature(weather.temperature)

    if source and source.startswith("weather."):
        unit = state.attributes.get("temperature_unit")
    else:
        unit = state.attributes.get("unit_of_measurement")

    return _plausible_temperature(_to_celsius(weather.temperature, unit))


def _is_on(hass: HomeAssistant, entity_id: str | None) -> bool:
    return bool(entity_id and hass.states.is_state(entity_id, "on"))


def warning_source_configured(entry: ConfigEntry) -> bool:
    """Return whether normalized warning-provider evaluation is enabled.

    Automatic warnings are a real source even though they have no foreign HA
    ConfigEntry ID.  Legacy entries without an explicit mode retain the old
    manual-source semantics until migration writes the v0.11 source mode.
    """
    mode = entry.data.get(CONF_WARNING_SOURCE_MODE)
    if mode in {WARNING_SOURCE_AUTO, WARNING_SOURCE_AUTO_PLUS_MANUAL}:
        return True
    source = entry.data.get(CONF_WARNING_SOURCE)
    return (
        isinstance(source, str)
        and bool(source)
        and source != WARNING_SOURCE_NONE
    )


def room_co2_value(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
) -> float | None:
    """Return stabilized room CO2 value without changing the decision engine."""
    tracker = get_co2_tracker(hass, entry, subentry)
    if tracker is not None:
        return _plausible_co2(tracker.current_value)
    source = subentry.data.get(CONF_CO2)
    if not source or not compatible_gas(hass.states.get(source), "co2"):
        return None
    return _plausible_co2(_number(hass, source))


def room_co2_data_status(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
) -> str:
    """Return current/grace/unavailable/not_configured for UI diagnostics."""
    tracker = get_co2_tracker(hass, entry, subentry)
    if tracker is not None:
        return tracker.data_status
    return (
        "not_configured"
        if not subentry.data.get(CONF_CO2)
        else (
            "current"
            if room_co2_value(hass, entry, subentry) is not None
            else "unavailable"
        )
    )


def _text(hass: HomeAssistant, entity_id: str | None) -> str | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in {"unknown", "unavailable", "none", ""}:
        return None
    for attr in ("aktuelle_warnung", "warning", "warnung", "headline", "description"):
        val = state.attributes.get(attr)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return state.state


def _target_reading(
    hass: HomeAssistant,
    subentry: ConfigSubentry,
) -> tuple[float, str | None]:
    """Return a plausible personal target in Celsius.

    The advisor itself deliberately supports a 5..35 °C comfort target. A
    climate entity may supply the live target, but only when that value is also
    inside the climate entity's own advertised range. Manipulated/out-of-range
    states therefore fall back to the user's stored advisor target instead of
    distorting the recommendation.
    """
    stored = _finite_number(subentry.data.get(CONF_TARGET_TEMP))
    fallback = stored if stored is not None and 5.0 <= stored <= 35.0 else DEFAULT_TARGET_TEMP
    climate_id = subentry.data.get(CONF_CLIMATE)

    if climate_id:
        climate_state = hass.states.get(climate_id)
        if climate_state and climate_state.state not in {"unknown", "unavailable", "none", ""}:
            unit = climate_state.attributes.get("temperature_unit")
            converted = _to_celsius(climate_state.attributes.get("temperature"), unit)
            min_temp = _to_celsius(climate_state.attributes.get("min_temp"), unit)
            max_temp = _to_celsius(climate_state.attributes.get("max_temp"), unit)
            if converted is not None and 5.0 <= converted <= 35.0:
                if min_temp is not None and converted < min_temp:
                    return fallback, None
                if max_temp is not None and converted > max_temp:
                    return fallback, None
                return converted, climate_id

    return fallback, None


def target_temperature(hass: HomeAssistant, subentry: ConfigSubentry) -> float:
    return _target_reading(hass, subentry)[0]


def room_co2_window_values(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
) -> tuple[float | None, bool]:
    """Return the two raw inputs needed by the CO₂ session hysteresis."""
    tracker = get_tracker(hass, entry, subentry)
    windows = subentry.data.get(CONF_WINDOWS, []) or []
    window_open = (
        tracker.is_open
        if tracker is not None
        else any(contact_value(key, hass.states.get(key)) for key in windows)
    )
    return room_co2_value(hass, entry, subentry), bool(window_open)


def room_window_data_status(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
) -> str:
    """Return current/grace/unavailable/not_configured for window contacts."""
    windows = subentry.data.get(CONF_WINDOWS, []) or []
    if not windows:
        return "not_configured"
    tracker = get_tracker(hass, entry, subentry)
    if tracker is not None:
        return tracker.data_status
    states = [contact_value(key, hass.states.get(key)) for key in windows]
    return "current" if any(states) or None not in states else "unavailable"


def _apply_local_outdoor_index_context(
    tracker,
    weather: WeatherAssessment,
) -> None:
    """Use learned local vendor indices only as relative outdoor evidence."""
    if tracker is None or not weather.local_station_values:
        return
    scope = "outside:local_station"
    tracker.observe_scope(scope, weather.local_station_values)
    candidates: list[tuple[str, str, float, Any]] = []
    for kind, value in weather.local_station_values.items():
        context = tracker.context_scope(scope, kind, value)
        quality = classify_relative_context(
            value,
            baseline=context.baseline,
            unusual=context.unusual,
            trend=context.trend,
            samples=context.samples,
        )
        candidates.append((quality, kind, value, context))
    if not candidates:
        return
    quality, kind, value, _context = max(
        candidates,
        key=lambda item: LOCAL_AQ_RANK.get(item[0], -1),
    )
    if LOCAL_AQ_RANK.get(quality, -1) > LOCAL_AQ_RANK.get(weather.air_quality_index, -1):
        weather.air_quality_index = quality
        weather.air_quality_pollutant = kind
        weather.air_quality_value = value
        weather.air_quality_unit = "ppb" if kind.endswith("_parts") else None
        weather.air_quality_measurement_type = (
            "parts" if kind.endswith("_parts") else "index"
        )


def _indoor_air_quality_values(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
    paused_particles: tuple[str, ...] = (),
    grades: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Normalize optional room-air sensors without inventing missing values."""
    readings = {
        "pm2_5": concentration_ugm3(hass, subentry.data.get(CONF_INDOOR_PM25), kind="pm25"),
        "pm10": concentration_ugm3(hass, subentry.data.get(CONF_INDOOR_PM10), kind="pm10"),
        "formaldehyde": formaldehyde_mgm3(
            hass, subentry.data.get(CONF_INDOOR_FORMALDEHYDE)
        ),
    }
    for pollutant, config_key in (
        ("voc", CONF_INDOOR_VOC),
        ("no2", CONF_INDOOR_NO2),
    ):
        reading = pollutant_reading(
            hass, subentry.data.get(config_key), pollutant=pollutant
        )
        if reading.pollutant_key:
            readings[reading.pollutant_key] = reading

    raw_values = {
        kind: reading.value
        for kind, reading in readings.items()
        if reading.value is not None
    }
    sources = {
        kind: reading.source
        for kind, reading in readings.items()
        if reading.source
    }
    units = {
        kind: reading.unit
        for kind, reading in readings.items()
        if reading.value is not None
    }
    measurement_types = {
        kind: reading.measurement_type
        for kind, reading in readings.items()
        if reading.value is not None
    }

    classified: dict[str, tuple[str, float]] = {}
    for kind in (
        "pm2_5",
        "pm10",
        "formaldehyde",
        "voc",
        "no2",
        "no2_parts",
    ):
        value = raw_values.get(kind)
        if value is not None:
            classified[kind] = (classify_absolute(kind, value), value)

    tracker = get_air_quality_tracker(hass, entry)
    contexts: dict[str, Any] = {}
    if tracker is not None:
        scope = f"room:{subentry.subentry_id}"
        relative_values = {
            kind: value
            for kind, value in raw_values.items()
            if measurement_types.get(kind) == "index" or kind == "voc_parts"
        }
        if relative_values:
            tracker.observe_scope(scope, relative_values)
        for kind, value in relative_values.items():
            context = tracker.context_scope(scope, kind, value)
            contexts[kind] = context
            quality = classify_relative_context(
                value,
                baseline=context.baseline,
                unusual=context.unusual,
                trend=context.trend,
                samples=context.samples,
            )
            if quality != "unknown":
                classified[kind] = (quality, value)

    if grades is not None:
        grades.update((key, result[0]) for key, result in classified.items())
    quality, pollutant, value = worst_quality(classified)
    if pollutant in paused_particles and quality != "very_poor":
        alternative = worst_quality({k: v for k, v in classified.items() if k not in paused_particles})
        if alternative[0] in {"moderate", "poor", "very_poor"}:
            quality, pollutant, value = alternative
    context = contexts.get(pollutant)
    main_reading = readings.get(pollutant) if pollutant else None
    return {
        "indoor_air_quality": quality,
        "indoor_air_quality_pollutant": pollutant,
        "indoor_air_quality_value": value,
        "indoor_air_quality_unit": main_reading.unit if main_reading else None,
        "indoor_air_quality_measurement_type": (
            main_reading.measurement_type if main_reading else "unknown"
        ),
        "indoor_air_quality_values": raw_values,
        "indoor_air_quality_units": units,
        "indoor_air_quality_measurement_types": measurement_types,
        "indoor_air_quality_sources": sources,
        "indoor_air_quality_baseline_value": (
            context.baseline if context is not None else None
        ),
        "indoor_air_quality_typical": (
            context.typical if context is not None else None
        ),
        "indoor_air_quality_unusual": bool(
            context.unusual if context is not None else False
        ),
        "indoor_air_quality_trend": (
            context.trend if context is not None else "unknown"
        ),
        "indoor_air_quality_history_samples": int(
            context.samples if context is not None else 0
        ),
    }


def outdoor_co2_reading(hass, entry, weather):
    """Return the chosen ppm value and its matching source as one decision."""
    local = _manual_outdoor_entity(entry, CONF_OUTDOOR_CO2)
    value = state_number(hass, local, minimum=250.0, maximum=1_000_000.0).value
    if value is not None and compatible_gas(hass.states.get(local), "co2"):
        return value, local
    model = _plausible_co2(getattr(weather, "outdoor_co2_ppm", None))
    return model, getattr(weather, "outdoor_co2_source", None) if model is not None else None


def _room_values(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
    weather: WeatherAssessment,
    paused_particles: tuple[str, ...] = (),
    grades: dict[str, str] | None = None,
) -> dict[str, Any]:
    tracker = get_tracker(hass, entry, subentry)
    windows = subentry.data.get(CONF_WINDOWS, []) or []
    has_windows = bool(windows)
    co2_ppm, window_open = room_co2_window_values(hass, entry, subentry)
    outdoor_co2, outdoor_source = outdoor_co2_reading(hass, entry, weather)
    target, target_source = _target_reading(hass, subentry)

    values = {
        # All temperatures exposed by this snapshot are Celsius. The frontend
        # converts them to the user's display unit when necessary.
        "temperature_inside": _temperature_state_celsius(
            hass, subentry.data.get(CONF_INDOOR_TEMP)
        ),
        "temperature_outside": weather_temperature_celsius(hass, weather),
        "target_temperature": target,
        "source_target_temperature": target_source,
        "humidity_inside": _plausible_humidity(
            _number(hass, subentry.data.get(CONF_INDOOR_HUMIDITY))
        ),
        "humidity_outside": _plausible_humidity(weather.humidity),
        "air_quality_index": weather.air_quality_index,
        "air_quality_pollutant": weather.air_quality_pollutant,
        "air_quality_value": weather.air_quality_value,
        "air_quality_unit": weather.air_quality_unit,
        "air_quality_measurement_type": weather.air_quality_measurement_type,
        "air_quality_values": dict(weather.air_quality_values),
        "co2_ppm": co2_ppm,
        "source_outdoor_co2": outdoor_source,
        "outdoor_co2_ppm": outdoor_co2,
        "surface_temperature": _temperature_state_celsius(
            hass, subentry.data.get(CONF_SURFACE_TEMP)
        ),
        "co2_data_status": room_co2_data_status(hass, entry, subentry),
        "has_co2": bool(subentry.data.get(CONF_CO2)),
        "has_window_contacts": has_windows,
        "window_open": window_open if has_windows else None,
        "window_data_status": room_window_data_status(hass, entry, subentry),
        "open_minutes": (
            tracker.current_open_minutes
            if tracker is not None and tracker.is_open
            else None
        ),
        "current_airing_qualified": (
            tracker.current_airing_qualified
            if tracker is not None
            else False
        ),
        "current_airing_minimum_reached_at": (
            tracker.minimum_reached_at
            if tracker is not None and tracker.current_airing_qualified
            else None
        ),
        "last_confirmed_airing": (
            tracker.last_confirmed_airing
            if tracker is not None
            else None
        ),
        "last_qualified_airing_seen_at": (
            tracker.last_qualified_airing_seen_at
            if tracker is not None
            else None
        ),
        "hours_since_last_airing": (
            tracker.hours_since_last_airing
            if tracker is not None
            else None
        ),
        "hours_since_airing_for_routine": (
            tracker.hours_since_routine_anchor
            if tracker is not None
            else None
        ),
        "air_quality_baseline_value": None,
        "air_quality_typical": None,
        "air_quality_unusual": False,
        "air_quality_unusually_low": False,
        "air_quality_low_pollutants": [],
        "air_quality_trend": "unknown",
        "air_quality_history_samples": 0,
        "night_ventilation_status": "unavailable",
        "night_ventilation_key": None,
        "night_ventilation_args": {},
    }
    fallback = list(getattr(weather, "local_fallbacks", ()))
    local = _manual_outdoor_entity(entry, CONF_OUTDOOR_CO2)
    if local and outdoor_co2 is not None and local != outdoor_source:
        fallback.append("co2_out")
    if fallback:
        values["outside_fallback"] = fallback
    values.update(_indoor_air_quality_values(hass, entry, subentry, paused_particles, grades))
    return values


def room_display_values(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
) -> dict[str, Any]:
    """Return normalized room input values for UI/attributes."""
    from .outside import get_outside_coordinator

    outside = get_outside_coordinator(hass, entry)
    weather = outside.data.weather if outside is not None and outside.data is not None else weather_assessment(hass, entry)
    return _room_values(hass, entry, subentry, weather)


def room_source_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
) -> set[str]:
    """Return only room-local entities; outside sources are shared per advisor."""
    entities: set[str] = set()
    for key in (
        CONF_INDOOR_TEMP,
        CONF_INDOOR_HUMIDITY,
        CONF_CO2,
        CONF_CLIMATE,
        CONF_SURFACE_TEMP,
        CONF_INDOOR_PM25,
        CONF_INDOOR_PM10,
        CONF_INDOOR_VOC,
        CONF_INDOOR_NO2,
        CONF_INDOOR_FORMALDEHYDE,
    ):
        val = subentry.data.get(key)
        if isinstance(val, str) and val:
            entities.add(val)
    # RoomAiringTracker dispatches after updating the session. A second contact
    # listener could publish a closed window before the completed airing is recorded.
    return entities


def _night_start_minutes(subentry: ConfigSubentry) -> int:
    """Return configured local display start as minutes after midnight."""
    raw = subentry.data.get(CONF_NIGHT_START_TIME)
    if isinstance(raw, str):
        parts = raw.split(":")
        try:
            hour = max(0, min(23, int(parts[0])))
            minute = max(0, min(59, int(parts[1]) if len(parts) > 1 else 0))
            return hour * 60 + minute
        except (TypeError, ValueError):
            pass
    try:
        hour = int(subentry.data.get(CONF_NIGHT_START_HOUR, DEFAULT_NIGHT_START_HOUR))
    except (TypeError, ValueError):
        hour = DEFAULT_NIGHT_START_HOUR
    return max(0, min(23, hour)) * 60


def _time_minutes(value: object, default: str) -> int:
    raw = value if isinstance(value, str) else default
    parts = str(raw).split(":")
    try:
        hour = max(0, min(23, int(parts[0])))
        minute = max(0, min(59, int(parts[1]) if len(parts) > 1 else 0))
    except (TypeError, ValueError):
        hour, minute = (int(part) for part in default.split(":"))
    return hour * 60 + minute


def _night_end_minutes(subentry: ConfigSubentry) -> int:
    """Return configured local display end as minutes after midnight."""
    return _time_minutes(subentry.data.get(CONF_NIGHT_END_TIME), DEFAULT_NIGHT_END_TIME)


def _warning_context(
    hass: HomeAssistant,
    entry: ConfigEntry,
    weather: WeatherAssessment,
    warnings: WarningAssessment,
) -> dict[str, Any]:
    """Return one severity-consistent warning context for the engine.

    Severity and explanation must originate from the same decisive source. A
    weaker provider caution must never supply the text for a hard danger that
    actually came from the weather entity (or vice versa).
    """
    if warning_source_configured(entry):
        normalized_nina = warnings.nina_status
        nina_reason_key = warnings.nina_reason_key
        nina_reason_args = dict(warnings.nina_reason_args)
        nina_original_reason = warnings.nina_original_reason
        provider_weather_caution = warnings.weather_caution
        provider_weather_danger = warnings.weather_danger
        provider_weather_hard_lock = warnings.weather_hard_lock
        provider_weather_reason_key = warnings.weather_reason_key
        provider_weather_reason_args = dict(warnings.weather_reason_args)
        provider_weather_original_reason = warnings.weather_original_reason
    else:
        nina_state = _text(hass, entry.data.get(CONF_NINA_STATUS)) or "none"
        normalized_nina = {
            "gefahr": "danger",
            "danger": "danger",
            "on": "danger",
            "vorsicht": "caution",
            "caution": "caution",
            "warning": "caution",
            "keine": "none",
            "none": "none",
            "off": "none",
        }.get(nina_state.lower(), "none")
        nina_reason_key = None
        nina_reason_args = {}
        nina_original_reason = _text(hass, entry.data.get(CONF_NINA_STATUS))
        provider_weather_caution = False
        provider_weather_danger = False
        provider_weather_hard_lock = False
        provider_weather_reason_key = None
        provider_weather_reason_args = {}
        provider_weather_original_reason = None

    legacy_weather_danger = _is_on(hass, entry.data.get(CONF_WEATHER_DANGER))
    legacy_weather_reason = _text(hass, entry.data.get(CONF_WEATHER_REASON))

    # Keep severity and absolute lock separate. A severe DWD/CAP warning can be
    # a strong outside disadvantage without being a command to keep windows
    # closed. Only an explicit provider close instruction or a directly
    # window-dangerous live weather condition may set weather_hard_lock.
    danger_sources = []
    hard_sources = []
    if provider_weather_danger:
        item = (
            provider_weather_reason_key or "weather_danger",
            provider_weather_reason_args,
            provider_weather_original_reason,
        )
        danger_sources.append(item)
        if provider_weather_hard_lock:
            hard_sources.append(item)
    if weather.weather_danger:
        item = (
            weather.weather_reason_key or "weather_danger",
            dict(weather.weather_reason_args),
            weather.weather_original_reason,
        )
        danger_sources.append(item)
        if weather.weather_hard_lock:
            hard_sources.append(item)
    if legacy_weather_danger:
        item = ("weather_danger", {}, legacy_weather_reason)
        danger_sources.append(item)
        # Preserve explicit legacy hard-weather installations. New automatic
        # providers no longer use severity alone for this flag.
        hard_sources.append(item)

    weather_hard_lock = bool(hard_sources)
    if hard_sources:
        weather_danger = True
        weather_caution = False
        weather_reason_key, weather_reason_args, weather_original_reason = hard_sources[0]
    elif danger_sources:
        weather_danger = True
        weather_caution = False
        weather_reason_key, weather_reason_args, weather_original_reason = danger_sources[0]
    else:
        weather_danger = False
        caution_sources = []
        if provider_weather_caution:
            caution_sources.append((
                provider_weather_reason_key or "weather_caution",
                provider_weather_reason_args,
                provider_weather_original_reason,
            ))
        if weather.weather_caution:
            caution_sources.append((
                weather.weather_reason_key or "weather_caution",
                dict(weather.weather_reason_args),
                weather.weather_original_reason,
            ))
        weather_caution = bool(caution_sources)
        if caution_sources:
            weather_reason_key, weather_reason_args, weather_original_reason = caution_sources[0]
        else:
            weather_reason_key, weather_reason_args, weather_original_reason = (None, {}, None)

    return {
        "nina_status": normalized_nina,
        "nina_reason_key": nina_reason_key,
        "nina_reason_args": nina_reason_args,
        "nina_original_reason": nina_original_reason,
        "weather_caution": weather_caution,
        "weather_danger": weather_danger,
        "weather_hard_lock": weather_hard_lock,
        "weather_reason_key": weather_reason_key,
        "weather_reason_args": weather_reason_args,
        "weather_original_reason": weather_original_reason,
    }


def _incomplete_data_safety_result(
    values: dict[str, Any],
    context: dict[str, Any],
) -> VentilationResult | None:
    """Preserve hard close-window instructions even with missing sensors."""
    if context["nina_status"] == "danger":
        mode = "nina_aussenluftgefahr"
        reason_key = context["nina_reason_key"] or "nina_air_danger"
        reason_args = dict(context["nina_reason_args"])
        original_reason = context["nina_original_reason"]
    elif context["weather_hard_lock"]:
        mode = "wettergefahr"
        reason_key = context["weather_reason_key"] or "weather_danger"
        reason_args = dict(context["weather_reason_args"])
        original_reason = context["weather_original_reason"]
    else:
        return None

    window_open = bool(values.get("window_open"))
    recommendation_key = "close_now" if window_open else "keep_closed"
    return VentilationResult(
        color="red",
        mode=mode,
        recommendation_key=recommendation_key,
        reason_key=reason_key,
        reason_args=reason_args,
        duration_key="not_needed",
        duration_args={},
        original_reason=original_reason,
        indoor_absolute_humidity=None,
        outdoor_absolute_humidity=None,
        absolute_humidity_difference=None,
        co2_status=co2_status(values.get("co2_ppm")),
        room_status_color="red",
        room_recommendation_key=recommendation_key,
        room_reason_key=reason_key,
        room_reason_args=dict(reason_args),
        primary_need="safety",
        decision_need="safety",
        safety_lock=True,
        surface_relative_humidity=values.get("surface_relative_humidity"),
        mold_persistent=bool(values.get("mold_persistent")),
        mold_current_critical_minutes=values.get("mold_current_critical_minutes"),
        mold_critical_minutes_24h=values.get("mold_critical_minutes_24h"),
        air_quality=str(values.get("air_quality_index") or "unknown"),
        air_quality_pollutant=values.get("air_quality_pollutant"),
        air_quality_value=values.get("air_quality_value"),
        outdoor_co2=values.get("outdoor_co2_ppm"),
        air_quality_baseline_value=values.get("air_quality_baseline_value"),
        air_quality_typical=values.get("air_quality_typical"),
        air_quality_unusual=bool(values.get("air_quality_unusual")),
        air_quality_trend=str(values.get("air_quality_trend") or "unknown"),
        air_quality_history_samples=int(values.get("air_quality_history_samples") or 0),
    )


def build_room_snapshot(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
    previous_mode: str | None = None,
    previous_need: str | None = None,
    co2_pending_hold: bool = False,
    co2_airing_active: bool = False,
    co2_session_strong_origin: bool = False,
    co2_finish_ready: bool = False,
    co2_finish_target: float | None = None,
    co2_near_target: float | None = None,
    co2_rearm_threshold: float | None = None,
    co2_minimum_airing_active: bool = False,
    co2_minimum_airing_cautious: bool = False,
    co2_measurement_timed_out: bool = False,
    humidity_session_active: bool = False,
    humidity_session_exhausted: bool = False,
    humidity_disarmed: bool = False,
    humidity_optional_opportunity: bool = False,
    humidity_peak_recovery: bool = False,
    temperature_session_exhausted: bool = False,
    particulate_session_exhausted: bool = False,
    paused_particles: tuple[str, ...] = (),
    indoor_air_disarmed: bool = False,
    co2_high_load: bool = False,
    co2_trend_ppm_per_min: float | None = None,
    co2_high_band: bool | None = None,
    co2_minutes_to_2000: float | None = None,
    night_temperature_already_active: bool = False,
    routine_suppressed: bool = False,
    weather: WeatherAssessment | None = None,
    warnings: WarningAssessment | None = None,
) -> RoomSnapshot:
    """Build all room data once so every room entity sees the same snapshot."""
    weather = weather or weather_assessment(hass, entry)
    warnings = warnings or warning_assessment(hass, entry)
    air_tracker = get_air_quality_tracker(hass, entry)
    _apply_local_outdoor_index_context(air_tracker, weather)
    grades = {}
    values = _room_values(hass, entry, subentry, weather, paused_particles, grades)
    if paused_particles:
        particulate_session_exhausted = values.get("indoor_air_quality_pollutant") in paused_particles

    if air_tracker is not None and weather.air_quality_values:
        air_context = air_tracker.context(
            weather.air_quality_pollutant, weather.air_quality_value
        )
        values["air_quality_baseline_value"] = air_context.baseline
        values["air_quality_typical"] = air_context.typical
        values["air_quality_unusual"] = air_context.unusual
        values["air_quality_trend"] = air_context.trend
        values["air_quality_history_samples"] = air_context.samples
        # Resolve the position once. A low secondary pollutant can never
        # override the absolute class or an unusual peak in another field.
        low = []
        peak = False
        for kind, value in weather.air_quality_values.items():
            if (
                kind == weather.air_quality_pollutant
                and type(value) is type(weather.air_quality_value)
                and value == weather.air_quality_value
            ):
                context = air_context
            else:
                context = air_tracker.context_scope(air_context.location_key, kind, value)
            if context.unusually_low:
                low.append(kind)
            peak |= context.unusual
        values["air_quality_low_pollutants"] = sorted(low)
        values["air_quality_unusually_low"] = bool(
            low and not peak and weather.air_quality_index in {"good", "very_good"}
        )

    ti = values["temperature_inside"]
    hi = values["humidity_inside"]
    ta = values["temperature_outside"]
    ha = values["humidity_outside"]

    surface_rh = (
        surface_relative_humidity(ti, hi, values.get("surface_temperature"))
        if ti is not None and hi is not None
        else None
    )
    mold_tracker = get_mold_tracker(hass, entry, subentry)
    if mold_tracker is not None:
        # The surface risk is a joint reading: the oldest source must still be
        # fresh. Different coordinator rebuilds with identical source stamps
        # are not new measurements, even if weather or recommendations change.
        source_ids = (
            subentry.data.get(CONF_SURFACE_TEMP),
            subentry.data.get(CONF_INDOOR_HUMIDITY),
            subentry.data.get(CONF_INDOOR_TEMP) or subentry.data.get(CONF_CLIMATE),
        )
        source_stamps = []
        for entity_id in source_ids:
            state = hass.states.get(entity_id) if entity_id else None
            stamp = getattr(state, "last_reported", None) or getattr(state, "last_updated", None)
            if stamp is None:
                source_stamps = []
                break
            source_stamps.append(stamp)
        if len(source_stamps) == len(source_ids):
            mold_tracker.observe_from_sources(surface_rh, min(source_stamps))
        else:
            # Preserve behaviour of synthetic/test Home Assistant state objects
            # lacking report timestamps; real HA always exposes timestamps.
            mold_tracker.observe(surface_rh)
        values["mold_current_critical_minutes"] = mold_tracker.current_critical_minutes
        values["mold_critical_minutes_24h"] = mold_tracker.critical_minutes_24h
        values["mold_persistent"] = mold_tracker.persistent
    else:
        values["mold_current_critical_minutes"] = None
        values["mold_critical_minutes_24h"] = None
        values["mold_persistent"] = False
    values["surface_relative_humidity"] = surface_rh

    warning_context = _warning_context(hass, entry, weather, warnings)
    normalized_nina = warning_context["nina_status"]
    nina_reason_key = warning_context["nina_reason_key"]
    nina_reason_args = dict(warning_context["nina_reason_args"])
    nina_original_reason = warning_context["nina_original_reason"]
    weather_caution = bool(warning_context["weather_caution"])
    weather_danger = bool(warning_context["weather_danger"])
    weather_reason_key = warning_context["weather_reason_key"]
    weather_reason_args = dict(warning_context["weather_reason_args"])
    weather_original_reason = warning_context["weather_original_reason"]

    snapshot = RoomSnapshot(None, values, weather, warnings)
    if grades:
        snapshot.air_triggers = tuple(
            kind for kind, grade in grades.items()
            if indoor_air_need(
                grade, kind, disarmed=indoor_air_disarmed,
                paused=kind in paused_particles if paused_particles else particulate_session_exhausted,
            )
        )
        snapshot.air_recovered = tuple(k for k, v in grades.items() if v in {"good", "very_good"})

    if getattr(weather, "startup_pending", False):
        snapshot.result = _incomplete_data_safety_result(values, warning_context)
        return snapshot

    if None in (ti, hi, ta, ha):
        # A fresh reading can disprove a recorded recovery even when the
        # remaining measurements are insufficient for a new recommendation.
        ppm = values["co2_ppm"]
        snapshot.recovery_contradicted = surface_mold_risk(
            surface_rh, previous_mode or "", previous_need or ""
        ) or (
            values["co2_data_status"] == "current" and ppm is not None
            and ppm >= CO2_GOOD_UPPER_PPM
            and (co2_rearm_threshold is None or ppm >= co2_rearm_threshold)
        ) or (hi is not None and (
            hi < RH_GOOD_LOWER or hi >= 75
            or (hi >= RH_GOOD_UPPER and not humidity_disarmed and not humidity_peak_recovery)
        )) or (
            ti is not None and ta is not None
            and temperature_need_applicable(
                ti=ti,
                ta=ta,
                target=values["target_temperature"],
                previous_mode=previous_mode or "",
                previous_need=previous_need or "",
                has_window_contacts=bool(values.get("has_window_contacts")),
            )
        )
        # Hard official/weather protection is independent of comfort sensors.
        # Missing temperature/humidity makes the normal ventilation model
        # incomplete, but it must never turn an already-known close-window
        # instruction into safety_lock=False.
        snapshot.result = _incomplete_data_safety_result(values, warning_context)
        return snapshot

    legacy_rain_now = _is_on(hass, entry.data.get(CONF_RAIN_NOW))
    legacy_rain_soon = _is_on(hass, entry.data.get(CONF_RAIN_SOON))

    room_input = RoomInput(
        indoor_temp=ti,
        indoor_humidity=hi,
        outdoor_temp=ta,
        outdoor_humidity=ha,
        target_temp=values["target_temperature"],
        co2=values["co2_ppm"],
        outdoor_co2=values.get("outdoor_co2_ppm"),
        window_open=bool(values["window_open"]),
        has_window_contacts=bool(values.get("has_window_contacts")),
        window_data_status=str(values.get("window_data_status") or "not_configured"),
        open_minutes=values.get("open_minutes"),
        current_airing_qualified=bool(values.get("current_airing_qualified")),
        hours_since_airing=values.get("hours_since_airing_for_routine"),
        routine_suppressed=routine_suppressed,
        rain_now=(weather.rain_now or legacy_rain_now),
        rain_soon=(weather.rain_soon or legacy_rain_soon),
        rain_minutes_until=weather.rain_minutes_until,
        weather_caution=weather_caution,
        weather_danger=weather_danger,
        weather_hard_lock=bool(warning_context["weather_hard_lock"]),
        weather_reason_key=weather_reason_key,
        weather_reason_args=weather_reason_args,
        weather_original_reason=weather_original_reason,
        short_term_weather_change=weather.short_term_change,
        short_term_weather_kind=weather.short_term_kind,
        short_term_weather_minutes=weather.short_term_minutes,
        short_term_weather_condition=weather.short_term_condition,
        nina_status=normalized_nina,
        nina_reason_key=nina_reason_key,
        nina_reason_args=nina_reason_args,
        nina_original_reason=nina_original_reason,
        surface_temp=values.get("surface_temperature"),
        mold_current_critical_minutes=values.get("mold_current_critical_minutes"),
        mold_critical_minutes_24h=values.get("mold_critical_minutes_24h"),
        mold_persistent=bool(values.get("mold_persistent")),
        air_quality=weather.air_quality_index,
        air_quality_pollutant=weather.air_quality_pollutant,
        air_quality_value=weather.air_quality_value,
        air_quality_unit=weather.air_quality_unit,
        air_quality_measurement_type=weather.air_quality_measurement_type,
        air_quality_baseline_value=values.get("air_quality_baseline_value"),
        air_quality_typical=values.get("air_quality_typical"),
        air_quality_unusual=bool(values.get("air_quality_unusual")),
        air_quality_trend=str(values.get("air_quality_trend") or "unknown"),
        air_quality_history_samples=int(values.get("air_quality_history_samples") or 0),
        indoor_air_quality=str(values.get("indoor_air_quality") or "unknown"),
        indoor_air_quality_pollutant=values.get("indoor_air_quality_pollutant"),
        indoor_air_quality_value=values.get("indoor_air_quality_value"),
        indoor_air_quality_unit=values.get("indoor_air_quality_unit"),
        indoor_air_quality_measurement_type=values.get(
            "indoor_air_quality_measurement_type"
        ),
        indoor_air_quality_baseline_value=values.get("indoor_air_quality_baseline_value"),
        indoor_air_quality_typical=values.get("indoor_air_quality_typical"),
        indoor_air_quality_unusual=bool(values.get("indoor_air_quality_unusual")),
        indoor_air_quality_trend=str(values.get("indoor_air_quality_trend") or "unknown"),
        indoor_air_quality_history_samples=int(values.get("indoor_air_quality_history_samples") or 0),
        outdoor_air_quality_values=dict(weather.air_quality_values),
        previous_mode=previous_mode,
        previous_need=previous_need,
        co2_pending_hold=co2_pending_hold,
        co2_airing_active=co2_airing_active,
        co2_session_strong_origin=co2_session_strong_origin,
        co2_finish_ready=co2_finish_ready,
        co2_finish_target=co2_finish_target,
        co2_near_target=co2_near_target,
        co2_rearm_threshold=co2_rearm_threshold,
        co2_minimum_airing_active=co2_minimum_airing_active,
        co2_minimum_airing_cautious=co2_minimum_airing_cautious,
        co2_measurement_timed_out=co2_measurement_timed_out,
        humidity_session_active=humidity_session_active,
        humidity_session_exhausted=humidity_session_exhausted,
        humidity_disarmed=humidity_disarmed,
        humidity_optional_opportunity=humidity_optional_opportunity,
        humidity_peak_recovery=humidity_peak_recovery,
        temperature_session_exhausted=temperature_session_exhausted,
        particulate_session_exhausted=particulate_session_exhausted,
        indoor_air_disarmed=indoor_air_disarmed,
        co2_high_band=co2_high_band,
        co2_high_load=co2_high_load,
        co2_trend_ppm_per_min=co2_trend_ppm_per_min,
        co2_minutes_to_2000=co2_minutes_to_2000,
    )
    # Internal-only category snapshot for the five-minute CO₂ hold. Keeping it
    # in the shared room snapshot lets the coordinator compare outdoor changes
    # without adding recorder attributes or a second decision path.
    values["_co2_outdoor_context"] = co2_outdoor_context(room_input)
    result = evaluate_room(room_input)

    # Build the night card after the live advisor. The night planner may plan a
    # longer/later window, but it must never contradict the current room action
    # (for example "keep closed" vs. "open now" or vice versa).
    night_advice = evaluate_night_ventilation(
        now=dt_util.now(),
        indoor_temp=ti,
        indoor_humidity=hi,
        target_temp=values["target_temperature"],
        indoor_co2=values.get("co2_ppm"),
        outdoor_co2=values.get("outdoor_co2_ppm"),
        outdoor_temp=ta,
        outdoor_humidity=ha,
        rain_now=(weather.rain_now or legacy_rain_now),
        wind_speed_kmh=weather.wind_speed_kmh,
        wind_gust_kmh=weather.wind_gust_kmh,
        start_minute=_night_start_minutes(subentry),
        end_minute=_night_end_minutes(subentry),
        hourly_forecast=weather.hourly_forecast,
        air_quality=weather.air_quality_index,
        nina_status=normalized_nina,
        weather_caution=weather_caution,
        weather_danger=weather_danger,
        weather_hard_lock=bool(warning_context["weather_hard_lock"]),
        air_quality_typical=values.get("air_quality_typical"),
        air_quality_unusual=bool(values.get("air_quality_unusual")),
        air_quality_trend=str(values.get("air_quality_trend") or "unknown"),
        live_recommendation_key=result.recommendation_key,
        live_mode=result.mode,
        has_window_contacts=bool(values.get("has_window_contacts")),
        temperature_already_active=night_temperature_already_active,
    )
    values["night_ventilation_status"] = night_advice.status
    values["night_ventilation_key"] = night_advice.reason_key
    values["night_ventilation_args"] = dict(night_advice.reason_args)
    # Internal coordinator metadata only; sensor.py deliberately does not expose
    # this extra flag as an entity attribute.
    values["_night_ventilation_safety_block"] = night_advice.safety_block
    values["_night_rain_now"] = weather.rain_now or legacy_rain_now

    snapshot.result = result
    snapshot.inputs = room_input
    return snapshot


def build_result(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
) -> VentilationResult | None:
    """Compatibility helper returning only the current room result."""
    return build_room_snapshot(hass, entry, subentry).result
