"""Recover interrupted provider setup without releasing unverified advice."""

import asyncio
from datetime import timedelta
import sqlite3

from homeassistant.core import CoreState, SupportsResponse
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import auto_polling, outside

from test_startup_sources import _action, _room_entry


@pytest.mark.parametrize("core", [CoreState.starting, CoreState.running])
@pytest.mark.parametrize("source", ["weather", "nina"])
@pytest.mark.parametrize("unload", [False, True])
async def test_manual_service_timeout(hass, enable_custom_integrations, monkeypatch, core, source, unload):
    monkeypatch.setattr(hass, "state", core)
    monkeypatch.setattr(outside, "_MANUAL_TIMEOUT", 10 if unload else 0.1)
    weather = "weather.fixture"
    hass.states.async_set(weather, "sunny", {"temperature": 18, "humidity": 55})
    warning_source = "none"
    service = "get_forecasts"
    if source == "nina":
        nina = MockConfigEntry(domain="nina", data={})
        nina.add_to_hass(hass)
        slot = er.async_get(hass).async_get_or_create(
            "binary_sensor", "nina", "one", config_entry=nina,
        ).entity_id
        hass.states.async_set(slot, "on", {"id": "alert"})
        warning_source = nina.entry_id
        service = "get_details"
    entry = _room_entry(hass, {"weather_entity": weather, "warning_source_mode": "manual", "warning_source": warning_source})
    started, cancelled = asyncio.Event(), asyncio.Event()
    calls = []

    async def delayed(call):
        calls.append(call.domain)
        if len(calls) == 1:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        if len(calls) == 2:
            return {}
        if source == "nina":
            return {slot: {"id": "alert", "instruction": "Lüften Sie nicht."}}
        return {weather: {"forecast": []}}

    hass.services.async_register(source, service, delayed, supports_response=SupportsResponse.ONLY)
    try:
        async with asyncio.timeout(15):
            coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
            await started.wait()
            assert coord.data.weather.startup_pending
            assert _action(hass, entry, coord) == (None, None)
            if unload:
                await outside.async_stop_outside_coordinator(hass, entry)
                assert cancelled.is_set()
                coord._handle_local_tick(None)
                assert calls == [source]
                return

            if coord._manual_task:
                await coord._manual_task
            assert cancelled.is_set()
            monkeypatch.setattr(outside, "_MANUAL_TIMEOUT", 20)
            assert coord.data.weather.startup_pending
            if source == "nina":
                assert coord.data.warnings.provider_error == "nina_details_unavailable"
            else:
                assert coord.data.weather.forecast_error == "manual_forecast_unavailable"
            await coord.async_refresh()
            assert _action(hass, entry, coord) == (None, None)
            for _ in range(3):
                coord._handle_local_tick(None)
            assert calls == [source]
            for attempt in (2, 3):
                coord._manual_retries[source] = dt_util.utcnow() - timedelta(seconds=1)
                coord._handle_local_tick(None)
                if coord._manual_task:
                    await coord._manual_task
                assert len(calls) == attempt
                if attempt == 2:
                    assert coord.data.weather.startup_pending
                    assert _action(hass, entry, coord) == (None, None)
            assert not coord.data.weather.startup_pending
            assert not coord._manual_retries
            state, result = _action(hass, entry, coord)
            if source == "nina":
                assert state is False and result.safety_lock
            else:
                assert state is True
    finally:
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)
        hass.services.async_remove(source, service)


@pytest.mark.parametrize("core", [CoreState.starting, CoreState.running])
@pytest.mark.parametrize("failures", [1, 2])
async def test_country_retry(hass, enable_custom_integrations, monkeypatch, core, failures):
    monkeypatch.setattr(hass, "state", core)
    entry = _room_entry(hass, {
        "weather_source_mode": "auto", "warning_source_mode": "auto",
        "manual_outdoor": {"outdoor_temperature": "sensor.out", "outdoor_humidity": "sensor.rh"},
    })
    hass.states.async_set("sensor.out", "18", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.rh", "55", {"unit_of_measurement": "%"})
    lookups, jobs = [], []

    def country(lat, lon):
        lookups.append((lat, lon))
        if len(lookups) <= failures:
            raise sqlite3.OperationalError("temporary")
        return "DE"

    async def fetch(self, name, **kwargs):
        jobs.append(name)
        return True

    monkeypatch.setattr(auto_polling, "coordinate_country", country)
    monkeypatch.setattr(auto_polling.AutomaticPolling, "_job", fetch)
    try:
        async with asyncio.timeout(10):
            coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
            if coord._location_task:
                await coord._location_task
            for index in range(failures):
                for _ in range(5):
                    await coord.async_refresh()
                assert coord.data.warnings.provider_error == "country_unresolved"
                assert coord.data.weather.startup_pending
                assert _action(hass, entry, coord)[0] is None
                assert not jobs and len(lookups) == index + 1
                coord._location_retry_at = dt_util.utcnow() - timedelta(seconds=1)
                await asyncio.gather(*(coord.async_refresh() for _ in range(4)))
                await coord._location_task
            assert len(set(lookups)) == 1 and len(lookups) == failures + 1
            assert len(jobs) == 5 and set(jobs) == set(coord._automatic.tasks)
            assert not coord.data.weather.startup_pending
            assert coord.data.warnings.provider_error != "country_unresolved"
            assert _action(hass, entry, coord)[0] is True
    finally:
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)


