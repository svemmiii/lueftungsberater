"""Fetch weather and warnings for the current position."""
from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from functools import partial
from io import BytesIO
import csv
from datetime import datetime, timedelta, timezone, tzinfo
import logging
import lzma
import math
import re
import sqlite3
import zipfile
from typing import Any
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .air_model import FIELDS as AIR_MODEL_FIELDS, MAX_AGE as AIR_MAX_AGE, ModelEvidence, TimedValues
from .cap_geometry import simple_ring
from .const import (
    AUTO_PROVIDER_STALE_MAX_AGE,
    AUTO_WARNING_REFRESH_INTERVAL,
    AUTO_WEATHER_REFRESH_INTERVAL,
    CONF_WARNING_SOURCE,
    CONF_WARNING_SOURCE_MODE,
    CONF_WEATHER,
    CONF_WEATHER_SOURCE_MODE,
    DATA_AUTO_PROVIDER_CACHE,
    DEFAULT_WARNING_SOURCE_MODE,
    DEFAULT_WEATHER_SOURCE_MODE,
    DOMAIN,
    WARNING_SOURCE_AUTO,
    WARNING_SOURCE_AUTO_PLUS_MANUAL,
    WARNING_SOURCE_NONE,
    WEATHER_SOURCE_AUTO,
    WEATHER_SOURCE_MANUAL,
)
from .const import INTEGRATION_VERSION
from .location import EffectiveLocation
from .region_store import KEY as REGION_STORE_KEY, regional_job, request_regions, read_regions
from .warning_regions import geocode_geometry, coordinate_country, nina_geometry
from .warning_policy import aware as _cap_time
from .warning_language import (
    attach_infos as _attach_cap_infos, json_infos as _cap_json_infos, CAPInfo,
    xml_infos as _cap_xml_infos, with_area as _cap_with_area,
    info_area_element as _cap_info_area_element,
    geographic_signature as _cap_geographic_signature,
    shared_mowas_order as _shared_mowas_order, protection_evidence,
)

_LOGGER = logging.getLogger(__name__)

_OPEN_METEO_FORECAST = "https://api.open-meteo.com/v1/forecast"
_OPEN_METEO_DWD = "https://api.open-meteo.com/v1/dwd-icon"
_OPEN_METEO_AIR_QUALITY = "https://air-quality-api.open-meteo.com/v1/air-quality"
_UBA_API_BASE = "https://luftdaten.umweltbundesamt.de/api-proxy"
_UBA_STATIONS = f"{_UBA_API_BASE}/stations/json"
_UBA_COMPONENTS = f"{_UBA_API_BASE}/components/json"
_UBA_AIRQUALITY = f"{_UBA_API_BASE}/airquality/json"
_DWD_STATION_CATALOG = "https://opendata.dwd.de/weather/weather_reports/stationlist_synoptic_germany.csv"
_DWD_MEASUREMENT_INDEX = "https://opendata.dwd.de/weather/weather_reports/poi/"
_DWD_FORECAST_INDEX = "https://opendata.dwd.de/weather/local_forecasts/mos/MOSMIX_L/single_stations/"
_DWD_MEASUREMENT_URL = "https://opendata.dwd.de/weather/weather_reports/poi/{station_id:_<5}-BEOB.csv"
_DWD_FORECAST_URL = "https://opendata.dwd.de/weather/local_forecasts/mos/MOSMIX_L/single_stations/{station_id}/kml/MOSMIX_L_LATEST_{station_id}.kmz"
_NINA_BASE = "https://warnung.bund.de/api31"
_NINA_DISTRICT_GEOMETRIES = "https://warnung.bund.de/assets/json/converted_corona_kreise.json"
_BKG_DISTRICT_WFS = "https://sgx.geodatenzentrum.de/wfs_vg250"
_DWD_STATION_CANDIDATE_LIMIT = 8
_DWD_OBSERVATION_MAX_AGE = timedelta(hours=3)
_UBA_STATION_CANDIDATE_LIMIT = 12
_NWS_ALERTS = "https://api.weather.gov/alerts/active"
_METEOALARM_FEED = "https://feeds.meteoalarm.org/feeds/meteoalarm-legacy-atom-{slug}"
_HTTP_TIMEOUT = aiohttp.ClientTimeout(total=20)
# At most three early retries per outage, shared by every room in one entry.
# Later failures follow the existing fifteen-minute weather refresh cadence.
_FORECAST_RETRY_DELAYS = (
    timedelta(minutes=1), timedelta(minutes=2), timedelta(minutes=5),
)
_FORECAST_CONDITIONS = frozenset({
    "sunny", "partlycloudy", "cloudy", "fog", "rainy", "pouring",
    "snowy-rainy", "snowy", "lightning-rainy", "hail",
})

# Only providers explicitly listed here are treated as supported automatic
# warning providers.  This is intentionally a controlled registry rather than
# guessing arbitrary alert feeds at runtime.
_METEOALARM_COUNTRIES: dict[str, str] = {
    "AD": "andorra",
    "AT": "austria",
    "BE": "belgium",
    "BA": "bosnia-herzegovina",
    "BG": "bulgaria",
    "HR": "croatia",
    "CY": "cyprus",
    "CZ": "czechia",
    "DK": "denmark",
    "EE": "estonia",
    "FI": "finland",
    "FR": "france",
    "GR": "greece",
    "HU": "hungary",
    "IS": "iceland",
    "IE": "ireland",
    "IL": "israel",
    "IT": "italy",
    "LV": "latvia",
    "LT": "lithuania",
    "LU": "luxembourg",
    "MT": "malta",
    "MD": "moldova",
    "ME": "montenegro",
    "NL": "netherlands",
    "MK": "republic-of-north-macedonia",
    "NO": "norway",
    "PL": "poland",
    "PT": "portugal",
    "RO": "romania",
    "RS": "serbia",
    "SK": "slovakia",
    "SI": "slovenia",
    "ES": "spain",
    "SE": "sweden",
    "CH": "switzerland",
    "UA": "ukraine",
    "GB": "united-kingdom",
}

# Compatibility mapping for direct weather-adapter calls. The coordinator
# resolves countries from geographic boundaries before choosing warning feeds.
_TIMEZONE_COUNTRY: dict[str, str] = {
    "Europe/Andorra": "AD", "Europe/Vienna": "AT", "Europe/Brussels": "BE",
    "Europe/Sarajevo": "BA", "Europe/Sofia": "BG", "Europe/Zagreb": "HR",
    "Asia/Nicosia": "CY", "Europe/Prague": "CZ", "Europe/Copenhagen": "DK",
    "Europe/Tallinn": "EE", "Europe/Helsinki": "FI", "Europe/Paris": "FR",
    "Europe/Athens": "GR", "Europe/Budapest": "HU", "Atlantic/Reykjavik": "IS",
    "Europe/Dublin": "IE", "Asia/Jerusalem": "IL", "Europe/Rome": "IT", "Europe/Riga": "LV",
    "Europe/Vilnius": "LT", "Europe/Luxembourg": "LU", "Europe/Malta": "MT",
    "Europe/Chisinau": "MD", "Europe/Podgorica": "ME", "Europe/Amsterdam": "NL",
    "Europe/Skopje": "MK", "Europe/Oslo": "NO", "Europe/Warsaw": "PL",
    "Europe/Lisbon": "PT", "Atlantic/Madeira": "PT", "Atlantic/Azores": "PT",
    "Europe/Bucharest": "RO", "Europe/Belgrade": "RS", "Europe/Bratislava": "SK",
    "Europe/Ljubljana": "SI", "Europe/Madrid": "ES", "Atlantic/Canary": "ES",
    "Europe/Stockholm": "SE", "Europe/Zurich": "CH", "Europe/London": "GB",
    "Europe/Kyiv": "UA", "Europe/Kiev": "UA", "Europe/Uzhgorod": "UA", "Europe/Zaporozhye": "UA",
    "Europe/Mariehamn": "FI", "Africa/Ceuta": "ES",
    "Europe/Berlin": "DE", "Europe/Busingen": "DE",
    "America/New_York": "US", "America/Detroit": "US", "America/Kentucky/Louisville": "US",
    "America/Kentucky/Monticello": "US", "America/Indiana/Indianapolis": "US",
    "America/Indiana/Vincennes": "US", "America/Indiana/Winamac": "US",
    "America/Indiana/Marengo": "US", "America/Indiana/Petersburg": "US",
    "America/Indiana/Vevay": "US", "America/Chicago": "US", "America/Indiana/Knox": "US",
    "America/Menominee": "US", "America/North_Dakota/Center": "US",
    "America/North_Dakota/New_Salem": "US", "America/North_Dakota/Beulah": "US",
    "America/Denver": "US", "America/Boise": "US", "America/Phoenix": "US",
    "America/Los_Angeles": "US", "America/Anchorage": "US", "America/Juneau": "US",
    "America/Sitka": "US", "America/Metlakatla": "US", "America/Yakutat": "US",
    "America/Nome": "US", "America/Adak": "US", "Pacific/Honolulu": "US",
}


@dataclass(frozen=True, slots=True)
class DwdStation:
    """One DWD station with current POI measurement data."""

    station_id: str
    name: str
    latitude: float
    longitude: float
    altitude: float | None = None


@dataclass(frozen=True, slots=True)
class UbaStation:
    """One German UBA/Länder air-quality measurement station."""

    station_id: str
    code: str
    name: str
    latitude: float
    longitude: float


@dataclass(slots=True)
class AutoWeatherData:
    """Normalized coordinate weather from the automatic provider."""

    provider_domain: str
    fetched_at: datetime
    safety_source_key: str = ""
    available: bool = True
    timezone: str | None = None
    country: str | None = None
    temperature: float | None = None
    humidity: float | None = None
    condition: str | None = None
    precipitation: float | None = None
    wind_speed_kmh: float | None = None
    wind_gust_kmh: float | None = None
    hourly_forecast: list[dict[str, Any]] = field(default_factory=list)
    station_id: str | None = None
    station_name: str | None = None
    station_distance_km: float | None = None
    measurement_sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    air_quality_values: dict[str, float] = field(default_factory=dict)
    air_quality_sources: dict[str, str] = field(default_factory=dict)
    air_quality_updated_at: dict[str, datetime] = field(default_factory=dict)
    air_quality_observed_at: dict[str, datetime] = field(default_factory=dict)
    outdoor_co2_ppm: float | None = None
    outdoor_co2_source: str | None = None
    outdoor_co2_updated_at: datetime | None = None
    outdoor_co2_observed_at: datetime | None = None
    model_fallback: dict[str, tuple[Any, dict]] = field(default_factory=dict)
    station_fallback: dict[str, list[tuple[Any, dict]]] = field(default_factory=dict)
    forecast_error: str | None = None
    condition_reserve: str | None = None


@dataclass(slots=True)
class AutoWarningRecord:
    """One location-matched official warning."""

    warning_id: str
    provider_domain: str
    category: str  # civil | weather
    headline: str = ""
    description: str = ""
    instruction: str = ""
    event: str = ""
    severity: str = "unknown"
    msg_type: str = "Alert"
    references: Any = ""
    effective: datetime | None = None
    expires: datetime | None = None
    evidence_at: datetime | None = None  # Last successful observation as active
    issued_at: datetime | None = None  # Original CAP sent date (not fresh evidence)
    sender: str = ""  # Original CAP sender, not the NINA feed/provider name
    onset: datetime | None = None  # Event start, distinct from CAP effective
    event_end: datetime | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    event_codes: dict[str, str] = field(default_factory=dict)
    area_altitude: float | None = None  # CAP feet above mean sea level
    area_ceiling: float | None = None
    area_restriction_unknown: bool = False
    timing_uncertain: bool = False
    language: str = ""
    info_blocks: tuple[Any, ...] = ()
    area_label: str = ""

    @property
    def protection(self):
        return protection_evidence(self)


@dataclass(slots=True)
class AutoWarningData:
    """Result of one automatic warning-provider refresh."""

    provider_domain: str
    fetched_at: datetime
    available: bool
    country: str | None
    safety_source_key: str = ""
    warnings: list[AutoWarningRecord] = field(default_factory=list)
    error: str | None = None
    coverage: str = "weather_only"
    source_availability: dict[str, bool] = field(default_factory=dict)
    region_ars: str | None = None
    active_sources: list[str] = field(default_factory=list)
    # One latest feed and its validated details, never exported or persisted.
    pending_feed: tuple[str, datetime, Any, dict[str, str]] | None = None
    retired: set[tuple[str, str, str, datetime]] = field(default_factory=set)
    feed_outage: bool = False
    unverified_withdrawals: set[tuple[str, str]] = field(default_factory=set)
    # Originals removed from the visible list still serve as evidence for this fetch.
    withdrawn_evidence: tuple[AutoWarningRecord, ...] = field(default=(), repr=False, compare=False)


@dataclass(slots=True)
class AutoProviderState:
    """Per-entry automatic provider cache."""

    location_key: tuple[float, float] | None = None
    weather: AutoWeatherData | None = None
    weather_attempted_at: datetime | None = None
    weather_available: bool = False
    part_data: dict[str, Any] = field(default_factory=dict)
    part_updated_at: dict[str, datetime] = field(default_factory=dict)
    part_attempted_at: dict[str, datetime] = field(default_factory=dict)
    part_errors: dict[str, str] = field(default_factory=dict)
    air_model: ModelEvidence = field(default_factory=ModelEvidence)
    polling_diagnostics: dict[str, Any] = field(default_factory=dict)
    # Forecast evidence has its own lifetime. Current station observations must
    # neither erase it on a partial failure nor renew its successful-fetch time.
    hourly_forecast: list[dict[str, Any]] = field(default_factory=list)
    forecast_updated_at: datetime | None = None
    forecast_attempted_at: datetime | None = None
    forecast_error: str | None = None
    forecast_failures: int = 0
    forecast_retry_at: datetime | None = None
    warning: AutoWarningData | None = None
    warning_attempted_at: datetime | None = None
    nina_unresolved: set[tuple[str, str]] = field(default_factory=set)
    nina_latest: dict[tuple[str, str], tuple[str, AutoWarningRecord]] = field(default_factory=dict)
    nina_cache: dict[str, tuple[datetime, dict[str, Any] | None, Any]] = field(default_factory=dict)
    nina_districts: list[tuple[str, dict[str, Any], tuple[float, float, float, float] | None]] | None = None
    nina_districts_at: datetime | None = None
    nina_region_key: tuple[float, float] | None = None
    nina_region_arses: list[str] = field(default_factory=list)
    nina_region_at: datetime | None = None
    nina_region_source: str | None = None
    meteoalarm_cache: dict[str, tuple[datetime, str, list]] = field(default_factory=dict)
    dwd_station_index: list[DwdStation] | None = None
    dwd_station_index_at: datetime | None = None
    dwd_station: DwdStation | None = None
    uba_station_index: list[UbaStation] | None = None
    uba_station_index_at: datetime | None = None
    uba_components: dict[int, str] | None = None
    uba_components_at: datetime | None = None


def weather_mode(entry: ConfigEntry) -> str:
    configured = entry.data.get(CONF_WEATHER_SOURCE_MODE)
    if configured is None:
        # Pre-v0.11 entries and lightweight unit-test fixtures have no explicit
        # source mode. Preserve their selected weather entity until migration
        # writes the new field instead of silently switching them to Auto.
        return (
            WEATHER_SOURCE_MANUAL
            if str(entry.data.get(CONF_WEATHER) or "").strip()
            else DEFAULT_WEATHER_SOURCE_MODE
        )
    value = str(configured)
    return value if value in {WEATHER_SOURCE_AUTO, WEATHER_SOURCE_MANUAL} else DEFAULT_WEATHER_SOURCE_MODE


def warning_mode(entry: ConfigEntry) -> str:
    configured = entry.data.get(CONF_WARNING_SOURCE_MODE)
    if configured is None:
        # Same compatibility rule for legacy warning selections. Real migrated
        # entries with an existing provider are explicitly upgraded to
        # auto_plus_manual; this branch keeps pre-migration/test callers stable.
        source = str(entry.data.get(CONF_WARNING_SOURCE) or "").strip()
        return (
            "manual"
            if source and source != WARNING_SOURCE_NONE
            else DEFAULT_WARNING_SOURCE_MODE
        )
    value = str(configured)
    return value if value in {WARNING_SOURCE_AUTO, "manual", WARNING_SOURCE_AUTO_PLUS_MANUAL} else DEFAULT_WARNING_SOURCE_MODE


def uses_auto_weather(entry: ConfigEntry) -> bool:
    return weather_mode(entry) == WEATHER_SOURCE_AUTO


def uses_auto_warning(entry: ConfigEntry) -> bool:
    return warning_mode(entry) in {WARNING_SOURCE_AUTO, WARNING_SOURCE_AUTO_PLUS_MANUAL}


def _bucket(hass: HomeAssistant) -> dict[str, AutoProviderState]:
    return hass.data.setdefault(DOMAIN, {}).setdefault(DATA_AUTO_PROVIDER_CACHE, {})


def _state(hass: HomeAssistant, entry: ConfigEntry) -> AutoProviderState:
    bucket = _bucket(hass)
    current = bucket.get(entry.entry_id)
    if isinstance(current, AutoProviderState):
        return current
    current = AutoProviderState()
    bucket[entry.entry_id] = current
    return current


WEATHER_FIELDS = {
    "temperature": "temperature", "humidity": "humidity", "condition": "condition",
    "precipitation": "precipitation", "wind_speed": "wind_speed_kmh", "wind_gust": "wind_gust_kmh",
}


