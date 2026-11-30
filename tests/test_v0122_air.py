"""Exercise the scheduled production provider with simulated days of network responses."""
import asyncio
from dataclasses import replace
from datetime import timedelta
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import air_model as model, auto_providers as ap
from custom_components.lueftungsberater.auto_polling import AutomaticPolling
from custom_components.lueftungsberater.const import (
    CONF_MANUAL_OUTDOOR, CONF_OUTDOOR_CO2, CONF_WEATHER_SOURCE_MODE, DOMAIN, WEATHER_SOURCE_AUTO,
)
from custom_components.lueftungsberater.diagnostics import async_get_config_entry_diagnostics
from custom_components.lueftungsberater.runtime import outdoor_co2_reading
from test_auto_weather_resilience import LOCATION, NOW


def payload(now, **overrides):
    return {"timezone": "UTC", "current": {"time": int(now.timestamp()), "pm2_5": 16,
            "pm10": 22, "nitrogen_dioxide": 3.5, "ozone": 65, "carbon_dioxide": 463, **overrides}}


def entry(hass, **data):
    config = MockConfigEntry(domain=DOMAIN, data={CONF_WEATHER_SOURCE_MODE: WEATHER_SOURCE_AUTO, **data})
    config.add_to_hass(hass)
    return config


@pytest.mark.parametrize(("overrides", "status"), [
    ({"carbon_dioxide": None}, "missing"), ({"carbon_dioxide": False}, "invalid"),
    ({"carbon_dioxide": 249}, "invalid"), ({"carbon_dioxide": 2001}, "invalid"),
    ({"carbon_dioxide": "NaN"}, "invalid"), ({"time": None}, "invalid"),
    ({"time": (NOW - timedelta(hours=3)).timestamp()}, "stale"),
    ({"time": (NOW + timedelta(hours=1)).timestamp()}, "invalid"),
])
async def test_per_field_validation(hass, freezer, monkeypatch, overrides, status):
    freezer.move_to(NOW)
    fetch = AsyncMock(return_value=payload(NOW, **overrides))
    monkeypatch.setattr(ap, "_get_json", fetch)
    values, _, co2 = await ap._fetch_coordinate_air_quality(None, LOCATION)
    assert co2 is None and values.status["co2"] == status
    if "time" not in overrides:
        assert values["pm2_5"] == 16 and values.observed_at["pm10"] == NOW


async def test_partial_outage_recovery_and_source_timestamps(hass, freezer, monkeypatch):
    freezer.move_to(NOW)
    config = entry(hass)
    job = AutomaticPolling(hass, config, AsyncMock())
    job.location = LOCATION
    calls = []
    co2 = 463

    async def route(session, url, *, params=None):
        if url == model.META_URL:
            return {}
        calls.append(params["current"])
        return payload(ap.dt_util.utcnow(), carbon_dioxide=co2)

    monkeypatch.setattr(ap, "_get_json", route)
    state = ap._state(hass, config)
    try:
        assert await job._job("air_model", bootstrap=True)
        co2 = None
        freezer.tick(timedelta(minutes=20))
        assert await job._job("air_model", bootstrap=True)
        diagnostics = await async_get_config_entry_diagnostics(hass, config)
        rows = diagnostics["outdoor_air"]["metrics"]
        assert diagnostics["outdoor_air"]["model_response"] == "partial"
        assert rows["co2"]["validity"] == "cached" and rows["co2"]["model_response"] == "missing"
        assert rows["co2"]["age_seconds"] == 1200 and rows["pm2_5"]["age_seconds"] == 0
        assert ap.auto_weather_data(hass, config).outdoor_co2_updated_at == NOW
        assert await job._job("air_model", keys=("co2",), bootstrap=True) is False
        assert calls[-1] == "carbon_dioxide"
        assert ap.auto_weather_data(hass, config).air_quality_updated_at["pm10"] == NOW + timedelta(minutes=20)
        freezer.tick(timedelta(hours=3))
        assert await job._job("air_model", bootstrap=True)
        weather = ap.auto_weather_data(hass, config)
        assert weather.outdoor_co2_ppm is None and weather.air_quality_values["pm10"] == 22
        rows = (await async_get_config_entry_diagnostics(hass, config))["outdoor_air"]["metrics"]
        assert rows["co2"]["validity"] == "stale" and rows["co2"]["actual_source"] is None
        co2 = 478
        freezer.tick(timedelta(minutes=15))
        assert await job._job("air_model", bootstrap=True)
        assert state.air_model.complete and ap.auto_weather_data(hass, config).outdoor_co2_ppm == 478
    finally:
        await job.close()


