"""Real coordinator regressions for every previously oscillating binary decision."""

from datetime import timedelta
from types import MappingProxyType, SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import airing, coordinator, providers
from custom_components.lueftungsberater.binary_sensor import (
    RoomRecommendationBinarySensor,
)
from custom_components.lueftungsberater.const import DATA_OUTSIDE_COORDINATORS, DOMAIN


# Signal, two raw inputs, indoor ppm, outside °C, indoor RH, original actions.
CASES = (
    ("co2", 1699.0, 1700.0, 750, 10, 50, False, True),
    ("h", 59.9, 60.0, 1400, 10, 50, False, True),
    ("h", 59.9, 60.0, 1699, 10, 50, False, True),
    ("h", 62.9, 63.0, 750, 10, 50, False, True),
    ("h", 62.9, 63.0, 750, 17, 50, False, True),
    ("ta", 16.0, 16.1, 1400, 17, 50, False, True),
    ("ta", 16.0, 16.1, 1699, 17, 50, False, True),
    ("ta", 25.9, 26.0, 1400, 17, 50, True, False),
    ("ta", 25.9, 26.0, 1699, 17, 50, True, False),
    ("wind", 49.9, 50.0, 1400, 17, 50, True, False),
    ("wind", 49.9, 50.0, 1699, 17, 50, True, False),
    ("wind", 74.9, 75.0, 1800, 17, 50, True, False),
    ("gust", 64.9, 65.0, 1400, 17, 50, True, False),
    ("gust", 64.9, 65.0, 1699, 17, 50, True, False),
    ("gust", 89.9, 90.0, 1800, 17, 50, True, False),
    ("pm25", 30.0, 30.1, 1550, 17, 50, True, False),
    ("pm25", 50.0, 50.1, 750, 17, 50, False, True),
    ("pm25", 50.0, 50.1, 1399, 17, 50, False, True),
    ("pm25", 50.0, 50.1, 1550, 17, 50, False, True),
    ("out_pm25", 30.0, 30.1, 1550, 17, 50, True, False),
    ("pm10", 54.0, 54.1, 1550, 17, 50, True, False),
    ("pm10", 90.0, 90.1, 750, 17, 50, False, True),
    ("pm10", 90.0, 90.1, 1399, 17, 50, False, True),
    ("pm10", 90.0, 90.1, 1550, 17, 50, False, True),
    ("out_pm10", 54.0, 54.1, 1550, 17, 50, True, False),
    ("formaldehyde", 0.1, 0.101, 1550, 17, 50, True, False),
    ("formaldehyde", 0.2, 0.201, 750, 17, 50, False, True),
    ("formaldehyde", 0.2, 0.201, 1399, 17, 50, False, True),
    ("formaldehyde", 0.2, 0.201, 1550, 17, 50, False, True),
    ("voc", 3000.0, 3000.1, 1550, 17, 50, True, False),
    ("voc", 10000.0, 10000.1, 750, 17, 50, False, True),
    ("voc", 10000.0, 10000.1, 1399, 17, 50, False, True),
    ("voc", 10000.0, 10000.1, 1550, 17, 50, False, True),
    ("out_voc", 3000.0, 3000.1, 1550, 17, 50, True, False),
    ("no2", 60.0, 60.1, 1550, 17, 50, True, False),
    ("no2", 100.0, 100.1, 750, 17, 50, False, True),
    ("no2", 100.0, 100.1, 1399, 17, 50, False, True),
    ("no2", 100.0, 100.1, 1550, 17, 50, False, True),
    ("out_no2", 60.0, 60.1, 1550, 17, 50, True, False),
    ("out_o3", 144.0, 144.1, 1550, 17, 50, True, False),
    ("ca", 1449.0, 1450.0, 1550, 17, 50, True, False),
    ("ca", 1999.0, 2000.0, 1900, 17, 50, True, False),
    ("ha", 82.347, 82.447, 750, 20, 75, True, False),
)
UNITS = {
    "co2": "ppm",
    "h": "%",
    "t": "°C",
    "pm25": "µg/m³",
    "pm10": "µg/m³",
    "no2": "µg/m³",
    "o3": "µg/m³",
    "voc": "µg/m³",
    "formaldehyde": "mg/m³",
}


