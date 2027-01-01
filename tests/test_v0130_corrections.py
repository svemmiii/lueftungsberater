"""Release, contact and ownership regressions based on the v0.13.0 acceptance cases."""

from datetime import timedelta
from homeassistant.util import dt as dt_util
from types import SimpleNamespace

import pytest
from custom_components.lueftungsberater import coordinator, language_packs, providers
from custom_components.lueftungsberater.binary_sensor import (
    RoomRecommendationBinarySensor,
)
from custom_components.lueftungsberater.sensor import RoomAdvisorSensor
from custom_components.lueftungsberater.const import DOMAIN, DATA_CO2_TRACKERS
from custom_components.lueftungsberater.co2 import RoomCo2Tracker
from test_v0123_observed import ROOF, SIDE, change, register, room_setup


def transitions(values):
    return sum(a != b for a, b in zip(values, values[1:]))


class Lab:
    async def start(self, hass, monkeypatch, freezer, outside=17, window=SIDE, rh=65):

        self.hass = hass
        self.freezer = freezer
        self.window = window
        self.owner, self.room = room_setup(hass, (window,))
        self.ext = SimpleNamespace(
            data=SimpleNamespace(
                weather=providers.WeatherAssessment(temperature=outside, humidity=rh),
                warnings=providers.WarningAssessment(),
            )
        )
        monkeypatch.setattr(coordinator, "get_outside_coordinator", lambda *_: self.ext)
        language_packs._prepare("de")
        language_packs._prepare("en")
        for k, v, u in [("t", 21, "°C"), ("h", 50, "%"), ("co2", 650, "ppm")]:
            hass.states.async_set("sensor." + k, str(v), {"unit_of_measurement": u})
        self.tracker = await register(hass, self.owner, self.room)
        self.co = RoomCo2Tracker(hass, self.owner, self.room)
        await self.co.async_initialize()
        hass.data[DOMAIN][self.owner.entry_id][DATA_CO2_TRACKERS] = {
            self.room.subentry_id: self.co
        }
        self.setup()

    def setup(self):
        self.c = coordinator.LueftungsberaterRoomCoordinator(
            self.hass, self.owner, self.room
        )
        self.c._started = True
        self.b = RoomRecommendationBinarySensor(self.owner, self.room, self.c)
        self.a = RoomAdvisorSensor(self.owner, self.room, self.c)
        self.b.hass = self.a.hass = self.hass

    async def reload(self, seconds):
        await self.c.async_shutdown()
        self.freezer.tick(timedelta(seconds=seconds))
        self.setup()
        await self.c._restore_memory()

    async def close(self):
        await self.c.async_shutdown()
        await self.tracker.async_stop()
        await self.co.async_stop()

    async def tick(self, n, seconds=1, open_window=None):
        self.freezer.tick(timedelta(seconds=seconds))
        if open_window is not None:
            change(self.hass, self.window, open_window)
        self.hass.states.async_set("sensor.co2", str(n), {"unit_of_measurement": "ppm"})
        await self.hass.async_block_till_done()
        self.tracker._sync_timers()
        self.c._handle_tracker_change()
        result = self.c.data.result

        line = (
            result.room_status_color,
            result.room_recommendation_key,
            result.color,
            self.a.native_value,
            self.b.is_on,
        )
        return line

    async def finish(self, trigger=1400, target=1200):
        await self.tick(trigger)
        await self.tick(trigger, 1, True)
        await self.tick(target, 120)
        await self.tick(target, 181)
        await self.tick(target, 1, False)

    async def cycle(self, lo, hi, repeat=60, seconds=1):
        tests = []
        for i, n in enumerate([lo, hi] * repeat):
            tests.append(await self.tick(n, seconds))
        return tests


@pytest.mark.parametrize("window", [SIDE, ROOF])
async def test_rearm(hass, monkeypatch, freezer, window):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, window=window)
    try:
        await lab.finish()
        assert lab.c._co2_hysteresis.rearm_threshold_ppm == 1400
        checks = await lab.cycle(1399, 1400)
        assert transitions([x[-1] for x in checks]) == 1
    finally:
        await lab.close()