async def test_three_days_missing_co2_bounded_http_and_metadata(hass, freezer, monkeypatch):
    freezer.move_to(NOW)
    config = entry(hass)
    job = AutomaticPolling(hass, config, AsyncMock())
    job.location = LOCATION
    calls = {"full": 0, "target": 0, "meta": 0}
    until = NOW + timedelta(days=5)
    async def route(session, url, *, params=None):
        if url == model.META_URL:
            calls["meta"] += 1
            return {"last_run_initialisation_time": int(NOW.timestamp()),
                    "last_run_availability_time": int(NOW.timestamp()),
                    "data_end_time": int(until.timestamp()), "update_interval_seconds": 86400}
        calls["target" if params["current"] == "carbon_dioxide" else "full"] += 1
        return payload(ap.dt_util.utcnow(), carbon_dioxide=None)

    monkeypatch.setattr(ap, "_get_json", route)
    state = ap._state(hass, config)
    real_sleep = asyncio.sleep
    async def virtual_sleep(seconds):
        assert seconds == 60
        await real_sleep(0)
    try:
        for _ in range(3 * 24 * 4):
            assert await job._job("air_model", bootstrap=True)
            with patch("custom_components.lueftungsberater.auto_polling.asyncio.sleep", virtual_sleep):
                await job._retry_partial(state)
            await real_sleep(0)
            freezer.tick(timedelta(minutes=15))
        assert calls == {"full": 288, "target": 1, "meta": 12}
        note = (await async_get_config_entry_diagnostics(hass, config))["cams_greenhouse_gas_run"]
        assert note["status"] == "delayed" and note["forecast_end"] == until.isoformat()
    finally:
        await job.close()


async def test_independent_local_reading_and_recovery_match_exported_source(hass):
    entity = "sensor.private_outdoor"
    config = entry(hass, **{CONF_MANUAL_OUTDOOR: {CONF_OUTDOOR_CO2: entity}})
    weather = SimpleNamespace(outdoor_co2_ppm=460, outdoor_co2_source="cams_air_quality_model")
    for state, expected in (("470", (470, entity)), ("unavailable", (460, "cams_air_quality_model")),
                            ("0", (460, "cams_air_quality_model")), ("455", (455, entity))):
        hass.states.async_set(entity, state)
        assert outdoor_co2_reading(hass, config, weather) == expected
        result = await async_get_config_entry_diagnostics(hass, config)
        assert entity not in json.dumps(result)
        assert result["outdoor_air"]["metrics"]["co2"]["preferred_source"] == "local_sensor"
    hass.states.async_set(entity, "unavailable")
    weather.outdoor_co2_ppm = None
    assert outdoor_co2_reading(hass, config, weather) == (None, None)


async def test_reboot_during_network_failure_has_no_stale_values(hass, freezer, monkeypatch):
    freezer.move_to(NOW)
    config = entry(hass)
    job = AutomaticPolling(hass, config, AsyncMock())
    job.location = LOCATION
    async def fail(*args, **kwargs):
        raise OSError("https://secret.invalid/?lat=50&token=private")
    monkeypatch.setattr(ap, "_get_json", fail)
    try:
        for _ in range(2):
            assert not await job._job("air_model", bootstrap=True)
            result = await async_get_config_entry_diagnostics(hass, config)
            assert result["outdoor_air"]["model_response"] == "unavailable"
            assert result["outdoor_air"]["metrics"]["co2"]["model_response"] == "provider_error"
            assert "secret.invalid" not in json.dumps(result)
            assert ap._state(hass, config).air_model.result(NOW) == ({}, {}, None)
            # HA recreates its in-memory domain data on an actual restart.
            hass.data.pop(DOMAIN)
            freezer.tick(timedelta(minutes=15))
    finally:
        await job.close()


async def test_metadata_is_shared_advisory_and_expired_evidence_is_removed(hass, freezer):
    freezer.move_to(NOW)
    fetch = AsyncMock(return_value={"last_run_initialisation_time": int((NOW-timedelta(days=4)).timestamp()),
        "last_run_availability_time": int((NOW-timedelta(days=3)).timestamp()),
        "update_interval_seconds": 86400, "data_end_time": int((NOW+timedelta(minutes=30)).timestamp())})
    meta = model.request_metadata(hass, fetch)
    assert model.request_metadata(hass, fetch) is meta
    await meta.task
    assert fetch.await_count == 1 and meta.status(NOW) == "delayed"
    config = entry(hass)
    state = ap._state(hass, config)
    state.weather = ap.AutoWeatherData("model", NOW, outdoor_co2_ppm=455, outdoor_co2_observed_at=NOW,
                                      outdoor_co2_updated_at=NOW, outdoor_co2_source="cams_air_quality_model")
    assert ap.auto_weather_data(hass, config).outdoor_co2_ppm == 455
    freezer.tick(timedelta(minutes=31))
    assert ap.auto_weather_data(hass, config).outdoor_co2_ppm is None
    assert meta.status(ap.dt_util.utcnow()) == "horizon_ended"
    # A newer, directly timestamped point may reach the data API before the metadata replica.
    state.weather.outdoor_co2_observed_at = ap.dt_util.utcnow()
    assert ap.auto_weather_data(hass, config).outdoor_co2_ppm == 455


