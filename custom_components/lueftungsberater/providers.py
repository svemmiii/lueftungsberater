"""Provider adapters for weather, radar and warning integrations."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import math
import re
from typing import Any

from homeassistant.components.weather import WeatherEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    UnitOfPrecipitationDepth,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError, ServiceNotFound, ServiceNotSupported, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import (
    DistanceConverter,
    SpeedConverter,
    TemperatureConverter,
)

from .warning_language import foreign_all_clear, has_foreign_close_order, plain_text, protection_evidence
from .warning_policy import assess_official_warning, aware
from .warning_language import json_infos as _cap_json_infos, action_context as _cap_action_context
from .location import effective_location

from .auto_providers import (
    AutoWarningRecord,
    auto_forecast_data,
    auto_forecast_diagnostics,
    auto_warning_data,
    auto_weather_available,
    auto_weather_data,
    auto_weather_safety_key,
    uses_auto_weather,
    warning_mode,
)
from .air_sensors import (
    classify_absolute,
    concentration_ugm3,
    pollutant_reading,
    state_is_fresh,
    state_number,
    worst_quality,
)
from .const import (
    CONF_MANUAL_OUTDOOR,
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
    CONF_WARNING_SOURCE,
    CONF_SHOW_GENERAL_WARNINGS,
    CONF_WEATHER,
    DATA_FORECAST_CACHE,
    DOMAIN,
    WARNING_SOURCE_NONE,
    WARNING_SOURCE_AUTO,
    WARNING_SOURCE_AUTO_PLUS_MANUAL,
    WARNING_SOURCE_MANUAL,
)

WEATHER_DANGER_CONDITIONS = {
    "lightning",
    "lightning-rainy",
    "hail",
    "exceptional",
}

# Live window-safety thresholds are independent of official warning levels.
# Only the highest band enforces closure.
WIND_CAUTION_KMH = 50.0
GUST_CAUTION_KMH = 65.0
WIND_DANGER_KMH = 75.0
GUST_DANGER_KMH = 90.0
WIND_HARD_LOCK_KMH = 89.0
GUST_HARD_LOCK_KMH = 105.0

RAIN_CONDITIONS = {
    "rainy",
    "pouring",
    "lightning-rainy",
    "snowy-rainy",
}

WEATHER_WARNING_WORDS = (
    "gewitter",
    "thunderstorm",
    "sturm",
    "storm",
    "orkan",
    "hurricane",
    "wind",
    "hagel",
    "hail",
    "starkregen",
    "heavy rain",
    "dauerregen",
    "continuous rain",
)

_LOGGER = logging.getLogger(__name__)
HOURLY_FORECAST_CACHE_MAX_AGE = timedelta(minutes=15)
HOURLY_FORECAST_MAX_USABLE_AGE = timedelta(minutes=60)
NINA_DETAILS_CACHE_MAX_AGE = timedelta(minutes=5)
# A temporary nina.get_details failure must not drop an otherwise still-active
# safety instruction immediately. Refresh after five minutes, but permit the
# same warning id to use its last successful details for at most one hour.
NINA_DETAILS_CACHE_STALE_MAX_AGE = timedelta(hours=1)
SHORT_TERM_FORECAST_WINDOW = timedelta(minutes=60)


@dataclass(slots=True)
class WeatherAssessment:
    """Normalized data from the selected weather provider."""

    temperature: float | None = None
    humidity: float | None = None
    rain_now: bool = False
    rain_soon: bool = False
    rain_minutes_until: float | None = None
    weather_caution: bool = False
    weather_danger: bool = False
    weather_hard_lock: bool = False
    weather_reason_key: str | None = None
    weather_reason_args: dict[str, Any] = field(default_factory=dict)
    weather_original_reason: str | None = None
    # Exact entities whose current value produced a hard live-weather danger.
    # This is deliberately separate from the broader subscription/source set so
    # persistent safety can distinguish CLEAR from UNKNOWN on the real hazard
    # source (for example a local gust sensor while weather.* is unavailable).
    weather_danger_sources: set[str] = field(default_factory=set)
    source_entities: set[str] = field(default_factory=set)
    local_fallbacks: tuple[str, ...] = ()
    source_temperature: str | None = None
    source_humidity: str | None = None
    source_wind: str | None = None
    source_gust: str | None = None
    source_rain: str | None = None
    local_rain: bool | None = None
    rain_now_source: str | None = None
    rain_weather_entity: str | None = None
    rain_forecast_source: str | None = None
    local_station_values: dict[str, float] = field(default_factory=dict)
    temperature_source_kind: str | None = None
    humidity_source_kind: str | None = None
    provider_domain: str | None = None
    provider_station_id: str | None = None
    provider_station_name: str | None = None
    provider_station_distance_km: float | None = None
    sample_times: dict[str, datetime] = field(default_factory=dict, repr=False)
    measurement_sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    outdoor_co2_ppm: float | None = None
    outdoor_co2_source: str | None = None
    radar_current_entity: str | None = None
    radar_next_entity: str | None = None
    wind_speed_kmh: float | None = None
    wind_gust_kmh: float | None = None
    air_quality_index: str = "unknown"
    air_quality_pollutant: str | None = None
    air_quality_value: float | None = None
    air_quality_unit: str | None = None
    air_quality_measurement_type: str = "unknown"
    air_quality_values: dict[str, float] = field(default_factory=dict)
    air_quality_sources: dict[str, str] = field(default_factory=dict)
    # Recorder metadata only: keys and units of *actual local* pollutant readings.
    # Unlike the overall air_quality_pollutant, these retain every concurrently
    # valid local measurement, including ppb gas values in air_quality_values.
    local_air_quality_keys: set[str] = field(default_factory=set)
    air_quality_variant_units: dict[str, str] = field(default_factory=dict)
    hourly_forecast: list[dict[str, Any]] = field(default_factory=list)
    hourly_forecast_updated: datetime | None = None
    forecast_data_status: str = "not_configured"  # not_configured | fresh | stale | unavailable
    forecast_last_attempt: datetime | None = None
    forecast_error: str | None = None
    forecast_next_retry: datetime | None = None
    short_term_change: str | None = None
    short_term_kind: str | None = None
    short_term_minutes: float | None = None
    short_term_condition: str | None = None
    # Automatic providers are not Home Assistant entities. Persistent safety
    # uses these explicit fields to distinguish a fresh clear from a provider
    # outage without inventing pseudo entity IDs.
    provider_available: bool | None = None
    safety_source_key: str | None = None
    startup_pending: bool = False


@dataclass(slots=True)
class WarningAssessment:
    """Normalized data from the selected warning provider."""

    weather_caution: bool = False
    weather_danger: bool = False
    weather_hard_lock: bool = False
    weather_reason_key: str | None = None
    weather_reason_args: dict[str, Any] = field(default_factory=dict)
    weather_original_reason: str | None = None
    nina_status: str = "none"
    nina_reason_key: str | None = None
    nina_reason_args: dict[str, Any] = field(default_factory=dict)
    nina_original_reason: str | None = None
    warning_notice_kind: str | None = None
    warning_notice_text: str | None = None
    warning_notices: list[dict[str, Any]] = field(default_factory=list)
    next_transition_at: datetime | None = None
    hard_safety_expires_at: datetime | None = None
    official_close_instruction: bool = False
    source_entities: set[str] = field(default_factory=set)
    provider_domain: str | None = None
    warning_ids: set[str] = field(default_factory=set)
    # Persist the origin of each hard warning; NINA feeds and a separately
    # configured HA warning source can share the same provider prefix.
    warning_origins: dict[str, str] = field(default_factory=dict)
    # Full CAP sender + sent identity for each source-qualified warning ID.
    # Kept separate from display/legacy IDs so existing configurations and
    # persisted windows remain readable after an update.
    warning_cap_identities: dict[str, set[str]] = field(default_factory=dict)
    pending_manual_updates: set[tuple[str, str]] = field(default_factory=set)
    manual_withdrawals: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    retired_cap: set[tuple[str, str, str]] = field(default_factory=set)
    # Collision-safe per-hazard identities; never keyed by the short warning ID.
    # Two CAP senders can issue the same ID within one NINA provider.
    warning_components: list[dict[str, str]] = field(default_factory=list)
    # Per-active-CAP-message proof time, independent of whichever alert was
    # selected to drive the visible recommendation. Never refresh a different
    # authority's cached warning with the selected message's newer timestamp.
    warning_observations: list[dict[str, Any]] = field(default_factory=list)
    # Unresolved partial/future withdrawal: do not treat a reachable feed as
    # proof that ALL previously stored window hazards were cancelled.
    warning_ambiguous_clear: bool = False
    uncertain_alerts: set[tuple[str, str]] = field(default_factory=set)
    source_nina_entity: str | None = None
    source_weather_entity: str | None = None
    # Timestamp of the last provider evidence that actually contained the hard
    # close/outdoor-air instruction. ``None`` means the current assessment has
    # fresh live evidence and may use the current time. Cached NINA details set
    # this explicitly so a second persistence TTL cannot extend stale evidence.
    hard_safety_evidence_at: datetime | None = None
    safety_source_key: str | None = None
    provider_availability: dict[str, bool] = field(default_factory=dict)
    provider_coverage: str | None = None
    provider_error: str | None = None
    provider_region_ars: str | None = None
    provider_active_sources: list[str] = field(default_factory=list)
    nina_details_missing: bool = False

    def flag_uncertainty(self, record, source, now):
        """Limit an independent CAP alert's ambiguity to its own identity."""
        if (source and record.warning_id and record.sender and record.issued_at
                and record.issued_at <= now and not record.references
                and str(record.msg_type).casefold() == "alert" and not record.timing_uncertain):
            self.uncertain_alerts.add((source, record.warning_id))
        else:
            self.warning_ambiguous_clear = True

    def finish_uncertainty(self):
        if self.warning_ambiguous_clear:
            self.uncertain_alerts.clear()
        elif self.uncertain_alerts:
            self.warning_ambiguous_clear = True

    def clearance_references(
        self, record: AutoWarningRecord, now: datetime,
    ) -> tuple[set[str], dict[str, set[str]]] | None:
        """Keep legacy IDs separate from verified CAP revisions."""
        domain = record.provider_domain
        reference = record.references
        nina = domain in {"manual_warning", "nina"} or domain.startswith("nina_auto")
        if nina and reference and (getattr(record, "sender", None) or record.issued_at):
            verified = _sourced_cap_reference_identities(reference, envelope=record, now=now)
            if verified:
                return set(verified), verified
            self.warning_ambiguous_clear = True
            self.warning_notices.append({
                "id": record.warning_id, "wind": False, "hard_lock": False,
                "level": "", "interpretation_uncertain": True,
            })
            return None
        ids = _sourced_warning_reference_ids(
            reference, message_id=record.warning_id, provider_domain=domain,
        )
        signatures = {} if nina else _sourced_cap_reference_identities(
            reference, message_id=record.warning_id, provider_domain=domain,
        )
        return ids or {record.warning_id}, signatures