@pytest.mark.parametrize("delay", [1, 15, 60])
@pytest.mark.parametrize("case", CASES)
async def test_two_independent_reports(hass, freezer, delay, case):
    key, low, high, ppm, temp, rh, low_action, high_action = case
    room_config = {
        "indoor_temperature": "sensor.t",
        "indoor_humidity": "sensor.h",
        "co2_entity": "sensor.co2",
        "window_entities": ["binary_sensor.side"],
    }
    options = {
        "entry_kind": "local",
        "display_mode": "room_air",
        "weather_source_mode": "manual",
        "warning_source_mode": "manual",
        "warning_source": "controlled-warning-provider",
    }
    if key.startswith("out_"):
        options["outdoor_" + key[4:]] = "sensor." + key
    elif key in UNITS and key not in ("co2", "h"):
        room_config["indoor_" + key] = "sensor." + key
    owner = ConfigEntry(
        version=1,
        minor_version=16,
        domain=DOMAIN,
        title="Test",
        options={},
        data=options,
        source="user",
        unique_id=None,
        discovery_keys=MappingProxyType({}),
        subentries_data=[
            {
                "title": "Test",
                "subentry_type": "room",
                "unique_id": None,
                "data": room_config,
            }
        ],
    )
    room = next(iter(owner.subentries.values()))
    external = SimpleNamespace(data=None)
    hass.data.setdefault(DOMAIN, {}).setdefault(DATA_OUTSIDE_COORDINATORS, {})[
        owner.entry_id
    ] = external
    c = coordinator.LueftungsberaterRoomCoordinator(hass, owner, room)
    c._memory_store_readonly = True
    binary = RoomRecommendationBinarySensor(owner, room, c)
    binary.hass = hass
    hass.states.async_set("binary_sensor.side", "off")
    tracker = airing.RoomAiringTracker(hass, owner, room)
    tracker._store_readonly = True
    tracker._active = True
    tracker.tracking_started_at = dt_util.utcnow()
    airing._tracker_bucket(hass, owner.entry_id)[room.subentry_id] = tracker
    tracker._contacts = {id_: hass.states.get(id_) for id_ in tracker.windows}
    tracker._async_window_changed(None)
    initial = {"co2": ppm, "h": rh, "t": 21, "ta": temp, "ha": 65}

    def evaluate():
        c.data = c._build_snapshot()
        c._remember_snapshot(c.data)
        return binary.is_on

    def report(value):
        freezer.tick(timedelta(seconds=delay))
        values = {**initial, key: value}
        for name, n in values.items():
            unit = UNITS.get(name.removeprefix("out_"))
            if unit and (name == key or hass.states.get("sensor." + name) is None):
                hass.states.async_set(
                    "sensor." + name, str(n), {"unit_of_measurement": unit}
                )
        weather = providers.WeatherAssessment(
            temperature=values["ta"],
            humidity=values["ha"],
            outdoor_co2_ppm=values.get("ca", 457),
            outdoor_co2_source="cams_air_quality_model",
            wind_speed_kmh=values.get("wind", 0),
            wind_gust_kmh=values.get("gust", 0),
        )
        providers._apply_local_air_quality(hass, owner, weather)
        providers._apply_live_weather_safety(
            weather, "sunny", condition_source="weather.demo"
        )
        stamp = dt_util.utcnow()
        weather.sample_times["outdoor_co2"] = stamp
        weather.measurement_sources = {
            field: {"observation_at": stamp.isoformat()}
            for field in ("wind_speed", "wind_gust", "temperature", "humidity")
        }
        external.data = SimpleNamespace(
            weather=weather, warnings=providers.WarningAssessment()
        )
        return evaluate()

    try:
        # Approaching target from the cold side reverses the temperature pair.
        if key == "ta" and low < 21:
            low, high, low_action, high_action = high, low, high_action, low_action
        assert report(low) is low_action
        assert report(high) is high_action
        for _ in range(3):
            assert report(low) is high_action
            assert c._confirmation is not None
            held = c.data.result
            freezer.tick(timedelta(seconds=delay))
            for meta in external.data.weather.measurement_sources.values():
                meta["fetched_at"] = dt_util.utcnow().isoformat()
            for _ in range(3):
                assert evaluate() is high_action
                assert (
                    c.data.result.room_recommendation_key
                    == held.room_recommendation_key
                )
                assert c.data.result.recommendation_key == held.recommendation_key
            assert report(high) is high_action
            assert c._confirmation is None
        assert report(low) is high_action
        assert report(low) is low_action
        assert c._confirmation is None
        assert report(high) is high_action
        assert report(low) is high_action
        external.data.warnings = providers.WarningAssessment(nina_status="danger")
        assert evaluate() is False and c.data.result.safety_lock
        assert c._confirmation is None
    finally:
        await c.async_shutdown()
        await tracker.async_stop()
