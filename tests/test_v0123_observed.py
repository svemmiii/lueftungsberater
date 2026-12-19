"""Observed time, contact identity, GPS clock and rain attribution."""
from datetime import timedelta
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import (
    airing, api, coordinator, language_packs, location, outside, providers,
)
from custom_components.lueftungsberater.binary_sensor import RoomRecommendationBinarySensor
from custom_components.lueftungsberater.const import CONF_WINDOWS, DATA_TRACKERS, DOMAIN
from custom_components.lueftungsberater.sensor import RoomAdvisorSensor, RoomAiringStatusSensor
from test_providers import FakeHass, FakeState

ROOF, SIDE = "cover.roof", "binary_sensor.side"
CASES = [(SIDE,), (ROOF,), (SIDE, ROOF), (ROOF, SIDE)]


def room_setup(hass, sensors):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    room = SimpleNamespace(
        title="Living", subentry_id="living", data={
            CONF_WINDOWS: list(sensors), "indoor_temperature": "sensor.t",
            "indoor_humidity": "sensor.h", "co2_entity": "sensor.co2",
        },
    )
    for key in sensors:
        change(hass, key, False)
    return entry, room


def change(hass, key, opened):
    if key.startswith("cover."):
        hass.states.async_set(key, "opening" if opened else "closing",
                              {"current_position": 30 if opened else 0})
    else:
        hass.states.async_set(key, "on" if opened else "off")


async def register(hass, entry, room):
    t = airing.RoomAiringTracker(hass, entry, room)
    await t.async_initialize()
    hass.data.setdefault(DOMAIN, {}).setdefault(entry.entry_id, {})[DATA_TRACKERS] = {
        room.subentry_id: t
    }
    return t


@pytest.mark.parametrize("sensors", CASES)
async def test_status_boundary(hass, freezer, sensors):
    entry, room = room_setup(hass, sensors)
    local = coordinator.LueftungsberaterRoomCoordinator(hass, entry, room)
    status = RoomAiringStatusSensor(entry, room, local)
    status.hass = hass
    assert status.native_value is None
    t = await register(hass, entry, room)
    try:
        assert status.native_value == "closed"
        key = sensors[0]
        change(hass, key, True)
        if len(sensors) > 1:
            hass.states.async_set(sensors[1], "unknown")
        await hass.async_block_till_done()
        assert (status.native_value, t.data_status) == ("airing", "current")
        assert t.partial_outage == (len(sensors) > 1)
        freezer.tick(timedelta(seconds=299))
        hass.states.async_set(key, "unavailable")
        await hass.async_block_till_done()
        freezer.tick(timedelta(seconds=119, microseconds=999999))
        assert (status.native_value, t.data_status) == ("airing", "grace")
        assert t.current_open_minutes == 299 / 60 and not t.current_airing_qualified
        freezer.tick(timedelta(microseconds=1))
        assert (status.native_value, t.data_status) == (None, "unavailable")
        freezer.tick(timedelta(seconds=1))
        assert status.native_value is None
        change(hass, key, True)
        await hass.async_block_till_done()
        assert status.native_value == "airing"
        for k in sensors:
            change(hass, k, False)
        await hass.async_block_till_done()
        assert status.native_value == "closed" and t.last_confirmed_airing is None
    finally:
        await t.async_stop()
        await local.async_shutdown()