def _float(value: Any) -> float | None:
    """Return a finite float or ``None`` for broken provider values."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _state_float(state: State | None) -> float | None:
    if state is None or state.state in {"unknown", "unavailable", "none", ""}:
        return None
    return _float(state.state)


def _manual_override(entry: ConfigEntry, key: str) -> str | None:
    section = entry.data.get(CONF_MANUAL_OUTDOOR)
    if isinstance(section, dict):
        value = section.get(key)
        if isinstance(value, str) and value:
            return value

    legacy = entry.data.get(key)
    if isinstance(legacy, str) and legacy:
        return legacy
    return None


def _registry_entry(
    hass: HomeAssistant,
    entity_id: str | None,
):
    if not entity_id:
        return None
    return er.async_get(hass).async_get(entity_id)


def _config_entry_entities(
    hass: HomeAssistant,
    config_entry_id: str | None,
) -> list[str]:
    if not config_entry_id:
        return []
    registry = er.async_get(hass)
    return [
        item.entity_id
        for item in er.async_entries_for_config_entry(
            registry,
            config_entry_id,
        )
    ]


def _provider_domain_for_entity(
    hass: HomeAssistant,
    entity_id: str | None,
) -> str | None:
    registry_entry = _registry_entry(hass, entity_id)
    if registry_entry is None or not registry_entry.config_entry_id:
        return None
    config_entry = hass.config_entries.async_get_entry(
        registry_entry.config_entry_id
    )
    return config_entry.domain if config_entry else None


def _wind_to_kmh(value: Any, unit: str | None) -> float | None:
    """Normalize a Home Assistant wind value to km/h.

    Weather entities expose converted values plus their explicit unit.  Use
    Home Assistant's own converter so Beaufort and ft/s stay correct and a
    provider with broken/unknown unit metadata can never be interpreted as
    km/h by accident.
    """
    number = _float(value)
    if number is None or unit is None:
        return None
    try:
        return float(
            SpeedConverter.convert(
                number,
                unit,
                UnitOfSpeed.KILOMETERS_PER_HOUR,
            )
        )
    except (HomeAssistantError, TypeError, ValueError):
        return None


def _precipitation_to_mm(value: Any, unit: str | None) -> float | None:
    """Normalize accumulated forecast precipitation to millimetres."""
    number = _float(value)
    if number is None or unit is None:
        return None
    try:
        return float(
            DistanceConverter.convert(
                number,
                unit,
                UnitOfPrecipitationDepth.MILLIMETERS,
            )
        )
    except (HomeAssistantError, TypeError, ValueError):
        return None


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str) and value:
        result = dt_util.parse_datetime(value)
    else:
        return None

    if result is None:
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=dt_util.UTC)
    return result



AIR_QUALITY_LIMITS: dict[str, tuple[float, float, float, float]] = {
    # UBA LQI 2025/2026 hourly classes: very good / good / moderate / poor /
    # very poor. Values are µg/m³ and the worst available pollutant wins.
    "no2": (10.0, 30.0, 60.0, 100.0),
    "no2_parts": (5.0, 16.0, 32.0, 53.0),
    "pm10": (9.0, 27.0, 54.0, 90.0),
    "pm2_5": (5.0, 15.0, 30.0, 50.0),
    "o3": (24.0, 72.0, 144.0, 240.0),
    "so2": (10.0, 30.0, 60.0, 100.0),
    # TVOC is a hygienic orientation metric, not a single-substance health
    # limit. The second boundary follows the current AIR 950 µg/m³ reference.
    "voc": (300.0, 950.0, 3000.0, 10000.0),
}
AIR_QUALITY_MAX_AGE = timedelta(hours=3)

AIR_QUALITY_RANK = {
    "unknown": -1,
    "very_good": 0,
    "good": 1,
    "moderate": 2,
    "poor": 3,
    "very_poor": 4,
}


def _air_quality_kind(entity_id: str, original_name: str = "") -> str | None:
    low = f"{entity_id} {original_name}".lower().replace("-", "_")
    if "pm2_5" in low or "pm25" in low or "pm2.5" in low:
        return "pm2_5"
    if "pm10" in low:
        return "pm10"
    if "stickstoffdioxid" in low or "nitrogen_dioxide" in low or " no2" in f" {low}":
        return "no2"
    if "tvoc" in low or "volatile_organic" in low or " voc" in f" {low}":
        return "voc"
    if "ozon" in low or "ozone" in low or " o3" in f" {low}":
        return "o3"
    if "schwefeldioxid" in low or "sulfur_dioxide" in low or "sulphur_dioxide" in low or " so2" in f" {low}":
        return "so2"
    return None


def _air_quality_state_is_fresh(state: State) -> bool:
    """Reject stale pollutant values without penalising lightweight test stubs."""
    stamp = getattr(state, "last_reported", None) or getattr(state, "last_updated", None)
    if not isinstance(stamp, datetime):
        return True
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt_util.UTC)
    age = dt_util.utcnow() - stamp
    return timedelta(0) <= age <= AIR_QUALITY_MAX_AGE


def _air_quality_ugm3(state: State | None) -> float | None:
    if state is None or state.state in {"unknown", "unavailable", "none", ""}:
        return None
    if not _air_quality_state_is_fresh(state):
        return None
    value = _state_float(state)
    if value is None or value < 0:
        return None
    unit = str(state.attributes.get("unit_of_measurement") or "").lower().replace("μ", "µ")
    if unit in {"µg/m³", "ug/m³", "µg/m3", "ug/m3"}:
        converted = value
    elif unit in {"mg/m³", "mg/m3"}:
        converted = value * 1000.0
    else:
        # Do not guess concentrations from a unitless/foreign sensor.
        return None
    if converted > 5000:
        return None
    return converted


def _air_quality_class(kind: str, value: float) -> str:
    """Classify a pollutant on its original measurement scale."""
    shared = classify_absolute(kind, value)
    if shared != "unknown":
        return shared
    limits = AIR_QUALITY_LIMITS.get(kind)
    if limits is None:
        return "unknown"
    if value <= limits[0]:
        return "very_good"
    if value <= limits[1]:
        return "good"
    if value <= limits[2]:
        return "moderate"
    if value <= limits[3]:
        return "poor"
    return "very_poor"


def _discover_air_quality(
    hass: HomeAssistant,
    weather_entity_id: str,
) -> tuple[str, str | None, float | None, dict[str, float], set[str]]:
    """Return the UBA-LQI class from plausible sibling air-quality sensors."""
    registry_entry = _registry_entry(hass, weather_entity_id)
    if registry_entry is None:
        return "unknown", None, None, {}, set()

    registry = er.async_get(hass)
    candidates: list[tuple[str, str, State | None]] = []
    used: set[str] = set()
    for entity_id in _config_entry_entities(hass, registry_entry.config_entry_id):
        item = registry.async_get(entity_id)
        original_name = str(getattr(item, "original_name", "") or "") if item else ""
        kind = _air_quality_kind(entity_id, original_name)
        if kind is None:
            continue
        state = hass.states.get(entity_id)
        candidates.append((kind, entity_id, state))
        used.add(entity_id)

    values: dict[str, float] = {}
    valid_items: list[tuple[str, float]] = []
    for kind, _entity_id, state in candidates:
        value = _air_quality_ugm3(state)
        if value is None:
            continue
        # Keep the worst sensor when a provider exposes the same pollutant twice.
        values[kind] = max(value, values.get(kind, value))

    # dwd_weather temporarily exposed a lone 0 while its other air-quality
    # siblings were unavailable. A single zero surrounded by unavailable
    # siblings is therefore treated as a provider placeholder, not "perfect air".
    if len(candidates) >= 2 and len(values) == 1 and next(iter(values.values())) == 0:
        return "unknown", None, None, {}, used

    for kind, value in values.items():
        valid_items.append((kind, value))
    if not valid_items:
        return "unknown", None, None, {}, used

    worst_kind = None
    worst_value = None
    worst_class = "unknown"
    for kind, value in valid_items:
        classification = _air_quality_class(kind, value)
        if AIR_QUALITY_RANK[classification] > AIR_QUALITY_RANK[worst_class]:
            worst_class = classification
            worst_kind = kind
            worst_value = value

    return worst_class, worst_kind, worst_value, values, used


def _discover_air_quality_sources(
    hass: HomeAssistant, weather_entity_id: str, values: dict[str, float]
) -> dict[str, str]:
    """Return the entity that actually supplied each provider pollutant value."""
    if not values:
        return {}
    try:
        registry_entry = _registry_entry(hass, weather_entity_id)
        registry = er.async_get(hass)
    except (AttributeError, TypeError):
        # Source IDs are dashboard metadata only. A stripped-down test harness
        # or temporarily unavailable registry must never affect AQ decisions.
        return {}
    if registry_entry is None:
        return {}

    sources: dict[str, str] = {}
    source_values: dict[str, float] = {}
    for entity_id in _config_entry_entities(hass, registry_entry.config_entry_id):
        item = registry.async_get(entity_id)
        original_name = str(getattr(item, "original_name", "") or "") if item else ""
        kind = _air_quality_kind(entity_id, original_name)
        if kind is None or kind not in values:
            continue
        value = _air_quality_ugm3(hass.states.get(entity_id))
        if value is None:
            continue
        # _discover_air_quality keeps the highest duplicate value. Mirror that
        # exact choice so the clickable source always belongs to the displayed
        # value rather than merely to a configured/related entity.
        if kind not in source_values or value >= source_values[kind]:
            source_values[kind] = value
            sources[kind] = entity_id

    return {
        kind: entity_id
        for kind, entity_id in sources.items()
        if kind in values and source_values.get(kind) == values[kind]
    }


def _forecast_temperature_to_celsius(value: Any, unit: str | None) -> float | None:
    number = _float(value)
    if number is None:
        return None
    if not unit or unit == UnitOfTemperature.CELSIUS:
        return number
    try:
        return float(TemperatureConverter.convert(number, unit, UnitOfTemperature.CELSIUS))
    except (HomeAssistantError, TypeError, ValueError):
        # Unknown/foreign units are unusable. Treating them as Celsius can turn
        # a provider metadata bug into an absurd night-ventilation decision.
        return None


def _local_temperature(hass, entity_id):
    """Validate in Celsius, retaining the native unit for the selected sensor."""
    value = state_number(hass, entity_id).value
    state = hass.states.get(entity_id)
    if value is None or state is None:
        return None
    celsius = _forecast_temperature_to_celsius(value, state.attributes.get("unit_of_measurement"))
    return value if celsius is not None and -100 <= celsius <= 100 else None


def _normalize_hourly_forecast(
    hass: HomeAssistant,
    weather_entity_id: str,
    items: Any,
) -> list[dict[str, Any]]:
    """Normalize best-effort hourly forecast data into engine-friendly units."""
    if not isinstance(items, list):
        return []
    state = hass.states.get(weather_entity_id)
    temperature_unit = state.attributes.get("temperature_unit") if state else None
    wind_unit = state.attributes.get("wind_speed_unit") if state else None
    precipitation_unit = state.attributes.get("precipitation_unit") if state else None
    normalized: list[dict[str, Any]] = []
    for raw in items[:36]:
        if not isinstance(raw, dict):
            continue
        stamp = _parse_datetime(raw.get("datetime"))
        temp = _forecast_temperature_to_celsius(raw.get("temperature"), temperature_unit)
        if stamp is None or temp is None:
            continue
        item: dict[str, Any] = {
            "datetime": dt_util.as_local(stamp),
            "temperature": temp,
        }
        for key in ("humidity", "precipitation_probability"):
            value = _float(raw.get(key))
            if value is not None and 0.0 <= value <= 100.0:
                item[key] = value
        precipitation = _precipitation_to_mm(
            raw.get("precipitation"), precipitation_unit
        )
        if precipitation is not None and precipitation >= 0.0:
            item["precipitation"] = precipitation
        condition = raw.get("condition")
        if isinstance(condition, str) and condition:
            item["condition"] = condition
        wind = _float(raw.get("wind_speed"))
        gust = _float(raw.get("wind_gust_speed"))
        if wind is not None:
            normalized_wind = _wind_to_kmh(wind, wind_unit)
            if normalized_wind is not None and normalized_wind >= 0.0:
                item["wind_speed"] = normalized_wind
        if gust is not None:
            normalized_gust = _wind_to_kmh(gust, wind_unit)
            if normalized_gust is not None and normalized_gust >= 0.0:
                item["wind_gust_speed"] = normalized_gust
        normalized.append(item)
    return normalized


def _cached_hourly_forecast(
    hass: HomeAssistant, entry: ConfigEntry
) -> tuple[list[dict[str, Any]], datetime | None, str]:
    entry_id = getattr(entry, "entry_id", None)
    domain_data = getattr(hass, "data", {})
    if not entry_id or not isinstance(domain_data, dict):
        return [], None, "unavailable"
    cache = domain_data.get(DOMAIN, {}).get(DATA_FORECAST_CACHE, {}).get(entry_id)
    if not isinstance(cache, dict):
        return [], None, "unavailable"

    weather_entity_id = entry.data.get(CONF_WEATHER)
    if (
        not isinstance(weather_entity_id, str)
        or not weather_entity_id
        or cache.get("source_entity") != weather_entity_id
    ):
        # A forecast is only valid for the weather entity that produced it.
        # Reconfigure keeps the config-entry id stable, so without this source
        # binding an otherwise fresh cache from the previous provider could be
        # combined with current conditions from the newly selected provider.
        return [], None, "unavailable"

    items = cache.get("forecast")
    updated = cache.get("updated")
    if not isinstance(updated, datetime):
        return [], None, "unavailable"

    now = dt_util.utcnow()
    try:
        age = now - updated
    except TypeError:
        return [], updated, "stale"

    # A far-future cache timestamp is just as untrustworthy as an old one. A
    # small negative offset can happen from clock adjustments, so only reject a
    # future timestamp once it exceeds the same one-hour usability window.
    if age > HOURLY_FORECAST_MAX_USABLE_AGE or age < -HOURLY_FORECAST_MAX_USABLE_AGE:
        return [], updated, "stale"

    forecast = list(items) if isinstance(items, list) else []
    if not forecast:
        return [], updated, "unavailable"
    return forecast, updated, "fresh"


def _window_weather_profile(
    condition: str | None,
    wind_speed_kmh: float | None,
    wind_gust_kmh: float | None,
    *,
    rain_now: bool = False,
) -> tuple[int, str | None]:
    """Return a coarse window-safety profile for short-term comparison.

    This is deliberately not another warning scale. It only compares the
    current weather with the next hourly forecast point so the live card can
    notice that opening conditions are about to become materially better or
    worse. Future severe weather is a *caution*, never a hard lock by itself.
    """
    condition = str(condition or "").lower()
    wind = float(wind_speed_kmh or 0.0)
    gust = float(wind_gust_kmh or 0.0)

    if condition in {"lightning", "lightning-rainy"}:
        return 3, "thunderstorm"
    if condition == "hail":
        return 3, "hail"
    if condition == "exceptional":
        return 3, "severe_weather"
    if wind >= 75 or gust >= 105:
        return 3, "wind"
    if wind >= 50 or gust >= 65:
        return 2, "wind"
    if condition == "pouring":
        return 2, "heavy_rain"
    if rain_now or condition in RAIN_CONDITIONS:
        return 1, "rain"
    return 0, None


def _short_term_forecast_outlook(
    *,
    now: datetime,
    current_condition: str | None,
    current_wind_kmh: float | None,
    current_gust_kmh: float | None,
    rain_now: bool,
    hourly_forecast: list[dict[str, Any]],
) -> tuple[str | None, str | None, float | None, str | None]:
    """Describe the first material weather change within the next hour.

    Home Assistant hourly forecasts are not minute-accurate nowcasts. The
    returned minute value therefore means "the next forecast point showing a
    change is this far away", not "the event starts exactly then".
    """
    current_level, current_kind = _window_weather_profile(
        current_condition,
        current_wind_kmh,
        current_gust_kmh,
        rain_now=rain_now,
    )
    end = now + SHORT_TERM_FORECAST_WINDOW
    now_key = now.astimezone(timezone.utc) if now.tzinfo is not None else now
    end_key = end.astimezone(timezone.utc) if end.tzinfo is not None else end

    # Compare forecast points on an absolute timeline. During the repeated
    # autumn hour, Python's direct comparison/subtraction of two aware
    # datetimes carrying the same tzinfo ignores ``fold`` and can treat a
    # chronologically future point as already past.
    points: list[tuple[datetime, datetime, dict[str, Any]]] = []
    for raw in hourly_forecast:
        stamp = raw.get("datetime")
        if not isinstance(stamp, datetime):
            continue
        stamp_key = (
            stamp.astimezone(timezone.utc) if stamp.tzinfo is not None else stamp
        )
        if stamp_key <= now_key or stamp_key > end_key:
            continue
        points.append((stamp_key, stamp, raw))
    points.sort(key=lambda item: item[0])

    for stamp_key, stamp, raw in points:
        future_wind = _float(raw.get("wind_speed"))
        future_gust = _float(raw.get("wind_gust_speed"))
        forecast_rain = (
            (_float(raw.get("precipitation")) or 0.0) > 0
            or (_float(raw.get("precipitation_probability")) or 0.0) >= 50
        )
        level, kind = _window_weather_profile(
            raw.get("condition"),
            future_wind, future_gust, rain_now=forecast_rain,
        )
        if level == current_level:
            continue
        if level < current_level:
            # Missing forecast fields are unknown, never proof that the live
            # hazard will disappear. Worsening from actual supplied evidence
            # can still be reported even when another variable is absent.
            if current_kind == "wind" and (
                (current_wind_kmh is not None and future_wind is None)
                or (current_gust_kmh is not None and future_gust is None)
            ):
                continue
            if current_kind != "wind" and not raw.get("condition"):
                continue
        minutes = max(0.0, (stamp_key - now_key).total_seconds() / 60.0)
        if level > current_level:
            return "worsening", kind or "weather", minutes, str(raw.get("condition") or "") or None
        return "improving", current_kind or "weather", minutes, str(raw.get("condition") or "") or None

    return None, None, None, None


async def async_refresh_hourly_forecast(
    hass: HomeAssistant, entry: ConfigEntry, *, force: bool = False
) -> bool | None:
    """Return False on retrieval errors. Hourly support remains optional."""
    if uses_auto_weather(entry):
        return
    weather_entity_id = entry.data.get(CONF_WEATHER)
    if not isinstance(weather_entity_id, str) or not weather_entity_id:
        return
    domain_data = hass.data.setdefault(DOMAIN, {})
    store = domain_data.setdefault(DATA_FORECAST_CACHE, {})
    cached = store.get(entry.entry_id)
    now = dt_util.utcnow()
    if (
        not force
        and isinstance(cached, dict)
        and cached.get("source_entity") == weather_entity_id
    ):
        updated = cached.get("updated")
        if isinstance(updated, datetime):
            try:
                age = now - updated
            except TypeError:
                age = None
            # Only a genuinely recent past timestamp from the same weather
            # entity may suppress a refresh. A reconfigured weather source or
            # a future timestamp must self-heal by fetching fresh data.
            if (
                age is not None
                and timedelta(0) <= age < HOURLY_FORECAST_CACHE_MAX_AGE
            ):
                return

    try:
        response = await hass.services.async_call(
            "weather",
            "get_forecasts",
            {"type": "hourly"},
            target={"entity_id": weather_entity_id},
            blocking=True,
            return_response=True,
        )
    except (ServiceNotFound, ServiceNotSupported):
        return
    except TimeoutError:
        raise
    except ServiceValidationError as exc:
        if exc.translation_key in {"unsupported_forecast_type", "entity_does_not_support_this_service"}:
            return
        _LOGGER.debug("Hourly forecast unavailable for %s: %s", weather_entity_id, exc)
        return False
    except HomeAssistantError as exc:
        # State-only weather sources have no entity to answer HA's service.
        _LOGGER.debug("Forecast service unavailable for %s: %s", weather_entity_id, exc)
        response = None
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug("Hourly forecast unavailable for %s: %s", weather_entity_id, exc)
        return False

    entity_response = response.get(weather_entity_id) if isinstance(response, dict) else None
    raw_forecast = entity_response.get("forecast") if isinstance(entity_response, dict) else None
    if not isinstance(raw_forecast, list):
        state = hass.states.get(weather_entity_id)
        features = state.attributes.get("supported_features") if state else None
        if isinstance(features, int) and features & WeatherEntityFeature.FORECAST_HOURLY:
            return False
        return
    normalized = _normalize_hourly_forecast(hass, weather_entity_id, raw_forecast)
    # A successful empty response is authoritative: keeping an older forecast
    # would make the advisor act on data the provider has explicitly stopped
    # supplying. Temporary request failures keep the previous cache only until
    # the independent 60-minute usability limit marks it stale.
    store[entry.entry_id] = {
        "source_entity": weather_entity_id,
        "updated": now,
        "forecast": normalized,
    }
    return True

def _discover_dwd_radar_entities(
    hass: HomeAssistant,
    weather_entity_id: str,
) -> tuple[str | None, str | None, set[str]]:
    """Find dwd_weather radar sensors related to the selected weather entry."""
    registry_entry = _registry_entry(hass, weather_entity_id)
    if registry_entry is None:
        return None, None, set()

    related = _config_entry_entities(
        hass,
        registry_entry.config_entry_id,
    )

    current = None
    next_rain = None
    used: set[str] = set()

    for entity_id in related:
        low = entity_id.lower()

        if (
            "radar_niederschlag_aktuell" in low
            or "radar_precipitation_current" in low
        ):
            current = entity_id
            used.add(entity_id)
        elif (
            "radar_nachster_niederschlag" in low
            or "radar_naechster_niederschlag" in low
            or "radar_next_precipitation" in low
        ):
            next_rain = entity_id
            used.add(entity_id)

    return current, next_rain, used


def _local_station_air_quality(
    hass: HomeAssistant, entry: ConfigEntry
) -> tuple[
    str,
    str | None,
    float | None,
    dict[str, float],
    dict[str, float],
    dict[str, str | None],
    dict[str, str],
    set[str],
]:
    """Return normalized local-station pollutants without guessing scales."""
    configured = {
        "pm2_5": _manual_override(entry, CONF_OUTDOOR_PM25),
        "pm10": _manual_override(entry, CONF_OUTDOOR_PM10),
    }
    used = {entity for entity in configured.values() if entity}
    values: dict[str, float] = {}
    relative_values: dict[str, float] = {}
    units: dict[str, str | None] = {}
    measurement_types: dict[str, str] = {}
    classes: dict[str, tuple[str, float]] = {}

    for kind, entity_id in configured.items():
        if not entity_id:
            continue
        reading = concentration_ugm3(hass, entity_id, kind='pm25' if kind == 'pm2_5' else kind)
        if reading.value is None:
            continue
        values[kind] = reading.value
        units[kind] = reading.unit
        measurement_types[kind] = "mass"
        classes[kind] = (classify_absolute(kind, reading.value), reading.value)

    for pollutant, key in (
        ("voc", CONF_OUTDOOR_VOC),
        ("no2", CONF_OUTDOOR_NO2),
        ("o3", CONF_OUTDOOR_O3),
    ):
        entity_id = _manual_override(entry, key)
        if not entity_id:
            continue
        used.add(entity_id)
        reading = pollutant_reading(hass, entity_id, pollutant=pollutant)
        if reading.value is None or reading.pollutant_key is None:
            continue
        normalized_key = reading.pollutant_key
        units[normalized_key] = reading.unit
        measurement_types[normalized_key] = reading.measurement_type
        if reading.measurement_type == "mass" or normalized_key in {"no2_parts", "o3_parts"}:
            values[normalized_key] = reading.value
            classes[normalized_key] = (
                classify_absolute(normalized_key, reading.value),
                reading.value,
            )
        else:
            relative_values[normalized_key] = reading.value

    quality, kind, value = worst_quality(classes)
    return (
        quality,
        kind,
        value,
        values,
        relative_values,
        units,
        measurement_types,
        used,
    )



def _local_rain_reading(hass: HomeAssistant, entity_id: str) -> bool | None:
    """Only explicit binary states or fresh intensity, never a daily total."""
    state = hass.states.get(entity_id)
    if entity_id.startswith("binary_sensor."):
        if state is not None and state.state in {"on", "off"}:
            return state.state == "on"
    elif state_is_fresh(state):
        device_class = str(state.attributes.get("device_class") or "").lower()
        unit = str(state.attributes.get("unit_of_measurement") or "").lower()
        if device_class == "precipitation_intensity" or unit in {
            "mm/h", "mm/d", "in/h", "in/d", "mm/hr", "in/hr", "mm/day", "in/day",
        }:
            value = _float(state.state)
            if value is not None and value >= 0:
                return value > 0
    return None


def _read_local_rain(hass, entry, result):
    if entity_id := _manual_override(entry, CONF_OUTDOOR_RAIN):
        result.source_entities.add(entity_id)
        result.local_rain = _local_rain_reading(hass, entity_id)
        if result.local_rain is not None:
            result.rain_now = result.local_rain
            result.source_rain = entity_id
            result.rain_now_source = "local"


def _apply_local_weather_overrides(
    hass: HomeAssistant,
    entry: ConfigEntry,
    result: WeatherAssessment,
) -> None:
    """Apply explicitly configured local outdoor sensors to any weather source."""
    temp_override = _manual_override(entry, CONF_OUTDOOR_TEMP)
    humidity_override = _manual_override(entry, CONF_OUTDOOR_HUMIDITY)
    if temp_override:
        result.source_entities.add(temp_override)
        local = _local_temperature(hass, temp_override)
        if local is not None:
            result.temperature = local
            result.source_temperature = temp_override
            result.temperature_source_kind = "local_sensor"
    if humidity_override:
        result.source_entities.add(humidity_override)
        local = state_number(hass, humidity_override, minimum=0.0, maximum=110.0).value
        if local is not None:
            result.humidity = local
            result.source_humidity = humidity_override
            result.humidity_source_kind = "local_sensor"

    local_wind_id = _manual_override(entry, CONF_OUTDOOR_WIND)
    local_gust_id = _manual_override(entry, CONF_OUTDOOR_GUST)
    for entity_id in (local_wind_id, local_gust_id):
        if entity_id:
            result.source_entities.add(entity_id)
    if local_wind_id:
        raw = state_number(hass, local_wind_id, minimum=0.0, maximum=300.0)
        normalized = _wind_to_kmh(raw.value, raw.unit) if raw.value is not None else None
        if normalized is not None and 0.0 <= normalized <= 300.0:
            result.wind_speed_kmh = normalized
            result.source_wind = local_wind_id
    if local_gust_id:
        raw = state_number(hass, local_gust_id, minimum=0.0, maximum=400.0)
        normalized = _wind_to_kmh(raw.value, raw.unit) if raw.value is not None else None
        if normalized is not None and 0.0 <= normalized <= 400.0:
            result.wind_gust_kmh = normalized
            result.source_gust = local_gust_id

    _read_local_rain(hass, entry, result)


def _apply_local_air_quality(
    hass: HomeAssistant,
    entry: ConfigEntry,
    result: WeatherAssessment,
) -> None:
    """Merge only configured local air-quality sensors into an assessment."""
    (
        _local_quality,
        _local_kind,
        _local_value,
        local_values,
        local_relative_values,
        local_units,
        local_measurement_types,
        local_air_entities,
    ) = _local_station_air_quality(hass, entry)
    result.source_entities.update(local_air_entities)
    local_source_candidates = {
        "pm2_5": _manual_override(entry, CONF_OUTDOOR_PM25),
        "pm10": _manual_override(entry, CONF_OUTDOOR_PM10),
        "voc": _manual_override(entry, CONF_OUTDOOR_VOC),
        "no2": _manual_override(entry, CONF_OUTDOOR_NO2),
        "o3": _manual_override(entry, CONF_OUTDOOR_O3),
    }
    result.local_air_quality_keys.update((*local_values, *local_relative_values))
    result.air_quality_variant_units.update(
        {key: unit for key, unit in local_units.items() if unit}
    )
    for normalized_key in (*local_values.keys(), *local_relative_values.keys()):
        base_kind = normalized_key.removesuffix("_parts").removesuffix("_index")
        source_id = local_source_candidates.get(base_kind)
        if source_id:
            result.air_quality_sources[normalized_key] = source_id
    if local_values:
        combined_values = dict(result.air_quality_values)
        combined_values.update(local_values)
        worst_class = "unknown"
        worst_kind = None
        worst_value = None
        for kind, value in combined_values.items():
            classification = _air_quality_class(kind, value)
            if classification != "unknown" and AIR_QUALITY_RANK[classification] > AIR_QUALITY_RANK[worst_class]:
                worst_class = classification
                worst_kind = kind
                worst_value = value
        result.air_quality_values = combined_values
        if worst_kind is not None:
            result.air_quality_index = worst_class
            result.air_quality_pollutant = worst_kind
            result.air_quality_value = worst_value
            result.air_quality_unit = local_units.get(worst_kind, "µg/m³")
            result.air_quality_measurement_type = local_measurement_types.get(worst_kind, "mass")
    result.local_station_values.update(local_relative_values)


def _mark_local_fallbacks(entry: ConfigEntry, result: WeatherAssessment) -> None:
    if result.temperature is None:
        result.source_temperature = _manual_override(entry, CONF_OUTDOOR_TEMP) or result.source_temperature
    if result.humidity is None:
        result.source_humidity = _manual_override(entry, CONF_OUTDOOR_HUMIDITY) or result.source_humidity
    result.local_fallbacks = tuple(
        key for key, option, source, value in (
            ("temp_out", CONF_OUTDOOR_TEMP, result.source_temperature, result.temperature),
            ("humidity_out", CONF_OUTDOOR_HUMIDITY, result.source_humidity, result.humidity),
            ("wind", CONF_OUTDOOR_WIND, result.source_wind, result.wind_speed_kmh),
            ("gust", CONF_OUTDOOR_GUST, result.source_gust, result.wind_gust_kmh),
        ) if value is not None and (local := _manual_override(entry, option)) and source != local
    )


def _apply_live_weather_safety(
    result: WeatherAssessment,
    condition: str,
    *,
    condition_source: str | None,
) -> None:
    """Apply the existing physical window-safety thresholds to normalized live data."""
    wind_kmh = result.wind_speed_kmh or 0.0
    gust_kmh = result.wind_gust_kmh or 0.0
    # Wind-only hard locks require an official, location-matched warning.
    hard_live_weather = condition in {"hail", "ice-pellets"}
    danger_live_weather = bool(
        condition in WEATHER_DANGER_CONDITIONS
        or wind_kmh >= WIND_DANGER_KMH
        or gust_kmh >= GUST_DANGER_KMH
    )
    if hard_live_weather or danger_live_weather:
        result.weather_danger = True
        result.weather_caution = False
        result.weather_hard_lock = hard_live_weather
        # Persist only sources that crossed their own hard threshold. A moderate
        # gust must not inherit the hold time of a concurrent hail warning.
        if condition_source and (hard_live_weather or condition in WEATHER_DANGER_CONDITIONS):
            result.weather_danger_sources.add(condition_source)
        if result.source_wind and wind_kmh >= (
            WIND_HARD_LOCK_KMH if hard_live_weather else WIND_DANGER_KMH
        ):
            result.weather_danger_sources.add(result.source_wind)
        if result.source_gust and gust_kmh >= (
            GUST_HARD_LOCK_KMH if hard_live_weather else GUST_DANGER_KMH
        ):
            result.weather_danger_sources.add(result.source_gust)
        if condition in {"lightning", "lightning-rainy"}:
            result.weather_reason_key = "weather_thunderstorm_danger"
        elif condition == "ice-pellets":
            result.weather_reason_key = "weather_ice_pellets_danger"
        elif condition == "hail":
            result.weather_reason_key = "weather_hail_danger"
        elif condition == "exceptional":
            result.weather_reason_key = "weather_exceptional_danger"
        else:
            speed = gust_kmh if gust_kmh >= GUST_DANGER_KMH else wind_kmh
            result.weather_reason_key = "weather_wind_danger"
            result.weather_reason_args = {"speed_kmh": speed}
    elif wind_kmh >= WIND_CAUTION_KMH or gust_kmh >= GUST_CAUTION_KMH:
        result.weather_caution = True
        speed = gust_kmh if gust_kmh >= GUST_CAUTION_KMH else wind_kmh
        result.weather_reason_key = "weather_wind_caution"
        result.weather_reason_args = {"speed_kmh": speed}


def _automatic_weather_assessment(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> WeatherAssessment:
    data = auto_weather_data(hass, entry)
    result = WeatherAssessment(
        provider_available=auto_weather_available(hass, entry),
        safety_source_key=auto_weather_safety_key(hass, entry),
        forecast_data_status="unavailable",
    )
    condition = ""
    if data is not None:
        result.provider_domain = data.provider_domain
        result.provider_station_id = data.station_id
        result.provider_station_name = data.station_name
        result.provider_station_distance_km = data.station_distance_km
        result.measurement_sources = dict(data.measurement_sources)
        result.safety_source_key = data.safety_source_key
        result.temperature = data.temperature
        result.humidity = data.humidity
        result.outdoor_co2_ppm = data.outdoor_co2_ppm
        result.outdoor_co2_source = data.outdoor_co2_source
        result.temperature_source_kind = "automatic_weather" if data.temperature is not None else "unavailable"
        result.humidity_source_kind = "automatic_weather" if data.humidity is not None else "unavailable"
        temp_source = data.measurement_sources.get("temperature", {})
        humidity_source = data.measurement_sources.get("humidity", {})
        result.source_temperature = (
            f"{temp_source.get('provider')}:{temp_source.get('station_id')}"
            if temp_source.get("station_id")
            else str(temp_source.get("provider") or data.provider_domain)
        )
        result.source_humidity = (
            f"{humidity_source.get('provider')}:{humidity_source.get('station_id')}"
            if humidity_source.get("station_id")
            else str(humidity_source.get("provider") or data.provider_domain)
        )
        result.wind_speed_kmh = data.wind_speed_kmh
        result.wind_gust_kmh = data.wind_gust_kmh
        result.source_wind = data.safety_source_key if data.wind_speed_kmh is not None else None
        result.source_gust = data.safety_source_key if data.wind_gust_kmh is not None else None
        result.air_quality_values = dict(data.air_quality_values)
        result.sample_times = {**getattr(data, "air_quality_updated_at", {}),
                               **getattr(data, "air_quality_observed_at", {})}
        result.sample_times["outdoor_co2"] = (getattr(data, "outdoor_co2_observed_at", None)
                                               or getattr(data, "outdoor_co2_updated_at", None))
        result.air_quality_sources = dict(data.air_quality_sources)
        worst_class = "unknown"
        worst_kind = None
        worst_value = None
        for kind, value in result.air_quality_values.items():
            classification = _air_quality_class(kind, value)
            if classification != "unknown" and AIR_QUALITY_RANK[classification] > AIR_QUALITY_RANK[worst_class]:
                worst_class = classification
                worst_kind = kind
                worst_value = value
        if worst_kind is not None:
            result.air_quality_index = worst_class
            result.air_quality_pollutant = worst_kind
            result.air_quality_value = worst_value
            result.air_quality_unit = "µg/m³"
            result.air_quality_measurement_type = "mass"
        condition = str(data.condition or "")
        hailstorm = condition == "hail" and data.measurement_sources.get("condition", {}).get("provider") == "dwd_station"
        result.rain_now = bool((data.precipitation or 0.0) > 0 or condition in RAIN_CONDITIONS or hailstorm)
        if condition == "pouring":
            result.weather_reason_key = "weather_heavy_rain_current"

    (
        result.hourly_forecast, result.hourly_forecast_updated,
        result.forecast_data_status,
    ) = auto_forecast_data(hass, entry)
    forecast_diagnostics = auto_forecast_diagnostics(hass, entry)
    result.forecast_last_attempt = forecast_diagnostics["last_attempt"]
    result.forecast_error = forecast_diagnostics["error"]
    result.forecast_next_retry = forecast_diagnostics["next_retry"]

    if data is not None and (data.precipitation is not None or condition):
        field_name = "condition" if (condition in RAIN_CONDITIONS or hailstorm) and not data.precipitation else "precipitation"
        measurement = data.measurement_sources.get(field_name) or {}
        provider = measurement.get("provider") if isinstance(measurement, dict) else None
        result.rain_now_source = provider if provider in {"dwd_station", "dwd_icon", "open_meteo"} else "weather"
    _apply_local_weather_overrides(hass, entry, result)
    _mark_local_fallbacks(entry, result)
    _apply_local_air_quality(hass, entry, result)
    _apply_live_weather_safety(
        result,
        condition,
        condition_source=(data.safety_source_key if data is not None else None),
    )
    if data is not None and hailstorm:
        result.weather_reason_key = "weather_hailstorm_danger"

    now = dt_util.now()
    now_key = now.astimezone(timezone.utc)
    for raw in result.hourly_forecast:
        stamp = raw.get("datetime")
        if not isinstance(stamp, datetime):
            continue
        stamp_key = stamp.astimezone(timezone.utc) if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)
        if stamp_key <= now_key or stamp_key > now_key + timedelta(hours=2):
            continue
        forecast_condition = str(raw.get("condition") or "")
        precipitation = _float(raw.get("precipitation")) or 0.0
        probability = _float(raw.get("precipitation_probability")) or 0.0
        if precipitation > 0 or probability >= 50 or forecast_condition in RAIN_CONDITIONS:
            result.rain_soon = True
            result.rain_minutes_until = max(0.0, (stamp_key - now_key).total_seconds() / 60.0)
            result.rain_forecast_source = "open_meteo"
            break

    (
        result.short_term_change,
        result.short_term_kind,
        result.short_term_minutes,
        result.short_term_condition,
    ) = _short_term_forecast_outlook(
        now=now,
        current_condition=condition,
        current_wind_kmh=result.wind_speed_kmh,
        current_gust_kmh=result.wind_gust_kmh,
        rain_now=result.rain_now,
        hourly_forecast=result.hourly_forecast,
    )
    return result

def weather_assessment(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> WeatherAssessment:
    """Normalize the selected weather entity or automatic location provider."""
    if uses_auto_weather(entry):
        return _automatic_weather_assessment(hass, entry)
    result = WeatherAssessment(provider_available=None)
    weather_entity_id = entry.data.get(CONF_WEATHER)

    if not isinstance(weather_entity_id, str) or not weather_entity_id:
        # Without a selected provider, preserve the existing assessment policy
        # while still reporting the independent contact value.
        if local_rain := _manual_override(entry, CONF_OUTDOOR_RAIN):
            result.source_entities.add(local_rain)
            result.local_rain = _local_rain_reading(hass, local_rain)
        temp_override = _manual_override(entry, CONF_OUTDOOR_TEMP)
        humidity_override = _manual_override(entry, CONF_OUTDOOR_HUMIDITY)

        if temp_override:
            result.source_entities.add(temp_override)
            result.source_temperature = temp_override
            result.temperature = _state_float(hass.states.get(temp_override))
            result.temperature_source_kind = (
                "local_sensor" if result.temperature is not None else "unavailable"
            )

        if humidity_override:
            result.source_entities.add(humidity_override)
            result.source_humidity = humidity_override
            result.humidity = _state_float(hass.states.get(humidity_override))
            result.humidity_source_kind = (
                "local_sensor" if result.humidity is not None else "unavailable"
            )

        return result

    state = hass.states.get(weather_entity_id)
    result.source_entities.add(weather_entity_id)
    result.provider_domain = _provider_domain_for_entity(
        hass,
        weather_entity_id,
    )
    (
        result.hourly_forecast,
        result.hourly_forecast_updated,
        result.forecast_data_status,
    ) = _cached_hourly_forecast(hass, entry)

    temp_override = _manual_override(entry, CONF_OUTDOOR_TEMP)
    humidity_override = _manual_override(entry, CONF_OUTDOOR_HUMIDITY)

    # Always subscribe to configured local sensors as well as the weather
    # entity. This lets the advisor fall back immediately when a local
    # sensor disappears and switch back automatically when it recovers.
    if temp_override:
        result.source_entities.add(temp_override)
    if humidity_override:
        result.source_entities.add(humidity_override)

    weather_available = (
        state is not None
        and state.state not in {"unknown", "unavailable", "none", ""}
    )
    weather_temperature = (
        _float(state.attributes.get("temperature"))
        if weather_available
        else None
    )
    weather_humidity = (
        _float(state.attributes.get("humidity"))
        if weather_available
        else None
    )

    local_temperature = (
        _local_temperature(hass, temp_override)
        if temp_override
        else None
    )
    if local_temperature is not None:
        result.temperature = local_temperature
        result.source_temperature = temp_override
        result.temperature_source_kind = "local_sensor"
    elif weather_temperature is not None:
        result.temperature = weather_temperature
        result.source_temperature = weather_entity_id
        result.temperature_source_kind = (
            "weather_fallback" if temp_override else "weather_service"
        )
    else:
        result.source_temperature = temp_override or weather_entity_id
        result.temperature_source_kind = "unavailable"

    local_humidity = (
        state_number(hass, humidity_override, minimum=0.0, maximum=110.0).value
        if humidity_override
        else None
    )
    if local_humidity is not None:
        result.humidity = local_humidity
        result.source_humidity = humidity_override
        result.humidity_source_kind = "local_sensor"
    elif weather_humidity is not None:
        result.humidity = weather_humidity
        result.source_humidity = weather_entity_id
        result.humidity_source_kind = (
            "weather_fallback" if humidity_override else "weather_service"
        )
    else:
        result.source_humidity = humidity_override or weather_entity_id
        result.humidity_source_kind = "unavailable"

    # Air-quality sensors are sibling entities of the selected weather config
    # entry and can remain valid even when the weather entity itself is briefly
    # unavailable. Evaluate them independently and subscribe to their changes.
    (
        result.air_quality_index,
        result.air_quality_pollutant,
        result.air_quality_value,
        result.air_quality_values,
        air_entities,
    ) = _discover_air_quality(hass, weather_entity_id)
    result.source_entities.update(air_entities)
    if air_entities and result.air_quality_values:
        result.air_quality_sources.update(
            _discover_air_quality_sources(
                hass, weather_entity_id, result.air_quality_values
            )
        )
    if result.air_quality_pollutant is not None:
        result.air_quality_unit = "µg/m³"
        result.air_quality_measurement_type = "mass"

    (
        _local_quality,
        _local_kind,
        _local_value,
        local_values,
        local_relative_values,
        local_units,
        local_measurement_types,
        local_air_entities,
    ) = _local_station_air_quality(hass, entry)
    result.source_entities.update(local_air_entities)
    local_source_candidates = {
        "pm2_5": _manual_override(entry, CONF_OUTDOOR_PM25),
        "pm10": _manual_override(entry, CONF_OUTDOOR_PM10),
        "voc": _manual_override(entry, CONF_OUTDOOR_VOC),
        "no2": _manual_override(entry, CONF_OUTDOOR_NO2),
        "o3": _manual_override(entry, CONF_OUTDOOR_O3),
    }
    result.local_air_quality_keys.update((*local_values, *local_relative_values))
    result.air_quality_variant_units.update(
        {key: unit for key, unit in local_units.items() if unit}
    )
    for normalized_key in (*local_values.keys(), *local_relative_values.keys()):
        base_kind = normalized_key.removesuffix("_parts").removesuffix("_index")
        source_id = local_source_candidates.get(base_kind)
        if source_id:
            result.air_quality_sources[normalized_key] = source_id
    # A fresh local station is physically closer to the window than a regional
    # provider. Use it when it supplies a valid absolute pollutant value;
    # otherwise retain the official/provider assessment unchanged.
    if local_values:
        # Prefer the local station *per pollutant*. A local PM2.5 sensor must not
        # erase an official O3/NO2 value that the station does not measure.
        combined_values = dict(result.air_quality_values)
        combined_values.update(local_values)
        worst_class = "unknown"
        worst_kind = None
        worst_value = None
        for kind, value in combined_values.items():
            classification = _air_quality_class(kind, value)
            if classification == "unknown":
                continue
            if AIR_QUALITY_RANK[classification] > AIR_QUALITY_RANK[worst_class]:
                worst_class = classification
                worst_kind = kind
                worst_value = value
        result.air_quality_values = combined_values
        if worst_kind is not None:
            result.air_quality_index = worst_class
            result.air_quality_pollutant = worst_kind
            result.air_quality_value = worst_value
            result.air_quality_unit = local_units.get(worst_kind, "µg/m³")
            result.air_quality_measurement_type = local_measurement_types.get(
                worst_kind, "mass"
            )

    # Vendor indices and physical parts-per-billion/million readings cannot be
    # safely converted into generic mass concentrations. Keep them in their own
    # learned context instead of pretending the scales are interchangeable.
    result.local_station_values.update(local_relative_values)

    # Provider condition/wind are optional inputs. Local wind, gust and rain
    # are evaluated independently below, even while the selected weather entity
    # is unavailable. One broken provider must not disable a valid local safety
    # measurement.
    condition = state.state if weather_available else ""
    if weather_available:
        result.rain_now = condition in RAIN_CONDITIONS
        result.rain_now_source = "weather" if condition else None
        result.rain_weather_entity = weather_entity_id if condition else None
        if condition == "pouring":
            result.weather_reason_key = "weather_heavy_rain_current"

        wind_unit = state.attributes.get("wind_speed_unit")
        wind = _wind_to_kmh(state.attributes.get("wind_speed"), wind_unit)
        gust = _wind_to_kmh(state.attributes.get("wind_gust_speed"), wind_unit)
        result.wind_speed_kmh = wind if wind is not None and wind >= 0 else None
        result.wind_gust_kmh = gust if gust is not None and gust >= 0 else None
        if result.wind_speed_kmh is not None:
            result.source_wind = weather_entity_id
        if result.wind_gust_kmh is not None:
            result.source_gust = weather_entity_id

    local_wind_id = _manual_override(entry, CONF_OUTDOOR_WIND)
    local_gust_id = _manual_override(entry, CONF_OUTDOOR_GUST)
    for entity_id in (local_wind_id, local_gust_id):
        if entity_id:
            result.source_entities.add(entity_id)
    if local_wind_id:
        raw = state_number(hass, local_wind_id, minimum=0.0, maximum=300.0)
        normalized = _wind_to_kmh(raw.value, raw.unit) if raw.value is not None else None
        if normalized is not None and 0.0 <= normalized <= 300.0:
            result.wind_speed_kmh = normalized
            result.source_wind = local_wind_id
    if local_gust_id:
        raw = state_number(hass, local_gust_id, minimum=0.0, maximum=400.0)
        normalized = _wind_to_kmh(raw.value, raw.unit) if raw.value is not None else None
        if normalized is not None and 0.0 <= normalized <= 400.0:
            result.wind_gust_kmh = normalized
            result.source_gust = local_gust_id

    _read_local_rain(hass, entry, result)
    _mark_local_fallbacks(entry, result)
    _apply_live_weather_safety(result, condition, condition_source=weather_entity_id)

    if not weather_available:
        return result

    current_radar, next_radar, radar_entities = _discover_dwd_radar_entities(
        hass,
        weather_entity_id,
    )
    result.source_entities.update(radar_entities)
    result.radar_current_entity = current_radar
    result.radar_next_entity = next_radar

    if current_radar:
        current_value = _state_float(hass.states.get(current_radar))
        if current_value is not None and current_value > 0:
            result.rain_now = True
            result.source_rain = current_radar
            result.rain_now_source = "dwd_radar"

    if next_radar:
        next_state = hass.states.get(next_radar)
        next_dt = None

        if next_state is not None:
            if next_state.state not in {
                "unknown",
                "unavailable",
                "none",
                "",
            }:
                next_dt = _parse_datetime(next_state.state)

            if next_dt is None:
                next_dt = _parse_datetime(
                    next_state.attributes.get("beginn")
                    or next_state.attributes.get("start")
                )

        if next_dt is not None:
            now = dt_util.utcnow()
            if now <= next_dt:
                result.rain_minutes_until = (next_dt - now).total_seconds() / 60.0
                result.rain_forecast_source = "dwd_radar"
                # Keep the old boolean as a compatibility signal for exported
                # diagnostics/legacy inputs; the engine now decides whether the
                # forecast is actually relevant to the expected airing duration.
                if next_dt <= now + timedelta(hours=2):
                    result.rain_soon = True

    (
        result.short_term_change,
        result.short_term_kind,
        result.short_term_minutes,
        result.short_term_condition,
    ) = _short_term_forecast_outlook(
        now=dt_util.now(),
        current_condition=condition,
        current_wind_kmh=result.wind_speed_kmh,
        current_gust_kmh=result.wind_gust_kmh,
        rain_now=result.rain_now,
        hourly_forecast=result.hourly_forecast,
    )

    return result


def _text(state: State, attr: str) -> str:
    value = state.attributes.get(attr)
    return str(value).strip() if value is not None else ""


def _contains_any(text: str, words: tuple[str, ...]) -> bool:
    low = text.lower()
    return any(word in low for word in words)


def _warning_reference_ids(value: Any) -> set[str]:
    """Extract original warning IDs from CAP references (sender,id,sent).

    CAP references may be a space-delimited sequence of comma triples; some
    provider integrations expose a list/dict instead. Never infer an ID from
    arbitrary warning prose, and never match substrings of another ID.
    """
    if not value:
        return set()
    if isinstance(value, dict):
        identifier = value.get("identifier") or value.get("id")
        return {str(identifier).strip()} if identifier else set()
    if isinstance(value, (list, tuple, set)):
        found: set[str] = set()
        for item in value:
            found.update(_warning_reference_ids(item))
        return found
    if not isinstance(value, str):
        return set()
    found = set()
    for item in value.split():
        fields = item.split(",")
        if len(fields) >= 3 and fields[1].strip():
            found.add(fields[1].strip())
    return found


_NINA_CAP_PREFIXES = {
    "mow": "mow", "mowas": "mow", "dwd": "dwd", "lhp": "lhp",
    "kat": "kat", "katwarn": "kat", "biw": "biw", "biwapp": "biw",
    "pol": "pol", "police": "pol", "polizei": "pol",
}


def _sourced_warning_reference_ids(
    value: Any, *, message_id: str = "", provider_domain: str = ""
) -> set[str]:
    """Scope CAP references to the *issuing source* when established.

    NINA dashboard IDs expose a source prefix, and automatic records expose
    their fetched provider. CAP 'references' itself normally holds a bare ID.
    Preserving that provenance prevents one provider's cancellation from
    lifting another provider's identically numbered alert.
    """
    source = ""
    prefix, sep, _ = str(message_id or "").partition(".")
    if sep:
        source = _NINA_CAP_PREFIXES.get(prefix.lower(), "")
    if not source and provider_domain.startswith("nina_auto_"):
        source = _NINA_CAP_PREFIXES.get(provider_domain[len("nina_auto_"):], "")
    result: set[str] = set()
    for warning_id in _warning_reference_ids(value):
        reference_prefix, dot, _ = warning_id.partition(".")
        if dot and reference_prefix.lower() in _NINA_CAP_PREFIXES:
            explicit_source = _NINA_CAP_PREFIXES[reference_prefix.lower()]
            # A cancellation from one known feed cannot claim another feed's
            # source-qualified identity without verified CAP sender evidence.
            if source and explicit_source != source:
                continue
            result.add(f"{explicit_source}.{warning_id.split('.', 1)[1]}")
        elif source:
            result.add(f"{source}.{warning_id}")
        else:
            # For an external/manual source with no source-identifying
            # metadata, keep the bare reference rather than inventing one.
            result.add(warning_id)
    return result


def _cap_identity_signature(sender: Any, sent: Any) -> str:
    """Canonical CAP sender/sent pair; warning ID is checked independently.

    A CAP reference identifies the original message via sender, identifier,
    sent. Never infer a sender or time from the provider name or the Cancel
    message's own timestamp.
    """
    sender_text = str(sender or "").strip()
    if not sender_text or not sent:
        return ""
    try:
        stamp = (
            sent if isinstance(sent, datetime)
            else datetime.fromisoformat(str(sent).strip().replace("Z", "+00:00"))
        )
        if stamp.tzinfo is None:
            return ""
        normalized = stamp.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return ""
    return f"{sender_text}\x1f{normalized}"


def _sourced_cap_reference_identities(
    value: Any, *, message_id: str = "", provider_domain: str = "",
    envelope=None, now: datetime | None = None,
) -> dict[str, set[str]]:
    """Parse CAP references or verify them against the issuing message."""
    if envelope is not None:
        issued = aware(getattr(envelope, "issued_at", None))
        sender = getattr(envelope, "sender", None)
        effective = aware(getattr(envelope, "effective", None))
        expires = aware(getattr(envelope, "expires", None))
        now = now or dt_util.utcnow()
        if (not sender or not issued or issued > now or getattr(envelope, "timing_uncertain", False)
                or (effective and effective > now) or (expires and expires <= now)):
            return {}
        refs = _sourced_cap_reference_identities(
            value, message_id=envelope.warning_id, provider_domain=envelope.provider_domain,
        )
        verified = {}
        for ident, signatures in refs.items():
            for signature in signatures:
                author, _, prior = signature.partition("\x1f")
                sent = aware(prior)
                if author == sender and sent and sent < issued:
                    verified.setdefault(ident, set()).add(signature)
        return verified
    found: dict[str, set[str]] = {}
    if isinstance(value, (list, tuple, set)):
        for item in value:
            for ident, signatures in _sourced_cap_reference_identities(
                item, message_id=message_id, provider_domain=provider_domain
            ).items():
                found.setdefault(ident, set()).update(signatures)
        return found
    if isinstance(value, dict):
        ref_id = value.get("identifier") or value.get("id")
        if ref_id:
            sig = _cap_identity_signature(value.get("sender"), value.get("sent"))
            for ident in _sourced_warning_reference_ids(
                f"{value.get('sender')},{ref_id},{value.get('sent')}",
                message_id=message_id, provider_domain=provider_domain,
            ) if sig else ():
                found.setdefault(ident, set()).add(sig)
        return found
    if not isinstance(value, str):
        return found
    for ref in value.split():
        parts = ref.split(",", 2)
        if len(parts) != 3:
            continue
        sig = _cap_identity_signature(parts[0], parts[2])
        if not sig:
            continue
        for ident in _sourced_warning_reference_ids(
            ref, message_id=message_id, provider_domain=provider_domain
        ):
            found.setdefault(ident, set()).add(sig)
    return found


def _is_ambiguous_clear_update(text: str, message_type: str = "") -> bool:
    """Partial/conditional withdrawal is not an authoritative full clear."""
    low = " ".join(str(text).lower().split())
    if str(message_type).strip().lower() == "cancel":
        return False
    if str(message_type).casefold() != "update" and not re.search(
        r"\b(?:warnung|teil-?entwarnung|entwarnt|aufgehoben|all[- ]clear|(?:bedingte|teilweise|partielle) entwarnung)\b|^entwarnung\b", low
    ):
        return False
    return _is_clear_warning(low, conflicts_only=True)


# Match a complete declaration in one CAP field. A quoted fragment, question
# or conditional clause cannot override an explicit order to close windows.
STRONG_CLEAR_WORDS = re.compile(
    r"(?:(?:die )?warnung (?:ist|wurde|wird) aufgehoben(?: worden)?"
    r"|(?:die )?gefahr ist vor(?:über|ueber)|(?:the )?warning (?:has been )?lifted)"
)


def _is_clear_warning(text: str, *, strong_only: bool = False, conflicts_only: bool = False) -> bool:
    low = " ".join(str(text).lower().split())
    conflict = foreign_all_clear(low, conflicts_only=True)
    if conflicts_only:
        return conflict
    if not low or conflict:
        return False
    statements = [part.strip() for part in re.split(r"[.!]+", low) if part.strip()]
    for part in statements:
        if STRONG_CLEAR_WORDS.fullmatch(part) or foreign_all_clear(part):
            continue
        if not strong_only and re.fullmatch(
            r"(?:es wurde|hiermit wird|wir geben|die behörde gibt) (?:ausdrücklich )?entwarnung(?: gegeben| erteilt)?"
            r"|entwarnung (?:wurde )?(?:gegeben|erteilt|ausgesprochen)"
            r"|(?:es besteht )?keine gefahr mehr|entwarnung|all[- ]clear", part,
        ):
            continue
        return False
    return bool(statements)


def _is_strong_clear_warning(text: str, message_type: str = "") -> bool:
    return str(message_type).strip().lower() == "cancel" or _is_clear_warning(text, strong_only=True)


def _matches_close_instruction(text: str, *, include_prohibitions: bool = True) -> bool:
    return has_foreign_close_order(text, include_german=True, include_prohibitions=include_prohibitions)


def _has_official_close_instruction(actions: str, description: str = "") -> bool:
    """Return whether either provider field contains a protective close order."""
    return _matches_close_instruction(actions) or _matches_close_instruction(description)


def _weather_warning_kind(text: str) -> str:
    """Classify a warning so UI text can stay specific in every language."""
    low = text.lower()
    if any(word in low for word in ("starkregen", "heavy rain")):
        return "heavy_rain"
    if any(word in low for word in ("dauerregen", "continuous rain")):
        return "continuous_rain"
    if any(word in low for word in ("hagel", "hail")):
        return "hail"
    if any(word in low for word in ("gewitter", "thunderstorm")):
        return "thunderstorm"
    if any(word in low for word in ("orkan", "hurricane", "sturm", "storm")):
        return "storm"
    if "wind" in low or "bö" in low or "boe" in low:
        return "wind"
    return "weather"


def _weather_reason_key(text: str, danger: bool) -> str:
    kind = _weather_warning_kind(text)
    suffix = "danger" if danger else "caution"
    if kind == "weather":
        return f"weather_{suffix}"
    return f"weather_{kind}_{suffix}"


def _evaluate_air_warning(
    headline: str,
    description: str,
    actions: str,
    message_type: str = "",
    *,
    event: str = "",
    cap=None,
    coded: bool | None = None,
    now: datetime | None = None,
) -> str | tuple[str, bool]:
    """Keep the original order available until CAP evidence has been reconciled."""
    if str(message_type).strip().casefold() == "cancel":
        return ("clear", False) if cap is not None else "clear"
    codes = getattr(cap, "response_types", ())
    values = codes if isinstance(codes, (list, tuple)) else (codes,)
    responses = {str(code).strip().casefold() for code in values if code}
    fields = (headline, event, description, actions)
    conflict = any(_is_clear_warning(text, conflicts_only=True) for text in fields if text)
    if coded and "allclear" not in responses:
        if str(message_type).casefold() == "update" and (
            _is_clear_warning(headline) or _is_strong_clear_warning(description)
        ):
            return "none", True
        return "danger", conflict
    described_order = any(_matches_close_instruction(text) for text in fields[:3])
    instructed = _matches_close_instruction(actions)
    order = described_order or instructed
    if described_order and not instructed and ("allclear" in responses or _is_clear_warning(headline)):
        # A ban quoted in a withdrawal is disputed evidence, not a new order.
        if not any(_matches_close_instruction(text, include_prohibitions=False) for text in fields[:3]):
            return ("none", True) if cap is not None else "none"
    if instructed and (not _matches_close_instruction(actions, include_prohibitions=False) or re.search(
        r"\b(?:weiterhin|nach wie vor|bis auf weiteres|erneut|until further notice|still|continue to)\b",
        actions.casefold(),
    )):
        conflict = True
    headline_low = " ".join(headline.lower().split())
    title_clear = bool(
        re.match(r"^(?:entwarnung|all[- ]clear)\s*[:–-]\s*\S", headline_low)
        and re.fullmatch(r"(?:gefahr vor(?:über|ueber)[.!]?)?", description.strip().lower())
    )
    # A complete withdrawal can contain an old, copied instruction. A sentence
    # embedded in a new hazard description cannot establish that withdrawal.
    strong = title_clear or _is_strong_clear_warning(description or headline)
    if strong and not conflict and not described_order:
        status = "clear"
    elif order:
        status = "danger"
    elif not conflict and any(_is_clear_warning(field) for field in fields if field):
        status = "clear"
    else:
        status = "none"
    if cap is None:
        return status
    if (status == "danger" and not conflict and not described_order and not coded
            and not message_type and "entwarnung:" in headline_low
            and _unlinked_withdrawal(cap)):
        return "none", True
    if responses:
        if order and responses != {"none"} and not (coded and "allclear" in responses):
            return "danger", status == "clear" or "allclear" in responses
        if "allclear" in responses:
            if (responses != {"allclear"} or conflict or described_order
                    or _matches_close_instruction(getattr(cap, "additional_instruction", ""))
                    or str(message_type).casefold() != "update"):
                return "none", True
            refs = _sourced_cap_reference_identities(cap.references, envelope=cap, now=now)
            return ("clear", False) if refs else ("none", True)
        if status == "clear" and responses != {"none"}:
            return "none", True
    return status, conflict and status != "danger"


def _unlinked_withdrawal(record: AutoWarningRecord) -> bool:
    """HA can omit CAP references while retaining the withdrawn instructions."""
    if record.msg_type or record.references or not record.warning_id.startswith("mow."):
        return False
    title = plain_text(record.headline).casefold()
    subject = re.search(r"(?:^|: )entwarnung: (.+)$", title)
    if not subject:
        return False
    body = plain_text(record.description).casefold()
    return bool(
        f'"{subject[1]}"' in body
        and re.search(r"\b\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}\b", body)
        and any(STRONG_CLEAR_WORDS.fullmatch(part.strip()) for part in re.split(r"[.!]+", body))
        and not _matches_close_instruction(body)
    )


def _optional_entity_registry(hass: HomeAssistant):
    """Return the entity registry when available.

    Warning evaluation can still work from legacy warning attributes when the
    registry is unavailable (for example in lightweight unit-test stubs or
    during very early startup).
    """
    try:
        return er.async_get(hass)
    except (AttributeError, KeyError):
        return None




def _nina_details_bucket(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    return hass.data.setdefault(DOMAIN, {}).setdefault("nina_details_cache", {})


def _nina_identity(attributes) -> str | None:
    """Distinguish a missing legacy ID from conflicting IDs."""
    values = set()
    for key in ("id", "identifier"):
        value = attributes.get(key)
        if value is None:
            continue
        if not isinstance(value, str):
            return None
        if value.strip():
            values.add(value.strip())
    return next(iter(values), "") if len(values) <= 1 else None


def _align_nina_slots(hass: HomeAssistant, entry: ConfigEntry, entity_ids) -> None:
    """Match the complete slot snapshot before a displaced record is pruned."""
    bucket = _nina_details_bucket(hass)
    if not bucket:
        return
    prefix = f"{entry.entry_id}:"
    slots = [key for key in entity_ids if key.startswith("binary_sensor.")]
    records = {}
    for slot in slots:
        record = bucket.get(prefix + slot)
        if record and (warning_id := record.get("warning_id")):
            records[warning_id] = record
    for slot in slots:
        state = hass.states.get(slot)
        if state is None or state.state != "on":
            continue
        key = prefix + slot
        identity = _nina_identity(state.attributes)
        record = records.get(identity)
        if not record or bucket.get(key, {}).get("warning_id") == identity:
            continue
        details = record.get("details")
        if not isinstance(details, dict) or _nina_identity(details) not in ("", identity):
            continue
        if any(state.attributes.get(k) and details.get(k) and state.attributes[k] != details[k]
               for k in ("sender", "sent")):
            continue
        # The original expiry and cache age still apply while details reload.
        bucket[key] = {**record, "moved": True}


async def async_refresh_nina_details(
    hass: HomeAssistant, entry: ConfigEntry, *, retry_new: bool = False
) -> tuple[bool, bool]:
    """Return whether details changed and whether HA answered for a different ID.

    Five minutes is the normal refresh TTL. If NINA temporarily becomes
    unavailable, keep the last *known active* warning details for at most one
    hour. An explicit ``off`` state is authoritative and clears immediately; an
    ``unknown``/``unavailable`` state is not an all-clear.
    """
    if warning_mode(entry) == WARNING_SOURCE_AUTO:
        return False, False
    source = entry.data.get(CONF_WARNING_SOURCE)
    if not isinstance(source, str) or not source or source == WARNING_SOURCE_NONE:
        return False, False
    source_entry = hass.config_entries.async_get_entry(source)
    if source_entry is None or source_entry.domain != "nina":
        return False, False

    entity_ids = _config_entry_entities(hass, source_entry.entry_id)
    active: dict[str, str] = {}
    uncertain: set[str] = set()
    for entity_id in entity_ids:
        if not entity_id.startswith("binary_sensor."):
            continue
        state = hass.states.get(entity_id)
        if state is None or state.state in {"unknown", "unavailable", "none", ""}:
            uncertain.add(entity_id)
            continue
        if state.state != "on":
            # ``off`` is an authoritative all-clear for this NINA slot.
            continue
        warning_id = _nina_identity(state.attributes)
        if warning_id:
            active[entity_id] = warning_id
        else:
            # An active slot whose identifier is temporarily missing is not an
            # authoritative all-clear either. Keep only a bounded, identity-
            # neutral stale record rather than deleting a known safety lock.
            uncertain.add(entity_id)

    bucket = _nina_details_bucket(hass)
    prefix = f"{entry.entry_id}:"
    now = dt_util.utcnow()

    _align_nina_slots(hass, entry, entity_ids)
    for key in list(bucket):
        if not key.startswith(prefix):
            continue
        entity_id = key[len(prefix):]
        if entity_id in uncertain or entity_id in active:
            _cached_nina_record(hass, entry, entity_id)
        else:
            bucket.pop(key, None)

    def still_active(entity_id: str, warning_id: str) -> bool:
        state = hass.states.get(entity_id)
        return state is not None and state.state == "on" and _nina_identity(state.attributes) == warning_id

    changed = mismatched = False
    service_available = hass.services.has_service("nina", "get_details")
    for entity_id, warning_id in active.items():
        key = f"{prefix}{entity_id}"
        if not still_active(entity_id, warning_id):
            continue
        cached = bucket.get(key)
        if cached and cached.get("warning_id") == warning_id:
            cached["active_seen_at"] = now.isoformat()
            cached_at = _parse_datetime(cached.get("cached_at"))
            if not cached.get("moved") and cached_at and timedelta(0) <= now - cached_at < NINA_DETAILS_CACHE_MAX_AGE:
                continue

        if not service_available:
            continue
        # A new slot can precede its local detail service. Recheck only this ID once.
        attempts = 2 if retry_new and cached is None else 1
        for attempt in range(attempts):
            if attempt and (bucket.get(key) is not cached or not still_active(entity_id, warning_id)):
                break
            try:
                response = await hass.services.async_call(
                    "nina",
                    "get_details",
                    {},
                    target={"entity_id": entity_id},
                    blocking=True,
                    return_response=True,
                )
            except TimeoutError:
                raise
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Unable to fetch NINA details for %s", entity_id, exc_info=True)
                continue

            # A slot can be reassigned or refreshed while the service is running.
            if bucket.get(key) is not cached:
                break
            if not still_active(entity_id, warning_id):
                _align_nina_slots(hass, entry, entity_ids)
                _cached_nina_record(hass, entry, entity_id)
                break
            details = response.get(entity_id) if isinstance(response, dict) else None
            if not isinstance(details, dict):
                continue
            if _nina_identity(details) not in ("", warning_id):
                mismatched |= attempt == attempts - 1
                continue
            if not any(
                value and (not isinstance(value, str) or value.strip())
                for name, value in details.items()
                if name not in {"id", "identifier", "sender", "sent", "start", "end", "expires", "severity", "web"}
            ):
                continue
            changed |= not cached or cached.get("warning_id") != warning_id or cached.get("details") != details
            stamp = dt_util.utcnow().isoformat()
            bucket[key] = {
                "warning_id": warning_id,
                "details": dict(details),
                "cached_at": stamp,
                "active_seen_at": stamp,
            }
            break
    return changed, mismatched


@callback
def async_clear_nina_details_cache(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the small per-advisor NINA detail cache on unload."""
    bucket = _nina_details_bucket(hass)
    prefix = f"{entry.entry_id}:"
    for key in [key for key in bucket if key.startswith(prefix)]:
        bucket.pop(key, None)