async def test_duplicate_evaluation_and_independent_report(hass, monkeypatch, freezer):
    from unittest.mock import AsyncMock, patch
    from homeassistant.config_entries import ConfigEntryState

    freezer.move_to("2026-12-23 11:30:00+00:00")
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    lab.ext.async_request_refresh = AsyncMock()
    lab.ext.async_add_listener = lambda *_: lambda: None
    monkeypatch.setattr(
        coordinator,
        "async_get_or_create_outside_coordinator",
        AsyncMock(return_value=lab.ext),
    )
    lab.c._started = False
    try:
        lab.owner._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
        await lab.c.async_start()

        async def sample(ppm):
            freezer.tick(timedelta(seconds=2))
            hass.states.async_set(
                "sensor.co2", str(ppm), {"unit_of_measurement": "ppm"}
            )
            await hass.async_block_till_done()
            return lab.b.is_on

        with patch.object(
            lab.c, "_build_snapshot", wraps=lab.c._build_snapshot
        ) as build:
            assert await sample(1700) is True
            assert await sample(1699) is True
            assert build.call_count == 2
        for _ in range(10):
            lab.c._handle_tracker_change()
            assert lab.b.is_on is True
        assert await sample(1699) is False
        assert lab.c._report_unsub is None
        assert await sample(1700) is True
        assert await sample(1600) is False
        assert await sample(1700) is True
        assert await sample(1699) is True
        assert await sample(2000.1) is True
        assert lab.c.data.result.co2_status == "critical"
        assert lab.c._confirmation is None
        assert await sample(1700) is True
        assert await sample(1699) is True
        change(hass, SIDE, True)
        await hass.async_block_till_done()
        assert lab.c.data.values["window_open"] is True
        assert lab.c._confirmation is None
    finally:
        await lab.close()


async def test_night_start_refreshes_once(hass, monkeypatch, freezer):
    from unittest.mock import AsyncMock
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.util import dt as dt_util

    freezer.move_to("2026-12-23 11:30:00+00:00")
    start = dt_util.now().replace(hour=22, minute=0, second=0, microsecond=0)
    freezer.move_to(dt_util.as_utc(start - timedelta(seconds=10)))
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    lab.ext.async_add_listener = lambda *_: lambda: None
    lab.ext.async_request_refresh = AsyncMock()
    monkeypatch.setattr(coordinator, "async_get_or_create_outside_coordinator", AsyncMock(return_value=lab.ext))
    lab.c._started = False
    try:
        lab.owner._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
        await lab.c.async_start()
        lab.ext.async_request_refresh.assert_not_awaited()
        for _ in range(10):
            freezer.tick(timedelta(seconds=2))
            await hass.async_block_till_done()
        lab.ext.async_request_refresh.assert_awaited_once()
    finally:
        await lab.close()


@pytest.mark.parametrize("duration", [125, 179, 299, 300])
async def test_no_rebound_from_aborted_session(hass, monkeypatch, freezer, duration):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer)
    try:
        for _ in range(2):
            await lab.tick(1400)
            await lab.tick(1400, 1, True)
            await lab.tick(1200, 1)
            await lab.tick(1200, duration - 1, False)
            assert lab.tracker.last_session_was_aborted is (duration < 300)
            if duration < 300:
                assert lab.c._co2_hysteresis.last_completed_at is None
            await lab.tick(1400)
        assert bool(lab.c._co2_hysteresis.high_load_until) is (duration >= 300)
    finally:
        await lab.close()


async def test_unrelated_report(hass, monkeypatch, freezer):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    try:
        assert (await lab.tick(1700))[-1] is True
        assert (await lab.tick(1699))[-1] is True
        freezer.tick(timedelta(seconds=2))
        hass.states.async_set("sensor.h", "50.1", {"unit_of_measurement": "%"})
        lab.c._handle_tracker_change()
        assert lab.b.is_on is True
        assert (await lab.tick(1699))[-1] is False
    finally:
        await lab.close()


async def test_cached_weather(hass, monkeypatch, freezer):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=17)
    try:
        await lab.tick(1500)

        def wind(speed, stamp):
            freezer.tick(timedelta(seconds=2))
            lab.ext.data.weather = w = providers.WeatherAssessment(
                temperature=17, humidity=65, wind_speed_kmh=speed
            )
            w.measurement_sources["wind_speed"] = {
                "observation_at": stamp.isoformat(),
                "fetched_at": dt_util.utcnow().isoformat(),
            }
            providers._apply_live_weather_safety(
                w, "sunny", condition_source="weather.demo"
            )
            lab.c._handle_tracker_change()
            return lab.b.is_on

        assert wind(50, dt_util.utcnow()) is False
        stamp = dt_util.utcnow()
        assert wind(49.9, stamp) is False
        assert wind(49.9, stamp) is False
        assert (await lab.tick(1501))[-1] is False
        assert wind(49.9, dt_util.utcnow()) is True
    finally:
        await lab.close()
