"""Cross-source decisions, warning revisions and history ownership."""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers as ap
from custom_components.lueftungsberater import location, providers
from custom_components.lueftungsberater.auto_polling import _merge_weather_fields
from custom_components.lueftungsberater.history_support import history_cutoffs
from test_v0130_corrections import Lab


@pytest.mark.parametrize("start,end", [(17, 17.1), (24, 23.9)])
async def test_two_independent_air_obstacles(hass, monkeypatch, freezer, start, end):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=start)
    try:
        for temp, pm, co2, expected in [
            (start, 5, 457, True),
            (end, 30.1, 1300, False),
        ]:
            now = dt_util.utcnow()
            weather = providers.WeatherAssessment(
                temperature=temp,
                humidity=65,
                outdoor_co2_ppm=co2,
                outdoor_co2_source="cams_air_quality_model",
                air_quality_index="poor" if pm > 30 else "good",
                air_quality_pollutant="pm2_5",
                air_quality_value=pm,
                air_quality_unit="µg/m³",
                air_quality_values={"pm2_5": pm},
                air_quality_sources={"pm2_5": "cams_air_quality_model"},
            )
            weather.sample_times.update(pm2_5=now, outdoor_co2=now)
            weather.measurement_sources["temperature"] = {
                "observation_at": now.isoformat()
            }
            lab.ext.data.weather = weather
            assert (await lab.tick(1400, 30))[-1] is expected
        assert lab.c.data.result.room_recommendation_key == "room_watch"
        assert (
            lab.a.extra_state_attributes["native_ventilation_recommendation_key"]
            == "short_observation"
        )
    finally:
        await lab.close()


@pytest.mark.parametrize("change", [True, False])
async def test_same_entity_name_after_replacement(hass, monkeypatch, freezer, change):
    registry = er.async_get(hass)
    original = registry.async_get_or_create(
        "sensor", "demo", "first", suggested_object_id="co2"
    )
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer)
    try:
        await lab.tick(1500)
        assert lab.c._co2_high_band
        if change:
            registry.async_remove(original.entity_id)
            hass.states.async_remove(original.entity_id)
            await hass.async_block_till_done()
            new = registry.async_get_or_create(
                "sensor", "demo", "new", suggested_object_id="co2"
            )
            assert new.entity_id == original.entity_id and new.id != original.id
        await lab.tick(1370)
        assert lab.c._co2_high_band is not change
    finally:
        await lab.close()


@pytest.mark.parametrize(
    "first,second,age,expected",
    [
        ("sunny", "hail", 5, "hail"),
        ("sunny", "hail", 60, "sunny"),
        ("sunny", "hail", 70, "sunny"),
        ("hail", "sunny", 5, "hail"),
    ],
)
async def test_condition_from_active_reserve(hass, first, second, age, expected):
    now = dt_util.utcnow()

    def observation(station, distance, minutes, condition):
        meta = {
            "provider": "dwd_station",
            "station_id": station,
            "distance_km": distance,
            "observation_at": (now - timedelta(minutes=minutes)).isoformat(),
            "fetched_at": now.isoformat(),
        }
        return ap.AutoWeatherData(
            "dwd_station",
            now,
            condition=condition,
            measurement_sources={"condition": meta},
        )

    old = observation("A", 1, 60, first)
    current = observation("B", 2, age, second)
    _merge_weather_fields(old, current, now)
    assert current.condition == expected
    primary = observation("A", 1, 0, "sunny")
    _merge_weather_fields(current, primary, now)
    assert primary.condition == "sunny"


@pytest.mark.parametrize("age", [-5, 0, 5])
async def test_changed_footprint_requires_new_revision(hass, monkeypatch, freezer, age):
    now = dt_util.utcnow()
    point = location.EffectiveLocation(50.5, 6.5, 60, "DE", "device_tracker.test", now)
    state = ap.AutoProviderState()
    current = False

    async def read(_, url, **kwargs):
        if "/dashboard/" in url:
            data = {"valid": True, "provider": "mowas"}
            return [
                {"id": "mow.home", "payload": {"version": str(current), "data": data}}
            ]
        if url.endswith(".geojson"):
            x = 8 if current else 6
            return {
                "type": "Polygon",
                "coordinates": [[[x, 50], [x, 51], [x + 1, 51], [x + 1, 50], [x, 50]]],
            }
        return {
            "identifier": "mow.home",
            "sender": "regional",
            "status": "Actual",
            "sent": (now + timedelta(minutes=age if current else 0)).isoformat(),
            "info": [{"event": "Rauch", "instruction": "Fenster schließen."}],
        }

    monkeypatch.setattr(ap, "_get_json", read)
    monkeypatch.setattr(
        ap, "_resolve_nina_region_arses", AsyncMock(return_value=["123456789000"])
    )
    state.warning = await ap._fetch_nina_warnings(hass, None, point, state)
    assert state.warning.warnings[0].instruction
    current = True
    freezer.tick(timedelta(minutes=5))
    result = await ap._fetch_nina_warnings(hass, None, point, state)
    assert result.available is (age > 0)


def test_cutoff_only_for_replaced_sensor():
    now = dt_util.utcnow()
    before = {"o3_out": "sensor.a", "temp_out": "sensor.t"}
    after = {**before, "o3_out": "sensor.b"}
    result = history_cutoffs(before, after, {"temp_out": 10}, now)
    assert result == {"o3_out": int(now.timestamp() * 1000), "temp_out": 10}
    assert history_cutoffs(after, after, result, now + timedelta(hours=2)) == result