def _cached_nina_record(
    hass: HomeAssistant, entry: ConfigEntry, entity_id: str
) -> dict[str, Any]:
    """Return one still-valid NINA cache record, pruning expired data."""
    key = f"{entry.entry_id}:{entity_id}"
    bucket = _nina_details_bucket(hass)
    cached = bucket.get(key)
    if not isinstance(cached, dict):
        return {}
    state = hass.states.get(entity_id)
    current_id = _nina_identity(state.attributes) if state is not None else ""
    warning_id = cached.get("warning_id")
    details = cached.get("details")
    cached_at = _parse_datetime(cached.get("cached_at"))
    active_seen_at = _parse_datetime(cached.get("active_seen_at")) or cached_at
    now = dt_util.utcnow()
    if (
        not warning_id
        or current_id not in ("", warning_id)
        or (state is not None and state.state == "off")
        or not isinstance(details, dict)
        or _nina_identity(details) not in ("", warning_id)
        or cached_at is None
        or active_seen_at is None
        or cached_at > now
        or not timedelta(0) <= now - active_seen_at < NINA_DETAILS_CACHE_STALE_MAX_AGE
        or (state is not None and state.state == "on" and any(
            state.attributes.get(k) and details.get(k) and state.attributes[k] != details[k]
            for k in ("sent", "sender")
        ))
    ):
        bucket.pop(key, None)
        return {}
    if now - cached_at >= NINA_DETAILS_CACHE_STALE_MAX_AGE:
        # A continuous live slot retains its original CAP deadline, never its stale advice.
        if (state is None or state.state != "on" or current_id != warning_id
                or not aware(details.get("expires") or details.get("end"))):
            bucket.pop(key, None)
            return {}
        cached["details"] = {k: details[k] for k in ("id", "identifier", "sender", "sent", "expires", "end")
                             if k in details}
        cached["envelope_only"] = True
    return cached