async def test_location_cache_shares_identical_queries_and_bounds_mobile_positions(hass):
    fetch = AsyncMock(return_value=({}, {}, None))
    await asyncio.gather(*(model.shared_response(hass, LOCATION, ("co2",), fetch) for _ in range(8)))
    assert fetch.await_count == 1
    for i in range(42):
        await model.shared_response(hass, replace(LOCATION, longitude=i), ("co2",), fetch)
    assert fetch.await_count == 43 and len(hass.data[DOMAIN]["air_model_responses"]) == 32


async def test_station_expiry_selects_existing_model_then_recovers(hass, freezer):
    freezer.move_to(NOW)
    config = entry(hass)
    state = ap._state(hass, config)
    values = ap.TimedValues()
    values["pm10"] = 18
    values.observed_at["pm10"] = values.fetched_at["pm10"] = NOW
    state.air_model.record(("pm10",), (values, {}, None), NOW, NOW)
    earlier = NOW - timedelta(hours=2, minutes=56)
    state.weather = ap.AutoWeatherData("dwd_station", NOW, country="DE", air_quality_values={"pm10": 10},
        air_quality_sources={"pm10": "uba_station:DE123:privatestreet:1km"},
        air_quality_observed_at={"pm10": earlier}, air_quality_updated_at={"pm10": NOW})
    assert ap.auto_weather_data(hass, config).air_quality_values["pm10"] == 10
    freezer.tick(timedelta(minutes=5))
    assert ap.auto_weather_data(hass, config).air_quality_values["pm10"] == 18
    diagnostics = await async_get_config_entry_diagnostics(hass, config)
    assert diagnostics["outdoor_air"]["metrics"]["pm10"]["fallback_reason"] == "no_fresh_station_measurement"
    assert "privatestreet" not in json.dumps(diagnostics)
    state.weather.air_quality_observed_at["pm10"] = ap.dt_util.utcnow()
    assert ap.auto_weather_data(hass, config).air_quality_values["pm10"] == 10


async def test_total_outage_scheduler_bounds_retries_for_three_days(hass, freezer, monkeypatch):
    """Include bootstrap, the regular 15-minute jobs and every early scheduler retry."""
    freezer.move_to(NOW)
    config = entry(hass)
    job = AutomaticPolling(hass, config, AsyncMock())
    state = ap._state(hass, config)
    state.part_errors["air_model"] = "provider_unavailable"
    elapsed, runs = 0, []
    monkeypatch.setattr(job.pacer, "clock", lambda: elapsed)
    async def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds
        freezer.tick(timedelta(seconds=seconds))
    async def failure(name, **kwargs):
        runs.append(elapsed)
        if elapsed >= 72 * 3600:
            job.stopping = True
        return False
    monkeypatch.setattr(job, "_job", failure)
    with patch("custom_components.lueftungsberater.auto_polling.asyncio.sleep", sleep):
        await job._loop("air_model")
    assert 288 <= len(runs) <= 292
    assert all(b - a == 900 for a, b in zip(runs[-90:-1], runs[-89:]))
    await job.close()


async def test_history_follows_actual_local_or_model_source(hass):
    from custom_components.lueftungsberater.api import _history_room_attributes
    from custom_components.lueftungsberater.const import DATA_OUTSIDE_COORDINATORS
    local = "sensor.outside_private"
    config = entry(hass, **{CONF_MANUAL_OUTDOOR: {CONF_OUTDOOR_CO2: local}})
    room = SimpleNamespace(data={}, subentry_id="room")
    weather = SimpleNamespace(outdoor_co2_ppm=465, outdoor_co2_source="cams_air_quality_model")
    hass.data.setdefault(DOMAIN, {}).setdefault(DATA_OUTSIDE_COORDINATORS, {})[config.entry_id] = SimpleNamespace(
        data=SimpleNamespace(weather=weather))
    for state, expected in (("480", local), ("unavailable", None), ("458", local)):
        hass.states.async_set(local, state)
        attrs = _history_room_attributes(hass, config, room, "sensor.advisor")
        assert attrs.get("source_outdoor_co2") == expected
        if expected is None:
            assert "co2_out" in attrs["_history_auto_available"]
