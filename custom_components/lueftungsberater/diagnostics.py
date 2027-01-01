"""On-demand, entry-scoped HTTP polling diagnostics."""
from __future__ import annotations

import math
import re

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from homeassistant.util import dt as dt_util

from .air_model import FIELDS, MetricEvidence, ModelEvidence
from .air_sensors import state_is_fresh, state_number
from .auto_providers import AutoProviderState, _parse_dt, auto_weather_data, uses_auto_weather
from .const import (
    DOMAIN, DATA_AUTO_PROVIDER_CACHE, CONF_OUTDOOR_CO2, CONF_OUTDOOR_PM25,
    CONF_OUTDOOR_PM10, CONF_OUTDOOR_NO2, CONF_OUTDOOR_O3, CONF_OUTDOOR_VOC,
)
from .outside import get_outside_coordinator
from .providers import _manual_override


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    state = hass.data.get(DOMAIN, {}).get(DATA_AUTO_PROVIDER_CACHE, {}).get(entry.entry_id)
    stats = getattr(state, "polling_diagnostics", {})
    polling = {key: stats[key] for key in (
        "requests", "retries", "spacing_seconds", "queued", "deadline_overrides",
        "urgent_bypasses", "expected_requests_per_hour",
    ) if type(stats.get(key)) in (int, float) and math.isfinite(stats[key])}
    sources = {}
    for name, source in stats.get("sources", {}).items():
        if name not in {"weather", "observations", "forecast", "air_model", "air_stations", "warnings"} or not isinstance(source, dict):
            continue
        # Provider exceptions may contain a URL, coordinates or credentials.
        error = source.get("error")
        safe = re.fullmatch(r"(?:(?:TimeoutError|ClientError|ClientResponseError|ClientConnectorError|OSError|ValueError|ConnectionError|RuntimeError|ServerTimeoutError)(?:: HTTP [1-5][0-9]{2})?|provider_unavailable|partial_response|refresh_budget_exhausted|nina_partial_failure)", str(error))
        sources[name] = {
            "last_attempt": _iso(_parse_dt(source.get("last_attempt"))),
            "last_success": _iso(_parse_dt(source.get("last_success"))),
            "error": safe.group() if safe else "**REDACTED**" if error else None,
        }
    polling["sources"] = sources
    output = {"http_polling": polling}
    if not hasattr(entry, "data"):
        return output
    now = dt_util.utcnow()
    state = state if isinstance(state, AutoProviderState) else None
    metrics = _model_metrics(hass, entry, state, now)
    responses = [metrics[k]["model_response"] for k in FIELDS]
    valid = responses.count("fresh")
    output["outdoor_air"] = {
        "model_response": ("not_requested" if all(v == "not_requested" for v in responses)
                           else "complete" if valid == len(FIELDS) else "partial" if valid else "unavailable"),
        "metrics": metrics,
    }
    if uses_auto_weather(entry):
        output["automatic_weather"] = _weather_fields(hass, entry, state, now)
        meta = hass.data.get(DOMAIN, {}).get("cams_run_metadata")
        if meta:
            output["cams_greenhouse_gas_run"] = {
                "status": meta.status(now), "last_attempt": _iso(meta.attempted),
                "last_success": _iso(meta.success), "initialized": _iso(meta.initialization),
                "available_since": _iso(meta.available), "forecast_end": _iso(meta.end),
                "update_interval_seconds": meta.interval, "age_seconds": _age(meta.initialization, now),
                "requests_all_entries": meta.requests,
            }
    return output


def _iso(stamp):
    return stamp.isoformat() if stamp is not None else None


def _age(stamp, now):
    return max(0, int((now - stamp).total_seconds())) if stamp else None