def _cached_nina_details(
    hass: HomeAssistant, entry: ConfigEntry, entity_id: str
) -> dict[str, Any]:
    cached = _cached_nina_record(hass, entry, entity_id)
    details = cached.get("details") if cached else None
    return dict(details) if isinstance(details, dict) else {}


def _nina_slot_sensor_values(
    hass: HomeAssistant,
    entity_ids: list[str],
) -> dict[str, dict[str, str]]:
    """Collect NINA's newer per-slot detail sensor values.

    NINA is moving warning details away from binary-sensor attributes. Home
    Assistant currently exposes headline and severity as dedicated sensors whose
    unique IDs extend the warning binary sensor's unique ID. Keeping this small
    lookup means the advisor keeps classifying warnings after those legacy
    attributes disappear.
    """
    sensor_ids = [entity_id for entity_id in entity_ids if entity_id.startswith("sensor.")]
    if not sensor_ids:
        return {}

    registry = _optional_entity_registry(hass)
    if registry is None:
        return {}

    details: dict[str, dict[str, str]] = {}
    for entity_id in sensor_ids:
        registry_entry = registry.async_get(entity_id)
        unique_id = registry_entry.unique_id if registry_entry else None
        if not isinstance(unique_id, str):
            continue
        state = hass.states.get(entity_id)
        if state is None or state.state in {"unknown", "unavailable", "none", ""}:
            continue
        for detail_field in ("headline", "severity"):
            suffix = f"-{detail_field}"
            if unique_id.endswith(suffix):
                slot_id = unique_id[: -len(suffix)]
                details.setdefault(slot_id, {})[detail_field] = str(state.state)
                break
    return details