def auto_weather_data(hass: HomeAssistant, entry: ConfigEntry) -> AutoWeatherData | None:
    state = _state(hass, entry)
    data = state.weather
    if data is None:
        return None
    now = dt_util.utcnow()
    changes = {}
    sources = dict(data.measurement_sources)
    for key, attribute in WEATHER_FIELDS.items():
        source = sources.get(key, {})
        fetched = _parse_dt(source.get("fetched_at")) or data.fetched_at
        observed = _parse_dt(source.get("observation_at"))
        if not _fresh(fetched, AUTO_PROVIDER_STALE_MAX_AGE, now) or (
            observed is not None and not _fresh(observed, _DWD_OBSERVATION_MAX_AGE, now)
        ):
            changes[attribute] = None
            sources.pop(key, None)
            alternatives = list(data.station_fallback.get(key, ()))
            if key in data.model_fallback:
                alternatives.append(data.model_fallback[key])
            for value, meta in alternatives:
                measured = _parse_dt(meta.get("observation_at"))
                retrieved = _parse_dt(meta.get("fetched_at")) or data.fetched_at
                if (_fresh(retrieved, AUTO_PROVIDER_STALE_MAX_AGE, now)
                        and (measured is None or _fresh(measured, _DWD_OBSERVATION_MAX_AGE, now))):
                    changes[attribute] = value
                    sources[key] = dict(meta)
                    break
    if changes and data.station_id:
        primary = min((m for m in sources.values() if m.get("provider") == "dwd_station"),
                      key=lambda m: m.get("distance_km", float("inf")), default={})
        changes.update(station_id=primary.get("station_id"), station_name=primary.get("station_name"),
                       station_distance_km=primary.get("distance_km"))
        if not primary:
            changes["provider_domain"] = "dwd_icon" if data.country == "DE" else "open_meteo"
    quality = {kind: value for kind, value in data.air_quality_values.items()
               if _fresh(data.air_quality_updated_at.get(kind, data.fetched_at), timedelta(hours=3), now)
               and (kind not in data.air_quality_observed_at or
                    _fresh(data.air_quality_observed_at[kind], timedelta(hours=3), now))}
    quality_sources = {key: data.air_quality_sources[key] for key in quality if key in data.air_quality_sources}
    quality_observed = {key: data.air_quality_observed_at[key] for key in quality if key in data.air_quality_observed_at}
    quality_fetched = {key: data.air_quality_updated_at[key] for key in quality if key in data.air_quality_updated_at}
    # A station hour can expire between scheduled jobs while a model point is
    # still valid. Select the fallback immediately without another HTTP call.
    for key, item in state.air_model.metrics.items():
        if key != "co2" and key not in quality and item.fresh(now):
            quality[key] = item.value
            quality_sources[key] = "cams_air_quality_model"
            quality_observed[key], quality_fetched[key] = item.observed, item.success
    meta = hass.data.get(DOMAIN, {}).get("cams_run_metadata")
    horizon_expired = (meta is not None and meta.end is not None and data.outdoor_co2_observed_at is not None
                       and data.outdoor_co2_observed_at < meta.end <= now)
    if (horizon_expired or not _fresh(data.outdoor_co2_updated_at or data.fetched_at, timedelta(hours=3), now)
            or data.outdoor_co2_observed_at is not None and not _fresh(data.outdoor_co2_observed_at, timedelta(hours=3), now)):
        changes["outdoor_co2_ppm"] = None
        changes["outdoor_co2_source"] = None
    return replace(data, **changes, measurement_sources=sources, air_quality_values=quality,
                   air_quality_sources=quality_sources, air_quality_observed_at=quality_observed,
                   air_quality_updated_at=quality_fetched, available=bool(sources))


def auto_warning_data(hass: HomeAssistant, entry: ConfigEntry) -> AutoWarningData | None:
    return _state(hass, entry).warning


