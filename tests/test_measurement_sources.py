"""Source identity, fallback order and partial notification delivery."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers as ap, notifications
from custom_components.lueftungsberater.auto_polling import _merge_weather_fields
from custom_components.lueftungsberater.co2 import _Co2Store
from custom_components.lueftungsberater.const import CONF_NOTIFY_TARGET, STORAGE_VERSION


@pytest.mark.parametrize("old_source", [None, "sensor.other"])
async def test_unverified_grace(hass, old_source):
    key = "test.co2"
    payload = {"last_valid_value": 2420}
    if old_source:
        payload["entity_id"] = old_source
    await Store(hass, STORAGE_VERSION, key).async_save(payload)
    assert await _Co2Store(hass, key, "sensor.co2").async_load() is None


async def test_registered_source_identity(hass):
    registry = er.async_get(hass)
    row = registry.async_get_or_create("sensor", "demo", "living")
    key = "test.co2"
    store = _Co2Store(hass, key, row.entity_id)
    payload = {
        "last_valid_value": 2420,
        "registry_id": row.id,
        "entity_id": row.entity_id,
    }
    await store.async_save(payload)
    registry.async_update_entity(row.entity_id, new_entity_id="sensor.renamed")
    assert await _Co2Store(hass, key, "sensor.renamed").async_load() == payload
    registry.async_remove("sensor.renamed")
    registry.async_get_or_create(
        "sensor", "demo", "other", suggested_object_id="renamed"
    )
    assert await _Co2Store(hass, key, "sensor.renamed").async_load() is None


@pytest.mark.parametrize("provider", ["dwd_station", "dwd_icon"])
def test_hail_survives_partial_or_older_sample(provider):
    now = dt_util.utcnow()
    meta = {
        "provider": provider,
        "observation_at": now.isoformat(),
        "fetched_at": now.isoformat(),
        "distance_km": 1,
        "station_id": "A",
    }
    earlier = dict(meta, observation_at=(now - timedelta(minutes=5)).isoformat())
    prior = ap.AutoWeatherData(
        "local",
        now,
        condition="hail",
        wind_gust_kmh=102,
        measurement_sources={"condition": meta, "wind_gust": meta},
    )
    update = ap.AutoWeatherData(
        "local", now, temperature=20, measurement_sources={"temperature": meta}
    )
    if provider == "dwd_icon":
        prior.model_fallback = {"condition": ("hail", meta), "wind_gust": (102, meta)}
        update.model_fallback = {
            "condition": ("sunny", earlier),
            "wind_gust": (20, earlier),
        }
    _merge_weather_fields(prior, update, now)
    assert (update.temperature, update.condition, update.wind_gust_kmh) == (
        20,
        "hail",
        102,
    )


def test_model_only_after_station_expiry():
    now = dt_util.utcnow()
    old = {
        "provider": "dwd_station",
        "observation_at": (now - timedelta(hours=3)).isoformat(),
        "fetched_at": now.isoformat(),
    }
    model = {
        "provider": "dwd_icon",
        "observation_at": now.isoformat(),
        "fetched_at": now.isoformat(),
    }
    prior = ap.AutoWeatherData(
        "local", now, condition="sunny", measurement_sources={"condition": old}
    )
    update = ap.AutoWeatherData(
        "local", now, model_fallback={"condition": ("hail", model)}
    )
    _merge_weather_fields(prior, update, now)
    assert update.condition == "hail"
    assert update.measurement_sources["condition"] == model


async def test_retry_only_failed_recipients(hass, monkeypatch):
    groups = {lang: ["notify." + lang] for lang in ("de", "en", "tr")}
    monkeypatch.setattr(
        notifications, "_target_languages", AsyncMock(return_value=groups)
    )
    monkeypatch.setattr(notifications, "_message", lambda *_: ("title", "body"))
    calls = []

    async def send(call):
        target = call.data["entity_id"]
        calls.append(target)
        if target == "notify.en" and calls.count(target) == 1:
            raise RuntimeError("offline")

    hass.services.async_register("notify", "send_message", send)
    owner = SimpleNamespace(data={CONF_NOTIFY_TARGET: "notify.family"})
    args = hass, owner, SimpleNamespace(title="room"), "air_danger"
    state = {}
    assert not await notifications._async_send(*args, delivery=state)
    assert calls == ["notify.de", "notify.en", "notify.tr"]
    assert not await notifications._async_send(*args, delivery=state)
    assert len(calls) == 3
    state["retry_at"] = 0
    assert await notifications._async_send(*args, delivery=state)
    assert calls == ["notify.de", "notify.en", "notify.tr", "notify.en"]


@pytest.mark.parametrize("field", ["temperature", "wind_speed"])
async def test_benign_pm_change_cannot_confirm_weather(
    hass, monkeypatch, freezer, field
):
    from custom_components.lueftungsberater import providers
    from test_v0130_corrections import Lab

    lab = Lab()
    await lab.start(hass, monkeypatch, freezer)
    try:
        await lab.tick(1400)
        base = dt_util.utcnow()

        def sample(index, pm):
            freezer.tick(timedelta(seconds=15))
            temp = (16.1 if index else 16) if field == "temperature" else 17
            wind = (49.9 if index else 50) if field == "wind_speed" else 10
            weather = providers.WeatherAssessment(
                temperature=temp,
                humidity=65,
                wind_speed_kmh=wind,
                outdoor_co2_ppm=457,
                air_quality_index="good" if pm > 5 else "very_good",
                air_quality_pollutant="pm2_5",
                air_quality_value=pm,
                air_quality_values={"pm2_5": pm},
                air_quality_unit="µg/m³",
                air_quality_sources={"pm2_5": "cams_air_quality_model"},
                sample_times={"pm2_5": dt_util.utcnow()},
                measurement_sources={
                    field: {
                        "provider": "dwd_icon",
                        "observation_at": (base + timedelta(seconds=index)).isoformat(),
                    }
                },
            )
            providers._apply_live_weather_safety(
                weather, "sunny", condition_source="dwd_icon"
            )
            lab.ext.data.weather = weather
            lab.c._handle_tracker_change()
            return lab.b.is_on

        assert not sample(0, 5)
        assert not sample(1, 5.1)
        assert not sample(1, 5.1)
        assert sample(2, 5.1)
    finally:
        await lab.close()


@pytest.mark.parametrize("latitude", [50.50005, 50.53, 51.2])
async def test_warning_revision_after_move(hass, monkeypatch, freezer, latitude):
    from custom_components.lueftungsberater.location import EffectiveLocation

    state = ap.AutoProviderState()
    now = dt_util.utcnow()
    geometry = {
        "type": "Polygon",
        "coordinates": [[[6, 50], [6, 51], [7, 51], [7, 50], [6, 50]]],
    }
    version = "2"

    async def read(_, url, **kwargs):
        if "/dashboard/" in url:
            data = {"valid": True, "provider": "mowas"}
            return [{"id": "mow.test", "payload": {"version": version, "data": data}}]
        if url.endswith(".geojson"):
            return geometry
        current = version == "2"
        sent = now if current else now - timedelta(minutes=10)
        return {
            "identifier": "mow.test",
            "status": "Actual",
            "sender": "regional",
            "sent": sent.isoformat(),
            "info": [{"event": "Rauch", "instruction": "Fenster schließen."}]
            if current
            else [{"event": "Verkehr", "headline": "Stau"}],
        }

    async def at(lat):
        point = EffectiveLocation(
            lat, 6.5, 60, "DE", "device_tracker.test", dt_util.utcnow()
        )
        return await ap._fetch_nina_warnings(hass, None, point, state)

    monkeypatch.setattr(ap, "_get_json", read)
    monkeypatch.setattr(
        ap, "_resolve_nina_region_arses", AsyncMock(return_value=["123456789000"])
    )
    initial = await at(50.5)
    assert initial.warnings[0].instruction
    freezer.tick(timedelta(minutes=5))
    version = "1"
    result = await at(latitude)
    if latitude > 51:
        assert result.available and not result.warnings
    else:
        assert result.warnings[0].issued_at == initial.warnings[0].issued_at
        assert result.warnings[0].evidence_at == initial.warnings[0].evidence_at
        assert result.warnings[0].instruction == initial.warnings[0].instruction