def _evaluate_nina_like_entities(
    hass: HomeAssistant,
    entry: ConfigEntry | list[str],
    entity_ids: list[str] | None = None,
    *,
    nina: bool = False,
) -> WarningAssessment:
    """Evaluate action-driven NINA-like warning entities.

    Multiple simultaneous slots are aggregated deliberately: any active close
    instruction wins over an all-clear from another slot, and only warnings that
    actually influence ventilation contribute to the notification fingerprint.
    """
    # Keep the older two-argument helper shape for focused unit tests and for
    # third-party callers. Full NINA detail caching is available only when the
    # owning Lüftungsassistent ConfigEntry is supplied.
    advisor_entry: ConfigEntry | None
    if entity_ids is None:
        entity_ids = list(entry) if isinstance(entry, list) else []
        advisor_entry = None
    else:
        advisor_entry = entry if not isinstance(entry, list) else None

    cache_owner = advisor_entry if getattr(advisor_entry, "entry_id", None) else None
    if cache_owner is not None:
        _align_nina_slots(hass, cache_owner, entity_ids)
    result = WarningAssessment()
    slot_details = _nina_slot_sensor_values(hass, entity_ids)
    registry = _optional_entity_registry(hass) if slot_details else None
    clear_candidates: list[tuple[set[str], str, str, dict[str, set[str]]]] = []
    info_candidates: list[str] = []
    show_general = bool(advisor_entry and advisor_entry.data.get(CONF_SHOW_GENERAL_WARNINGS, False))
    fresh_hard_danger_seen = False
    cached_hard_danger_times: list[datetime] = []

    for entity_id in entity_ids:
        if not entity_id.startswith("binary_sensor."):
            continue
        state = hass.states.get(entity_id)
        live_active = state is not None and state.state == "on"
        provider_unknown = state is None or state.state in {
            "unknown",
            "unavailable",
            "none",
            "",
        }
        cached_record = (
            _cached_nina_record(hass, cache_owner, entity_id)
            if cache_owner is not None
            else {}
        )
        stale_active = provider_unknown and bool(cached_record)
        if not live_active and not stale_active:
            continue

        registry_entry = (
            registry.async_get(entity_id)
            if live_active and registry is not None
            else None
        )
        slot_id = registry_entry.unique_id if registry_entry else None
        detail = (
            slot_details.get(slot_id, {})
            if live_active and isinstance(slot_id, str)
            else {}
        )
        full = (
            dict(cached_record.get("details", {}))
            if isinstance(cached_record.get("details"), dict)
            else {}
        )
        if any(
            str(block.get("status", "")).strip().casefold() in {"test", "exercise", "draft", "system"}
            for data in (full, state.attributes if live_active else {})
            for block in (data, data.get("alert")) if isinstance(block, dict)
        ):
            result.warning_ambiguous_clear = True
            continue
        live_headline = (
            (_text(state, "headline") if live_active else "")
            or (detail.get("headline", "") if live_active else "")
        )
        live_description = _text(state, "description") if live_active else ""
        live_actions = ". ".join(
            part
            for part in (
                (_text(state, "recommended_actions") if live_active else ""),
                (_text(state, "recommended_action") if live_active else ""),
                (_text(state, "instruction") if live_active else ""),
                (_text(state, "instructions") if live_active else ""),
                (_text(state, "recommendation") if live_active else ""),
                (_text(state, "recommendations") if live_active else ""),
                (_text(state, "advice") if live_active else ""),
            )
            if part
        )
        live_message_type = next(
            (
                str(value).strip()
                for value in (
                    state.attributes.get("msg_type") if live_active else None,
                    state.attributes.get("message_type") if live_active else None,
                    state.attributes.get("msgType") if live_active else None,
                )
                if value not in (None, "")
            ),
            "",
        )

        # Never relabel a cached instruction with the entity name during an ID outage.
        if live_active and full and not (state.attributes.get("id") or state.attributes.get("identifier")):
            if _has_official_close_instruction(live_actions, live_description) or state.attributes.get("info"):
                full = {}
                cached_record = {}
            else:
                live_active = False
                stale_active = True
                live_headline = live_description = live_actions = live_message_type = ""

        headline = live_headline or str(full.get("headline") or "")
        description = live_description or str(full.get("description") or "")
        actions = ". ".join(
            part
            for part in (
                live_actions,
                str(full.get("recommended_actions") or ""),
                str(full.get("recommended_action") or ""),
                str(full.get("instruction") or ""),
                str(full.get("instructions") or ""),
                str(full.get("recommendation") or ""),
                str(full.get("recommendations") or ""),
                str(full.get("advice") or ""),
            )
            if part
        )
        message_type = live_message_type or next(
            (
                str(value).strip()
                for value in (
                    full.get("msg_type"),
                    full.get("message_type"),
                    full.get("msgType"),
                )
                if value not in (None, "")
            ),
            "",
        )
        live_air_state = _evaluate_air_warning(
            live_headline,
            live_description,
            live_actions,
            live_message_type,
        ) if live_active else "none"
        record_attributes = {**full, **(dict(state.attributes) if live_active else {})}
        record_id = str(record_attributes.get("id") or record_attributes.get("identifier") or entity_id)
        raw_times = {
            "effective": record_attributes.get("effective"),
            "onset": record_attributes.get("onset") or record_attributes.get("start"),
            "expires": record_attributes.get("expires") or record_attributes.get("end"),
        }
        times = {key: aware(value) for key, value in raw_times.items()}
        info_blocks = _cap_json_infos(record_attributes)
        responses = record_attributes.get("responseType") or record_attributes.get("response_type")
        if not info_blocks and (responses or any(k in record_attributes for k in (
            "parameter", "parameters", "instructionCode"
        ))):
            info_blocks = _cap_json_infos({"info": {
                **record_attributes, "headline": headline, "description": description,
                "instruction": actions, "responseType": responses,
            }})
        record = AutoWarningRecord(
            warning_id=record_id, provider_domain="manual_warning", category="weather",
            area_label=record_attributes.get("affected_areas") or "",
            headline=headline, description=description, instruction=actions, msg_type=message_type,
            event=str(record_attributes.get("event") or ""),
            parameters=record_attributes.get("parameters") if isinstance(record_attributes.get("parameters"), dict) else {},
            language=str(record_attributes.get("language") or ""),
            info_blocks=info_blocks, references=record_attributes.get("references") or record_attributes.get("reference"),
            **times,
            timing_uncertain=any(value not in (None, "") and times[key] is None
                                 for key, value in raw_times.items()),
            evidence_at=(_parse_datetime(cached_record.get("cached_at"))
                         if not live_active or (nina and full and not cached_record.get("envelope_only")) else dt_util.utcnow()),
            sender=str(record_attributes.get("sender") or ""), issued_at=aware(record_attributes.get("sent")),
        )
        elevation = None
        context = None
        if info_blocks:
            if advisor_entry is not None:
                try:
                    elevation = effective_location(hass, advisor_entry).elevation
                except (AttributeError, TypeError, ValueError):
                    elevation = None
            context = _cap_action_context(record, _evaluate_air_warning, dt_util.utcnow(), elevation=elevation)
            air_state = context[0]
            if live_active and (any(k in state.attributes for k in ("info", "parameter", "parameters", "instructionCode"))
                                or _has_official_close_instruction(live_actions, live_description)):
                live_air_state = air_state
        else:
            air_state, ambiguous = _evaluate_air_warning(
                headline, description, actions, message_type, event=record.event, cap=record,
            )
            context = (air_state, air_state == "danger", ambiguous)
        notice = _apply_manual_official_notice(
            result, record, entity_id=entity_id, elevation=elevation, context=context,
            source=advisor_entry.data.get(CONF_WARNING_SOURCE) if nina and advisor_entry else None,
            live_nina=(state.attributes, live_headline, live_description, live_actions)
            if nina and live_active and full else None,
        )
        if air_state == "danger" and (notice is None or not notice["hard_lock"]):
            if notice and not notice["area_verified"]:
                result.warning_ambiguous_clear = True
            air_state = "none"
            live_air_state = "none"
        # A newly assigned NINA slot can expose only its ID until get_details returns.
        if (live_active and air_state == "none" and not full and not live_actions
                and not live_description and not state.attributes.get("info")):
            result.nina_details_missing = True
        if air_state == "none" or (stale_active and air_state != "danger"):
            if (live_active and message_type.strip().casefold() in {"update", "cancel"}
                    and record.references):
                refs = _sourced_cap_reference_identities(record.references, message_id=record_id)
                result.pending_manual_updates.update(
                    (ident, cap) for ident, signatures in refs.items() for cap in signatures
                )
            if live_active and _is_ambiguous_clear_update(
                ". ".join((headline, record.event, description, actions)), message_type
            ):
                result.warning_ambiguous_clear = True
            if air_state == "none" and live_active and show_general and (headline or description):
                info_candidates.append(headline or description)
                if notice is not None and not notice["relevant"] and notice not in result.warning_notices:
                    result.warning_notices.append(notice)
            continue

        warning_id = (
            (state.attributes.get("id") or state.attributes.get("identifier"))
            if live_active
            else cached_record.get("warning_id")
        )
        warning_key = str(warning_id) if warning_id else entity_id
        display_text = headline or description or actions or None

        if air_state == "danger":
            result.warning_ids.add(warning_key)
            original_sender = (
                (state.attributes.get("sender") if live_active else None)
                or full.get("sender")
            )
            original_sent = (
                (state.attributes.get("sent") if live_active else None)
                or full.get("sent")
            )
            signature = _cap_identity_signature(original_sender, original_sent)
            if signature:
                result.warning_cap_identities.setdefault(warning_key, set()).add(signature)
            # Store the actual HA warning slot for each CAP message, not only
            # source_nina_entity (which identifies the strongest slot).  This
            # matters when one slot turns off and another becomes unavailable.
            result.warning_components.append({
                "id": warning_key, "origin": "", "cap": signature or "",
                "entity": entity_id,
            })
            observed = (dt_util.utcnow() if live_air_state == "danger" else
                        _parse_datetime(cached_record.get("cached_at")))
            if observed is not None:
                observation = {
                    "id": warning_key, "origin": "", "cap": signature or "",
                    "entity": entity_id, "confirmed_at": observed.isoformat(),
                }
                if nina and not record.timing_uncertain and not notice.get("timing_uncertain"):
                    ends = [t for t in (record.expires, aware(notice.get("close_ends"))) if t]
                    if (ends and _nina_identity(record_attributes) == warning_key
                            and (not full or _nina_identity(full) == warning_key)):
                        observation["expires"] = min(ends).isoformat()
                if signature and nina:
                    observation["protection"] = protection_evidence(record, dt_util.utcnow(), elevation=elevation)
                result.warning_observations.append(observation)
            result.official_close_instruction = True
            result.nina_status = "danger"
            if live_air_state == "danger":
                fresh_hard_danger_seen = True
            else:
                cached_at = _parse_datetime(cached_record.get("cached_at"))
                if cached_at is not None:
                    cached_hard_danger_times.append(cached_at)
            if result.nina_reason_key is None:
                result.nina_reason_key = "official_close_instruction"
                result.nina_original_reason = display_text
                result.source_nina_entity = entity_id
            continue

        # Delay publishing the all-clear until every slot has been inspected.
        # A separate simultaneous hazard must suppress the global all-clear
        # notice instead of producing contradictory UI/notifications.
        references = result.clearance_references(record, dt_util.utcnow())
        if references is not None:
            ids, signatures = references
            if nina and signatures:
                actions = (protection_evidence(record, dt_util.utcnow(), elevation=elevation)
                           if record.msg_type.casefold() == "update" else ())
                for identifier, revisions in signatures.items():
                    for signature in revisions:
                        result.manual_withdrawals.setdefault((identifier, signature), set()).update(actions)
            clear_candidates.append((ids, entity_id, display_text or "", signatures))

    result.finish_uncertainty()
    if result.nina_status == "danger":
        result.warning_notice_kind = None
        result.warning_notice_text = None
        if not fresh_hard_danger_seen and cached_hard_danger_times:
            # Use the newest actually successful detail response that still
            # proves a hard instruction. Persisted safety may remain conservative
            # only until one hour from this evidence, not one hour from every
            # later reuse of the stale cache.
            result.hard_safety_evidence_at = max(cached_hard_danger_times)
        return result

    if clear_candidates:
        _reference_ids, entity_id, display_text, _signatures = clear_candidates[0]
        result.nina_status = "clear"
        result.warning_ids = set().union(*(item[0] for item in clear_candidates))
        for _identifiers, _entity, _notice_text, signatures in clear_candidates:
            for ident, values in signatures.items():
                result.warning_cap_identities.setdefault(ident, set()).update(values)
        result.warning_notice_kind = "all_clear"
        result.warning_notice_text = display_text or None
        result.source_nina_entity = entity_id
    elif info_candidates:
        result.warning_notice_kind = "info"
        result.warning_notice_text = info_candidates[0]

    return result



