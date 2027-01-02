"""Cold startup must keep unconfirmed sources out of opening recommendations."""

import asyncio

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import CoreState, SupportsResponse
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import auto_polling, outside, remote, safety_state
from custom_components.lueftungsberater.binary_sensor import recommendation_state
from custom_components.lueftungsberater.const import DATA_SAFETY_STATE, DOMAIN
from custom_components.lueftungsberater.providers import WarningAssessment, WeatherAssessment
from custom_components.lueftungsberater.runtime import build_room_snapshot


def _room_entry(hass, data):
    entry = MockConfigEntry(
        domain=DOMAIN, data=data,
        subentries_data=[{
            "subentry_type": "room", "title": "Room", "unique_id": None,
            "data": {"indoor_temperature": "sensor.t", "indoor_humidity": "sensor.h",
                     "co2_entity": "sensor.co2"},
        }],
    )
    entry.add_to_hass(hass)
    entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    hass.states.async_set("sensor.t", "22", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.h", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.co2", "1750", {"unit_of_measurement": "ppm"})
    return entry


def _action(hass, entry, coordinator):
    data = coordinator.data
    snapshot = build_room_snapshot(
        hass, entry, next(iter(entry.subentries.values())),
        weather=data.weather, warnings=data.warnings,
    )
    assert snapshot.values["co2_ppm"] == 1750
    return recommendation_state(snapshot.result), snapshot.result


@pytest.mark.parametrize("saved_lock", [False, True])
async def test_cold_automatic_pending(hass, enable_custom_integrations, monkeypatch, saved_lock):
    monkeypatch.setattr(hass, "state", CoreState.starting)
    entry = _room_entry(hass, {"weather_source_mode": "auto", "warning_source_mode": "auto"})
    key = "auto_warning:50.7:7.1:nina_auto_mowas"
    if saved_lock:
        danger = WarningAssessment(
            safety_source_key=key, provider_availability={key: True},
            nina_status="danger", official_close_instruction=True,
            nina_reason_key="official_close_instruction", warning_ids={"mow.smoke"},
        )
        await safety_state.async_apply_persistent_safety_state(hass, entry, WeatherAssessment(), danger)
        hass.data[DOMAIN].pop(DATA_SAFETY_STATE)

    started = asyncio.Event()
    release = asyncio.Event()

    async def load(self, location):
        started.set()
        await release.wait()

    def warnings(*args):
        if not release.is_set():
            return WarningAssessment(safety_source_key=key, provider_availability={key: False})
        return WarningAssessment(
            safety_source_key=key, provider_availability={key: True},
            nina_status="clear", warning_notice_kind="all_clear", warning_ids={"mow.smoke"},
        )

    monkeypatch.setattr(auto_polling.AutomaticPolling, "start", load)
    monkeypatch.setattr(outside, "warning_assessment", warnings)
    monkeypatch.setattr(
        outside, "weather_assessment", lambda *_: WeatherAssessment(temperature=18, humidity=55)
    )
    try:
        async with asyncio.timeout(10):
            coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
            await started.wait()
            assert coord.data.weather.startup_pending
            assert coord.data.warnings.provider_error == "startup_pending"
            state, result = _action(hass, entry, coord)
            if saved_lock:
                assert state is False and result.safety_lock
                assert result.room_recommendation_key == "keep_closed"
            else:
                assert state is result is None

            release.set()
            await coord._location_task
            assert not coord.data.weather.startup_pending
            assert not coord.data.warnings.provider_error
            assert _action(hass, entry, coord)[0] is True
    finally:
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)