@pytest.mark.parametrize("sensors", CASES)
@pytest.mark.parametrize("gap", ["continuous", "lost", "stopped"])
@pytest.mark.parametrize("seconds", [299, 300, 301])
async def test_minimum_follows_tracker(hass, freezer, monkeypatch, sensors, gap, seconds):
    entry, room = room_setup(hass, sensors)
    for key, value, unit in (("t", "20", "°C"), ("h", "52", "%"), ("co2", "2200", "ppm")):
        hass.states.async_set("sensor." + key, value, {"unit_of_measurement": unit})
    ext = SimpleNamespace(data=SimpleNamespace(
        weather=providers.WeatherAssessment(temperature=20, humidity=42),
        warnings=providers.WarningAssessment(),
    ))
    monkeypatch.setattr(coordinator, "get_outside_coordinator", lambda *_: ext)
    language_packs._prepare("de")
    t = await register(hass, entry, room)
    local = coordinator.LueftungsberaterRoomCoordinator(hass, entry, room)
    try:
        local._started = True
        local._handle_tracker_change()
        change(hass, sensors[0], True)
        await hass.async_block_till_done()
        local._handle_tracker_change()
        assert local._co2_minimum_airing.started_at
        if gap == "stopped":
            freezer.tick(timedelta(seconds=60))
            await local.async_shutdown()
            await t.async_stop()
            freezer.tick(timedelta(seconds=300))
            t = await register(hass, entry, room)
            local = coordinator.LueftungsberaterRoomCoordinator(hass, entry, room)
            await local._restore_memory()
            local._started = True
        if gap == "lost":
            freezer.tick(timedelta(seconds=250))
            hass.states.async_set(sensors[0], "unknown")
            await hass.async_block_till_done()
            freezer.tick(timedelta(seconds=90))
            local._handle_tracker_change()
            assert local._co2_minimum_airing.started_at is not None
            change(hass, sensors[0], True)
            await hass.async_block_till_done()
            local._handle_tracker_change()
        binary = RoomRecommendationBinarySensor(entry, room, local)
        advisor = RoomAdvisorSensor(entry, room, local)
        binary.hass = advisor.hass = hass
        hass.states.async_set("sensor.co2", "600", {"unit_of_measurement": "ppm"})
        local._handle_tracker_change()
        freezer.tick(timedelta(seconds=seconds - (60 if gap == "stopped" else 0)))
        t._sync_timers()
        local._handle_tracker_change()
        assert t.current_open_minutes == seconds / 60
        assert t.current_airing_qualified == (seconds >= 300)
        assert bool(local._co2_minimum_airing.started_at) == (seconds < 300)
        if seconds < 300:
            assert advisor.native_value == "keep_open" and binary.is_on is True
        else:
            assert advisor.native_value == "can_close" and binary.is_on is False
            hass.states.async_set(sensors[0], "unavailable")
            await hass.async_block_till_done()
            freezer.tick(timedelta(seconds=60))
            local._handle_tracker_change()
            assert t.current_airing_qualified and not local._co2_minimum_airing.started_at
    finally:
        await local.async_shutdown()
        await t.async_stop()


@pytest.mark.parametrize("edition", ["0.12.2", "LOCALGEO", "RECHECK"])
@pytest.mark.parametrize("action", ["same", "rename", "replace", "switch"])
async def test_verified_session_history(hass, freezer, edition, action):
    registry = er.async_get(hass)
    registry.async_get_or_create("binary_sensor", "fixture", "A", suggested_object_id="side")
    second = "binary_sensor.other"
    registry.async_get_or_create("binary_sensor", "fixture", "B", suggested_object_id="other")
    entry, room = room_setup(hass, (SIDE, second) if action == "switch" else (SIDE,))
    change(hass, SIDE, True)
    t = await register(hass, entry, room)
    history = dt_util.utcnow() - timedelta(hours=12)
    t.last_confirmed_airing = history
    freezer.tick(timedelta(seconds=301))
    await t.async_stop()
    seen = t.last_qualified_airing_seen_at
    assert seen
    saved = await t._store.async_load()
    if edition != "RECHECK":
        for key in ("open_members", "contacts_checked_at", "unobserved_seconds"):
            saved.pop(key)
        if edition == "0.12.2":
            saved.pop("open_observed_at")
            saved.pop("cover_states")
        await t._store.async_save(saved)
    freezer.tick(timedelta(seconds=300))
    current = SIDE
    if action == "rename":
        current = "binary_sensor.new_name"
        registry.async_update_entity(SIDE, new_entity_id=current)
        hass.states.async_remove(SIDE)
    if action in ("replace", "switch"):
        current = second
        change(hass, SIDE, False)
        if action == "replace":
            room.data[CONF_WINDOWS] = [second]
    change(hass, current, True)
    t = await register(hass, entry, room)
    try:
        assert t.last_confirmed_airing == history
        assert t.current_airing_qualified == (action in ("same", "rename"))
        assert t.last_qualified_airing_seen_at == seen
        freezer.tick(timedelta(seconds=2))
        change(hass, current, False)
        await hass.async_block_till_done()
        if action in ("replace", "switch"):
            assert t.last_confirmed_airing == history and t.last_qualified_airing_seen_at == seen
            assert t.last_session_duration_minutes == 2 / 60
        else:
            assert t.last_confirmed_airing == dt_util.utcnow()
    finally:
        await t.async_stop()