def _dwd_warning_key(state: State, entity_id: str, index: int) -> str:
    """Return a stable warning identity even when DWD exposes no explicit ID."""
    explicit = (
        state.attributes.get(f"warning_{index}_identifier")
        or state.attributes.get(f"warning_{index}_id")
        or state.attributes.get(f"warning_{index}_event_id")
        or state.attributes.get(f"warning_{index}_sent")
    )
    if explicit not in (None, ""):
        return str(explicit)

    # Current DWD warning entities usually have no dedicated immutable ID. Use
    # the warning's semantic/time identity instead of its mutable list index so
    # sorting changes do not create a new notification fingerprint.
    parts = [
        entity_id,
        state.attributes.get(f"warning_{index}_event"),
        state.attributes.get(f"warning_{index}_type"),
        state.attributes.get(f"warning_{index}_name"),
        state.attributes.get(f"warning_{index}_start"),
        state.attributes.get(f"warning_{index}_end"),
        state.attributes.get(f"warning_{index}_headline"),
    ]
    normalized = [" ".join(str(item or "").split()).casefold() for item in parts]
    if any(normalized[1:]):
        digest = hashlib.sha256("\x1f".join(normalized).encode("utf-8")).hexdigest()[:24]
        return f"{entity_id}:dwd:{digest}"
    return f"{entity_id}:{index}"