@pytest.mark.parametrize("danger", [False, True])
@pytest.mark.parametrize("first", ["weather", "nina"])
async def test_manual_warning_details_pending(
    hass, enable_custom_integrations, monkeypatch, danger, first
):
    monkeypatch.setattr(hass, "state", CoreState.starting)
    nina = MockConfigEntry(domain="nina", data={})
    nina.add_to_hass(hass)
    warning = er.async_get(hass).async_get_or_create(
        "binary_sensor", "nina", "first", config_entry=nina,
    ).entity_id
    weather = "weather.station"
    hass.states.async_set(warning, "on", {"id": "alert"})
    hass.states.async_set(weather, "sunny", {"temperature": 18, "humidity": 55})
    entry = _room_entry(hass, {"weather_entity": weather, "warning_source": nina.entry_id})
    started = {source: asyncio.Event() for source in ("weather", "nina")}
    release = {source: asyncio.Event() for source in started}
    first_ready = asyncio.Event()
    calls = []

    # Await the first provider's parsed response before refreshing the room.
    name = "async_refresh_nina_details" if first == "nina" else "async_refresh_hourly_forecast"
    refresh = getattr(outside, name)

    async def observe(*args, **kwargs):
        result = await refresh(*args, **kwargs)
        first_ready.set()
        return result

    monkeypatch.setattr(outside, name, observe)

    async def forecast(call):
        calls.append(call.domain)
        started["weather"].set()
        await release["weather"].wait()
        return {weather: {"forecast": []}}

    async def details(call):
        calls.append(call.domain)
        started["nina"].set()
        await release["nina"].wait()
        text = "Lüften Sie nicht." if danger else "Umleitung beachten."
        return {warning: {"id": "alert", "instruction": text}}

    hass.services.async_register("nina", "get_details", details, supports_response=SupportsResponse.ONLY)
    hass.services.async_register("weather", "get_forecasts", forecast, supports_response=SupportsResponse.ONLY)
    try:
        async with asyncio.timeout(10):
            coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
            for event in started.values():
                await event.wait()
            task = coord._manual_task
            assert coord.data.weather.startup_pending
            assert _action(hass, entry, coord) == (None, None)
            published = asyncio.Event()
            unsubscribe = coord.async_add_listener(published.set)
            try:
                release[first].set()
                await first_ready.wait()
                if first == "nina" and danger:
                    await published.wait()
                else:
                    await coord.async_refresh()
            finally:
                unsubscribe()
            assert coord.data.weather.startup_pending
            state, result = _action(hass, entry, coord)
            if first == "nina" and danger:
                assert state is False and result.safety_lock
                assert not coord.data.warnings.provider_error
            else:
                assert state is result is None

            for event in release.values():
                event.set()
            await task
            assert not coord.data.weather.startup_pending
            state, result = _action(hass, entry, coord)
            assert result.safety_lock is danger
            assert state is (not danger)
            assert sorted(calls) == ["nina", "weather"]
    finally:
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)
        hass.services.async_remove("nina", "get_details")
        hass.services.async_remove("weather", "get_forecasts")


@pytest.mark.parametrize("online", [True, False])
async def test_cold_remote_awaits_first_reply(hass, enable_custom_integrations, monkeypatch, online):
    monkeypatch.setattr(hass, "state", CoreState.not_running)
    entry = MockConfigEntry(domain=DOMAIN, data={"entry_kind": "remote"})
    entry.add_to_hass(hass)
    entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    started = asyncio.Event()
    release = asyncio.Event()
    request = None

    async def fetch(hass, config):
        nonlocal request
        request = asyncio.current_task()
        started.set()
        await release.wait()
        if not online:
            raise remote.RemoteConnectionError("offline")
        return {"instances": [{"id": "vehicle"}]}

    monkeypatch.setattr(remote, "async_fetch_remote_snapshot", fetch)
    try:
        async with asyncio.timeout(10):
            coord = await remote.async_get_or_create_remote_coordinator(hass, entry)
            await started.wait()
            assert not coord.data.available and not coord.data.instances
            assert coord.snapshot_age is None
            release.set()
            await request
            assert coord.data.available is online
            assert coord.data.instances == (({"id": "vehicle"},) if online else ())
            assert (coord.snapshot_age is not None) is online
    finally:
        await remote.async_stop_remote_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)