async def test_original_mobile_clock(hass, freezer):
    tracker = "device_tracker.vehicle"
    entry = MockConfigEntry(domain=DOMAIN, data={location.CONF_LOCATION_TRACKER: tracker})
    entry.add_to_hass(hass)
    coordinator = outside.LueftungsberaterOutsideCoordinator(hass, entry)
    fixed = dt_util.utcnow() - timedelta(minutes=8)

    def send(stamp, lat, source=tracker):
        hass.states.async_set(source, "not_home", {
            "latitude": lat, "longitude": 5.2, "gps_timestamp": stamp.isoformat(),
        })
        return coordinator._candidate_location()

    try:
        initial = send(fixed, 50)
        assert initial.available
        for offset in (-60, 0, 900):
            same = send(fixed + timedelta(seconds=offset), 51)
            assert same == initial and not location.materially_changed(initial, same)
        newer = send(fixed + timedelta(seconds=1), 51)
        assert location.materially_changed(initial, newer)
        hass.states.async_set(tracker, "unavailable")
        freezer.tick(timedelta(minutes=22))
        assert coordinator._candidate_location() == newer
        freezer.tick(timedelta(seconds=1))
        assert coordinator._candidate_location() == newer
        freezer.tick(timedelta(seconds=1))
        assert not coordinator._candidate_location().available
        alt = "device_tracker.alternative"
        hass.config_entries.async_update_entry(entry, data={location.CONF_LOCATION_TRACKER: alt})
        assert not coordinator._candidate_location().available
        assert send(dt_util.utcnow(), 52, source=alt).source == alt
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("local", ["on", "off", "unavailable", "unknown"])
@pytest.mark.parametrize("radar", ["0", "1", "unavailable"])
@pytest.mark.parametrize("forecast", [False, True])
def test_rain_sources(local, radar, forecast):
    rain, current, upcoming = "binary_sensor.rain", "sensor.radar", "sensor.next"
    config = {"weather_entity": "weather.fixture", "manual_outdoor": {"outdoor_rain": rain}}
    entry = SimpleNamespace(data=config)
    now = dt_util.utcnow()
    hass = FakeHass({
        "weather.fixture": FakeState("cloudy", {"temperature": 20, "humidity": 50}),
        rain: FakeState(local), current: FakeState(radar),
        upcoming: FakeState((now + timedelta(minutes=30)).isoformat() if forecast else "unavailable"),
    })
    with (patch.object(providers, "_provider_domain_for_entity", return_value="fixture"),
          patch.object(providers, "_discover_dwd_radar_entities", return_value=(current, upcoming, set())),
          patch.object(providers, "_discover_air_quality", return_value=("unknown", None, None, {}, set()))):
        wx = providers.weather_assessment(hass, entry)
    assert wx.rain_now == (local == "on" or radar == "1")
    assert wx.local_rain is {"on": True, "off": False}.get(local)
    assert wx.rain_now_source == ("dwd_radar" if radar == "1" else
                                   "local" if local in ("on", "off") else "weather")
    assert wx.rain_forecast_source == ("dwd_radar" if forecast else None)
    assert (wx.rain_minutes_until is not None) == forecast
    attrs = {"rain_now_source": wx.rain_now_source, "rain_local": wx.local_rain,
             "source_rain_outside": current, "source_rain_forecast": upcoming, "source_rain_local": rain}
    remote = api._export_attributes(attrs, "°C", remote_export=True, entry_data=config)
    assert remote["rain_now_source"] == wx.rain_now_source and remote["rain_local"] == wx.local_rain
    assert "sensor." not in json.dumps(remote)