def auto_weather_available(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    data = auto_weather_data(hass, entry)
    return data is not None and data.available and _state(hass, entry).weather_available


def _complete_forecast(points: list[dict[str, Any]]) -> bool:
    """Require the real fields used by night/weather advice, never assume calm/dry."""
    return bool(points) and all(
        isinstance(item, dict)
        and isinstance(item.get("datetime"), datetime)
        and item["datetime"].tzinfo is not None
        and (temp := _as_float(item.get("temperature"))) is not None and -90 <= temp <= 60
        and (humidity := _as_float(item.get("humidity"))) is not None
        and 0 <= humidity <= 100
        and (wind := _as_float(item.get("wind_speed"))) is not None and 0 <= wind <= 400
        and (gust := _as_float(item.get("wind_gust_speed"))) is not None and 0 <= gust <= 500
        and item.get("condition") in _FORECAST_CONDITIONS
        for item in points
    )


def _usable_forecast(
    points: list[dict[str, Any]], updated: datetime | None, now: datetime,
) -> bool:
    """Require recent evidence and actual, nearby future points; never fill gaps."""
    if not _fresh(updated, AUTO_PROVIDER_STALE_MAX_AGE, now) or not _complete_forecast(points):
        return False
    return any(
        isinstance(item, dict)
        and isinstance(item.get("datetime"), datetime)
        and item["datetime"].tzinfo is not None
        and now < item["datetime"] <= now + timedelta(hours=2)
        and _as_float(item.get("temperature")) is not None
        for item in points
    )


def auto_forecast_data(
    hass: HomeAssistant, entry: ConfigEntry,
) -> tuple[list[dict[str, Any]], datetime | None, str]:
    """Expose bounded forecast evidence independently of current weather."""
    state = _state(hass, entry)
    now = dt_util.utcnow()
    if not _usable_forecast(state.hourly_forecast, state.forecast_updated_at, now):
        return [], state.forecast_updated_at, "unavailable"
    fresh = not state.forecast_error and _fresh(
        state.forecast_updated_at, AUTO_WEATHER_REFRESH_INTERVAL, now
    )
    return [dict(item) for item in state.hourly_forecast], state.forecast_updated_at, "fresh" if fresh else "stale"


def auto_forecast_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Small diagnostic bundle on the existing advisor, never extra entities."""
    state = _state(hass, entry)
    return {
        "last_attempt": state.forecast_attempted_at,
        "error": state.forecast_error,
        "next_retry": state.forecast_retry_at,
    }


def auto_forecast_next_update(hass: HomeAssistant, entry: ConfigEntry) -> datetime | None:
    """One-shot retry or evidence-expiry deadline for the shared coordinator."""
    if not uses_auto_weather(entry):
        return None
    state = _state(hass, entry)
    now = dt_util.utcnow()
    deadlines = []
    if state.forecast_retry_at is not None:
        deadlines.append(max(now, state.forecast_retry_at))
    if state.forecast_updated_at is not None:
        expires = state.forecast_updated_at + AUTO_PROVIDER_STALE_MAX_AGE
        if expires > now:
            deadlines.append(expires)
    future = [
        item["datetime"] for item in state.hourly_forecast
        if isinstance(item.get("datetime"), datetime)
        and item["datetime"].tzinfo is not None and item["datetime"] > now
    ]
    if future:
        deadlines.append(max(future))
    return min(deadlines) if deadlines else None


def _forecast_error_text(error: Any) -> str:
    if isinstance(error, aiohttp.ClientResponseError):
        return f"{type(error).__name__}: HTTP {error.status}"
    if isinstance(error, BaseException):
        return f"{type(error).__name__}: {error}".rstrip(": ")[:240]
    return "empty_or_invalid_forecast"


def _record_forecast_result(
    state: AutoProviderState, points: list[dict[str, Any]],
    updated: datetime, error: str | None, title: str,
) -> None:
    """Keep actual old points on failure without ever extending their lifetime."""
    now = dt_util.utcnow()
    state.forecast_attempted_at = now
    if _usable_forecast(points, updated, now):
        if state.forecast_failures:
            _LOGGER.info("Hourly forecast available again for %s", title)
        state.hourly_forecast = [dict(item) for item in points]
        state.forecast_updated_at = updated
        state.forecast_error = None
        state.forecast_failures = 0
        state.forecast_retry_at = None
        return
    state.forecast_error = error or (
        "incomplete_forecast" if points and not _complete_forecast(points)
        else "empty_or_invalid_forecast"
    )
    state.forecast_failures += 1
    state.forecast_retry_at = (
        now + _FORECAST_RETRY_DELAYS[state.forecast_failures - 1]
        if state.forecast_failures <= len(_FORECAST_RETRY_DELAYS) else None
    )
    if not _usable_forecast(state.hourly_forecast, state.forecast_updated_at, now):
        state.hourly_forecast = []
    log = _LOGGER.warning if state.forecast_failures == 1 else _LOGGER.debug
    log("Hourly forecast refresh failed for %s: %s", title, state.forecast_error)


def _clear_forecast(state: AutoProviderState) -> None:
    state.hourly_forecast = []
    state.forecast_updated_at = None
    state.forecast_attempted_at = None
    state.forecast_error = None
    state.forecast_failures = 0
    state.forecast_retry_at = None


def auto_weather_safety_key(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    state = _state(hass, entry)
    if state.weather is not None and state.weather.safety_source_key:
        return state.weather.safety_source_key
    if state.location_key is None:
        return None
    return f"auto_weather:{state.location_key[0]:.4f}:{state.location_key[1]:.4f}"


def clear_auto_provider_cache(hass: HomeAssistant, entry: ConfigEntry) -> None:
    domain_data = hass.data.get(DOMAIN)
    if not isinstance(domain_data, dict):
        return
    bucket = domain_data.get(DATA_AUTO_PROVIDER_CACHE)
    if isinstance(bucket, dict):
        bucket.pop(entry.entry_id, None)
        if not bucket:
            domain_data.pop(DATA_AUTO_PROVIDER_CACHE, None)


def _location_key(location: EffectiveLocation) -> tuple[float, float]:
    # ~100 m precision is enough to prevent GPS jitter from creating unique
    # provider cache keys while remaining far smaller than warning polygons.
    return (round(float(location.latitude), 3), round(float(location.longitude), 3))


def _safety_location_key(kind: str, location: EffectiveLocation) -> str:
    """Return a provider-independent safety identity for one accepted place.

    Persisted safety must survive Home Assistant/provider restarts at the same
    coordinate, but must never follow a vehicle to another place.  Provider
    names therefore deliberately do not participate in this key.
    """
    return f"auto_{kind}:{location.latitude:.4f}:{location.longitude:.4f}"


def _fresh(stamp: datetime | None, interval: timedelta, now: datetime) -> bool:
    if not isinstance(stamp, datetime):
        return False
    try:
        age = now - stamp
    except TypeError:
        return False
    return timedelta(0) <= age < interval


async def _get_json(
    session: aiohttp.ClientSession,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    from .polling import ScheduledSession
    if isinstance(session, ScheduledSession):
        return await session.fetch("json", url, params=params, headers=headers, timeout=_HTTP_TIMEOUT)
    async with session.get(url, params=params, headers=headers, timeout=_HTTP_TIMEOUT) as response:
        response.raise_for_status()
        return await response.json(content_type=None)


async def _get_text(
    session: aiohttp.ClientSession,
    url: str,
    *,
    headers: dict[str, str] | None = None,
) -> str:
    from .polling import ScheduledSession
    if isinstance(session, ScheduledSession):
        return await session.fetch("text", url, headers=headers, timeout=_HTTP_TIMEOUT)
    async with session.get(url, headers=headers, timeout=_HTTP_TIMEOUT) as response:
        response.raise_for_status()
        return await response.text()


async def _get_bytes(
    session: aiohttp.ClientSession,
    url: str,
    *,
    headers: dict[str, str] | None = None,
) -> bytes:
    from .polling import ScheduledSession
    if isinstance(session, ScheduledSession):
        return await session.fetch("bytes", url, headers=headers, timeout=_HTTP_TIMEOUT)
    async with session.get(url, headers=headers, timeout=_HTTP_TIMEOUT) as response:
        response.raise_for_status()
        return await response.read()


async def _post_json(session, url: str, payload: Any) -> Any:
    from .polling import ScheduledSession
    if isinstance(session, ScheduledSession):
        return await session.fetch("json", url, method="POST", json=payload, timeout=_HTTP_TIMEOUT)
    async with session.post(url, json=payload, timeout=_HTTP_TIMEOUT) as response:
        response.raise_for_status()
        return await response.json(content_type=None)


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _observation_time(value: Any, zone: tzinfo) -> datetime | None:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value, timezone.utc)
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (stamp.replace(tzinfo=zone) if stamp.tzinfo is None else stamp).astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _open_meteo_condition(code: Any) -> str | None:
    try:
        if isinstance(code, bool) or not float(code).is_integer():
            return None
        value = int(float(code))
    except (TypeError, ValueError, OverflowError):
        return None
    if value == 0:
        return "sunny"
    if value == 1:
        return "partlycloudy"
    if value in {2, 3}:
        return "cloudy"
    if value in {45, 48}:
        return "fog"
    if value in {51, 53, 55, 56, 57, 61, 63, 80, 81}:
        return "rainy"
    if value in {65, 82}:
        return "pouring"
    if value in {66, 67}:
        return "snowy-rainy"
    if value in {71, 73, 75, 77, 85, 86}:
        return "snowy"
    if value == 95:
        return "lightning-rainy"
    if value in {96, 99}:
        return "hail"
    return None


async def _async_forecast_timezone(name: Any) -> tzinfo:
    """Resolve provider zones without reading tzdata on the event loop."""
    if isinstance(name, str) and name:
        zone = await dt_util.async_get_time_zone(name)
        if zone is not None:
            return zone
    return timezone.utc


def _normalize_open_meteo_hourly(
    payload: dict[str, Any], *, zone: tzinfo,
) -> list[dict[str, Any]]:
    """Parse timestamps with an already resolved zone; perform no timezone I/O."""
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        return []
    times = hourly.get("time")
    temperatures = hourly.get("temperature_2m")
    if not isinstance(times, list) or not isinstance(temperatures, list):
        return []
    normalized: list[dict[str, Any]] = []
    for index, raw_time in enumerate(times[:36]):
        if index >= len(temperatures):
            break
        temp = _as_float(temperatures[index])
        if temp is None:
            continue
        try:
            stamp = (
                datetime.fromtimestamp(raw_time, timezone.utc)
                if isinstance(raw_time, (int, float)) and not isinstance(raw_time, bool)
                else datetime.fromisoformat(str(raw_time))
            )
        except (ValueError, OverflowError, OSError):
            continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=zone)
        item: dict[str, Any] = {"datetime": stamp, "temperature": temp}
        for source_key, target_key in (
            ("relative_humidity_2m", "humidity"),
            ("precipitation_probability", "precipitation_probability"),
            ("precipitation", "precipitation"),
            ("wind_speed_10m", "wind_speed"),
            ("wind_gusts_10m", "wind_gust_speed"),
        ):
            values = hourly.get(source_key)
            if isinstance(values, list) and index < len(values):
                value = _as_float(values[index])
                if value is not None:
                    item[target_key] = value
        codes = hourly.get("weather_code")
        if isinstance(codes, list) and index < len(codes):
            condition = _open_meteo_condition(codes[index])
            if condition:
                item["condition"] = condition
        normalized.append(item)
    return normalized


_DWD_STATION_LINE = re.compile(
    r"^([^ ]+)\s+([^ ]+)\s+(.+?[^ ])\s+(-?[0-9]+\.[0-9]+)\s+(-?[0-9]+\.[0-9]+)\s+(-?[0-9]+?)\s*$"
)
_DWD_MEASUREMENT_HREF = re.compile(
    r'''href=["']([^"']*?-BEOB\.csv)["']''', re.IGNORECASE
)
_DWD_FORECAST_HREF = re.compile(
    r'''href=["']([^"']+/)["']''', re.IGNORECASE
)


def _dwd_station_id_from_measurement_href(href: str) -> str | None:
    name = href.rsplit("/", 1)[-1]
    match = re.match(r"^(.*?)[_]*-BEOB\.csv$", name, re.IGNORECASE)
    if not match:
        return None
    station_id = match.group(1).strip()
    return station_id or None


def _dwd_catalog_coordinate(value: str, limit: int) -> float:
    """Convert MOSMIX DD.MM (degrees/minutes), preserving negative zero."""
    match = re.fullmatch(r"([+-]?)(\d+)\.(\d{2})", value.strip())
    if match is None:
        raise ValueError("invalid MOSMIX coordinate")
    sign, degrees, minutes = match.groups()
    degree, minute = int(degrees), int(minutes)
    if minute >= 60 or degree > limit or (degree == limit and minute):
        raise ValueError("MOSMIX coordinate out of range")
    return (-1 if sign == "-" else 1) * (degree + minute / 60)


def _parse_dwd_station_index(
    catalog_text: str, measurement_index: str, forecast_index: str | None = None
) -> list[DwdStation]:
    """Index DWD stations with current measurements."""
    measurement_ids = {
        station_id
        for href in _DWD_MEASUREMENT_HREF.findall(measurement_index)
        if (station_id := _dwd_station_id_from_measurement_href(href))
    }

    def coordinate(raw: str, limit: int) -> float:
        value = raw.strip().replace(",", ".")
        # DWD station lists historically use DD.MM where MM are minutes. If
        # more precision is present, treat it as ordinary decimal degrees.
        unsigned = value.lstrip("+-")
        fraction = unsigned.partition(".")[2]
        if len(fraction) == 2:
            return _dwd_catalog_coordinate(value, limit)
        number = float(value)
        if not -limit <= number <= limit:
            raise ValueError("station coordinate out of range")
        return number

    lines = [line for line in catalog_text.splitlines() if line.strip()]
    if lines and ";" in lines[0]:
        reader = csv.DictReader(lines, delimiter=";")
        result: list[DwdStation] = []

        def header_key(value: Any) -> str:
            text = str(value or "").strip().casefold()
            text = (text.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss"))
            return re.sub(r"[^a-z0-9]", "", text)

        for row in reader:
            normalized = {header_key(key): str(value or "").strip() for key, value in row.items()}
            # Current DWD live catalogue (stationlist_synoptic_germany.csv) uses
            # Kennung / Geog_Breite / Geog_Laenge / Stationsname.  Keep the
            # older generic aliases because historical fixtures and mirrors use
            # id/latitude/longitude/name.
            station_id = next((normalized.get(key) for key in (
                "kennung", "id", "stationid", "stationsid"
            ) if normalized.get(key)), None)
            if not station_id or station_id not in measurement_ids:
                continue
            lat_raw = next((normalized.get(key) for key in (
                "geogbreite", "latitude", "lat", "breite", "geobreite"
            ) if normalized.get(key)), None)
            lon_raw = next((normalized.get(key) for key in (
                "geoglaenge", "longitude", "lon", "laenge", "geolaenge"
            ) if normalized.get(key)), None)
            if lat_raw is None or lon_raw is None:
                continue
            try:
                latitude = coordinate(lat_raw, 90)
                longitude = coordinate(lon_raw, 180)
            except (TypeError, ValueError):
                continue
            altitude = None
            altitude_raw = next((normalized.get(key) for key in (
                "stationshoehe", "elevation", "altitude", "hoehe", "height"
            ) if normalized.get(key)), None)
            if altitude_raw is not None:
                altitude = _as_float(altitude_raw.replace(",", "."))
            name = next((normalized.get(key) for key in (
                "stationsname", "name", "stationname"
            ) if normalized.get(key)), None) or station_id
            result.append(DwdStation(
                station_id=station_id,
                name=" ".join(name.split()),
                latitude=latitude,
                longitude=longitude,
                altitude=altitude,
            ))
        if result:
            return result

    # Compatibility fallback for the former whitespace MOSMIX catalogue.
    result: list[DwdStation] = []
    for raw_line in catalog_text.splitlines():
        match = _DWD_STATION_LINE.match(raw_line.strip())
        if not match:
            continue
        station_id, _icao, name, lat, lon, altitude = match.groups()
        if station_id not in measurement_ids:
            continue
        try:
            latitude = _dwd_catalog_coordinate(lat, 90)
            longitude = _dwd_catalog_coordinate(lon, 180)
        except ValueError:
            continue
        result.append(DwdStation(
            station_id=station_id,
            name=" ".join(name.split()),
            latitude=latitude,
            longitude=longitude,
            altitude=float(altitude),
        ))
    return result


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlat = p2 - p1
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    )
    return radius * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1 - a)))


async def _dwd_station_candidates(
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    state: AutoProviderState,
    *,
    limit: int = _DWD_STATION_CANDIDATE_LIMIT,
) -> list[tuple[DwdStation, float]]:
    """Return nearest DWD POI measurement stations in geographic order."""
    now = dt_util.utcnow()
    if state.dwd_station_index is None or not _fresh(
        state.dwd_station_index_at, timedelta(hours=6), now
    ):
        catalog_raw, measurement_raw = await asyncio.gather(
            _get_bytes(session, _DWD_STATION_CATALOG),
            _get_text(session, _DWD_MEASUREMENT_INDEX),
        )
        try:
            catalog_text = catalog_raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            catalog_text = catalog_raw.decode("iso-8859-1")
        stations = _parse_dwd_station_index(catalog_text, measurement_raw)
        if not stations:
            raise ValueError("DWD station index contains no usable stations")
        state.dwd_station_index = stations
        state.dwd_station_index_at = now

    assert state.dwd_station_index is not None
    ordered = sorted(
        (
            (
                station,
                _distance_km(
                    location.latitude,
                    location.longitude,
                    station.latitude,
                    station.longitude,
                ),
            )
            for station in state.dwd_station_index
        ),
        key=lambda item: item[1],
    )
    return ordered[: max(1, limit)]


async def _resolve_dwd_station(
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    state: AutoProviderState,
) -> tuple[DwdStation, float]:
    """Compatibility helper returning the geographically nearest POI station."""
    station, distance = (await _dwd_station_candidates(session, location, state, limit=1))[0]
    state.dwd_station = station
    return station, distance


def _dwd_current_condition(value: Any) -> str | None:
    try:
        number = float(str(value).replace(",", "."))
        if not number.is_integer():
            return None
        code = int(number)
    except (TypeError, ValueError, OverflowError):
        return None
    if code == 1:
        return "sunny"
    if code in {2, 3}:
        return "partlycloudy"
    if code == 4:
        return "cloudy"
    if code in {5, 6}:
        return "fog"
    if code in {7, 8, 18}:
        return "rainy"
    if code in {9, 19}:
        return "pouring"
    if code in {10, 11, 12, 13, 20, 21}:
        return "snowy-rainy"
    if code in {14, 15, 16, 22, 23, 24, 25}:
        return "snowy"
    if code == 17:
        return "ice-pellets"
    if code in {29, 30}:
        return "hail"
    if code == 26:
        return "lightning"
    if code in {27, 28}:
        return "lightning-rainy"
    if code == 31:
        return "windy"
    return None


def _dwd_forecast_condition(value: Any) -> str | None:
    try:
        if isinstance(value, bool) or not float(value).is_integer():
            return None
        code = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    if code == 0:
        return "sunny"
    if code in {1, 2}:
        return "partlycloudy"
    if code == 3:
        return "cloudy"
    if 4 <= code <= 12:
        return "fog"
    if code in {13, 17, 29, 95}:
        return "lightning"
    if code in {
        14, 15, 16, 20, 21, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59,
        60, 61, 62, 63, 80, 81, 82,
    }:
        return "rainy"
    if code in {18, 19}:
        return "windy"
    if code in {22, 70, 71, 72, 73, 74, 75, 85, 86}:
        return "snowy"
    if code in {23, 24, 66, 67, 68, 69, 83, 84}:
        return "snowy-rainy"
    if code in {87, 88, 89, 90, 96, 99}:
        return "hail"
    return None


def _parse_dwd_observation_timestamp(columns: list[str], fields: list[str]) -> datetime | None:
    """Parse the observation time from the leading DWD POI columns."""
    if not fields:
        return None
    # DWD POI reports have historically used a date/time pair or a compact
    # timestamp in the first columns. Accept both and keep UTC as the source
    # time zone used by the reports.
    candidates: list[str] = []
    if len(fields) >= 2:
        candidates.append(f"{fields[0].strip()} {fields[1].strip()}")
    candidates.append(fields[0].strip())
    formats = (
        "%Y%m%d%H%M", "%Y%m%d %H%M", "%Y%m%d %H:%M",
        "%d.%m.%Y %H:%M", "%d.%m.%y %H:%M",
        "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
    )
    for raw in candidates:
        raw = raw.strip()
        if not raw:
            continue
        parsed = _parse_dt(raw)
        if parsed is not None:
            return parsed.astimezone(timezone.utc)
        for fmt in formats:
            try:
                return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                pass
    return None


def _parse_dwd_measurement(data: bytes) -> dict[str, str]:
    """Parse the newest coherent DWD POI observation row.

    The observation timestamp is retained as ``__observation_at`` so callers
    can reject a station whose downloadable file is present but whose actual
    measurement is stale.
    """
    text = data.decode("iso-8859-1", errors="replace")
    rows = [line.strip() for line in text.splitlines() if line.strip()]
    if len(rows) < 4:
        return {}
    columns = [item.strip() for item in rows[0].split(";")]
    weather_keys = {
        "dry_bulb_temperature_at_2_meter_above_ground",
        "relative_humidity",
        "present_weather",
        "mean_wind_speed_during last_10_min_at_10_meters_above_ground",
        "maximum_wind_speed_last_hour",
        "precipitation_amount_last_hour",
    }
    candidates: list[tuple[datetime | None, int, dict[str, str]]] = []
    for ordinal, raw in enumerate(rows[3:]):
        fields = [item.strip() for item in raw.split(";")]
        row: dict[str, str] = {}
        for index in range(2, min(len(columns), len(fields))):
            value = fields[index]
            if value and value != "---":
                row[columns[index]] = value
        if not any(key in row for key in weather_keys):
            continue
        stamp = _parse_dwd_observation_timestamp(columns, fields)
        if stamp is not None:
            row["__observation_at"] = stamp.isoformat()
        candidates.append((stamp, ordinal, row))
    if not candidates:
        return {}
    dated = [item for item in candidates if item[0] is not None]
    if dated:
        return max(dated, key=lambda item: item[0])[2]
    # Unknown legacy format: retain the provider ordering rather than mixing
    # individual fields from several rows.
    return min(candidates, key=lambda item: item[1])[2]




def _dwd_observation_is_fresh(
    measurement: dict[str, str], *, now: datetime | None = None
) -> bool:
    """Return whether a POI row has a plausible, recent observation time.

    A downloadable file is not sufficient evidence that its payload is current.
    Unknown timestamps deliberately fall back to coordinate-based ICON current
    data instead of letting an unverified station value look like a live reading.
    """
    stamp = _parse_dt(measurement.get("__observation_at"))
    if stamp is None or stamp.tzinfo is None:
        return False
    return _fresh(stamp, _DWD_OBSERVATION_MAX_AGE, now or dt_util.utcnow())


def _rh_from_temp_dewpoint(temp_c: float | None, dew_c: float | None) -> float | None:
    if temp_c is None or dew_c is None:
        return None
    try:
        a, b = 17.625, 243.04
        numerator = math.exp((a * dew_c) / (b + dew_c))
        denominator = math.exp((a * temp_c) / (b + temp_c))
        return max(0.0, min(100.0, 100.0 * numerator / denominator))
    except (OverflowError, ZeroDivisionError):
        return None


def _parse_dwd_mosmix(data: bytes) -> list[dict[str, Any]]:
    with zipfile.ZipFile(BytesIO(data)) as archive:
        name = next(
            (item for item in archive.namelist() if item.lower().endswith(".kml")),
            None,
        )
        if not name:
            return []
        root = ET.fromstring(archive.read(name))

    ns_dwd = "https://opendata.dwd.de/weather/lib/pointforecast_dwd_extension_V1_0.xsd"
    times: list[datetime] = []
    for node in root.findall(
        ".//{%s}ProductDefinition/{%s}ForecastTimeSteps/{%s}TimeStep"
        % (ns_dwd, ns_dwd, ns_dwd)
    ):
        if node.text and (stamp := _parse_dt(node.text)) is not None:
            times.append(stamp)

    values: dict[str, list[str]] = {}
    for forecast in root.findall(".//{%s}Forecast" % ns_dwd):
        element_name = forecast.attrib.get("{%s}elementName" % ns_dwd)
        value_node = forecast.find("{%s}value" % ns_dwd)
        if element_name and value_node is not None and value_node.text:
            values[element_name] = value_node.text.split()

    now = dt_util.utcnow().astimezone(timezone.utc)
    result: list[dict[str, Any]] = []
    for index, stamp in enumerate(times):
        stamp_utc = stamp.astimezone(timezone.utc)
        if stamp_utc < now - timedelta(hours=1) or stamp_utc > now + timedelta(hours=36):
            continue

        def number(
            key: str, *, factor: float = 1.0, offset: float = 0.0
        ) -> float | None:
            seq = values.get(key, [])
            if index >= len(seq) or seq[index] == "-":
                return None
            raw = _as_float(seq[index])
            return None if raw is None else raw * factor + offset

        temp = number("TTT", offset=-273.15)
        if temp is None:
            continue
        item: dict[str, Any] = {"datetime": stamp, "temperature": temp}
        dew = number("Td", offset=-273.15)
        humidity = _rh_from_temp_dewpoint(temp, dew)
        if humidity is not None:
            item["humidity"] = humidity
        precip = number("RR1c")
        if precip is not None:
            item["precipitation"] = precip
        probability = number("wwP")
        if probability is not None:
            item["precipitation_probability"] = probability
        wind = number("FF", factor=3.6)
        if wind is not None:
            item["wind_speed"] = wind
        gust = number("FX1", factor=3.6)
        if gust is not None:
            item["wind_gust_speed"] = gust
        ww = number("ww")
        condition = _dwd_forecast_condition(ww) if ww is not None else None
        if condition:
            item["condition"] = condition
        result.append(item)
    return result


def _auto_source(provider: str, **details: Any) -> dict[str, Any]:
    source: dict[str, Any] = {"provider": provider}
    source.update({key: value for key, value in details.items() if value is not None})
    return source



def _uba_pollutant_kind(value: Any) -> str | None:
    """Normalize a UBA component label/code to the integration pollutant key."""
    text = str(value or "").lower()
    text = (
        text.replace("₂", "2")
        .replace("₃", "3")
        .replace("₁", "1")
        .replace("₀", "0")
        .replace(".", "")
        .replace("_", "")
        .replace("-", "")
        .replace(" ", "")
    )
    if "pm25" in text or "particulatematter<25" in text:
        return "pm2_5"
    if "pm10" in text or "particulatematter<10" in text:
        return "pm10"
    if "no2" in text or "nitrogendioxide" in text or "stickstoffdioxid" in text:
        return "no2"
    if text == "o3" or "ozone" in text or "ozon" in text:
        return "o3"
    if "so2" in text or "sulphurdioxide" in text or "sulfurdioxide" in text or "schwefeldioxid" in text:
        return "so2"
    return None


def _parse_uba_stations(payload: Any) -> list[UbaStation]:
    """Parse UBA Air Data v4 station metadata defensively.

    The API's JSON metadata uses compact indexed arrays. Named-object support is
    kept as well so a harmless API representation change does not break Auto.
    """
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, (dict, list)):
        return []
    items = data.values() if isinstance(data, dict) else data
    result: list[UbaStation] = []
    for raw in items:
        station_id = code = name = None
        latitude = longitude = None
        if isinstance(raw, (list, tuple)):
            if len(raw) >= 9:
                station_id = str(raw[0] or "").strip()
                code = str(raw[1] or station_id).strip()
                name = str(raw[2] or code).strip()
                longitude = _as_float(raw[7])
                latitude = _as_float(raw[8])
        elif isinstance(raw, dict):
            station_id = str(raw.get("id") or raw.get("station_id") or raw.get("stationId") or "").strip()
            code = str(raw.get("code") or raw.get("station_code") or station_id).strip()
            name = str(raw.get("name") or raw.get("station_name") or raw.get("city") or code).strip()
            latitude = _as_float(raw.get("latitude") or raw.get("lat"))
            longitude = _as_float(raw.get("longitude") or raw.get("lon") or raw.get("lng"))
        if not station_id or latitude is None or longitude is None:
            continue
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            continue
        result.append(UbaStation(station_id, code or station_id, name or code or station_id, latitude, longitude))
    return result


def _parse_uba_components(payload: Any) -> dict[int, str]:
    """Accept list and ID-indexed UBA component metadata without guessing IDs.

    The API may expose an array of component rows or map component IDs to rows.
    Some versions omit the ID inside an indexed row. Both the indexed object
    and its top-level equivalent are supported; unrelated response metadata is
    never interpreted as a pollutant.
    """
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data", payload)
    if isinstance(data, dict):
        items = data.items()
    elif isinstance(data, list):
        items = enumerate(data)
    else:
        return {}
    result: dict[int, str] = {}
    for key, raw in items:
        component_id: int | None = None
        labels: list[Any] = []
        if isinstance(raw, (list, tuple)) and raw:
            try:
                component_id = int(raw[0])
            except (TypeError, ValueError, OverflowError):
                pass
            labels.extend(raw[1:] if component_id is not None else raw)
        elif isinstance(raw, dict):
            def field(name: str) -> Any:
                return raw.get(name)

            try:
                component_id = int(field("id") or field("component_id") or field("componentId"))
            except (TypeError, ValueError, OverflowError):
                pass
            # Numeric-keyed JSON arrays are sometimes returned as objects.
            if "0" in raw and component_id is None:
                try:
                    component_id = int(raw["0"])
                except (TypeError, ValueError, OverflowError):
                    pass
            labels.extend((field("code"), field("symbol"), field("name"),
                           field("description"), field("short_name")))
            labels.extend(raw[str(index)] for index in range(0, len(raw) + 1)
                          if str(index) in raw)
        else:
            continue
        if component_id is None and isinstance(key, str) and key.isdecimal():
            component_id = int(key)
        if component_id is None or component_id < 0:
            continue
        kind = next((_uba_pollutant_kind(label) for label in labels
                     if _uba_pollutant_kind(label)), None)
        if kind:
            result[component_id] = kind
    return result


def _uba_measurement_tuple(raw: Any) -> tuple[int, float] | None:
    if isinstance(raw, dict):
        values = [raw.get(str(index), raw.get(index)) for index in range(4)]
    elif isinstance(raw, (list, tuple)):
        values = list(raw)
    else:
        return None
    if len(values) < 2:
        return None
    if isinstance(values[0], bool):
        return None
    try:
        component_id = int(values[0])
        if float(values[0]) != component_id:
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    value = _as_float(values[1])
    if value is None or value < 0 or value > 5000:
        return None
    return component_id, value


def _parse_uba_airquality(payload: Any, components: dict[int, str]) -> dict[str, float]:
    """Return the latest hourly physical pollutant values from one UBA station."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return {}
    rows: list[tuple[str, Any]] = []
    for station_rows in data.values():
        if isinstance(station_rows, dict):
            rows.extend((str(stamp), values) for stamp, values in station_rows.items())
    if not rows:
        return {}
    # ISO-like timestamps are lexicographically sortable. The API returns the
    # latest available hourly observation in the requested one/two-day window.
    _stamp, measure_set = max(rows, key=lambda item: item[0])
    if isinstance(measure_set, dict):
        ordered = [measure_set.get(str(index), measure_set.get(index)) for index in range(len(measure_set) + 3)]
    elif isinstance(measure_set, (list, tuple)):
        ordered = list(measure_set)
    else:
        return {}
    result: dict[str, float] = {}
    for raw in ordered[3:]:
        parsed = _uba_measurement_tuple(raw)
        if parsed is None:
            continue
        component_id, value = parsed
        kind = components.get(component_id)
        if kind:
            result[kind] = value
    return result


async def _uba_station_candidates(
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    state: AutoProviderState,
    *,
    limit: int = _UBA_STATION_CANDIDATE_LIMIT,
) -> list[tuple[UbaStation, float]]:
    now = dt_util.utcnow()
    if state.uba_station_index is None or not _fresh(state.uba_station_index_at, timedelta(hours=6), now):
        berlin_zone = await dt_util.async_get_time_zone("Europe/Berlin")
        if berlin_zone is None:
            raise ValueError("Europe/Berlin time zone is unavailable")
        berlin_now = dt_util.utcnow().astimezone(berlin_zone)
        active_date = berlin_now.date().isoformat()
        payload = await _get_json(
            session,
            _UBA_STATIONS,
            params={
                "use": "airquality",
                "lang": "en",
                "index": "id",
                "date_from": active_date,
                "date_to": active_date,
                "time_from": 1,
                "time_to": 24,
            },
        )
        stations = _parse_uba_stations(payload)
        if not stations:
            raise ValueError("UBA station index contains no usable stations")
        state.uba_station_index = stations
        state.uba_station_index_at = now
    assert state.uba_station_index is not None
    ordered = sorted(
        (
            (
                station,
                _distance_km(location.latitude, location.longitude, station.latitude, station.longitude),
            )
            for station in state.uba_station_index
        ),
        key=lambda item: item[1],
    )
    return ordered[: max(1, limit)]


async def _uba_component_index(
    session: aiohttp.ClientSession,
    state: AutoProviderState,
) -> dict[int, str]:
    now = dt_util.utcnow()
    if state.uba_components is None or not _fresh(state.uba_components_at, timedelta(days=7), now):
        payload = await _get_json(
            session,
            _UBA_COMPONENTS,
            params={"lang": "en", "index": "id"},
        )
        components = _parse_uba_components(payload)
        if not components:
            raise ValueError("UBA component index contains no supported pollutants")
        state.uba_components = components
        state.uba_components_at = now
    return dict(state.uba_components)


async def _fetch_uba_air_quality(
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    state: AutoProviderState,
    *, on_progress=None,
) -> tuple[dict[str, float], dict[str, str]]:
    """Use the nearest *measuring* UBA station separately per pollutant."""
    candidates, components = await asyncio.gather(
        _uba_station_candidates(session, location, state),
        _uba_component_index(session, state),
    )
    berlin_zone = await dt_util.async_get_time_zone("Europe/Berlin")
    if berlin_zone is None:
        raise ValueError("Europe/Berlin time zone is unavailable")
    berlin_now = dt_util.utcnow().astimezone(berlin_zone)
    date_from = (berlin_now - timedelta(days=1)).date().isoformat()
    date_to = berlin_now.date().isoformat()
    values = TimedValues()
    sources: dict[str, str] = {}
    distances = {}
    wanted = {"pm2_5", "pm10", "no2", "o3", "so2"}
    # One attempt per station and fetch job. The next regular provider job
    # supplies the retry/backoff boundary; immediate repeats amplify outages.
    attempted_station_codes: set[str] = set()

    async def read_station(station, distance):
        response = await _get_json(session, _UBA_AIRQUALITY, params={
            "date_from": date_from, "date_to": date_to, "time_from": 1,
            "time_to": 24, "station": station.code, "lang": "en",
        })
        station_values = _parse_uba_airquality_fresh(response, components, berlin_zone)
        for kind, value in station_values.items():
            if kind not in wanted or distance >= distances.get(kind, math.inf):
                continue
            values[kind] = value
            distances[kind] = distance
            values.observed_at[kind] = station_values.observed_at[kind]
            values.fetched_at[kind] = dt_util.utcnow()
            sources[kind] = f"uba_station:{station.code}:{station.name}:{distance:.1f}km"
        if station_values and on_progress is not None:
            await on_progress((values, dict(sources)))
        return station_values

    for station, distance in candidates:
        if station.code in attempted_station_codes:
            continue
        attempted_station_codes.add(station.code)
        try:
            await read_station(station, distance)
        except Exception:  # A bad station cannot hide remaining candidates.
            pass
        if wanted.issubset(values):
            break
    # Missing individual pollutants are completed by the existing model path.
    return values, sources


def _parse_uba_airquality_fresh(payload, components, zone):
    """Keep each pollutant's newest usable hour, bounded by its real age."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return {}
    now = dt_util.utcnow()
    rows = []
    for station_rows in data.values():
        if not isinstance(station_rows, dict):
            continue
        for stamp, value in station_rows.items():
            text = str(stamp)
            try:
                # UBA uses 24:00 for the end of a reporting day.
                if " 24:" in text or "T24:" in text:
                    moment = datetime.fromisoformat(text.replace("24:", "00:", 1)) + timedelta(days=1)
                else:
                    moment = datetime.fromisoformat(text)
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=zone)
                age = now - moment
            except (ValueError, TypeError):
                continue
            if timedelta(minutes=-30) <= age < timedelta(hours=3):
                rows.append((moment, value))
    result = TimedValues()
    for moment, value in sorted(rows, key=lambda row: row[0], reverse=True):
        parsed = _parse_uba_airquality({"data": {"station": {moment.isoformat(): value}}}, components)
        for kind, number in parsed.items():
            if kind not in result:
                result[kind] = number
                result.observed_at[kind] = moment.astimezone(timezone.utc)
    return result


_DWD_FIELDS = {
    "dry_bulb_temperature_at_2_meter_above_ground": (-90.0, 60.0),
    "relative_humidity": (0.0, 100.0),
    "mean_wind_speed_during last_10_min_at_10_meters_above_ground": (0.0, 400.0),
    "maximum_wind_speed_last_hour": (0.0, 500.0),
    "precipitation_amount_last_hour": (0.0, 1000.0),
}


def _valid_dwd_measurement(raw: bytes) -> dict[str, str]:
    measurement = _parse_dwd_measurement(raw)
    if not _dwd_observation_is_fresh(measurement, now=dt_util.utcnow()):
        return {}
    for key, (lower, upper) in _DWD_FIELDS.items():
        value = _as_float(str(measurement.get(key, "")).replace(",", "."))
        if value is None or not lower <= value <= upper:
            measurement.pop(key, None)
    if not _dwd_current_condition(measurement.get("present_weather")):
        measurement.pop("present_weather", None)
    return measurement


async def _fetch_dwd_observations(session, location, state, *, on_progress=None):
    """Request reserves only while a required field is still missing."""
    candidates = await _dwd_station_candidates(session, location, state)
    observations = []
    attempted_station_ids: set[str] = set()
    missing = set(_DWD_FIELDS) | {"present_weather"}

    async def read_station(station, distance):
        raw = await _get_bytes(session, _DWD_MEASUREMENT_URL.format(station_id=station.station_id))
        measurement = _valid_dwd_measurement(raw)
        if not (set(measurement) & (set(_DWD_FIELDS) | {"present_weather"})):
            return False
        observations.append((station, distance, measurement))
        missing.difference_update(measurement)
        if on_progress is not None:
            await on_progress((candidates, sorted(observations, key=lambda row: row[1])))
        return True

    for station, distance in candidates:
        if station.station_id in attempted_station_ids:
            continue
        attempted_station_ids.add(station.station_id)
        try:
            await read_station(station, distance)
        except Exception:
            # Keep trying suitable reserves; the next provider job can retry
            # failed stations without doubling requests in this one.
            pass
        if not missing:
            break
    observations.sort(key=lambda row: row[1])
    return candidates, observations


async def _fetch_coordinate_air_quality(
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    keys=tuple(AIR_MODEL_FIELDS),
) -> tuple[dict[str, float], dict[str, str], float | None]:
    """Validate only the requested fields, with their actual model time."""
    payload = await _get_json(session, _OPEN_METEO_AIR_QUALITY, params={
        "latitude": location.latitude, "longitude": location.longitude,
        "current": ",".join(AIR_MODEL_FIELDS[k][0] for k in keys),
        "timezone": "auto", "domains": "auto", "timeformat": "unixtime",
    })
    values, sources, co2 = TimedValues(), {}, None
    current = payload.get("current") if isinstance(payload, dict) else None
    if not isinstance(current, dict):
        values.status = dict.fromkeys(keys, "invalid")
        return values, sources, co2
    now = dt_util.utcnow()
    observed = _observation_time(current.get("time"), await _async_forecast_timezone(payload.get("timezone")))
    for key in keys:
        name, low, high = AIR_MODEL_FIELDS[key]
        raw = current.get(name)
        number = _as_float(raw)
        if raw is None:
            status = "missing"
        elif number is None or not low <= number <= high or observed is None or observed > now:
            status = "invalid"
        elif now - observed >= AIR_MAX_AGE:
            status = "stale"
        else:
            status = "fresh"
            stamp_key = "_co2" if key == "co2" else key
            values.observed_at[stamp_key] = observed
            values.fetched_at[stamp_key] = now
            if key == "co2":
                co2 = number
            else:
                values[key] = number
                sources[key] = "cams_air_quality_model"
        values.status[key] = status
    return values, sources, co2


async def _fetch_dwd_station_weather(
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    state: AutoProviderState,
) -> AutoWeatherData:
    forecast_task = _get_json(
        session,
        _OPEN_METEO_DWD,
        params={
            "latitude": location.latitude,
            "longitude": location.longitude,
            "current": ",".join((
                "temperature_2m", "relative_humidity_2m", "precipitation",
                "weather_code", "wind_speed_10m", "wind_gusts_10m",
            )),
            "hourly": ",".join((
                "temperature_2m", "relative_humidity_2m",
                "precipitation_probability", "precipitation", "weather_code",
                "wind_speed_10m", "wind_gusts_10m",
            )),
            "forecast_hours": 36,
            "timezone": "auto",
            "timeformat": "unixtime",
            "wind_speed_unit": "kmh",
            **({"elevation": location.elevation} if location.elevation is not None else {}),
        },
    )
    aq_task = _fetch_coordinate_air_quality(session, replace(location, country="DE"))
    uba_task = _fetch_uba_air_quality(session, replace(location, country="DE"), state)
    results = await asyncio.gather(
        forecast_task, aq_task, uba_task,
        _fetch_dwd_observations(session, location, state), return_exceptions=True,
    )
    candidates, observations = results[3] if isinstance(results[3], tuple) else ([], [])
    forecast_payload = results[0] if isinstance(results[0], dict) else {}
    aq_result = results[1] if isinstance(results[1], tuple) else ({}, {}, None)
    uba_result = results[2] if isinstance(results[2], tuple) else ({}, {})
    return await _compose_weather(location, state, candidates, observations,
        forecast_payload, aq_result, uba_result, _forecast_error_text(results[0]))


async def _compose_weather(location, state, candidates, observations,
                           forecast_payload, aq_result, uba_result, forecast_error=None):
    model_air_quality_values, model_air_quality_sources, outdoor_co2 = aq_result
    uba_air_quality_values, uba_air_quality_sources = uba_result
    # Physical UBA/Länder measurements win per pollutant. CAMS remains the
    # coordinate-specific map/model fallback for pollutants that no nearby
    # measuring station among the candidates currently supplies.
    now = dt_util.utcnow()
    air_quality_values, air_quality_sources, quality_observed, quality_fetched = {}, {}, {}, {}
    for values, sources in ((model_air_quality_values, model_air_quality_sources),
                            (uba_air_quality_values, uba_air_quality_sources)):
        for key, value in values.items():
            observed = getattr(values, "observed_at", {}).get(key)
            fetched = getattr(values, "fetched_at", {}).get(key)
            if ((observed is not None and not _fresh(observed, AIR_MAX_AGE, now))
                    or (fetched is not None and not _fresh(fetched, AIR_MAX_AGE, now))):
                continue
            air_quality_values[key] = value
            air_quality_sources[key] = sources[key]
            if observed:
                quality_observed[key] = observed
            if fetched:
                quality_fetched[key] = fetched

    forecast_zone = await _async_forecast_timezone(forecast_payload.get("timezone"))
    forecast = _normalize_open_meteo_hourly(forecast_payload, zone=forecast_zone)
    current = forecast_payload.get("current") if isinstance(forecast_payload, dict) else None
    if not isinstance(current, dict):
        current = {}

    # Discard stale individual station rows before choosing the model fallback.
    observations = [item for item in observations if _fresh(
        _parse_dt(item[2].get("__observation_at")), _DWD_OBSERVATION_MAX_AGE, now
    )]

    measurement_sources: dict[str, dict[str, Any]] = {}
    station_fallback: dict[str, list[tuple[Any, dict]]] = {}

    def station_reading(field, column):
        # Keep the original ranking independently per metric. An observation
        # can expire between jobs while another already loaded row is fresh.
        selected = None
        for station, distance, measurement in observations:
            raw = measurement.get(column)
            if raw is None:
                continue
            if column == "present_weather":
                value = _dwd_current_condition(raw)
            else:
                value = _as_float(str(raw).replace(",", "."))
                lower, upper = _DWD_FIELDS[column]
                if value is None or not lower <= value <= upper:
                    continue
            if value is None:
                continue
            source = _auto_source(
                "dwd_station", station_id=station.station_id, station_name=station.name,
                distance_km=round(distance, 3), observation_at=measurement.get("__observation_at"),
            )
            if selected is None:
                selected = value
                measurement_sources[field] = source
            else:
                station_fallback.setdefault(field, []).append((value, source))
        return selected

    temperature = station_reading("temperature", "dry_bulb_temperature_at_2_meter_above_ground")
    humidity = station_reading("humidity", "relative_humidity")
    wind = station_reading("wind_speed", "mean_wind_speed_during last_10_min_at_10_meters_above_ground")
    gust = station_reading("wind_gust", "maximum_wind_speed_last_hour")
    precipitation = station_reading("precipitation", "precipitation_amount_last_hour")
    condition = station_reading("condition", "present_weather")

    model_provider = "dwd_icon" if location.country == "DE" else "open_meteo"
    model_observed = _observation_time(current.get("time"), forecast_zone)
    if current.get("time") is not None and not _fresh(model_observed, _DWD_OBSERVATION_MAX_AGE, now):
        current = {}
    current_limits = {"temperature_2m": (-90, 60), "relative_humidity_2m": (0, 100),
        "wind_speed_10m": (0, 400), "wind_gusts_10m": (0, 500), "precipitation": (0, 1000)}
    current = dict(current)
    for key, (lower, upper) in current_limits.items():
        number = _as_float(current.get(key))
        if number is None or not lower <= number <= upper:
            current.pop(key, None)
    model_source = _auto_source(model_provider, location="coordinate",
        **({"observation_at": model_observed.isoformat()} if model_observed else {}))
    if temperature is None:
        temperature = _as_float(current.get("temperature_2m"))
        if temperature is not None:
            measurement_sources["temperature"] = model_source
    if humidity is None:
        humidity = _as_float(current.get("relative_humidity_2m"))
        if humidity is not None:
            measurement_sources["humidity"] = model_source
    if condition is None:
        condition = _open_meteo_condition(current.get("weather_code"))
        if condition:
            measurement_sources["condition"] = model_source
    if wind is None:
        wind = _as_float(current.get("wind_speed_10m"))
        if wind is not None:
            measurement_sources["wind_speed"] = model_source
    if gust is None:
        gust = _as_float(current.get("wind_gusts_10m"))
        if gust is not None:
            measurement_sources["wind_gust"] = model_source
    if precipitation is None:
        precipitation = _as_float(current.get("precipitation"))
        if precipitation is not None:
            measurement_sources["precipitation"] = model_source
    # Primary station metadata follows the nearest physical station that
    # actually contributed a value.  This is diagnostic only; every field keeps
    # its own source metadata above.
    contributing_ids = {
        str(source.get("station_id"))
        for source in measurement_sources.values()
        if source.get("provider") == "dwd_station" and source.get("station_id")
    }
    primary: tuple[DwdStation, float] | None = next(
        ((station, distance) for station, distance in candidates if station.station_id in contributing_ids),
        None,
    )
    if primary is not None:
        state.dwd_station = primary[0]

    return AutoWeatherData(
        provider_domain="dwd_station+dwd_icon" if primary is not None else model_provider,
        fetched_at=dt_util.utcnow(),
        available=bool(measurement_sources),
        safety_source_key=_safety_location_key("weather", location),
        timezone=str(forecast_payload.get("timezone") or "Europe/Berlin") if isinstance(forecast_payload, dict) else "Europe/Berlin",
        country=location.country,
        temperature=temperature,
        humidity=humidity,
        condition=condition,
        precipitation=precipitation,
        wind_speed_kmh=wind,
        wind_gust_kmh=gust,
        hourly_forecast=forecast,
        station_id=primary[0].station_id if primary else None,
        station_name=primary[0].name if primary else None,
        station_distance_km=primary[1] if primary else None,
        model_fallback={key: (value, dict(model_source)) for key, value in {
            "temperature": _as_float(current.get("temperature_2m")),
            "humidity": _as_float(current.get("relative_humidity_2m")),
            "wind_speed": _as_float(current.get("wind_speed_10m")),
            "wind_gust": _as_float(current.get("wind_gusts_10m")),
            "precipitation": _as_float(current.get("precipitation")),
            "condition": _open_meteo_condition(current.get("weather_code")),
        }.items() if value is not None},
        station_fallback=station_fallback,
        measurement_sources=measurement_sources,
        air_quality_values=air_quality_values,
        air_quality_sources=air_quality_sources,
        air_quality_observed_at=quality_observed,
        air_quality_updated_at=quality_fetched,
        outdoor_co2_updated_at=getattr(model_air_quality_values, "fetched_at", {}).get("_co2"),
        outdoor_co2_ppm=outdoor_co2,
        outdoor_co2_source="cams_air_quality_model" if outdoor_co2 is not None else None,
        outdoor_co2_observed_at=getattr(model_air_quality_values, "observed_at", {}).get("_co2"),
        forecast_error=(
            forecast_error if not forecast else None
        ),
    )


async def _fetch_auto_weather(
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    country_hint: str | None,
    state: AutoProviderState | None = None,
) -> AutoWeatherData:
    country = str(country_hint or "").upper() or None
    if country == "DE" and state is not None:
        try:
            return await _fetch_dwd_station_weather(session, location, state)
        except Exception as exc:  # noqa: BLE001 - DWD station service has a safe fallback
            _LOGGER.debug("DWD station weather unavailable; using ICON fallback: %s", exc)

    endpoint = _OPEN_METEO_DWD if country == "DE" else _OPEN_METEO_FORECAST
    provider = "dwd_icon" if country == "DE" else "open_meteo"
    params: dict[str, Any] = {
        "latitude": location.latitude,
        "longitude": location.longitude,
        "current": ",".join((
            "temperature_2m", "relative_humidity_2m", "precipitation", "rain",
            "showers", "weather_code", "wind_speed_10m", "wind_gusts_10m",
        )),
        "hourly": ",".join((
            "temperature_2m", "relative_humidity_2m", "precipitation_probability",
            "precipitation", "weather_code", "wind_speed_10m", "wind_gusts_10m",
        )),
        "forecast_hours": 36,
        "timezone": "auto",
        "timeformat": "unixtime",
        "wind_speed_unit": "kmh",
    }
    if location.elevation is not None:
        params["elevation"] = location.elevation
    payload = await _get_json(session, endpoint, params=params)
    if not isinstance(payload, dict):
        raise ValueError("automatic weather provider returned a non-object response")

    timezone_name = str(payload.get("timezone") or "") or None
    resolved_country = country or _TIMEZONE_COUNTRY.get(str(timezone_name or ""))

    # For mobile locations use the coordinate timezone to select DWD ICON in
    # Germany immediately, independently of the home installation's country.
    if country is None and resolved_country == "DE":
        if state is not None:
            try:
                return await _fetch_dwd_station_weather(session, location, state)
            except Exception as exc:  # noqa: BLE001 - fall back to the DWD ICON coordinate model
                _LOGGER.debug("DWD station weather unavailable for mobile location; using ICON fallback: %s", exc)
        if endpoint != _OPEN_METEO_DWD:
            payload = await _get_json(session, _OPEN_METEO_DWD, params=params)
            if not isinstance(payload, dict):
                raise ValueError("DWD automatic weather provider returned a non-object response")
            provider = "dwd_icon"
            timezone_name = str(payload.get("timezone") or timezone_name or "") or None
            resolved_country = "DE"

    current = payload.get("current")
    if not isinstance(current, dict):
        current = {}
    rain_values = [
        value for value in (
            _as_float(current.get("rain")),
            _as_float(current.get("showers")),
        )
        if value is not None
    ]
    precipitation = _as_float(current.get("precipitation"))
    if precipitation is None and len(rain_values) == 2:
        precipitation = sum(rain_values)
    try:
        air_quality_values, air_quality_sources, outdoor_co2 = await _fetch_coordinate_air_quality(
            session, replace(location, country=resolved_country)
        )
    except Exception as exc:  # noqa: BLE001 - air quality is an optional fallback
        _LOGGER.debug("Coordinate air-quality fallback unavailable: %s", exc)
        air_quality_values, air_quality_sources, outdoor_co2 = {}, {}, None
    model_source = _auto_source(provider, location="coordinate")
    measurement_sources = {
        key: model_source
        for key, value in {
            "temperature": _as_float(current.get("temperature_2m")),
            "humidity": _as_float(current.get("relative_humidity_2m")),
            "condition": _open_meteo_condition(current.get("weather_code")),
            "precipitation": precipitation,
            "wind_speed": _as_float(current.get("wind_speed_10m")),
            "wind_gust": _as_float(current.get("wind_gusts_10m")),
        }.items()
        if value is not None
    }
    return AutoWeatherData(
        provider_domain=provider,
        fetched_at=dt_util.utcnow(),
        available=bool(measurement_sources),
        safety_source_key=_safety_location_key("weather", location),
        timezone=timezone_name,
        country=resolved_country,
        temperature=_as_float(current.get("temperature_2m")),
        humidity=_as_float(current.get("relative_humidity_2m")),
        condition=_open_meteo_condition(current.get("weather_code")),
        precipitation=precipitation,
        wind_speed_kmh=_as_float(current.get("wind_speed_10m")),
        wind_gust_kmh=_as_float(current.get("wind_gusts_10m")),
        hourly_forecast=_normalize_open_meteo_hourly(
            payload, zone=await _async_forecast_timezone(payload.get("timezone")),
        ),
        measurement_sources=measurement_sources,
        air_quality_values=air_quality_values,
        air_quality_sources=air_quality_sources,
        air_quality_observed_at=dict(getattr(air_quality_values, "observed_at", {})),
        air_quality_updated_at=dict(getattr(air_quality_values, "fetched_at", {})),
        outdoor_co2_updated_at=getattr(air_quality_values, "fetched_at", {}).get("_co2"),
        outdoor_co2_observed_at=getattr(air_quality_values, "observed_at", {}).get("_co2"),
        outdoor_co2_ppm=outdoor_co2,
        outdoor_co2_source="cams_air_quality_model" if outdoor_co2 is not None else None,
    )


async def _retry_hourly_forecast(
    session: aiohttp.ClientSession, location: EffectiveLocation,
    country: str | None, state: AutoProviderState, title: str,
) -> None:
    """Retry only the failed forecast, without refreshing station measurements."""
    # Clear before yielding: simultaneous timer/source callbacks cannot launch
    # the same retry twice. The outside coordinator also serializes refreshes.
    state.forecast_retry_at = None
    original_location = state.location_key
    try:
        payload = await _get_json(
            session, _OPEN_METEO_DWD if country == "DE" else _OPEN_METEO_FORECAST,
            params={
                "latitude": location.latitude,
                "longitude": location.longitude,
                "hourly": ",".join((
                    "temperature_2m", "relative_humidity_2m",
                    "precipitation_probability", "precipitation", "weather_code",
                    "wind_speed_10m", "wind_gusts_10m",
                )),
                "forecast_hours": 36, "timezone": "auto", "timeformat": "unixtime",
                "wind_speed_unit": "kmh",
                **({"elevation": location.elevation} if location.elevation is not None else {}),
            },
        )
        points = []
        if isinstance(payload, dict):
            forecast_zone = await _async_forecast_timezone(payload.get("timezone"))
            points = _normalize_open_meteo_hourly(payload, zone=forecast_zone)
    except Exception as exc:  # noqa: BLE001 - optional forecast must not break live advice
        if state.location_key == original_location:
            _record_forecast_result(state, [], dt_util.utcnow(), _forecast_error_text(exc), title)
    else:
        if state.location_key == original_location:
            _record_forecast_result(state, points, dt_util.utcnow(), None, title)


def _point_in_ring(lat: float, lon: float, ring: list[Any], *, geojson: bool) -> bool:
    points: list[tuple[float, float]] = []
    for point in ring:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            continue
        try:
            if geojson:
                px, py = float(point[0]), float(point[1])  # lon, lat
            else:
                py, px = float(point[0]), float(point[1])  # lat, lon (CAP)
        except (TypeError, ValueError):
            continue
        points.append((px, py))
    if len(points) < 3:
        return False
    inside = False
    j = len(points) - 1
    for i, (xi, yi) in enumerate(points):
        xj, yj = points[j]
        # Treat an exact border point as covered. This is conservative for a
        # safety warning and removes the old ray-casting ambiguity at district
        # or warning-polygon borders.
        cross = (lon - xi) * (yj - yi) - (lat - yi) * (xj - xi)
        if abs(cross) <= 1e-10 and min(xi, xj) - 1e-10 <= lon <= max(xi, xj) + 1e-10 and min(yi, yj) - 1e-10 <= lat <= max(yi, yj) + 1e-10:
            return True
        intersects = ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def _point_in_polygon(lat: float, lon: float, rings: Any, *, geojson: bool) -> bool:
    if not isinstance(rings, list) or not rings:
        return False
    if not _point_in_ring(lat, lon, rings[0], geojson=geojson):
        return False
    return not any(
        _point_in_ring(lat, lon, hole, geojson=geojson)
        for hole in rings[1:]
        if isinstance(hole, list)
    )


def _nina_contains(obj, lat, lon):
    """Distinguish malformed areas from proven non-coverage, in the executor."""
    if not isinstance(obj, dict):
        return None
    kind = obj.get("type")
    if kind == "Feature":
        return _nina_contains(obj.get("geometry"), lat, lon)
    if kind in {"FeatureCollection", "GeometryCollection", "MultiPolygon"}:
        items = obj.get({"FeatureCollection": "features", "GeometryCollection": "geometries",
                         "MultiPolygon": "coordinates"}[kind])
        if not isinstance(items, list) or not items:
            return None
        uncertain = False
        for item in items:
            if kind == "MultiPolygon":
                item = {"type": "Polygon", "coordinates": item}
            result = _nina_contains(item, lat, lon)
            if result is True:
                return True
            uncertain |= result is None
        return None if uncertain else False
    rings = obj.get("coordinates")
    if kind != "Polygon" or not isinstance(rings, list) or not rings:
        return None
    checked = []
    for ring in rings:
        if not isinstance(ring, list):
            return None
        points = []
        for point in ring:
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                return None
            x, y = point[:2]
            if (type(x) not in (int, float) or type(y) not in (int, float)
                    or not -180 <= x <= 180 or not -90 <= y <= 90):
                return None
            if not points or points[-1] != (x, y):
                points.append((x, y))
        if not simple_ring(points):
            return None
        if checked:
            from .cap_geometry import rings_intersect
            x, y = points[0]
            if not _point_in_ring(y, x, checked[0], geojson=True):
                return None
            for i, other in enumerate(checked):
                if rings_intersect(other, points):
                    return None
                if i and (_point_in_ring(y, x, other, geojson=True) or
                          _point_in_ring(other[0][1], other[0][0], points, geojson=True)):
                    return None
        checked.append(points)
    return _geojson_contains_point(obj, lat, lon)


def _geojson_contains_point(obj: Any, lat: float, lon: float) -> bool:
    if not isinstance(obj, dict):
        return False
    kind = str(obj.get("type") or "")
    if kind == "Feature":
        return _geojson_contains_point(obj.get("geometry"), lat, lon)
    if kind == "FeatureCollection":
        return any(_geojson_contains_point(item, lat, lon) for item in obj.get("features", []))
    if kind == "GeometryCollection":
        return any(_geojson_contains_point(item, lat, lon) for item in obj.get("geometries", []))
    coords = obj.get("coordinates")
    if kind == "Polygon":
        return _point_in_polygon(lat, lon, coords, geojson=True)
    if kind == "MultiPolygon" and isinstance(coords, list):
        return any(_point_in_polygon(lat, lon, polygon, geojson=True) for polygon in coords)
    return False


def _iter_warning_texts(payload: Any) -> list[dict[str, Any]]:
    """Return CAP-like info blocks from nested NINA detail JSON."""
    found: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        info = payload.get("info")
        if isinstance(info, list):
            found.extend(item for item in info if isinstance(item, dict))
        elif isinstance(info, dict):
            found.append(info)
        for value in payload.values():
            if isinstance(value, (dict, list)):
                found.extend(_iter_warning_texts(value))
    elif isinstance(payload, list):
        for value in payload:
            if isinstance(value, (dict, list)):
                found.extend(_iter_warning_texts(value))
    # Keep order but deduplicate objects repeated through wrapper structures.
    unique: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in found:
        marker = id(item)
        if marker not in seen:
            seen.add(marker)
            unique.append(item)
    return unique


def _pick_info(payload: dict[str, Any]) -> dict[str, Any]:
    infos = _iter_warning_texts(payload)
    if not infos:
        return payload
    for info in infos:
        language = str(info.get("language") or "").lower()
        if language.startswith("de"):
            return info
    return infos[0]



def _geometry_bbox(obj: Any) -> tuple[float, float, float, float] | None:
    """Return west/south/east/north bounds for GeoJSON-like geometry."""
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("bbox"), list) and len(obj["bbox"]) >= 4:
        try:
            west, south, east, north = map(float, obj["bbox"][:4])
            return west, south, east, north
        except (TypeError, ValueError):
            pass
    values: list[tuple[float, float]] = []

    def visit(value: Any) -> None:
        if isinstance(value, (list, tuple)):
            if len(value) >= 2 and all(isinstance(item, (int, float)) for item in value[:2]):
                values.append((float(value[0]), float(value[1])))
                return
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if "coordinates" in value:
                visit(value["coordinates"])
            for key in ("geometry", "geometries", "features"):
                if key in value:
                    visit(value[key])

    visit(obj)
    if not values:
        return None
    xs = [item[0] for item in values]
    ys = [item[1] for item in values]
    return min(xs), min(ys), max(xs), max(ys)


def _nina_district_ars(value: Any) -> str | None:
    digits = "".join(char for char in str(value or "") if char.isdigit())
    if len(digits) < 5:
        return None
    # NINA dashboard data is published at district/county level.  A district
    # Regionalschluessel is represented by its first five digits plus 7 zeros.
    return f"{digits[:5]}0000000"


def _parse_nina_district_geometries(
    payload: Any,
) -> list[tuple[str, dict[str, Any], tuple[float, float, float, float] | None]]:
    """Parse the BBK district geometry snapshot defensively.

    The BBK asset is not part of the stable warning schema, so accept the
    common FeatureCollection/list wrappers and several historical property
    spellings.  If the format changes, callers safely fall back to the
    nationwide source lists rather than guessing a region.
    """
    if isinstance(payload, dict) and isinstance(payload.get("features"), list):
        features = payload["features"]
    elif isinstance(payload, list):
        features = payload
    elif isinstance(payload, dict) and isinstance(payload.get("data"), list):
        features = payload["data"]
    else:
        return []

    result: list[tuple[str, dict[str, Any], tuple[float, float, float, float] | None]] = []
    for item in features:
        if not isinstance(item, dict):
            continue
        properties = item.get("properties") if isinstance(item.get("properties"), dict) else item
        code = None
        for key in ("ars", "ARS", "rs", "RS", "ags", "AGS", "regionalschluessel", "Regionalschluessel", "id"):
            if key in properties:
                code = _nina_district_ars(properties.get(key))
                if code:
                    break
        if code is None:
            code = _nina_district_ars(item.get("id"))
        geometry = item.get("geometry")
        if code is None or not isinstance(geometry, dict):
            continue
        result.append((code, geometry, _geometry_bbox(geometry)))
    return result


def _nina_bkg_matches(payload, location) -> set[str]:
    """Check BKG geometries on an executor thread."""
    features = payload.get("features") if isinstance(payload, dict) else None
    matches: set[str] = set()
    if isinstance(features, list):
        for item in features:
            if not isinstance(item, dict):
                continue
            props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
            code = None
            for prop in ("ars", "ARS", "rs", "RS", "ags", "AGS"):
                if props.get(prop) is not None:
                    code = _nina_district_ars(props.get(prop))
                    if code:
                        break
            geometry = item.get("geometry")
            if code and isinstance(geometry, dict) and _geojson_contains_point(
                geometry, location.latitude, location.longitude
            ):
                matches.add(code)
    return matches


def _nina_district_matches(districts, location) -> list[str]:
    matches: set[str] = set()
    for ars, geometry, bbox in districts:
        if bbox is not None:
            west, south, east, north = bbox
            if not (west <= location.longitude <= east and south <= location.latitude <= north):
                continue
        if _geojson_contains_point(geometry, location.latitude, location.longitude):
            matches.add(ars)
    return sorted(matches)


async def _resolve_nina_region_arses(
    hass: HomeAssistant,
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    state: AutoProviderState,
) -> list[str]:
    """Resolve the current coordinate to current BKG district ARS values.

    BKG's official VG250 WFS is the primary source. The older BBK Corona
    geometry remains only a compatibility fallback. Multiple districts are
    retained for an exact boundary point; final NINA warning GeoJSON still has
    to contain the actual coordinate.
    """
    now = dt_util.utcnow()
    key = (location.latitude, location.longitude)  # District edges can cross a rounded cell.
    if (
        state.nina_region_key == key
        and state.nina_region_arses
        and _fresh(state.nina_region_at, timedelta(hours=12), now)
    ):
        return list(state.nina_region_arses)

    delta = 0.03
    try:
        payload = await _get_json(
            session,
            _BKG_DISTRICT_WFS,
            params={
                "service": "WFS",
                "version": "2.0.0",
                "request": "GetFeature",
                "typenames": "vg250_krs",
                "bbox": (
                    f"{location.longitude-delta:.6f},{location.latitude-delta:.6f},"
                    f"{location.longitude+delta:.6f},{location.latitude+delta:.6f},EPSG:4326"
                ),
                "srsName": "EPSG:4326",
                "outputFormat": "application/json",
            },
        )
        matches = await hass.async_add_executor_job(_nina_bkg_matches, payload, location)
        if matches:
            result = sorted(matches)
            state.nina_region_key = key
            state.nina_region_arses = result
            state.nina_region_at = now
            state.nina_region_source = "bkg_vg250"
            return result
    except Exception as exc:  # noqa: BLE001 - legacy safe fallback follows
        _LOGGER.debug("BKG district resolution unavailable; using BBK fallback: %s", exc)

    # Legacy BBK geometry fallback. Refresh daily so an old in-memory snapshot
    # cannot survive for a week after the upstream asset changes.
    if state.nina_districts is None or not _fresh(
        state.nina_districts_at, timedelta(days=1), now
    ):
        payload = await _get_json(session, _NINA_DISTRICT_GEOMETRIES)
        districts = await hass.async_add_executor_job(_parse_nina_district_geometries, payload)
        if not districts:
            raise ValueError("NINA district geometry contains no usable districts")
        state.nina_districts = districts
        state.nina_districts_at = now
    assert state.nina_districts is not None
    result = await hass.async_add_executor_job(_nina_district_matches, state.nina_districts, location)
    if result:
        state.nina_region_key = key
        state.nina_region_arses = result
        state.nina_region_at = now
        state.nina_region_source = "bbk_legacy_geometry"
    return result


async def _resolve_nina_region_ars(
    hass: HomeAssistant,
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    state: AutoProviderState,
) -> str | None:
    """Compatibility helper returning the first exact district match."""
    matches = await _resolve_nina_region_arses(hass, session, location, state)
    return matches[0] if matches else None


def _nina_source_from_item(item: dict[str, Any]) -> str:
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    provider = str(data.get("provider") or "").strip().lower()
    aliases = {
        "dwd": "dwd",
        "mowas": "mowas",
        "katwarn": "katwarn",
        "biwapp": "biwapp",
        "lhp": "lhp",
        "police": "police",
        "polizei": "police",
    }
    for token, source in aliases.items():
        if token in provider:
            return source
    identifier = str(item.get("id") or payload.get("id") or "").lower()
    prefixes = {
        "dwd.": "dwd",
        "mow.": "mowas",
        "kat.": "katwarn",
        "biw.": "biwapp",
        "lhp.": "lhp",
        "pol.": "police",
    }
    return next((source for prefix, source in prefixes.items() if identifier.startswith(prefix)), "mowas")


async def _nina_regional_candidates(
    hass: HomeAssistant,
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    state: AutoProviderState,
) -> tuple[str, dict] | tuple[str, dict, bool] | None:
    arses = await _resolve_nina_region_arses(hass, session, location, state)
    if not arses:
        return None
    responses = await asyncio.gather(
        *(_get_json(session, f"{_NINA_BASE}/dashboard/{ars}.json") for ars in arses),
        return_exceptions=True,
    )
    # At an administrative boundary all matching dashboards matter. If one of
    # them cannot be read, use the nationwide safety fallback instead of
    # silently trusting an incomplete regional prefilter.
    if any(not isinstance(response, list) for response in responses):
        raise ValueError("NINA regional dashboard unavailable")
    candidates: dict[str, tuple[str, str, Any]] = {}
    invalid = False
    for response in responses:
        assert isinstance(response, list)
        for item in response:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
                invalid = True
                continue
            identifier = str(item.get("id") or "").strip()
            payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            if not identifier or data.get("valid") is False:
                continue
            source = _nina_source_from_item(item)
            version = str(payload.get("version") or item.get("version") or "")
            candidates[identifier] = (source, version, item)
    return (arses[0], candidates, True) if invalid else (arses[0], candidates)


async def _nina_nationwide_candidates(
    session: aiohttp.ClientSession,
) -> tuple[dict[str, tuple[str, str, Any]], dict[str, bool]]:
    endpoints = ("mowas", "katwarn", "biwapp", "dwd", "lhp", "police")
    responses = await asyncio.gather(
        *(_get_json(session, f"{_NINA_BASE}/{name}/mapData.json") for name in endpoints),
        return_exceptions=True,
    )
    if all(isinstance(item, Exception) for item in responses):
        raise RuntimeError("all NINA map-data endpoints failed")
    source_availability = {
        f"nina_auto_{source}": isinstance(response, list)
        for source, response in zip(endpoints, responses, strict=True)
    }
    candidates: dict[str, tuple[str, str, Any]] = {}
    for source, response in zip(endpoints, responses, strict=True):
        if not isinstance(response, list):
            continue
        for item in response:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
                source_availability[f"nina_auto_{source}"] = False
                continue
            identifier = str(item.get("id") or "").strip()
            if identifier:
                candidates[identifier] = (source, str(item.get("version") or ""), item)
    return candidates, source_availability

def _nina_parameter_text(info: dict[str, Any], *names: str) -> str:
    wanted = {name.lower() for name in names}
    params = info.get("parameter")
    if not isinstance(params, list):
        return ""
    values: list[str] = []
    for item in params:
        if not isinstance(item, dict):
            continue
        key = str(item.get("valueName") or item.get("name") or "").strip().lower()
        if key not in wanted:
            continue
        value = item.get("value")
        if isinstance(value, list):
            values.extend(str(part).strip() for part in value if str(part).strip())
        elif value is not None and str(value).strip():
            values.append(str(value).strip())
    return " ".join(values)


def _nina_record(
    identifier: str, detail: dict[str, Any], *, source: str = "mowas",
    observed_at: datetime | None = None,
    lat: float | None = None, lon: float | None = None,
    geometry_verified: bool = False,
) -> AutoWarningRecord:
    info = _pick_info(detail)
    instruction = str(info.get("instruction") or detail.get("instruction") or "").strip()
    if not instruction:
        instruction = _nina_parameter_text(
            info, "instructionText", "recommendedActions", "recommended_actions"
        )
    areas = info.get("area", [])
    if isinstance(areas, dict):
        areas = [areas]
    bounds = {(_as_float(a.get("altitude")), _as_float(a.get("ceiling")))
              for a in areas if isinstance(a, dict)}
    altitude, ceiling = next(iter(bounds)) if len(bounds) == 1 else (None, None)
    record = AutoWarningRecord(
        warning_id=identifier,
        provider_domain=f"nina_auto_{source}",
        category="weather" if source == "dwd" else "civil",
        headline=str(info.get("headline") or detail.get("headline") or "").strip(),
        description=str(info.get("description") or detail.get("description") or "").strip(),
        instruction=instruction,
        event=str(info.get("event") or detail.get("event") or "").strip(),
        severity=str(info.get("severity") or detail.get("severity") or "unknown"),
        msg_type=str(detail.get("msgType") or info.get("msgType") or "Alert"),
        references=detail.get("references") or info.get("references") or "",
        **_warning_times(info.get("effective") or detail.get("effective"),
            info.get("onset") or detail.get("onset"), info.get("expires") or detail.get("expires")),
        parameters=_cap_pairs(info.get("parameter")),
        event_codes=_cap_pairs(info.get("eventCode")),
        area_altitude=altitude, area_ceiling=ceiling,
        area_restriction_unknown=len(bounds) > 1 and any(lo is not None or hi is not None for lo, hi in bounds),
        evidence_at=observed_at or dt_util.utcnow(),
        issued_at=_cap_time(detail.get("sent") or info.get("sent")),
        sender=str(detail.get("sender") or info.get("sender") or "").strip(),
        language=str(info.get("language") or ""),
    )
    blocks = _cap_json_infos(detail)
    if not blocks and "info" not in detail and any(k in detail for k in ("parameter", "parameters", "instructionCode")):
        blocks = _cap_json_infos({"info": detail})
    if lat is not None and lon is not None:
        signatures = {_cap_geographic_signature(block) for block in blocks}
        same_footprint = (len(signatures) == 1 and None not in signatures
                          or geometry_verified and len(blocks) > 1 and _shared_mowas_order(blocks, record))
        partitioned = len(blocks) > 1 and any(b.data.get("area") for b in blocks)
        located = []
        for block in blocks:
            area = _cap_info_area_element(block)
            if len(area):
                try:
                    matched = _cap_area_matches(area, lat, lon, nina=True)
                except UnresolvedWarningArea:
                    # NINA's independently point-checked GeoJSON is proof for
                    # a single info or identical typed footprints. It cannot
                    # assign differing CAP subregions to the user's window.
                    malformed_shape = source == "mowas" and any(
                        node.tag in {"polygon", "circle"} for node in area.iter()
                    )
                    matched = True if (not malformed_shape and geometry_verified
                                       and (len(blocks) == 1 or same_footprint)) else None
                block = _cap_with_area(block, matched)
            elif partitioned:
                block = _cap_with_area(block, None)
            located.append(block)
        blocks = tuple(located)
    return _attach_cap_infos(record, blocks, preferred_language="de", now=dt_util.utcnow())


def _cap_pairs(rows: Any) -> dict[str, Any]:
    if isinstance(rows, dict):
        if "valueName" not in rows:
            return dict(rows)
        rows = [rows]
    result = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("valueName"):
            name = str(row["valueName"])
            value = row.get("value")
            if name in result:
                old = result[name]
                result[name] = (old if isinstance(old, list) else [old]) + [value]
            else:
                result[name] = value
    return result


def _warning_times(effective, onset, expires, event_end=None):
    raw = {"effective": effective, "onset": onset, "expires": expires, "event_end": event_end}
    times = {key: _cap_time(value) for key, value in raw.items()}
    return {**times, "timing_uncertain": any(value not in (None, "") and times[key] is None for key, value in raw.items())}


async def _fetch_nina_warnings(
    hass: HomeAssistant,
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    state: AutoProviderState,
) -> AutoWarningData:
    """Verify NINA warnings against the current position and the latest CAP evidence."""
    now = dt_util.utcnow()
    region_ars: str | None = None
    candidates: dict[str, tuple[str, str, Any]]
    source_availability: dict[str, bool]

    try:
        regional = await _nina_regional_candidates(hass, session, location, state)
    except Exception as exc:  # noqa: BLE001 - safe nationwide fallback below
        _LOGGER.debug("NINA regional prefilter unavailable; using nationwide fallback: %s", exc)
        regional = None

    if regional is not None:
        region_ars, candidates = regional[:2]
        source_availability = {"nina_auto_dashboard": len(regional) == 2}
        for source, _version, _item in candidates.values():
            source_availability[f"nina_auto_{source}"] = True
    else:
        candidates, source_availability = await _nina_nationwide_candidates(session)

    region_check = asyncio.Lock()
    inspected = False
    detail_limit = asyncio.Semaphore(8)
    geometry_limit = hass.data.setdefault(DOMAIN, {}).setdefault("nina_geometry_limit", asyncio.Semaphore(2))

    def _usable_nina_info(info, message_type):
        """Reject malformed CAP content before considering it as a cancellation."""
        if not isinstance(info, dict):
            return False
        if str(info.get("msgType", message_type)).strip().lower() not in ("alert", "update", "cancel"):
            return False
        texts = ("event", "headline", "description", "instruction")
        if any(k in info and not isinstance(info[k], str) for k in texts):
            return False
        for name in ("eventCode", "parameter", "area"):
            if name not in info:
                continue
            values = info[name] if isinstance(info[name], list) else [info[name]]
            if not all(isinstance(item, dict) for item in values):
                return False
            if name != "area" and not all(
                isinstance(item.get("valueName"), str) and item["valueName"].strip()
                and isinstance(item.get("value"), str) and item["value"].strip()
                for item in values
            ):
                return False
        return (message_type == "cancel" or any(info.get(k, "").strip() for k in texts)
                or bool(info.get("eventCode")))

    accepted = {}
    previous_records = {
        (item.provider_domain, item.warning_id): item
        for item in getattr(getattr(state, "warning", None), "warnings", ())
    }

    async def resolve(
        identifier: str, source: str, version: str
    ) -> AutoWarningRecord | None:
        nonlocal inspected
        cache_key = f"{source}:{identifier}:{version}"
        cached = state.nina_cache.get(cache_key)
        if cached and _fresh(cached[0], timedelta(minutes=30), now):
            detail, geometry = cached[1], cached[2]
        else:
            async with detail_limit:
                detail_result, geometry_result = await asyncio.gather(
                    _get_json(session, f"{_NINA_BASE}/warnings/{identifier}.json"),
                    _get_json(session, f"{_NINA_BASE}/warnings/{identifier}.geojson"),
                    return_exceptions=True,
                )
            detail = detail_result if isinstance(detail_result, dict) else None
            geometry = None if isinstance(geometry_result, Exception) else geometry_result

        source_key = f"nina_auto_{source}"
        identity = (source_key, identifier)
        previous = previous_records.get(identity)
        evidence_at = now
        replay = False
        # A position update invalidates the match, not the CAP revision.
        if previous is None and (prior := getattr(state, "nina_latest", {}).get(identity)):
            old_key, known = prior
            saved = state.nina_cache.get(old_key)
            sent = _cap_time(detail.get("sent")) if detail else None
            if (saved and known.issued_at and _fresh(known.evidence_at, timedelta(hours=1), now)
                    and (not known.expires or known.expires > now)
                    and (not sent or sent < known.issued_at or sent > now
                         or (known.sender and detail.get("sender") != known.sender)
                         or (sent == known.issued_at and (detail != saved[1] or geometry != saved[2])))):
                if cache_key != old_key:
                    state.nina_cache.pop(cache_key, None)
                cache_key, cached = old_key, saved
                detail, geometry = saved[1:]
                evidence_at = known.evidence_at
                replay = True
        if not isinstance(geometry, dict) or geometry.get("type") not in {
            "Feature", "FeatureCollection", "GeometryCollection", "Polygon", "MultiPolygon"
        }:
            source_availability[source_key] = False
            return None
        # The regional dashboard deliberately only narrows candidates. Exact
        # point-in-warning-polygon remains mandatory for every source.
        async with geometry_limit:
            inside = await hass.async_add_executor_job(
                _nina_contains, geometry, location.latitude, location.longitude
            )
            if inside is None:
                source_availability[source_key] = False
                return None
            if replay and inside:
                source_availability[source_key] = False
            # A different footprint alone cannot date a revision of a known
            # warning. A previously unrelated polygon outside remains harmless.
            if not detail:
                if inside or previous is not None:
                    source_availability[source_key] = False
                return None

            def uncertain():
                state.nina_cache.pop(cache_key, None)
                source_availability[source_key] = False

            if (detail.get("identifier", identifier) != identifier
                    or (previous and previous.issued_at and not detail.get("identifier"))):
                uncertain()
                return None
            status = str(detail.get("status", "Actual")).strip().lower()
            if status in {"test", "exercise", "draft", "system"}:
                if previous is not None:
                    uncertain()
                return None
            infos = detail.get("info")
            infos = infos if isinstance(infos, list) else [infos] if infos is not None else []
            message_type = str(detail.get("msgType", "Alert")).strip().lower()
            if (status != "actual"
                    or any(name in detail and not isinstance(detail[name], str)
                           for name in ("event", "headline", "description", "instruction"))
                    or message_type not in {"alert", "update", "cancel"}
                    or (not infos and message_type != "cancel") or not all(_usable_nina_info(i, message_type) for i in infos)):
                state.nina_cache.pop(cache_key, None)
                if inside or previous is not None:
                    source_availability[source_key] = False
                return None
            if inside and not inspected and any(isinstance(i, dict) and i.get("area") for i in infos):
                # The NINA dashboard itself needs no European map. Inspect an
                # existing copy once, only for local messages with CAP areas.
                async with region_check:
                    if not inspected:
                        await read_regions(hass)
                        inspected = True
            try:
                record = await hass.async_add_executor_job(regional_job(hass, partial(
                    _nina_record, identifier, detail, source=source, observed_at=evidence_at,
                    lat=location.latitude if inside else None, lon=location.longitude if inside else None,
                    geometry_verified=inside,
                )))
                # Dashboard versions are opaque. Recheck CAP chronology even
                # for cached details and before accepting a changed footprint.
                if record.issued_at and record.issued_at > now:
                    uncertain()
                    return None
                if previous is not None:
                    prior = state.nina_latest.get(identity)
                    saved = state.nina_cache.get(prior[0]) if prior else None
                    if (saved and previous.issued_at and record.issued_at == previous.issued_at
                            and geometry != saved[2]):
                        uncertain()
                        return None
                    if ((previous.issued_at and record.issued_at == previous.issued_at
                            and (record.instruction, record.msg_type) != (previous.instruction, previous.msg_type))
                            or (previous.issued_at and (not record.issued_at or record.issued_at < previous.issued_at))
                            or (previous.sender and previous.sender != record.sender)
                            or (message_type != "cancel" and previous.instruction
                                and not (record.instruction or record.description or record.headline))):
                        uncertain()
                        return None
                if not replay and (not cached or not _fresh(cached[0], timedelta(minutes=30), now)):
                    state.nina_cache[cache_key] = (now, detail, geometry)
                # A confirmed smaller footprint also supersedes earlier revisions.
                accepted[identity] = (cache_key, record)
                return record if inside else None
            except (ValueError, TypeError):
                source_availability[source_key] = False
                return None

    records = await asyncio.gather(
        *(
            resolve(identifier, source, version)
            for identifier, (source, version, _item) in candidates.items()
        ),
        return_exceptions=True,
    )
    warnings = [item for item in records if isinstance(item, AutoWarningRecord)]

    state.nina_unresolved = {
        (f"nina_auto_{source}", identifier)
        for identifier, (source, _, _) in candidates.items()
    } - accepted.keys()
    for identity, prior in getattr(state, "nina_latest", {}).items():
        if (identity not in accepted and source_availability.get(identity[0]) is False
                and _fresh(prior[1].evidence_at, timedelta(hours=1), now)):
            accepted[identity] = prior
    state.nina_latest = accepted

    # Cache revisions are location-independent (detail + geometry). Keep them
    # briefly across camper movement instead of redownloading the same warning
    # every time the accepted GPS position changes.
    state.nina_cache = {
        key: value
        for key, value in state.nina_cache.items()
        if _fresh(value[0], timedelta(hours=2), now)
    }
    record_errors = any(isinstance(item, Exception) for item in records)
    if record_errors or source_availability.get("nina_auto_dashboard") is False:
        for domain in ("mowas", "katwarn", "biwapp", "dwd", "lhp", "police"):
            source_availability[f"nina_auto_{domain}"] = False
    all_available = all(source_availability.values()) if source_availability else True
    active_sources = sorted({item.provider_domain for item in warnings})
    return AutoWarningData(
        provider_domain="nina_auto",
        fetched_at=now,
        available=all_available and not record_errors,
        country="DE",
        safety_source_key=_safety_location_key("warning", location),
        warnings=warnings,
        error="nina_partial_failure" if not all_available or record_errors else None,
        coverage="civil_and_weather",
        source_availability=source_availability,
        region_ars=region_ars,
        active_sources=active_sources,
    )

def _nws_record(feature: dict[str, Any]) -> AutoWarningRecord | None:
    props = feature.get("properties")
    if not isinstance(props, dict):
        return None
    identifier = str(props.get("id") or feature.get("id") or "").strip()
    if not identifier:
        return None
    return AutoWarningRecord(
        warning_id=identifier,
        provider_domain="nws_auto",
        category="weather",
        headline=str(props.get("headline") or "").strip(),
        description=str(props.get("description") or "").strip(),
        instruction=str(props.get("instruction") or "").strip(),
        event=str(props.get("event") or "").strip(),
        severity=str(props.get("severity") or "unknown"),
        msg_type=str(props.get("messageType") or "Alert"),
        references=props.get("references") or "",
        **_warning_times(props.get("effective"), props.get("onset"), props.get("expires"), props.get("ends")),
        parameters=_cap_pairs(props.get("parameters")),
        event_codes=_cap_pairs(props.get("eventCode")),
        evidence_at=dt_util.utcnow(),
        issued_at=_parse_dt(props.get("sent")),
        sender=str(props.get("sender") or "").strip(),
        language=str(props.get("language") or "en-US"),
    )


async def _fetch_nws_warnings(
    session: aiohttp.ClientSession, location: EffectiveLocation
) -> AutoWarningData:
    payload = await _get_json(
        session,
        _NWS_ALERTS,
        params={"point": f"{location.latitude:.5f},{location.longitude:.5f}"},
        headers={"User-Agent": f"HomeAssistant-Lueftungsassistent/{INTEGRATION_VERSION}"},
    )
    features = payload.get("features") if isinstance(payload, dict) else None
    warnings: list[AutoWarningRecord] = []
    if isinstance(features, list):
        for feature in features:
            if isinstance(feature, dict) and (record := _nws_record(feature)) is not None:
                warnings.append(record)
    return AutoWarningData(
        provider_domain="nws_auto",
        fetched_at=dt_util.utcnow(),
        available=True,
        country="US",
        safety_source_key=_safety_location_key("warning", location),
        warnings=warnings,
    )


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _first_text(element: ET.Element, *names: str) -> str:
    wanted = set(names)
    for child in element.iter():
        if _local_name(child.tag) in wanted and child.text:
            text = child.text.strip()
            if text:
                return text
    return ""


def _cap_polygon_contains(text: str, lat: float, lon: float) -> bool:
    ring = []
    try:
        for pair in text.replace(";", " ").split():
            parts = pair.split(",")
            if len(parts) != 2:
                raise ValueError("CAP polygon coordinate pair required")
            point = (float(parts[0]), float(parts[1]))
            if not all(math.isfinite(value) for value in point) or not -90 <= point[0] <= 90 or not -180 <= point[1] <= 180:
                raise ValueError("CAP polygon coordinate out of range")
            # Several providers repeat samples at segment joins. Zero-length
            # edges there are harmless, revisiting a vertex later is not.
            if not ring or ring[-1] != point:
                ring.append(point)
        if not simple_ring(ring):
            raise ValueError("CAP polygon must be a simple closed ring")
        # A closed line or a collapsed ring cannot establish coverage, even
        # when the point happens to be on one of its segments.
        if not math.fsum(
            (a[0] - ring[0][0]) * (b[1] - ring[0][1])
            - (a[1] - ring[0][1]) * (b[0] - ring[0][0])
            for a, b in zip(ring, ring[1:])
        ):
            raise ValueError("CAP polygon has no signed area")
    except ValueError as exc:
        raise UnresolvedWarningArea("invalid CAP polygon") from exc
    return _point_in_ring(lat, lon, ring, geojson=False)


def _cap_circle_contains(text: str, lat: float, lon: float) -> bool:
    try:
        parts = text.split()
        center = parts[0].split(",")
        if len(parts) != 2 or len(center) != 2:
            raise ValueError("CAP circle coordinate/radius required")
        clat, clon, radius = float(center[0]), float(center[1]), float(parts[1])
        if not all(math.isfinite(value) for value in (clat, clon, radius)) or not -90 <= clat <= 90 or not -180 <= clon <= 180 or radius < 0:
            raise ValueError("CAP circle values out of range")
    except (IndexError, ValueError) as exc:
        raise UnresolvedWarningArea("invalid CAP circle") from exc
    dy = (lat - clat) * 111.32
    dx = (lon - clon) * 111.32 * math.cos(math.radians((lat + clat) / 2))
    return math.hypot(dx, dy) <= radius


def _cap_preferred_info(element: ET.Element) -> ET.Element:
    """Choose display text only. Safety always receives every CAP info block."""
    infos = [child for child in element.iter() if _local_name(child.tag) == "info"]
    if not infos:
        return element
    for info in infos:
        language = _first_text(info, "language").lower()
        if language.startswith("en"):
            return info
    return infos[0]


class UnresolvedWarningArea(ValueError):
    """An active warning cannot be safely assigned to a location."""


def _uncertain_location(mask: dict[str, Any], lat: float, lon: float) -> bool:
    """Only disputed fragments of otherwise usable source polygons are unknown."""
    for (x1, y1), (x2, y2) in mask["segments"]:
        cross = (lon - x1) * (y2 - y1) - (lat - y1) * (x2 - x1)
        if (
            abs(cross) <= 1e-10
            and min(x1, x2) - 1e-10 <= lon <= max(x1, x2) + 1e-10
            and min(y1, y2) - 1e-10 <= lat <= max(y1, y2) + 1e-10
        ):
            return True
    return any(_geojson_contains_point(poly, lat, lon) for poly in mask["polygons"])


def _cap_geocode_match(code: ET.Element, lat: float, lon: float, *, nina=False) -> bool | None:
    """One geocode must be one pair. Never pick the first of conflicting fields."""
    names = [(part.text or "").strip() for part in code if _local_name(part.tag) == "valueName"]
    values = [(part.text or "").strip() for part in code if _local_name(part.tag) == "value"]
    if len(names) != 1 or len(values) != 1:
        return None
    try:
        lookup = nina_geometry if nina and names[0].upper() == "WARNCELLID" else geocode_geometry
        geometry = lookup(names[0], values[0])
        if (
            not isinstance(geometry, dict)
            or geometry.get("type") not in {"Polygon", "MultiPolygon"}
            or not geometry.get("coordinates")
        ):
            return None
        if "_uncertainty" in geometry and _uncertain_location(geometry["_uncertainty"], lat, lon):
            return None
        return _geojson_contains_point(geometry, lat, lon)
    except (sqlite3.Error, lzma.LZMAError, ValueError, KeyError, TypeError):
        # A failed read or corrupt payload is not evidence that the site is outside.
        return None


def _cap_footprint_match(
    polygons: Iterable[str], circles: Iterable[str], lat: float, lon: float,
) -> bool | None:
    """Union of independent shapes. Only a complete exclusion can prove False."""
    seen = unknown = False
    for parts, contains in ((polygons, _cap_polygon_contains), (circles, _cap_circle_contains)):
        for part in parts:
            seen = True
            try:
                if contains(part, lat, lon):
                    return True
            except UnresolvedWarningArea:
                unknown = True
    return None if unknown or not seen else False


def _cap_polygon_preference(info: ET.Element) -> bool | None:
    """MeteoAlarm 2.2.22, scoped to this info. None means no reliable choice."""
    preference = None
    for param in info:
        if _local_name(param.tag) != "parameter":
            continue
        names = [child for child in param if _local_name(child.tag) == "valueName"]
        if not any((child.text or "").strip().lower() == "use_polygon_over_geocode" for child in names):
            continue
        values = [child for child in param if _local_name(child.tag) == "value"]
        if len(names) != 1 or len(values) != 1 or len(names[0]) or len(values[0]):
            return None
        raw = (values[0].text or "").strip().lower()
        if raw not in {"true", "false"}:
            return None
        selected = raw == "true"
        if preference is not None and preference != selected:
            return None
        preference = selected
    return True if preference is None else preference


def _cap_area_verdict(info: ET.Element, area: ET.Element, lat: float, lon: float, *, nina=False) -> bool | None:
    """Match one area without widening a defective footprint to a broader code."""
    polygons = [str(item.text or "") for item in area.iter() if _local_name(item.tag) == "polygon"]
    circles = [str(item.text or "") for item in area.iter() if _local_name(item.tag) == "circle"]
    codes = [item for item in area.iter() if _local_name(item.tag) == "geocode"]
    unknown = False
    use_codes = not (polygons or circles)
    if polygons and codes:
        prefer_polygon = _cap_polygon_preference(info)
        if prefer_polygon is None:
            unknown = True
            polygons = []
        elif not prefer_polygon:
            polygons = []
            # Keep the existing priority of an explicit circle over a wider code.
            use_codes = not circles
    # A circle is independent of the choice between a polygon and a geocode.
    if polygons or circles:
        matched = _cap_footprint_match(polygons, circles, lat, lon)
        if matched is True:
            return True
        unknown |= matched is None
    if use_codes:
        if not codes:
            return None
        for code in codes:
            matched = _cap_geocode_match(code, lat, lon, nina=nina)
            if matched is True:
                return True
            unknown |= matched is None
    return None if unknown else False


def _cap_area_matches(
    element: ET.Element, lat: float, lon: float, matching: list[ET.Element] | None = None,
    *, nina=False,
) -> bool:
    """Test the union, optionally retaining each proven area for altitude checks."""
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise UnresolvedWarningArea("invalid location")
    found = unknown = False
    areas = [item for item in element.iter() if _local_name(item.tag) == "area"] or [element]
    for area in areas:
        verdict = _cap_area_verdict(element, area, lat, lon, nina=nina)
        if verdict is True:
            if matching is None:
                return True
            found = True
            if _local_name(area.tag) == "area":
                matching.append(area)
        unknown |= verdict is None
    if unknown and not found:
        raise UnresolvedWarningArea("unresolved CAP geocode/area")
    return found


def _cap_element_record(
    element: ET.Element, *, provider: str, lat: float, lon: float, header=None,
) -> AutoWarningRecord | None:
    if header is None:
        # Simple summaries without child fields can also be supplied by an
        # attribute-based reader. XML envelopes are always checked in full.
        header = _cap_header(element) if len(element) else {
            "identifier": _first_text(element, "identifier"),
            "sent": _parse_dt(_first_text(element, "sent")),
        }
    if header.get("status", "actual") != "actual" or header.get("scope", "public") != "public":
        return None
    identifier = header.get("identifier") or _first_text(element, "id")
    if not identifier:
        return None
    message = header.get("msgType", "alert").title()
    references = header.get("references", "")
    withdrawal = message == "Cancel"
    if withdrawal:
        # Without a footprint there is no info selection step. Validate every
        # explicit validity field before accepting a reference-only message.
        _validate_withdrawal(element, header)
        if not any(_local_name(part.tag) in {"area", "polygon", "geocode", "circle"}
                   for part in element.iter()):
            return AutoWarningRecord(
                warning_id=identifier, provider_domain=provider, category="weather",
                msg_type=message, references=references,
                sender=header["sender"], issued_at=header["sent"],
                evidence_at=dt_util.utcnow(), effective=header["sent"],
            )
    blocks = _cap_xml_infos(element)
    infos = [child for child in element if _local_name(child.tag) == "info"]
    resolved = []
    candidates = []
    candidate_bounds = {}
    for info, block in zip(infos, blocks):
        expires = _cap_time(_first_text(info, "expires"))
        matching = []
        try:
            matched = _cap_area_matches(info, lat, lon, matching)
        except UnresolvedWarningArea:
            matched = None
        bounds = set()
        invalid_bounds = False
        for area in matching:
            raw_bounds = (_first_text(area, "altitude"), _first_text(area, "ceiling"))
            parsed_bounds = tuple(_as_float(value) for value in raw_bounds)
            invalid_bounds |= any(raw not in (None, "") and parsed is None
                                  for raw, parsed in zip(raw_bounds, parsed_bounds))
            bounds.add(parsed_bounds)
        lower, upper = next(iter(bounds)) if len(bounds) == 1 else (None, None)
        uncertain = invalid_bounds or len(bounds) > 1 and any(lo is not None or hi is not None for lo, hi in bounds)
        resolved.append(_cap_with_area(block, matched, bounds=(lower, upper, uncertain)))
        if matched and (expires is None or expires > dt_util.utcnow()):
            candidates.append(info)
            candidate_bounds[info] = bounds
    if blocks:
        if not candidates:
            if any(block.area_match is None for block in resolved):
                raise UnresolvedWarningArea("unresolved CAP info area")
            return None
        display = ET.Element("alert")
        display.extend(candidates)
        info = _cap_preferred_info(display)
        bounds = candidate_bounds[info]
    else:
        # Atom summaries can have CAP fields directly on the entry.
        info = _cap_preferred_info(element)
        expires = _cap_time(_first_text(info, "expires"))
        if expires is not None and expires <= dt_util.utcnow():
            return None
        matching = []
        if not _cap_area_matches(info, lat, lon, matching):
            return None
        bounds = {
            (_as_float(_first_text(area, "altitude")), _as_float(_first_text(area, "ceiling")))
            for area in matching
        }
    altitude, ceiling = next(iter(bounds)) if len(bounds) == 1 else (None, None)
    record = AutoWarningRecord(
        warning_id=identifier, provider_domain=provider, category="weather",
        headline=_first_text(info, "headline", "title"),
        description=_first_text(info, "description", "summary"),
        instruction=_first_text(info, "instruction"), event=_first_text(info, "event"),
        severity=_first_text(info, "severity") or "unknown",
        msg_type=message,
        references=references,
        **_warning_times(_first_text(info, "effective"), _first_text(info, "onset"), _first_text(info, "expires")),
        parameters=_cap_pairs([{"valueName": _first_text(item, "valueName"), "value": _first_text(item, "value")}
                               for item in info.iter() if _local_name(item.tag) == "parameter"]),
        event_codes=_cap_pairs([{"valueName": _first_text(item, "valueName"), "value": _first_text(item, "value")}
                                for item in info.iter() if _local_name(item.tag) == "eventCode"]),
        area_altitude=altitude, area_ceiling=ceiling,
        area_restriction_unknown=len(bounds) > 1 and any(lo is not None or hi is not None for lo, hi in bounds),
        evidence_at=dt_util.utcnow(),
        issued_at=header.get("sent"),
        sender=header.get("sender", ""), language=_first_text(info, "language"),
    )
    return _attach_cap_infos(record, tuple(resolved), now=dt_util.utcnow())


def _xml_id(element, name):
    ids = [(item.text or "").strip() for item in element if _local_name(item.tag) == name]
    return len(ids) == 1 and bool(ids[0])


def _cap_header(element):
    """Normalize direct CAP fields. Atom id and updated are not CAP fields."""
    fields = {}
    aliases = {"message_type": "msgType", "messageType": "msgType", "msg_type": "msgType",
               "reference": "references"}
    allowed = {
        "status": {"actual", "exercise", "system", "test", "draft"},
        "scope": {"public", "restricted", "private"},
        "msgType": {"alert", "update", "cancel", "ack", "error"},
    }
    for child in element:
        name = _local_name(child.tag)
        key = aliases.get(name, name)
        if key not in {"identifier", "sender", "sent", "references", *allowed}:
            continue
        value = (child.text or "").strip()
        if not value or len(child):
            raise ValueError("Invalid CAP header field")
        if key in allowed:
            value = value.lower()
            if value not in allowed[key]:
                raise ValueError("Invalid CAP envelope code")
        elif key == "sent":
            value = _cap_time(value)
            if value is None:
                raise ValueError("Invalid CAP transmission time")
        elif key == "references":
            entries = []
            for item in value.split():
                parts = item.split(",")
                if len(parts) != 3 or not all(parts) or (stamp := _cap_time(parts[2])) is None:
                    raise ValueError("Invalid CAP reference")
                entries.append(f"{parts[0]},{parts[1]},{stamp.isoformat()}")
            value = " ".join(sorted(set(entries)))
        if key in fields and (key not in {"references", "msgType"} or fields[key] != value):
            raise ValueError("Ambiguous CAP header")
        fields[key] = value
    return fields


def _validate_withdrawal(element, header):
    now = dt_util.utcnow()
    if (not header.get("references") or not header.get("sender")
            or not header.get("sent") or header["sent"] > now):
        raise ValueError("Unconfirmed CAP withdrawal")
    for ref in header["references"].split():
        sender, _, sent = ref.split(",")
        if sender != header["sender"] or _cap_time(sent) >= header["sent"]:
            raise ValueError("Invalid CAP withdrawal target")
    for section in [element, *(part for part in element if _local_name(part.tag) == "info")]:
        seen = {}
        for part in section:
            key = _local_name(part.tag)
            if key not in {"effective", "onset", "expires"}:
                continue
            stamp = _cap_time((part.text or "").strip())
            if (stamp is None or len(part) or (key in seen and seen[key] != stamp)
                    or (stamp <= now if key == "expires" else stamp > now)):
                raise ValueError("Invalid or inactive CAP withdrawal")
            seen[key] = stamp


def _link_areas(element):
    """Comparable footprint fields of an otherwise bare CAP link."""
    keys = set()
    for part in element.iter():
        kind = _local_name(part.tag)
        if kind in {"polygon", "circle"}:
            keys.add((kind, " ".join((part.text or "").split())))
        elif kind == "geocode":
            keys.add((kind, tuple((_local_name(c.tag), (c.text or "").strip()) for c in part)))
    return frozenset(keys)


def _atom_plan(text: str, lat: float, lon: float):
    """Distinguish locally relevant links from unresolved code lookups."""
    root = ET.fromstring(text)
    if root.tag not in ("feed", "{http://www.w3.org/2005/Atom}feed"):
        raise ValueError("Invalid MeteoAlarm feed")
    records, links, deferred, fallback, expected = [], {}, {}, {}, {}
    unresolved = int(bool((root.text or "").strip()))
    for entry in root:
        kind = _local_name(entry.tag)
        if kind != "entry":
            if kind not in {"author", "category", "contributor", "generator", "icon", "id",
                            "link", "logo", "rights", "subtitle", "title", "updated"}:
                unresolved += 1
            continue
        if (entry.tag not in ("entry", "{http://www.w3.org/2005/Atom}entry")
                or not _xml_id(entry, "id")):
            unresolved += 1
            continue
        unknown = False
        try:
            header = _cap_header(entry)
            record = _cap_element_record(entry, provider="meteoalarm_auto", lat=lat, lon=lon, header=header)
        except UnresolvedWarningArea:
            record, unknown = None, True
        except (ValueError, TypeError, OverflowError):
            unresolved += 1
            continue
        targets = [str(item.attrib.get("href") or "").strip() for item in entry.iter()
                   if _local_name(item.tag) == "link" and (
                       "cap" in str(item.attrib.get("type") or "").lower()
                       or "cap" in str(item.attrib.get("rel") or "").lower()
                       or str(item.attrib.get("href") or "").lower().endswith((".xml", ".cap")))]
        if (record is not None or unknown) and targets:
            url = targets[0]
            # A bare Atom link may point to a complete alert in its own right.
            # A content-bearing summary needs an independent association.
            summary = any(_local_name(child.tag) in {
                "event", "instruction", "description", "headline", "severity", "info", "summary", "title"
            } for child in entry)
            parts = _link_areas(entry) if "identifier" not in header else None
            expected.setdefault(url, []).append((header, summary, parts))
            if unknown and any(_local_name(part.tag) == "geocode" for part in entry.iter()):
                deferred[url] = None
            else:
                links[url] = None
            if record is not None:
                fallback.setdefault(url, []).append(record)
        elif record is not None:
            records.append(record)
        elif unknown:
            unresolved += 1
    return records, list(links), unresolved, [url for url in deferred if url not in links], fallback, expected


def _parse_atom_entries(text: str, lat: float, lon: float) -> tuple[list[AutoWarningRecord], list[str], int]:
    records, links, unresolved, deferred, _, _ = _atom_plan(text, lat, lon)
    return records, links + deferred, unresolved


def _parse_cap_document(text: str, lat: float, lon: float, expected=()) -> AutoWarningRecord | None:
    root = ET.fromstring(text)
    if (root.tag not in ("alert",
                         "{urn:oasis:names:tc:emergency:cap:1.2}alert",
                         "{urn:oasis:names:tc:emergency:cap:1.1}alert")
            or not _xml_id(root, "identifier")):
        raise ValueError("Invalid CAP alert")
    header = _cap_header(root)
    if expected:
        # A non-CAP error page, nested alert or malformed validity must not
        # poison the cache or count as an exclusion of the Atom evidence.
        if any(_local_name(part.tag) in {"alert", "html", "error"} for part in root):
            raise ValueError("Invalid CAP content")
        for time_element in root.iter():
            if (_local_name(time_element.tag) in {"effective", "onset", "expires"}
                    and (len(time_element) or _cap_time((time_element.text or "").strip()) is None)):
                raise ValueError("Invalid CAP detail time")
        for atom, summary, parts in expected:
            for key in ("identifier", "sender", "sent", "references", "msgType", "scope", "status"):
                if key in atom and key in header and atom[key] != header[key]:
                    raise ValueError("CAP detail contradicts Atom envelope")
            # Atom's own id (often an URL) does not identify a CAP message.
            # For a link-only entry the explicitly designated CAP document is
            # primary. It may never turn an unassociated summary into a clear.
            if not atom.get("identifier") and (
                summary or "sender" in atom or "sent" in atom or (parts and not parts.issubset(_link_areas(root)))
                or header.get("msgType") in {"update", "cancel"}
            ):
                raise ValueError("CAP detail lacks an unambiguous association")
            if (header.get("status", "actual") != "actual" or header.get("scope", "public") != "public"
                    or any(key in atom and key not in header for key in ("sender", "sent", "references"))
                    or (atom.get("msgType", "alert") != header.get("msgType", "alert")
                        and ("msgType" in atom or header.get("msgType") == "cancel"))):
                raise ValueError("Incomplete or inactive CAP detail")
    return _cap_element_record(root, provider="meteoalarm_auto", lat=lat, lon=lon, header=header)


def _warning_identity(record: AutoWarningRecord):
    """CAP message identity is scoped to the sender and send time."""
    return record.provider_domain, record.sender, record.warning_id, record.issued_at


def _superseded(record):
    """Resolve CAP Update/Cancel references by issuer, identifier and instant."""
    if record.msg_type.lower() not in ("update", "cancel"):
        return set()
    if not record.sender or not record.issued_at or not isinstance(record.references, str):
        return set()
    result = set()
    for ref in record.references.split():
        parts = ref.split(",")
        if len(parts) != 3 or parts[0] != record.sender or not parts[1]:
            return set()
        stamp = _cap_time(parts[2])
        if stamp is None or stamp >= record.issued_at:
            return set()
        result.add((record.provider_domain, parts[0], parts[1], stamp))
    return result


def _safe_meteoalarm_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "meteoalarm.org" or host.endswith(".meteoalarm.org")
    )


async def _fetch_meteoalarm_warnings(
    hass: HomeAssistant, session: aiohttp.ClientSession,
    location: EffectiveLocation, country: str, state: AutoProviderState,
) -> AutoWarningData:
    slug = _METEOALARM_COUNTRIES[country]
    store = request_regions(hass)
    try:
        text = await _get_text(session, _METEOALARM_FEED.format(slug=slug))
    except Exception:
        store.feed_offline = True
        raise
    if store.feed_offline:
        store.feed_offline = False
        if store.failures:
            store.retry_at = 0
            store.request(hass)
    # A previous installation can serve the very first feed offline. Wait
    # only for local inspection, never for a network transfer or a rebuild.
    if store.inspected is not None:
        await store.inspected.wait()
    if store.task and store.task.done() and store.retry_at:
        await read_regions(hass)
    return await _resolve_feed(hass, session, location, country, state, store, text, dt_util.utcnow())


def _merge_variants(records, now):
    """Combine confirmed local evidence without mixing its scopes or time limits."""
    grouped = {}
    for item in records:
        record = replace(item, evidence_at=now)
        group = grouped.setdefault(_warning_identity(record), [])
        if record not in group:
            group.append(record)
    unique, retired, conflicts = {}, set(), 0
    for identity, group in grouped.items():
        disputed = len(group) > 1
        if disputed:
            conflicts += 1
            # A conflicting variant is no authority for a withdrawal. Preserve
            # every independently located active info, in a stable order.
            group = sorted((r for r in group if r.msg_type.lower() != "cancel"), key=repr)
            if not group:
                continue
        record = group[0]
        if len(group) > 1:
            blocks = []
            for item in group:
                if item.info_blocks:
                    for block in item.info_blocks:
                        blocks.append(replace(block, index=len(blocks)))
                else:
                    fields = {k: getattr(item, k) for k in (
                        "headline", "event", "instruction", "description", "severity", "language",
                        "effective", "expires", "onset", "event_end", "parameters", "event_codes",
                    )}
                    blocks.append(CAPInfo(len(blocks), item.language, fields, True, item.area_altitude,
                                          item.area_ceiling, item.area_restriction_unknown))
            record = _attach_cap_infos(replace(record), blocks, now=now)
        if not disputed and record.msg_type.lower() in ("update", "cancel"):
            refs = _superseded(record)
            if (not refs or record.timing_uncertain or record.issued_at > now
                    or (record.effective and record.effective > now)):
                conflicts += 1
                if record.msg_type.lower() == "cancel":
                    continue
            else:
                retired.update(refs)
        unique[identity] = record
    for key in retired:
        unique.pop(key, None)
    return list(unique.values()), retired, conflicts


def _read_details(plan, documents, lat, lon, now):
    records, links, unresolved, deferred, fallback, expected = plan
    verified = {}
    for url in links + deferred:
        try:
            if not documents.get(url):
                raise ValueError("Missing CAP document")
            record = _parse_cap_document(documents[url], lat, lon, expected[url])
        except (ValueError, TypeError, ET.ParseError, OverflowError):
            records.extend(fallback.get(url, ()))
            unresolved += 1
        else:
            verified[url] = documents[url]
            if record is not None:
                records.append(record)
    unique, retired, conflicts = _merge_variants(records, now)
    return unique, retired, unresolved + conflicts, verified


async def _resolve_feed(hass, session, location, country, state, store, text, now, saved=None):
    """Prioritize known targets. Refilter raw text after an atomic map swap."""
    point = location.latitude, location.longitude
    documents = dict(saved or {})
    cache_hits = set()
    allowance = 4

    async def fetch(url):
        try:
            if _safe_meteoalarm_url(url):
                if url in deferred:
                    # An optional, not-yet-located link must not consume the
                    # entire startup budget of already verified warnings.
                    async with asyncio.timeout(4):
                        return await _get_text(session, url)
                return await _get_text(session, url)
        except Exception as exc:  # noqa: BLE001 - individual links can fail independently
            _LOGGER.debug("MeteoAlarm detail unavailable (%s)", type(exc).__name__)
        return None

    # Only one edition can be installed per build. Bound retries even when
    # another process repeatedly replaces the published file.
    for _ in range(3):
        edition = store.snapshot
        plan = await hass.async_add_executor_job(regional_job(hass, _atom_plan), text, *point)
        _, links, _, deferred, _, expected = plan
        for url in links + deferred:
            if session is not _LOCAL_RECHECK:
                cached = state.meteoalarm_cache.get(url)
                if (cached and _fresh(cached[0], timedelta(minutes=5), now)
                        and len(cached) == 3 and cached[2] == expected[url]):
                    if url not in documents:
                        documents[url] = cached[1]
                        cache_hits.add(url)
        direct = [url for url in links if url not in documents]
        pending = [url for url in deferred if url not in documents][:allowance]
        if session is not _LOCAL_RECHECK:
            for urls in (direct, pending):
                for start in range(0, len(urls), 4):
                    if edition != store.snapshot:
                        break
                    batch = urls[start:start + 4]
                    if urls is pending:
                        allowance -= len(batch)
                    responses = await asyncio.gather(*(fetch(url) for url in batch))
                    for url, raw in zip(batch, responses, strict=True):
                        documents[url] = raw
        if edition != store.snapshot:
            continue
        records, retired, unresolved, verified = await hass.async_add_executor_job(
            regional_job(hass, _read_details), plan, documents, *point, now,
        )
        if edition == store.snapshot:
            break
    else:
        raise UnresolvedWarningArea("Region database changed repeatedly")
    if session is not _LOCAL_RECHECK:
        # Never turn an HTTP 200 into a success entry before CAP validation.
        # Reading the cache does not extend its original lifetime.
        for url in links + deferred:
            if url not in verified:
                state.meteoalarm_cache.pop(url, None)
            elif url not in cache_hits:
                state.meteoalarm_cache[url] = (now, verified[url], expected[url])
        state.meteoalarm_cache = {
            key: value for key, value in state.meteoalarm_cache.items()
            if _fresh(value[0], timedelta(hours=2), now)
        }
    return AutoWarningData(
        provider_domain="meteoalarm_auto", fetched_at=now, available=not unresolved,
        country=country, safety_source_key=_safety_location_key("warning", location),
        warnings=records, error="unresolved_warning_areas" if unresolved else None,
        retired=retired, pending_feed=(text, now, edition, verified),
    )


_LOCAL_RECHECK = object()


async def recheck_after_install(hass, location, state, previous):
    """Use only the original feed and raw details after a background install."""
    if (not previous.pending_feed or not location.available
            or previous.safety_source_key != _safety_location_key("warning", location)):
        return None
    text, received, edition, verified = previous.pending_feed
    if not _fresh(received, timedelta(hours=1), dt_util.utcnow()):
        return None
    store = hass.data.get(REGION_STORE_KEY)
    if not store or not store.snapshot or store.snapshot == edition:
        return None
    result = await _resolve_feed(
        hass, _LOCAL_RECHECK, location, previous.country, state, store, text, received, verified,
    )
    # A subsequent edition may bring back an area absent from this one.
    result.pending_feed[3].update(verified)
    if previous.feed_outage:
        # A map update is not a successful retry of a broken feed.
        result.available = False
        result.feed_outage = True
        result.error = previous.error if not previous.source_availability else None
    if previous.source_availability:
        availability = {**previous.source_availability, "meteoalarm_auto": result.available}
        errors = [part for part in (previous.error or "").split(";")
                  if part and (previous.feed_outage or not part.startswith("meteoalarm_auto:"))]
        if result.error:
            errors.append("meteoalarm_auto:" + result.error)
        result.warnings.extend(w for w in previous.warnings if w.provider_domain != "meteoalarm_auto")
        result = replace(previous, warnings=result.warnings, source_availability=availability,
                         pending_feed=result.pending_feed, retired=result.retired, feed_outage=result.feed_outage,
                         available=all(availability.values()), error=";".join(errors) or None)
    if not result.available and result.source_availability.get("meteoalarm_auto") is not True:
        present = {_warning_identity(w) for w in result.warnings}
        result.warnings.extend(w for w in previous.warnings
                               if w.provider_domain == "meteoalarm_auto" and _warning_identity(w) not in present
                               and _warning_identity(w) not in result.retired
                               and w.evidence_at and w.evidence_at <= received
                               and (not w.expires or w.expires > dt_util.utcnow()))
    return result


async def _fetch_auto_warning(
    hass: HomeAssistant,
    session: aiohttp.ClientSession,
    location: EffectiveLocation,
    country: str | None,
    state: AutoProviderState,
) -> AutoWarningData:
    normalized = str(country or "").upper() or None
    if normalized == "DE":
        result = await _fetch_nina_warnings(hass, session, location, state)
        result.coverage = "civil_and_weather"
        return result
    if normalized == "US":
        return await _fetch_nws_warnings(session, location)
    if normalized in _METEOALARM_COUNTRIES:
        from .national_warnings import CIVIL_PROVIDERS, combine_warning_sources
        if normalized in CIVIL_PROVIDERS:
            return await combine_warning_sources(
                hass, session, location, normalized,
                _fetch_meteoalarm_warnings(hass, session, location, normalized, state),
            )
        return await _fetch_meteoalarm_warnings(
            hass, session, location, normalized, state
        )
    if normalized is None:
        # Especially after a mobile/HA restart, country resolution may depend on
        # the weather request.  Failure to resolve the country is an outage /
        # unknown state, not proof that no warning applies.  This distinction is
        # important for bounded persistence of an already confirmed hard lock.
        return AutoWarningData(
            provider_domain="auto_warning_unresolved",
            fetched_at=dt_util.utcnow(),
            available=False,
            country=None,
            safety_source_key=_safety_location_key("warning", location),
            warnings=[],
            error="country_unresolved",
            coverage="none",
        )

    # Unsupported is a known state, not a provider outage. It must not claim
    # coverage, but it also must not leave a hard lock from a previous country.
    return AutoWarningData(
        provider_domain="auto_warning_unsupported",
        fetched_at=dt_util.utcnow(),
        available=True,
        country=normalized,
        safety_source_key=_safety_location_key("warning", location),
        warnings=[],
        error="unsupported_country",
        coverage="none",
    )


async def async_refresh_auto_providers(
    hass: HomeAssistant,
    entry: ConfigEntry,
    location: EffectiveLocation,
    *,
    force: bool = False,
) -> None:
    """Refresh only the automatic sources enabled for this config entry."""
    want_weather = uses_auto_weather(entry)
    want_warning = uses_auto_warning(entry)
    if not want_weather and not want_warning:
        return

    state = _state(hass, entry)
    now = dt_util.utcnow()
    if not location.available:
        # No new evidence may be generated from a vehicle's lost position.
        # The existing bounded safety store handles the previous confirmed lock.
        state.weather = None
        state.weather_available = False
        _clear_forecast(state)
        previous = state.warning
        state.warning = AutoWarningData(
            provider_domain=previous.provider_domain if previous else "auto_warning",
            fetched_at=previous.fetched_at if previous else now,
            available=False,
            country=previous.country if previous else None,
            safety_source_key=previous.safety_source_key if previous else _safety_location_key("warning", location),
            error="location_stale",
            coverage=previous.coverage if previous else "none",
            source_availability={domain: False for domain in previous.source_availability} if previous else {},
        )
        state.weather_attempted_at = None
        state.warning_attempted_at = None
        return
    key = _location_key(location)
    changed_location = state.location_key != key
    if changed_location:
        state.location_key = key
        # Never reuse successful data from a different physical location.
        state.weather = None
        state.weather_available = False
        _clear_forecast(state)
        state.warning = None
        state.weather_attempted_at = None
        state.warning_attempted_at = None
        # NINA detail/geometry cache is keyed by warning revision and remains
        # valid across location changes; regional candidate filtering prevents
        # unrelated warnings from being evaluated. Keep it to avoid refetching
        # the same warning while a mobile tracker moves.
        state.meteoalarm_cache.clear()
        state.dwd_station = None

    # Timezone borders are not national borders (e.g. Canada/US or Balkans).
    # Resolve the accepted point locally, also after moving HA's Home location.
    country = await hass.async_add_executor_job(
        coordinate_country, location.latitude, location.longitude
    )
    location = replace(location, country=country)
    session = async_get_clientsession(hass)
    if want_weather and (
        force
        or changed_location
        or not _fresh(state.weather_attempted_at, AUTO_WEATHER_REFRESH_INTERVAL, now)
    ):
        state.weather_attempted_at = now
        country_hint = str(location.country or "").upper() or None
        try:
            state.weather = await _fetch_auto_weather(session, location, country_hint, state)
            state.weather_available = state.weather.available
        except Exception as exc:  # noqa: BLE001 - network must never break ventilation logic
            _LOGGER.debug("Automatic weather refresh failed for %s: %s", entry.title, exc)
            state.weather_available = False
            _record_forecast_result(state, [], dt_util.utcnow(), _forecast_error_text(exc), entry.title)
            # Preserve only same-location successful data within a bounded age.
            if state.weather is not None and not _fresh(
                state.weather.fetched_at, AUTO_PROVIDER_STALE_MAX_AGE, now
            ):
                state.weather = None
        else:
            _record_forecast_result(
                state, state.weather.hourly_forecast, state.weather.fetched_at,
                state.weather.forecast_error, entry.title,
            )
    elif (
        want_weather and state.forecast_retry_at is not None
        and now >= state.forecast_retry_at
    ):
        await _retry_hourly_forecast(session, location, country, state, entry.title)

    if want_warning and (
        force
        or changed_location
        or not _fresh(state.warning_attempted_at, AUTO_WARNING_REFRESH_INTERVAL, now)
    ):
        state.warning_attempted_at = now
        country = location.country
        try:
            state.warning = await _fetch_auto_warning(
                hass, session, location, country, state
            )
        except Exception as exc:  # noqa: BLE001 - warning outages are fail-safe/deferred
            _LOGGER.debug("Automatic warning refresh failed for %s: %s", entry.title, exc)
            previous = state.warning
            if previous is None or not _fresh(
                previous.fetched_at, AUTO_PROVIDER_STALE_MAX_AGE, now
            ):
                state.warning = AutoWarningData(
                    provider_domain=(previous.provider_domain if previous else "auto_warning"),
                    fetched_at=(previous.fetched_at if previous else now),
                    available=False,
                    country=(previous.country if previous else country),
                    safety_source_key=(previous.safety_source_key if previous else _safety_location_key("warning", location)),
                    warnings=[],
                    error=str(exc),
                    coverage=previous.coverage if previous else "none",
                    source_availability={domain: False for domain in previous.source_availability} if previous else {},
                )
            else:
                # Keep the last successful warning list, but mark availability
                # unknown so persistent safety cannot extend its evidence forever.
                state.warning = AutoWarningData(
                    provider_domain=previous.provider_domain,
                    fetched_at=previous.fetched_at,
                    available=False,
                    country=previous.country,
                    safety_source_key=previous.safety_source_key,
                    warnings=list(previous.warnings),
                    error=str(exc),
                    coverage=previous.coverage,
                    source_availability={domain: False for domain in previous.source_availability},
                )