def _wind_rank(notice):
    """Compare only verified bounds from the same wind assertion."""
    upper = notice.get("gust_max_kmh")
    onset = aware(notice.get("gust_onset"))
    end = datetime.max.replace(tzinfo=timezone.utc)
    return (upper if upper is not None else notice["gust_min_kmh"],
            end - onset if onset else timedelta.max, aware(notice.get("gust_ends")) or end)


def _wind_reason(notice):
    key = "official_wind_prelock" if notice["phase"] == "prelock" else "official_wind_lock"
    upper = notice.get("gust_max_kmh")
    return key, {"gust_kmh": round(upper, 1) if upper is not None else None,
                 "gust_text": notice["gust_original_text"]}


def _live_nina_gust(record, live, now, elevation):
    """Assess the current slot without importing cached speeds."""
    attrs, headline, description, actions = live
    event = str(attrs.get("event") or "")
    if not (attrs.get("info") or attrs.get("parameters") or
            any(re.search(r"\d", text) for text in (headline, description, actions, event))):
        return None
    current = replace(
        record, headline=headline, description=description, instruction=actions,
        event=event, info_blocks=_cap_json_infos(dict(attrs)),
        parameters=attrs.get("parameters") if isinstance(attrs.get("parameters"), dict) else {},
    )
    proof = assess_official_warning(current, now, elevation=elevation)
    if proof and proof["wind"] and proof["hard_lock"] and not proof["explicit_close"]:
        return proof
    return None


def _apply_manual_official_notice(result, record, *, entity_id=None, elevation=None, context=None,
                                  live_nina=None, source=None):
    """Use the same numeric/timing policy for existing HA warning adapters."""
    if getattr(record, "timing_uncertain", False):
        result.warning_ambiguous_clear = True
    if context is None and getattr(record, "info_blocks", ()):
        context = _cap_action_context(record, _evaluate_air_warning, dt_util.utcnow(), elevation=elevation)
    if context is not None:
        air_status, close_context, uncertain = context
        if uncertain:
            result.flag_uncertainty(record, source, dt_util.utcnow())
    else:
        air_status = _evaluate_air_warning(
            record.headline, record.description, record.instruction, record.msg_type, event=getattr(record, "event", "")
        )
        close_context = air_status == "danger"
    if air_status == "clear":
        return None
    now = dt_util.utcnow()
    notice = assess_official_warning(record, now, explicit_close=close_context, elevation=elevation)
    if notice is None:
        return None
    confirmed = record.evidence_at or now
    if (live_nina and confirmed < now and notice["wind"] and notice["hard_lock"]
            and not notice["explicit_close"]):
        proof = _live_nina_gust(record, live_nina, now, elevation)
        if proof is not None:
            notice, confirmed = proof, now
    if context is not None and uncertain:
        notice["interpretation_uncertain"] = True
        if not notice["hard_lock"]:
            notice["safety_impact"] = "uncertain"
    if notice.get("timing_uncertain"):
        result.warning_ambiguous_clear = True
    elif notice.get("interpretation_uncertain"):
        result.flag_uncertainty(record, source, now)
    next_time = aware(notice["next_transition"])
    if next_time is not None and (result.next_transition_at is None or next_time < result.next_transition_at):
        result.next_transition_at = next_time
    if notice["relevant"] or (context is not None and uncertain):
        result.warning_notices.append(notice)
    if notice["wind"] and notice["hard_lock"] and not notice["explicit_close"]:
        wind_expires = notice.get("lock_ends") or notice["ends"]
        key, args = _wind_reason(notice)
        strongest = max((item for item in result.warning_notices
                         if item["wind"] and item["hard_lock"] and not item["explicit_close"]),
                        key=_wind_rank)
        if strongest is notice:
            result.weather_reason_key = key
            result.weather_reason_args = args
            result.weather_original_reason = notice["headline"]
            result.source_weather_entity = entity_id
        result.weather_hard_lock = True
        result.weather_danger = True
        result.weather_caution = False
        result.warning_ids.add(record.warning_id)
        signature = _cap_identity_signature(record.sender, record.issued_at)
        if signature:
            result.warning_cap_identities.setdefault(record.warning_id, set()).add(signature)
        result.warning_components.append({"id": record.warning_id, "origin": "", "cap": signature or "", "entity": entity_id or ""})
        result.warning_observations.append({"id": record.warning_id, "origin": "", "cap": signature or "", "entity": entity_id or "",
            "confirmed_at": confirmed.isoformat(),
            "kind": "warning_weather_danger", "reason_key": key,
            "reason_args": dict(args), "official_close_instruction": False,
            "notice": dict(notice),
            **({"expires": wind_expires} if wind_expires else {})})
        result.hard_safety_expires_at = aware(wind_expires)
    return notice


def _evaluate_dwd_warning_entities(
    hass: HomeAssistant,
    entity_ids: list[str],
) -> WarningAssessment:
    """Evaluate DWD Weather Warnings sensor(s)."""
    result = WarningAssessment()

    for entity_id in entity_ids:
        state = hass.states.get(entity_id)
        if state is None:
            continue

        count = int(_float(state.attributes.get("warning_count")) or 0)
        if count <= 0:
            continue

        low_id = entity_id.lower()
        is_advance = (
            "advance" in low_id
            or "vorwarn" in low_id
            or "prewarning" in low_id
        )
        sensor_level = _state_float(state) or 0.0

        for index in range(1, count + 1):
            warning_key = _dwd_warning_key(state, entity_id, index)
            name = str(
                state.attributes.get(f"warning_{index}_name", "")
                or ""
            )
            headline = str(
                state.attributes.get(f"warning_{index}_headline", "")
                or ""
            )
            instruction = str(
                state.attributes.get(f"warning_{index}_instruction", "") or ""
            )
            description = str(
                state.attributes.get(f"warning_{index}_description", "") or ""
            )
            text = f"{name} {headline} {description} {instruction}"

            raw_onset = state.attributes.get(f"warning_{index}_start")
            raw_expires = state.attributes.get(f"warning_{index}_end")
            notice = _apply_manual_official_notice(result, AutoWarningRecord(
                warning_id=warning_key, provider_domain="dwd_weather_warnings", category="weather",
                headline=headline or name, event=name, description=description, instruction=instruction,
                onset=aware(raw_onset), expires=aware(raw_expires),
                timing_uncertain=any(value not in (None, "") and aware(value) is None
                                     for value in (raw_onset, raw_expires)),
            ), entity_id=entity_id)
            if notice is None or not notice["relevant"] or notice["phase"] == "announced":
                continue

            # If DWD itself gives a window/ventilation protection instruction,
            # that instruction is authoritative regardless of the numeric level.
            if _has_official_close_instruction(instruction, description):
                notice["safety_impact"] = "active"
                result.warning_ids.add(warning_key)
                result.official_close_instruction = True
                result.weather_danger = True
                result.weather_hard_lock = True
                result.weather_caution = False
                if result.weather_reason_key is None:
                    result.weather_reason_key = "official_close_instruction"
                    result.weather_original_reason = headline or instruction or name or None
                    result.source_weather_entity = entity_id
                continue

            if not _contains_any(text, WEATHER_WARNING_WORDS):
                continue

            if result.weather_hard_lock:
                continue
            result.warning_ids.add(warning_key)

            # DWD exposes a level for every individual warning. Prefer that
            # over the sensor state (which is only the highest active level),
            # otherwise an unrelated level-3 warning could incorrectly turn a
            # level-2 Starkregen warning red.
            warning_level = _float(
                state.attributes.get(f"warning_{index}_level")
            )
            level = warning_level if warning_level is not None else sensor_level

            reason = headline or name
            if not is_advance and level >= 3:
                result.weather_danger = True
                result.weather_caution = False
                if result.weather_reason_key is None:
                    result.weather_reason_key = _weather_reason_key(text, True)
                    result.weather_reason_args = {"warning_level": level}
                    result.weather_original_reason = reason or None
                    result.source_weather_entity = entity_id
            elif not result.weather_danger:
                # DWD level 1/2 and advance information are advisory for
                # ventilation. Level 3/4 are actual severe-weather warnings.
                result.weather_caution = True
                if result.weather_reason_key is None:
                    result.weather_reason_key = _weather_reason_key(text, False)
                    result.weather_reason_args = {"warning_level": level}
                    result.weather_original_reason = reason or None
                    result.source_weather_entity = entity_id

    return result


