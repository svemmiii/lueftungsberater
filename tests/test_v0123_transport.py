"""HA registry-independent tests of publication, storage and remote delivery."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from custom_components.lueftungsberater import remote
from custom_components.lueftungsberater.api import _export_attributes
from custom_components.lueftungsberater.const import DOMAIN
from custom_components.lueftungsberater.coordinator import (
    LueftungsberaterRoomCoordinator,
)
from custom_components.lueftungsberater.models import RoomInput
from custom_components.lueftungsberater.sensor import (
    RoomAdvisorSensor,
    HistoryRoomSensor,
)
from test_v0123_rotation import snapshot


def measured():
    data = RoomInput(21, 70, 19, 40, co2=2200)
    snap = snapshot(data)
    snap.values.update(
        {
            "temperature_inside": 21,
            "humidity_inside": 70,
            "temperature_outside": 19,
            "humidity_outside": 40,
            "co2_ppm": 2200,
            "has_co2": True,
            "window_open": False,
            "open_minutes": None,
            "hours_since_last_airing": None,
            "last_confirmed_airing": None,
            "target_temperature": 21,
            "has_window_contacts": True,
            "window_data_status": "current",
        }
    )
    return snap


async def test_real_timer_restart_history_and_remote_loss(hass, freezer):
    entry = MockConfigEntry(domain=DOMAIN, data={"display_mode": "room_air"})
    entry.add_to_hass(hass)
    room = SimpleNamespace(subentry_id="two", title="Two", data={})
    now = dt_util.utcnow()
    first = LueftungsberaterRoomCoordinator(hass, entry, room)
    first._started = True
    first.data = measured()
    first._present(first.data, now)
    assert first._reason_due == now.timestamp() + 3600
    assert first.data.values["_display_reason"]["category"] == "inside_co2"
    freezer.tick(timedelta(minutes=30))
    await first.async_shutdown()
    assert first._reason_unsub is None
    local = LueftungsberaterRoomCoordinator(hass, entry, room)
    peer = remote.LueftungsberaterRemoteCoordinator(hass, entry)
    try:
        await local._restore_memory()
        local._started = True
        local.data = measured()
        local._present(local.data, dt_util.utcnow())
        assert local._reason_due == now.timestamp() + 3600
        advisor = RoomAdvisorSensor(entry, room, local)
        advisor.hass = hass
        history = HistoryRoomSensor(entry, room, local, "decision")
        before = (history.native_value, history.extra_state_attributes)
        start = advisor.extra_state_attributes
        freezer.tick(timedelta(seconds=1799))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        assert advisor.extra_state_attributes["reason"] == start["reason"]
        freezer.tick(timedelta(seconds=1))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        end = advisor.extra_state_attributes
        assert end["reason_category"] == "humidity"
        assert start["reason"] != end["reason"]
        assert before == (history.native_value, history.extra_state_attributes)
        export = _export_attributes(end, "°C", remote_export=True)
        assert not any(key.startswith("source_") for key in export)
        assert export["display_reason_args"] == end["display_reason_args"]
        payload = {"instances": [{"rooms": [{"attributes": export}]}]}
        error = remote.RemoteConnectionError("simulated offline")
        fetch = AsyncMock(side_effect=[payload, error, error, payload])
        with patch.object(remote, "async_fetch_remote_snapshot", fetch):
            peer.data = await peer._async_update_data()
            assert (await peer._async_update_data()).available
            freezer.tick(timedelta(minutes=4))
            assert not (await peer._async_update_data()).available
            restored = await peer._async_update_data()
            assert restored.available
            assert (
                restored.instances[0]["rooms"][0]["attributes"]["reason"]
                == end["reason"]
            )
        assert fetch.await_count == 4
    finally:
        await local.async_shutdown()
        await peer.async_shutdown()
    assert local._reason_unsub is None


@pytest.mark.parametrize(
    "pollutant,quality,low", [(9, "good", True), (45, "poor", False)]
)
async def test_local_learning_propagation(hass, monkeypatch, pollutant, quality, low):
    from custom_components.lueftungsberater import runtime
    from custom_components.lueftungsberater.providers import (
        WeatherAssessment,
        WarningAssessment,
    )
    from custom_components.lueftungsberater import air_quality
    from test_v0123_air import tracker, START

    learn = tracker(hass)
    for i in range(50):
        learn.observe_scope("a", {"pm2_5": 90}, now=START + timedelta(minutes=30 * i))
    monkeypatch.setattr(air_quality, "location_key", lambda *_: "a")
    monkeypatch.setattr(runtime, "get_air_quality_tracker", lambda *_: learn)
    entry = MockConfigEntry(domain=DOMAIN, data={})
    room = SimpleNamespace(
        data={
            "indoor_temperature": "sensor.t",
            "indoor_humidity": "sensor.h",
            "co2_entity": "sensor.co2",
        },
        subentry_id="z",
    )
    hass.states.async_set("sensor.t", "21", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.h", "48", {"unit_of_measurement": "%"})
    for co2 in (700, 1050, 2101):
        hass.states.async_set("sensor.co2", str(co2), {"unit_of_measurement": "ppm"})
        for lock in (False, True):
            weather = WeatherAssessment(
                temperature=20,
                humidity=42,
                air_quality_index=quality,
                air_quality_pollutant="pm2_5",
                air_quality_value=pollutant,
                air_quality_values={"pm2_5": pollutant},
                weather_danger=lock,
                weather_hard_lock=lock,
            )
            s = runtime.build_room_snapshot(
                hass, entry, room, weather=weather, warnings=WarningAssessment()
            )
            assert s.values["air_quality_low_pollutants"] == ["pm2_5"]
            assert s.values["air_quality_unusually_low"] is low
            assert s.result.safety_lock is lock
            if co2 == 700:
                assert s.result.recommendation_key != "open_now"
            if lock or not low:
                assert s.result.recommendation_key != "open_now"
            from custom_components.lueftungsberater import reason_rotation

            reason_rotation.present(s, "ventilation", {}, START.timestamp())
            if lock:
                assert "_display_reason" not in s.values
            if co2 == 1050 and low and not lock:
                assert s.result.recommendation_key == "open_now"
                assert s.values["_display_reason"]["variant"] == "opportunity"
            if co2 == 700 or not low:
                assert (
                    s.values.get("_display_reason", {}).get("variant") != "opportunity"
                )
