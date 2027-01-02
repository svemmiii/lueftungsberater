"""Publish safety observations while independent initial requests are pending."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import CoreState
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import airing, auto_polling, coordinator, outside
from custom_components.lueftungsberater import auto_providers as ap
from custom_components.lueftungsberater.binary_sensor import recommendation_state
from custom_components.lueftungsberater.const import DOMAIN
from custom_components.lueftungsberater.location import effective_location
from custom_components.lueftungsberater.notifications import _assistant_warning_fingerprint
from custom_components.lueftungsberater.providers import WarningAssessment, weather_assessment


def _entry(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, title="Local",
        data={"weather_source_mode": "auto", "warning_source_mode": "auto",
              "notify_target": "notify.test"},
        subentries_data=[{
            "subentry_type": "room", "title": "Room", "unique_id": None,
            "data": {"indoor_temperature": "sensor.t", "indoor_humidity": "sensor.h",
                     "co2_entity": "sensor.co2", "window_entities": ["binary_sensor.window"]},
        }],
    )
    entry.add_to_hass(hass)
    entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    return entry


def _observation():
    station = ap.DwdStation("A001", "Test", 51, 8)
    data = {"present_weather": "29", "dry_bulb_temperature_at_2_meter_above_ground": "18",
            "relative_humidity": "55", "__observation_at": dt_util.utcnow().isoformat()}
    return [(station, 5.)], [(station, 5., data)]


@pytest.mark.parametrize("first", ["warnings", "observations"])
@pytest.mark.parametrize("window", ["open", "opening", "closed"])
@pytest.mark.parametrize("partial", [False, True])
async def test_hail_before_air_data(
    hass, enable_custom_integrations, monkeypatch, first, window, partial,
):
    monkeypatch.setattr(hass, "state", CoreState.not_running)
    entry = _entry(hass)
    subentry = next(iter(entry.subentries.values()))
    for sensor, value, unit in (("t", "22", "°C"), ("h", "50", "%"), ("co2", "1750", "ppm")):
        hass.states.async_set(f"sensor.{sensor}", value, {"unit_of_measurement": unit})
    contact = "binary_sensor.window"
    hass.states.async_set(contact, "on" if window == "open" else "off", {"device_class": "window"})
    hass.states.async_set("notify.test", "idle")
    calls = []
    release = {key: asyncio.Event() for key in ("warnings", "observations", "air_stations")}
    done = {key: asyncio.Event() for key in release}
    final_station = asyncio.Event()
    real_job = auto_polling.AutomaticPolling._job

    async def send(call):
        calls.append(call.data["message"])

    async def job(self, name, **kwargs):
        if name not in release:
            return True
        await release[name].wait()
        result = name == "air_stations" or await real_job(self, name, **kwargs)
        done[name].set()
        return result

    async def observations(*args, on_progress):
        value = _observation()
        if partial:
            await on_progress(value)
            done["observations"].set()
            await final_station.wait()
        return value

    async def warnings(*args):
        return ap.AutoWarningData("nina_auto", dt_util.utcnow(), True, "DE", warnings=[])

    monkeypatch.setattr(auto_polling.AutomaticPolling, "_job", job)
    monkeypatch.setattr(auto_polling, "coordinate_country", lambda *_: "DE")
    monkeypatch.setattr(ap, "_fetch_auto_warning", warnings)
    monkeypatch.setattr(ap, "_fetch_dwd_observations", observations)
    hass.services.async_register("notify", "send_message", send)
    try:
        async with asyncio.timeout(10):
            coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
            await airing.async_get_or_create_tracker(hass, entry, subentry)
            room = await coordinator.async_get_or_create_room_coordinator(hass, entry, subentry)
            room.enable_notifications()
            decisions = []
            remove = room.async_add_listener(
                lambda: decisions.append(recommendation_state(room.data.result))
            )

            async def check_locked(opened):
                assert coord.data.weather.startup_pending
                assert coord.data.weather.weather_hard_lock
                assert room.data.values["window_open"] is opened
                assert room.data.result.safety_lock and recommendation_state(room.data.result) is False
                assert room.data.result.recommendation_key == ("close_now" if opened else "keep_closed")
                await asyncio.gather(*room._notification_tasks)
                assert len(calls) == int(opened)

            try:
                for source in (first, "warnings" if first == "observations" else "observations"):
                    release[source].set()
                    await done[source].wait()
                    if done["observations"].is_set():
                        await check_locked(window == "open")
                    else:
                        assert room.data.result is None
                if window == "opening":
                    monkeypatch.setattr(hass, "state", CoreState.running)
                    changed = asyncio.Event()
                    unsub = room.async_add_listener(changed.set)
                    try:
                        hass.states.async_set(contact, "on", {"device_class": "window"})
                        await changed.wait()
                    finally:
                        unsub()
                    await check_locked(True)
                final_station.set()
                release["air_stations"].set()
                await coord._location_task
                await asyncio.gather(*room._notification_tasks)
                assert not coord.data.weather.startup_pending
                assert room.data.result.safety_lock and True not in decisions
                assert len(calls) == int(window != "closed")
            finally:
                remove()
    finally:
        final_station.set()
        for event in release.values():
            event.set()
        await coordinator.async_stop_entry_coordinators(hass, entry)
        await airing.async_stop_entry_trackers(hass, entry)
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)
        hass.services.async_remove("notify", "send_message")


@pytest.mark.parametrize("action", ["move", "stop"])
async def test_ignore_late_weather(hass, enable_custom_integrations, monkeypatch, action):
    entry = _entry(hass)
    poll = auto_polling.AutomaticPolling(hass, entry, AsyncMock())
    poll.location = effective_location(hass, entry)
    poll.initial_warning_ready = AsyncMock()

    async def observations(*args, on_progress):
        if action == "move":
            poll.generation += 1
            poll.location = replace(poll.location, latitude=53)
        else:
            await poll.close()
        value = _observation()
        await on_progress(value)
        return value

    monkeypatch.setattr(ap, "_fetch_dwd_observations", observations)
    try:
        assert not await poll._job("observations", bootstrap=True)
        assert ap.auto_weather_data(hass, entry) is None
        poll.initial_warning_ready.assert_not_awaited()
        poll.publish.assert_not_awaited()
    finally:
        await poll.close()
        await entry._async_process_on_unload(hass)


@pytest.mark.parametrize("code, danger", [(96, True), (0, False)])
async def test_current_model_before_air_data(hass, enable_custom_integrations, monkeypatch, code, danger):
    entry = _entry(hass)
    poll = auto_polling.AutomaticPolling(hass, entry, AsyncMock())
    poll.location = effective_location(hass, entry)
    events = []

    async def publish():
        events.append(weather_assessment(hass, entry).weather_hard_lock)

    async def forecast(*args, **kwargs):
        now = dt_util.utcnow()
        return {
            "timezone": "UTC", "current": {"weather_code": code, "time": now.timestamp()},
            "hourly": {
                "time": [(now + timedelta(hours=i)).timestamp() for i in range(36)],
                "temperature_2m": [18] * 36, "relative_humidity_2m": [55] * 36,
                "precipitation": [0] * 36, "precipitation_probability": [0] * 36,
                "wind_speed_10m": [10] * 36, "wind_gusts_10m": [20] * 36, "weather_code": [0] * 36,
            },
        }

    poll.initial_warning_ready = publish
    monkeypatch.setattr(ap, "_get_json", forecast)
    try:
        assert await poll._job("forecast", bootstrap=True)
        assert events == [danger]
        assert not poll.ready
        poll.publish.assert_not_awaited()
    finally:
        await poll.close()
        await entry._async_process_on_unload(hass)


def test_weather_warning_identity():
    def fingerprint(provider, *ids):
        snapshot = SimpleNamespace(
            result=SimpleNamespace(mode="wettergefahr"), weather=None,
            warnings=WarningAssessment(provider_domain=provider, warning_ids=set(ids)),
        )
        return _assistant_warning_fingerprint(snapshot, "weather_danger")

    assert fingerprint(None) == fingerprint("nina_auto")
    assert fingerprint("nina_auto", "A") != fingerprint("nina_auto", "B")
    assert fingerprint("nina_auto", "A") != fingerprint("other", "A")