def _manual_warning_assessment(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> WarningAssessment:
    """Normalize an explicitly selected Home Assistant warning integration."""
    source = entry.data.get(CONF_WARNING_SOURCE)

    if (
        not isinstance(source, str)
        or not source
        or source == WARNING_SOURCE_NONE
    ):
        return WarningAssessment()

    source_entry = hass.config_entries.async_get_entry(source)
    if source_entry is None:
        return WarningAssessment()

    entity_ids = _config_entry_entities(hass, source_entry.entry_id)

    result = WarningAssessment(
        source_entities=set(entity_ids),
        provider_domain=source_entry.domain,
        safety_source_key=str(source),
    )

    if source_entry.domain == "dwd_weather_warnings":
        assessed = _evaluate_dwd_warning_entities(hass, entity_ids)
    else:
        # Generic warning integrations are action-driven. Do not reinterpret a
        # foreign provider's event type/severity as DWD weather semantics. If an
        # authority tells the user to close windows or stop ventilation, the
        # instruction is authoritative; otherwise the warning does not override
        # the ventilation engine.
        assessed = _evaluate_nina_like_entities(
            hass, entry, entity_ids, nina=source_entry.domain == "nina"
        )
        if source_entry.domain == "nina":
            if assessed.nina_details_missing:
                result.provider_availability[source] = False
            # An unavailable slot at startup is not an authoritative empty feed.
            result.nina_details_missing = assessed.nina_details_missing or not any(
                (slot := hass.states.get(entity_id)) and slot.state in {"on", "off"}
                for entity_id in entity_ids if entity_id.startswith("binary_sensor.")
            )

    result.weather_caution = assessed.weather_caution and not assessed.weather_danger
    result.weather_danger = assessed.weather_danger
    result.weather_hard_lock = assessed.weather_hard_lock
    result.weather_reason_key = assessed.weather_reason_key
    result.weather_reason_args = dict(assessed.weather_reason_args)
    result.weather_original_reason = assessed.weather_original_reason
    result.nina_status = assessed.nina_status
    result.nina_reason_key = assessed.nina_reason_key
    result.nina_reason_args = dict(assessed.nina_reason_args)
    result.nina_original_reason = assessed.nina_original_reason
    result.warning_notice_kind = assessed.warning_notice_kind
    result.warning_notice_text = assessed.warning_notice_text
    result.warning_notices = [dict(item) for item in assessed.warning_notices]
    result.next_transition_at = assessed.next_transition_at
    result.hard_safety_expires_at = assessed.hard_safety_expires_at
    result.official_close_instruction = assessed.official_close_instruction
    result.warning_ids = set(assessed.warning_ids)
    result.warning_origins = {ident: f"manual:{source}" for ident in result.warning_ids}
    result.warning_components = [
        {**item, "origin": f"manual:{source}"}
        for item in _assessment_warning_components(assessed)
    ]
    result.warning_observations = [
        {**item, "origin": f"manual:{source}"}
        for item in assessed.warning_observations
    ]
    result.warning_cap_identities = {
        ident: set(signatures) for ident, signatures in assessed.warning_cap_identities.items()
    }
    result.pending_manual_updates = set(assessed.pending_manual_updates)
    result.manual_withdrawals = dict(assessed.manual_withdrawals)
    result.warning_ambiguous_clear = assessed.warning_ambiguous_clear
    result.uncertain_alerts = set(assessed.uncertain_alerts)
    result.source_nina_entity = assessed.source_nina_entity
    result.source_weather_entity = assessed.source_weather_entity
    result.hard_safety_evidence_at = assessed.hard_safety_evidence_at
    return result


def _automatic_warning_assessment(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> WarningAssessment:
    """Normalize the current location-driven warning-provider cache."""
    data = auto_warning_data(hass, entry)
    result = WarningAssessment()
    if data is None:
        return result
    result.provider_domain = data.provider_domain
    result.safety_source_key = data.safety_source_key or None
    result.provider_coverage = data.coverage
    result.provider_error = data.error
    result.provider_region_ars = data.region_ars
    result.provider_active_sources = list(data.active_sources)
    if (getattr(data, "retired", None) and data.safety_source_key
            and timedelta(0) <= dt_util.utcnow() - data.fetched_at < timedelta(hours=1)):
        result.retired_cap = {
            (f"auto:{data.safety_source_key}", ident, _cap_identity_signature(sender, sent))
            for domain, sender, ident, sent in data.retired if domain == "meteoalarm_auto"
        }
    if data.safety_source_key:
        result.provider_availability[data.safety_source_key] = bool(data.available)
        for domain, available in data.source_availability.items():
            result.provider_availability[f"{data.safety_source_key}:{domain}"] = available

    hard_records: list[tuple[AutoWarningRecord, dict[str, Any]]] = []
    wind_hard_records: list[tuple[AutoWarningRecord, dict[str, Any]]] = []
    now = dt_util.utcnow()
    try:
        elevation = effective_location(hass, entry).elevation
    except (AttributeError, TypeError, ValueError):
        elevation = None
    clear_records: list[tuple[AutoWarningRecord, set[str], dict[str, set[str]]]] = []
    info_records: list[AutoWarningRecord] = []
    weather_danger_records: list[AutoWarningRecord] = []
    weather_caution_records: list[AutoWarningRecord] = []
    for warning in data.warnings:
        now = dt_util.utcnow()
        if warning.expires is not None and warning.expires <= now:
            continue
        combined_description = ". ".join(
            value for value in (warning.event, warning.description) if value
        )
        uncertain = False
        if getattr(warning, "info_blocks", ()) or "instructionCode" in (getattr(warning, "parameters", None) or {}):
            air_status, close_context, uncertain = _cap_action_context(
                warning, _evaluate_air_warning, now, elevation=elevation)
        else:
            air_status = _evaluate_air_warning(
                warning.headline, warning.description, warning.instruction, warning.msg_type, event=warning.event,
            )
            close_context = air_status == "danger"
        notice = assess_official_warning(warning, now, explicit_close=close_context, elevation=elevation)
        if uncertain and notice is not None:
            notice["interpretation_uncertain"] = True
            if not notice["hard_lock"]:
                notice["safety_impact"] = "uncertain"
        cleared_mowas = air_status == "clear" and getattr(warning, "provider_domain", None) == "nina_auto_mowas"
        if (getattr(warning, "timing_uncertain", False)
                or notice is not None and notice.get("timing_uncertain")):
            result.warning_ambiguous_clear = True
        elif uncertain or (notice and not cleared_mowas and notice.get("interpretation_uncertain")):
            source = (f"{data.safety_source_key}:{warning.provider_domain}"
                      if data.safety_source_key and warning.provider_domain == "nina_auto_mowas" else None)
            result.flag_uncertainty(warning, source, now)
        if air_status == "danger" and (notice is None or not notice["hard_lock"]):
            air_status = "none"
        proof_time = aware(getattr(warning, "evidence_at", None)) or aware(getattr(data, "fetched_at", None)) or now
        evidence_current = timedelta(0) <= now - proof_time < timedelta(hours=1)
        if notice is not None:
            next_time = aware(notice["next_transition"])
            if next_time is not None and (result.next_transition_at is None or next_time < result.next_transition_at):
                result.next_transition_at = next_time
            if (uncertain or notice["relevant"] or entry.data.get(CONF_SHOW_GENERAL_WARNINGS, False)) and air_status != "clear" and evidence_current:
                notice["using_cached_data"] = not data.available
                result.warning_notices.append(notice)
        if warning.effective is not None and warning.effective > now:
            continue
        if not evidence_current:
            continue
        if air_status == "danger":
            hard_records.append((warning, notice))
            result.warning_ids.add(warning.warning_id)
            signature = _cap_identity_signature(
                getattr(warning, "sender", ""), warning.issued_at
            )
            if signature:
                result.warning_cap_identities.setdefault(warning.warning_id, set()).add(signature)
        elif air_status == "clear":
            references = result.clearance_references(warning, now)
            if references is not None:
                clear_records.append((warning, *references))
        else:
            if _is_ambiguous_clear_update(
                " ".join((warning.headline, combined_description, warning.instruction)),
                warning.msg_type,
            ):
                result.warning_ambiguous_clear = True
            if bool(entry.data.get(CONF_SHOW_GENERAL_WARNINGS, False)):
                info_records.append(warning)
        # A CAP/NINA cancellation or explicit all-clear must never be re-read as
        # a current weather disadvantage merely because it retained the former
        # warning severity/text. The provider's active set will normally drop it
        # on the next refresh; this guard makes the transition deterministic.
        if air_status == "clear":
            continue
        if notice is not None and notice["wind"] and notice["hard_lock"] and air_status != "danger":
            wind_hard_records.append((warning, notice))
            result.warning_ids.add(warning.warning_id)
            signature = _cap_identity_signature(getattr(warning, "sender", ""), warning.issued_at)
            if signature:
                result.warning_cap_identities.setdefault(warning.warning_id, set()).add(signature)
        if (warning.category == "weather" and notice is not None and notice["relevant"]
                and notice["phase"] not in {"announced", "time_uncertain"}):
            severity = str(warning.severity or "").strip().lower()
            if notice["wind"]:
                if notice["gust_max_kmh"] is not None and notice["gust_max_kmh"] >= 65:
                    weather_danger_records.append(warning)
                else:
                    weather_caution_records.append(warning)
            elif severity in {"extreme", "severe"}:
                weather_danger_records.append(warning)
            elif severity in {"moderate", "minor"}:
                weather_caution_records.append(warning)
        # Only official close warnings identify the persisted fenster lock.

    if hard_records:
        strongest, close_notice = max(
            hard_records,
            key=lambda pair: pair[0].issued_at or pair[0].evidence_at or datetime.min.replace(tzinfo=timezone.utc),
        )
        result.official_close_instruction = True
        result.nina_status = "danger"
        result.nina_reason_key = "nina_air_danger"
        result.nina_original_reason = (
            close_notice.get("official_instruction")
            or strongest.instruction
            or strongest.headline
            or strongest.description
            or strongest.event
            or None
        )
        result.hard_safety_evidence_at = strongest.evidence_at
        if data.source_availability and data.safety_source_key:
            result.safety_source_key = f"{data.safety_source_key}:{strongest.provider_domain}"
    # Provide the same normalized cancellation and optional info view as a
    # manually selected NINA source, without altering hazard/wind evaluation.
    if not hard_records and not weather_danger_records:
        if clear_records:
            result.warning_notice_kind = "all_clear"
            first = clear_records[0][0]
            result.warning_notice_text = first.headline or first.event
            # A standalone CAP Cancel is a revocation of an older warning,
            # not an active NINA "clear" event. Retain the cancellation notice
            # and CAP references below so the persisted safety lock can still
            # be retired *only* when its original identity matches.
            result.nina_status = (
                "none" if all(str(record.msg_type).strip().lower() == "cancel"
                              for record, _, _ in clear_records) else "clear"
            )
            for _, ids, signatures in clear_records:
                result.warning_ids.update(ids)
                for ident, values in signatures.items():
                    result.warning_cap_identities.setdefault(ident, set()).update(values)
        elif info_records:
            result.warning_notice_kind = "info"
            result.warning_notice_text = info_records[0].headline or info_records[0].event

    result.finish_uncertainty()

    if weather_danger_records:
        strongest = weather_danger_records[0]
        result.weather_danger = True
        result.weather_caution = False
        # Official warning severity remains a soft outside disadvantage. Only
        # an explicit close/ventilation instruction may create the hard lock.
        result.weather_hard_lock = False
        result.weather_reason_key = "weather_danger"
        result.weather_original_reason = strongest.headline or strongest.event or None
    elif weather_caution_records:
        strongest = weather_caution_records[0]
        result.weather_caution = True
        result.weather_reason_key = "weather_caution"
        result.weather_original_reason = strongest.headline or strongest.event or None
    if wind_hard_records:
        strongest = max((notice for _, notice in wind_hard_records), key=_wind_rank)
        result.weather_hard_lock = True
        result.weather_danger = True
        result.weather_caution = False
        result.weather_reason_key, result.weather_reason_args = _wind_reason(strongest)
        result.weather_original_reason = strongest["headline"]
        if not hard_records:
            result.hard_safety_evidence_at = max(w.evidence_at or data.fetched_at for w, _ in wind_hard_records)
    ends = []
    for warning, notice in hard_records:
        times = [stamp for stamp in (aware(getattr(warning, "event_end", None)), aware(warning.expires),
                                    aware(notice.get("close_ends"))) if stamp]
        ends.append(min(times) if times else None)
    ends.extend(aware(notice.get("lock_ends") or notice["ends"]) for _, notice in wind_hard_records)
    if ends and all(ends):
        result.hard_safety_expires_at = max(ends)
    for domain, identifier in sorted(getattr(data, "unverified_withdrawals", ())):
        result.warning_ambiguous_clear = True
        result.warning_notices.append({
            "id": identifier, "provider": domain, "wind": False, "hard_lock": False,
            "level": "", "interpretation_uncertain": True,
        })
    result.warning_notices.sort(key=lambda notice: (not notice["hard_lock"], notice["level"] != "strong", notice["id"]))
    if data.safety_source_key:
        # Match each CAP record to its own assessment, independent of display text.
        for close, records in ((True, hard_records), (False, wind_hard_records)):
            for warning, notice in records:
                signature = _cap_identity_signature(getattr(warning, "sender", ""), warning.issued_at)
                proof = warning.evidence_at or dt_util.utcnow()
                if isinstance(proof, str):
                    proof = datetime.fromisoformat(proof)
                limits = (getattr(warning, "event_end", None), warning.expires,
                          notice.get("close_ends" if close else "lock_ends"))
                expiry = min((stamp for value in limits if (stamp := aware(value))), default=None)
                reason, args = ("nina_air_danger", {}) if close else _wind_reason(notice)
                result.warning_observations.append({
                    "id": warning.warning_id, "origin": f"auto:{data.safety_source_key}",
                    "cap": signature or "", "confirmed_at": proof.isoformat(),
                    "kind": "nina_danger" if close else "warning_weather_danger",
                    "reason_key": reason, "reason_args": args,
                    "official_close_instruction": close,
                    **(protection_evidence(warning, now, elevation=elevation, snapshot=True)
                       if close and signature and warning.provider_domain == "nina_auto_mowas" else {}),
                    "notice": dict(notice),
                    **({"expires": expiry.isoformat()} if expiry else {}),
                })
        result.warning_origins = {
            ident: f"auto:{data.safety_source_key}" for ident in result.warning_ids
        }
        result.warning_components = [
            {**item, "origin": f"auto:{data.safety_source_key}"}
            for item in _assessment_warning_components(result)
        ]
    return result


def _assessment_warning_components(assessment: WarningAssessment) -> list[dict[str, str]]:
    """Retain each distinct CAP identity and origin, even if IDs collide.

    Legacy assessments may only have warning_ids / origins / CAP signatures.
    Preserve their representation without modifying public warning IDs.
    """
    explicit = getattr(assessment, "warning_components", None)
    if explicit:
        values = [dict(item) for item in explicit]
    else:
        values = []
        for ident in sorted(assessment.warning_ids):
            origin = str(assessment.warning_origins.get(ident) or "")
            signatures = assessment.warning_cap_identities.get(ident) or {""}
            for signature in sorted(signatures):
                values.append({"id": str(ident), "origin": origin,
                               "cap": str(signature)})
    # The optional entity differentiates the slots of one manual NINA
    # integration.  Keep the historic 3-field representation for older
    # assessments and automatic CAP messages without a HA entity.
    unique = {
        (str(item.get("id") or ""), str(item.get("origin") or ""),
         str(item.get("cap") or ""), str(item.get("entity") or ""))
        for item in values if item.get("id")
    }
    return [
        {**{"id": ident, "origin": origin, "cap": cap},
         **({"entity": entity} if entity else {})}
        for ident, origin, cap, entity in sorted(unique)
    ]


def _copy_warning_assessment(target: WarningAssessment, source: WarningAssessment) -> None:
    target.weather_caution = source.weather_caution
    target.weather_danger = source.weather_danger
    target.weather_hard_lock = source.weather_hard_lock
    target.weather_reason_key = source.weather_reason_key
    target.weather_reason_args = dict(source.weather_reason_args)
    target.weather_original_reason = source.weather_original_reason
    target.nina_status = source.nina_status
    target.nina_reason_key = source.nina_reason_key
    target.nina_reason_args = dict(source.nina_reason_args)
    target.nina_original_reason = source.nina_original_reason
    target.warning_notice_kind = source.warning_notice_kind
    target.warning_notice_text = source.warning_notice_text
    target.warning_notices = [dict(item) for item in source.warning_notices]
    target.next_transition_at = source.next_transition_at
    target.hard_safety_expires_at = source.hard_safety_expires_at
    target.official_close_instruction = source.official_close_instruction
    target.source_entities = set(source.source_entities)
    target.provider_domain = source.provider_domain
    target.provider_coverage = source.provider_coverage
    target.provider_error = source.provider_error
    target.provider_region_ars = source.provider_region_ars
    target.provider_active_sources = list(source.provider_active_sources)
    target.warning_ids = set(source.warning_ids)
    target.warning_origins = dict(source.warning_origins)
    target.warning_components = _assessment_warning_components(source)
    target.warning_observations = [dict(item) for item in source.warning_observations]
    target.warning_cap_identities = {
        ident: set(signatures) for ident, signatures in source.warning_cap_identities.items()
    }
    target.warning_ambiguous_clear = source.warning_ambiguous_clear
    target.uncertain_alerts = set(source.uncertain_alerts)
    target.source_nina_entity = source.source_nina_entity
    target.source_weather_entity = source.source_weather_entity
    target.hard_safety_evidence_at = source.hard_safety_evidence_at
    target.safety_source_key = source.safety_source_key
    target.provider_availability = dict(source.provider_availability)


def _merge_warning_assessments(
    automatic: WarningAssessment,
    manual: WarningAssessment,
) -> WarningAssessment:
    """Merge auto + manual sources without allowing one clear to cancel another danger."""
    result = WarningAssessment()
    auto_active = automatic.official_close_instruction or automatic.weather_danger or automatic.weather_caution
    manual_active = manual.official_close_instruction or manual.weather_danger or manual.weather_caution
    _copy_warning_assessment(result, manual if manual_active or not auto_active else automatic)
    result.warning_notices = [dict(notice) for assessed in (automatic, manual) for notice in assessed.warning_notices]
    transitions = [item.next_transition_at for item in (automatic, manual) if item.next_transition_at is not None]
    result.next_transition_at = min(transitions) if transitions else None
    expiries = [item.hard_safety_expires_at for item in (automatic, manual)
                if item.official_close_instruction or item.weather_hard_lock]
    result.hard_safety_expires_at = max(expiries) if expiries and all(expiries) else None
    result.source_entities.update(automatic.source_entities)
    result.source_entities.update(manual.source_entities)
    result.nina_details_missing = manual.nina_details_missing
    # A simultaneous all-clear from one provider must not become a *hazard*
    # ID of the other provider. When hard instructions exist, track only their
    # actual warning IDs, not the unrelated cancellation's new message ID.
    active_assessments = [
        item for item in (automatic, manual)
        if item.official_close_instruction or item.weather_hard_lock
    ]
    if active_assessments:
        result.warning_ids = set().union(*(item.warning_ids for item in active_assessments))
        selected_assessments = active_assessments
    else:
        clears = [
            item for item in (automatic, manual)
            if item.warning_notice_kind == "all_clear"
        ]
        result.warning_ids = set().union(*(item.warning_ids for item in clears)) if clears else set()
        selected_assessments = clears
    # A merged hard lock may contain warnings from two *different* input
    # paths. The strongest warning's source_key does not describe the others.
    result.warning_origins = {
        ident: assessed.warning_origins.get(ident, "")
        for assessed in selected_assessments
        for ident in assessed.warning_ids
        if ident in result.warning_ids
    }
    # Neither origins nor CAP identities may be deduplicated by warning ID:
    # a manual and an automatic CAP alert can use the same provider + ID but
    # originate from different authorities and require separate verification.
    result.warning_components = []
    for assessed in selected_assessments:
        result.warning_components.extend(_assessment_warning_components(assessed))
    result.warning_components = _assessment_warning_components(result)
    result.warning_observations = [
        dict(proof) for assessed in selected_assessments
        for proof in assessed.warning_observations
    ]
    result.pending_manual_updates = set(manual.pending_manual_updates)
    result.manual_withdrawals = dict(manual.manual_withdrawals)
    result.retired_cap = set(automatic.retired_cap)
    result.warning_cap_identities = {}
    for assessed in selected_assessments:
        for ident, signatures in assessed.warning_cap_identities.items():
            if ident in result.warning_ids:
                result.warning_cap_identities.setdefault(ident, set()).update(signatures)
    result.warning_ambiguous_clear = (
        automatic.warning_ambiguous_clear or manual.warning_ambiguous_clear
    )
    if all(not item.warning_ambiguous_clear or item.uncertain_alerts for item in (automatic, manual)):
        result.uncertain_alerts = automatic.uncertain_alerts | manual.uncertain_alerts
    result.provider_availability.update(automatic.provider_availability)
    result.provider_availability.update(manual.provider_availability)
    if automatic.provider_domain and manual.provider_domain:
        result.provider_domain = f"{automatic.provider_domain}+{manual.provider_domain}"
    else:
        result.provider_domain = automatic.provider_domain or manual.provider_domain
    result.provider_coverage = automatic.provider_coverage
    result.provider_error = automatic.provider_error

    result.weather_danger = automatic.weather_danger or manual.weather_danger
    result.weather_hard_lock = automatic.weather_hard_lock or manual.weather_hard_lock
    result.weather_caution = (
        (automatic.weather_caution or manual.weather_caution)
        and not result.weather_danger
    )
    if automatic.weather_danger and not manual.weather_danger:
        result.weather_reason_key = automatic.weather_reason_key
        result.weather_reason_args = dict(automatic.weather_reason_args)
        result.weather_original_reason = automatic.weather_original_reason
    elif automatic.weather_caution and not (manual.weather_danger or manual.weather_caution):
        result.weather_reason_key = automatic.weather_reason_key
        result.weather_reason_args = dict(automatic.weather_reason_args)
        result.weather_original_reason = automatic.weather_original_reason

    if automatic.nina_status == "danger" or manual.nina_status == "danger":
        chosen = manual if manual.nina_status == "danger" else automatic
        result.nina_status = "danger"
        result.nina_reason_key = chosen.nina_reason_key
        result.nina_reason_args = dict(chosen.nina_reason_args)
        result.nina_original_reason = chosen.nina_original_reason
        result.official_close_instruction = True
        result.safety_source_key = chosen.safety_source_key
        result.hard_safety_evidence_at = chosen.hard_safety_evidence_at
    elif automatic.nina_status == "caution" or manual.nina_status == "caution":
        chosen = manual if manual.nina_status == "caution" else automatic
        result.nina_status = "caution"
        result.nina_reason_key = chosen.nina_reason_key
        result.nina_reason_args = dict(chosen.nina_reason_args)
        result.nina_original_reason = chosen.nina_original_reason
    else:
        result.nina_status = "none"

    if result.nina_status != "danger" and not result.weather_danger:
        # An actual cancellation takes precedence over purely optional info.
        notice = next(
            (item for item in (manual, automatic) if item.warning_notice_kind == "all_clear"),
            manual if manual.warning_notice_kind else automatic,
        )
        result.warning_notice_kind = notice.warning_notice_kind
        result.warning_notice_text = notice.warning_notice_text
    else:
        result.warning_notice_kind = None
        result.warning_notice_text = None
    return result


def warning_assessment(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> WarningAssessment:
    """Normalize automatic and/or explicitly selected warning providers."""
    mode = warning_mode(entry)
    if mode == WARNING_SOURCE_MANUAL:
        return _manual_warning_assessment(hass, entry)
    automatic = _automatic_warning_assessment(hass, entry)
    if mode == WARNING_SOURCE_AUTO_PLUS_MANUAL:
        return _merge_warning_assessments(
            automatic,
            _manual_warning_assessment(hass, entry),
        )
    return automatic