def _model_metrics(hass, entry, state, now):
    evidence = state.air_model if state else ModelEvidence()
    data = auto_weather_data(hass, entry) if state else None
    raw = state.weather if state else None
    german = raw is not None and raw.country == "DE"
    station_stamp = state.part_attempted_at.get("air_stations") if state else None
    coord = get_outside_coordinator(hass, entry)
    snapshot = getattr(getattr(coord, "data", None), "weather", None)
    model_enabled = uses_auto_weather(entry)
    rows = {}
    for key, config_key in (
        ("co2", CONF_OUTDOOR_CO2), ("pm2_5", CONF_OUTDOOR_PM25), ("pm10", CONF_OUTDOOR_PM10),
        ("no2", CONF_OUTDOOR_NO2), ("o3", CONF_OUTDOOR_O3), ("so2", None), ("voc", CONF_OUTDOOR_VOC),
    ):
        item = evidence.metrics.get(key, MetricEvidence())
        source = observed = fetched = None
        if data and key == "co2" and data.outdoor_co2_ppm is not None:
            source = "cams_greenhouse_gas_model"
            observed, fetched = data.outdoor_co2_observed_at, data.outdoor_co2_updated_at
        elif data and key in data.air_quality_values:
            label = data.air_quality_sources.get(key, "")
            source = "uba_station" if label.startswith("uba_station:") else "cams_air_quality_model"
            observed, fetched = data.air_quality_observed_at.get(key), data.air_quality_updated_at.get(key)
        local = _manual_override(entry, config_key) if config_key else None
        primary = ("uba_station" if german and key != "co2" else
                   "cams_greenhouse_gas_model" if key == "co2" else "cams_air_quality_model")
        if not model_enabled or key == "voc" or (key == "so2" and not german):
            primary = None
        preferred = "local_sensor" if local else primary
        reason = None
        local_status = None
        # Use the same validation as the room snapshot. No entity or station
        # identifier enters the diagnostic export, even for custom names.
        if local:
            current = hass.states.get(local)
            stamp = getattr(current, "last_reported", None) or getattr(current, "last_updated", None)
            if current is None or current.state in {"unknown", "unavailable", "none", ""}:
                local_status = "missing"
            elif not state_is_fresh(current):
                local_status = "stale"
            else:
                local_status = "invalid"
                if key == "co2":
                    usable = state_number(hass, local, minimum=250, maximum=1_000_000).value is not None
                else:
                    usable = snapshot is not None and any(
                        snapshot.air_quality_sources.get(variant) == local
                        for variant in (key, key + "_parts", key + "_index")
                    )
                if usable:
                    local_status = "fresh"
                    source, observed, fetched = "local_sensor", stamp, stamp
            if local_status != "fresh" and source:
                reason = "local_sensor_" + local_status
        if snapshot and key != "co2" and source is None and key in snapshot.air_quality_values:
            # Sibling air sensors of a manually selected HA weather integration.
            if not model_enabled and snapshot.air_quality_sources.get(key):
                source = "ha_weather_integration"
                point = hass.states.get(snapshot.air_quality_sources[key])
                observed = fetched = getattr(point, "last_reported", None)
                preferred = preferred or source
                if local:
                    reason = "local_sensor_" + local_status
        if source and preferred == "uba_station" and source != preferred:
            reason = "no_fresh_station_measurement"
        validity = "fresh" if source else local_status or item.response
        if source and source.startswith("cams") and item.response not in {"fresh", "not_requested"}:
            validity = "cached"
            reason = reason or "model_" + item.response
        if not source and not local_status and item.success and item.response in {"fresh", "provider_error", "missing"}:
            validity = "stale"
        if not source and validity == "not_requested" and station_stamp and primary == "uba_station":
            validity = "missing"
        last_point = observed or item.observed
        rows[key] = {
            "preferred_source": preferred, "actual_source": source,
            "validity": validity, "local_response": local_status,
            "last_attempt": _iso(max((t for t in (item.attempted, station_stamp if primary == "uba_station" else None) if t), default=None)),
            "last_success": _iso(fetched or item.success), "last_valid_point": _iso(last_point),
            "age_seconds": _age(last_point, now), "fallback_reason": reason,
            "model_response": item.response, "model_last_success": _iso(item.success),
            "model_last_valid_point": _iso(item.observed),
            "next_retry": _iso(evidence.retry_at if key in evidence.missing else None),
            "next_model_poll": _iso(evidence.next_poll) if key in FIELDS and evidence.next_poll and evidence.next_poll > now else None,
        }
    return rows


def _weather_fields(hass, entry, state, now):
    """Current and retained automatic weather evidence without station/location labels."""
    data = auto_weather_data(hass, entry) if state and state.weather else None
    raw = state.weather if state else None
    rows = {}
    for key in ("temperature", "humidity", "condition", "precipitation", "wind_speed", "wind_gust"):
        previous = raw.measurement_sources.get(key, {}) if raw else {}
        selected = data.measurement_sources.get(key, {}) if data else {}
        provider = selected.get("provider")
        safe = provider if provider in {"dwd_station", "dwd_icon", "open_meteo", "open_meteo_forecast"} else "coordinate_weather_model" if provider else None
        preferred = "dwd_station" if raw and raw.country == "DE" else "coordinate_weather_model"
        observed = _parse_dt(previous.get("observation_at"))
        part = "observations" if previous.get("provider") == "dwd_station" else "forecast"
        rows[key] = {
            "preferred_source": preferred, "actual_source": safe,
            "validity": "fresh" if selected else "stale" if previous else "missing",
            "last_attempt": _iso(state.part_attempted_at.get(part)) if state else None,
            "last_success": _iso(_parse_dt(previous.get("fetched_at"))), "last_valid_point": _iso(observed),
            "age_seconds": _age(observed, now),
            "fallback_reason": "no_fresh_station_measurement" if preferred == "dwd_station" and safe and safe != preferred else None,
        }
    return rows