@pytest.mark.parametrize("move", [False, True])
async def test_interrupted_country_retry(hass, enable_custom_integrations, monkeypatch, move):
    from dataclasses import replace

    monkeypatch.setattr(hass, "state", CoreState.starting)
    entry = _room_entry(hass, {"weather_source_mode": "auto", "warning_source_mode": "auto"})
    attempts = []
    waiting, interrupted = asyncio.Event(), asyncio.Event()

    async def blocked(self, location):
        attempts.append(location)
        if len(attempts) == 1:
            raise sqlite3.OperationalError("temporary")
        if len(attempts) == 2:
            waiting.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                interrupted.set()
                raise sqlite3.OperationalError("old attempt") from None

    monkeypatch.setattr(auto_polling.AutomaticPolling, "start", blocked)
    try:
        async with asyncio.timeout(10):
            coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
            await coord._location_task
            coord._location_retry_at = dt_util.utcnow() - timedelta(seconds=1)
            await coord.async_refresh()
            await waiting.wait()
            pending = coord._location_task
            if move:
                location = replace(attempts[0], latitude=attempts[0].latitude + 1)
                monkeypatch.setattr(coord, "_candidate_location", lambda: location)
                await coord.async_refresh()
                await coord._location_task
                assert not coord.data.weather.startup_pending
                assert attempts == [attempts[0], attempts[0], location]
            else:
                await outside.async_stop_outside_coordinator(hass, entry)
                coord._handle_local_tick(None)
                assert len(attempts) == 2
            await pending
            assert interrupted.is_set() and coord._location_retry_at is None
    finally:
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)

async def test_manual_warning_retry_priority(hass, enable_custom_integrations, monkeypatch):
    monkeypatch.setattr(hass, "state", CoreState.running)
    source = MockConfigEntry(domain="nina", data={})
    source.add_to_hass(hass)
    slot = er.async_get(hass).async_get_or_create(
        "binary_sensor", "nina", "one", config_entry=source,
    ).entity_id
    hass.states.async_set(slot, "on", {"id": "alert"})
    hass.states.async_set("weather.fixture", "sunny", {"temperature": 18, "humidity": 55})
    entry = _room_entry(hass, {"warning_source": source.entry_id, "weather_entity": "weather.fixture"})
    release, waiting, protected = asyncio.Event(), asyncio.Event(), asyncio.Event()
    recovery = False

    async def weather(call):
        if not recovery:
            raise TimeoutError
        waiting.set()
        await release.wait()
        return {"weather.fixture": {"forecast": []}}

    async def nina(call):
        if not recovery:
            raise TimeoutError
        return {slot: {"id": "alert", "instruction": "Lüften Sie nicht."}}

    hass.services.async_register("nina", "get_details", nina, supports_response=SupportsResponse.ONLY)
    hass.services.async_register("weather", "get_forecasts", weather, supports_response=SupportsResponse.ONLY)
    try:
        coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
        if coord._manual_task:
            await coord._manual_task
        assert set(coord._manual_retries) == {"weather", "nina"}
        assert _action(hass, entry, coord) == (None, None)
        recovery = True

        def publish():
            if coord.data.warnings.official_close_instruction:
                protected.set()

        remove = coord.async_add_listener(publish)
        try:
            for key in coord._manual_retries:
                coord._manual_retries[key] = dt_util.utcnow() - timedelta(seconds=1)
            coord._handle_local_tick(None)
            async with asyncio.timeout(5):
                await waiting.wait()
                await protected.wait()
            assert coord.data.weather.startup_pending
            assert _action(hass, entry, coord)[0] is False
            release.set()
            await coord._manual_task
            assert not coord.data.weather.startup_pending
            assert _action(hass, entry, coord)[0] is False
        finally:
            remove()
    finally:
        release.set()
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)
        hass.services.async_remove("weather", "get_forecasts")
        hass.services.async_remove("nina", "get_details")


@pytest.mark.parametrize("warning", [False, True])
async def test_first_nina_state_after_unavailable(hass, enable_custom_integrations, monkeypatch, warning):
    monkeypatch.setattr(hass, "state", CoreState.starting)
    nina = MockConfigEntry(domain="nina", data={})
    nina.add_to_hass(hass)
    slot = er.async_get(hass).async_get_or_create(
        "binary_sensor", "nina", "one", config_entry=nina,
    ).entity_id
    hass.states.async_set(slot, "unavailable")
    hass.states.async_set("weather.fixture", "sunny", {"temperature": 18, "humidity": 55})
    entry = _room_entry(hass, {
        "weather_entity": "weather.fixture", "warning_source_mode": "manual", "warning_source": nina.entry_id,
    })
    release, started, ready = asyncio.Event(), asyncio.Event(), asyncio.Event()
    changes = []

    async def nina_details(call):
        started.set()
        await release.wait()
        return {slot: {"id": "alert", "instruction": "Lüften Sie nicht."}}

    hass.services.async_register("nina", "get_details", nina_details, supports_response=SupportsResponse.ONLY)
    try:
        async with asyncio.timeout(10):
            coord = await outside.async_get_or_create_outside_coordinator(hass, entry)
            if coord._manual_task:
                await coord._manual_task
            assert coord.data.weather.startup_pending
            assert _action(hass, entry, coord) == (None, None)

            def observe():
                changes.append(_action(hass, entry, coord)[0])
                if not coord.data.weather.startup_pending:
                    ready.set()

            unsubscribe = coord.async_add_listener(observe)
            try:
                hass.states.async_set(slot, "on" if warning else "off", {"id": "alert"} if warning else {})
                if warning:
                    await started.wait()
                    await coord.async_refresh()
                    assert _action(hass, entry, coord) == (None, None)
                release.set()
                await ready.wait()
                assert changes[-1] is (not warning)
                if warning:
                    assert True not in changes
                else:
                    assert not started.is_set()
            finally:
                unsubscribe()
    finally:
        release.set()
        await outside.async_stop_outside_coordinator(hass, entry)
        await entry._async_process_on_unload(hass)
        hass.services.async_remove("nina", "get_details")