async def test_cold_automatic_close_before_forecast(hass, enable_custom_integrations, monkeypatch):
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.lueftungsberater import auto_providers as ap

    monkeypatch.setattr(hass, "state", CoreState.starting)
    entry = _room_entry(hass, {"weather_source_mode": "auto", "warning_source_mode": "auto"})
    release = asyncio.Event()
    ready = asyncio.Event()
    run_job = auto_polling.AutomaticPolling._job

    async def job(self, name, **kwargs):
        if name != "warnings":
            await release.wait()
            return True
        result = await run_job(self, name, **kwargs)
        ready.set()
        return result

    async def warning(*args):
        now = dt_util.utcnow()
        record = ap.AutoWarningRecord(
            "mow.smoke", "nina_auto_mowas", "civil", instruction="Lüften Sie nicht.",
            effective=now - timedelta(minutes=5), expires=now + timedelta(hours=1),
            evidence_at=now,
        )
        return ap.AutoWarningData("nina_auto", now, True, "DE", warnings=[record])

    monkeypatch.setattr(auto_polling.AutomaticPolling, "_job", job)
    monkeypatch.setattr(auto_polling, "coordinate_country", lambda *_: "DE")
    monkeypatch.setattr(ap, "_fetch_auto_warning", warning)
    try:
        async with asyncio.timeout(10):
            coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
            await ready.wait()
            assert coord.data.weather.startup_pending
            assert not coord.data.warnings.provider_error
            state, result = _action(hass, entry, coord)
            assert state is False and result.safety_lock
            release.set()
            await coord._location_task
            assert not coord.data.weather.startup_pending
            assert _action(hass, entry, coord)[1].safety_lock
    finally:
        release.set()
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)


@pytest.mark.parametrize("old", ["inactive", "neutral", "danger"])
@pytest.mark.parametrize("weather_first", [False, True])
async def test_manual_nina_slot_change_during_first_forecast(
    hass, enable_custom_integrations, monkeypatch, old, weather_first
):
    """The first weather response cannot release a newer, unanswered warning."""
    monkeypatch.setattr(hass, "state", CoreState.starting)
    nina = MockConfigEntry(domain="nina", data={})
    nina.add_to_hass(hass)
    slot = er.async_get(hass).async_get_or_create(
        "binary_sensor", "nina", "one", config_entry=nina
    ).entity_id
    station = "weather.station"
    hass.states.async_set(slot, "off" if old == "inactive" else "on", {"id": "first"})
    hass.states.async_set(station, "sunny", {"temperature": 18, "humidity": 55})
    entry = _room_entry(hass, {"weather_entity": station, "warning_source": nina.entry_id})
    first_ready, weather_started, second_started = asyncio.Event(), asyncio.Event(), asyncio.Event()
    release_weather, release_detail = asyncio.Event(), asyncio.Event()
    weather_ready, locked = asyncio.Event(), asyncio.Event()
    calls, states = [], []
    refresh = outside.async_refresh_nina_details

    async def observe(*args, **kwargs):
        result = await refresh(*args, **kwargs)
        first_ready.set()
        return result

    async def forecast(call):
        calls.append("weather")
        weather_started.set()
        await release_weather.wait()
        weather_ready.set()
        return {station: {"forecast": []}}

    async def details(call):
        identifier = hass.states.get(slot).attributes["id"]
        calls.append(identifier)
        if identifier == "second":
            second_started.set()
            await release_detail.wait()
        danger = old == "danger" or identifier == "second"
        text = "Lüften Sie nicht." if danger else "Umleitung beachten."
        return {slot: {"id": identifier, "instruction": text}}

    def record():
        state, result = _action(hass, entry, coord)
        states.append(state)
        if release_detail.is_set() and result and result.safety_lock:
            locked.set()

    monkeypatch.setattr(outside, "async_refresh_nina_details", observe)
    hass.services.async_register("nina", "get_details", details, supports_response=SupportsResponse.ONLY)
    hass.services.async_register("weather", "get_forecasts", forecast, supports_response=SupportsResponse.ONLY)
    try:
        async with asyncio.timeout(10):
            coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
            await first_ready.wait()
            await weather_started.wait()
            task = coord._manual_task
            remove = coord.async_add_listener(record)
            try:
                record()
                hass.states.async_set(slot, "on", {"id": "second"})
                await second_started.wait()
                if weather_first:
                    release_weather.set()
                    await weather_ready.wait()
                    await coord.async_refresh()
                else:
                    release_detail.set()
                    await locked.wait()
                assert coord.data.weather.startup_pending
                release_detail.set()
                release_weather.set()
                await task
                assert not coord.data.weather.startup_pending
                assert True not in states
                assert states[-1] is False and locked.is_set()
                assert calls.count("weather") == calls.count("second") == 1
                assert calls.count("first") == int(old != "inactive")
            finally:
                remove()
    finally:
        release_weather.set()
        release_detail.set()
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)
        hass.services.async_remove("nina", "get_details")
        hass.services.async_remove("weather", "get_forecasts")
