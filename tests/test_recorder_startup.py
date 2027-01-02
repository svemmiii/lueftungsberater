"""Entry lifecycle around optional Recorder work."""

import asyncio
from unittest.mock import AsyncMock, Mock

from homeassistant.components.lovelace.const import EVENT_LOVELACE_UPDATED
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components import lueftungsberater as integration
from custom_components.lueftungsberater import recorder_maintenance as maintenance
from custom_components.lueftungsberater.const import DATA_RECORDER_RETENTION, DOMAIN


@pytest.fixture
async def entry(hass, enable_custom_integrations, monkeypatch):
    item = MockConfigEntry(domain=DOMAIN, minor_version=16, data={"entry_kind": "local"})
    item.add_to_hass(hass)
    hass.config.components.add(DOMAIN)
    for name in (
        "_async_register_frontend", "async_get_or_create_air_quality_tracker",
        "async_get_or_create_outside_coordinator",
    ):
        monkeypatch.setattr(integration, name, AsyncMock())
    monkeypatch.setattr(integration, "async_register_api", Mock())
    monkeypatch.setattr(hass.config_entries, "async_forward_entry_setups", AsyncMock())
    monkeypatch.setattr(hass.config_entries, "async_unload_platforms", AsyncMock(return_value=True))
    yield item
    if item.state is ConfigEntryState.LOADED:
        await hass.config_entries.async_unload(item.entry_id)
    integration.finish_history_transfer(hass, item)


def listeners(hass):
    return hass.bus.async_listeners().get(EVENT_LOVELACE_UPDATED, 0)


@pytest.mark.parametrize("unload", [None, "before_start", "pending_task"])
async def test_wait_for_started(hass, entry, monkeypatch, unload):
    index, purge = AsyncMock(), AsyncMock()
    monkeypatch.setattr(integration, "async_refresh_recorder_entity_index", index)
    monkeypatch.setattr(integration, "async_purge_recorder_history", purge)
    monkeypatch.setattr(hass, "state", CoreState.starting)
    before = listeners(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(entry.update_listeners) == 1
    assert listeners(hass) == before + 1
    index.assert_not_awaited()
    purge.assert_not_awaited()
    assert DATA_RECORDER_RETENTION not in hass.data[DOMAIN]
    if unload == "before_start":
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert not entry.update_listeners

    hass.state = CoreState.running
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    if unload == "pending_task":
        assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    if unload:
        assert DATA_RECORDER_RETENTION not in hass.data[DOMAIN]
        index.assert_not_awaited()
        purge.assert_not_awaited()
    else:
        index.assert_awaited_once_with(hass, entry)
        purge.assert_awaited_once_with(hass, {entry.entry_id})


async def test_setup_cancelled_during_forwarding(hass, entry, monkeypatch):
    forwarding = asyncio.Event()
    stop = AsyncMock()
    monkeypatch.setattr(integration, "async_stop_outside_coordinator", stop)

    async def forward(*args):
        forwarding.set()
        await asyncio.Event().wait()

    hass.config_entries.async_forward_entry_setups.side_effect = forward
    setup = asyncio.create_task(hass.config_entries.async_setup(entry.entry_id))
    try:
        await asyncio.wait_for(forwarding.wait(), 5)
    finally:
        setup.cancel()
        with pytest.raises(asyncio.CancelledError):
            await setup
    hass.config_entries.async_unload_platforms.assert_awaited_once_with(entry, integration.PLATFORMS)
    stop.assert_awaited_once_with(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert not entry.update_listeners
    assert DATA_RECORDER_RETENTION not in hass.data[DOMAIN]


@pytest.mark.parametrize("action", ["index", "purge"])
async def test_maintenance_failure_does_not_disable_history(hass, entry, monkeypatch, caplog, action):
    index, purge = AsyncMock(), AsyncMock()
    (index if action == "index" else purge).side_effect = RuntimeError("maintenance unavailable")
    monkeypatch.setattr(integration, "async_refresh_recorder_entity_index", index)
    monkeypatch.setattr(integration, "async_purge_recorder_history", purge)
    before = listeners(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert len(entry.update_listeners) == 1
    assert listeners(hass) == before + 1
    assert "maintenance unavailable" in caplog.text


async def test_failed_daily_registration_does_not_prevent_initial_run(hass, entry, monkeypatch, caplog):
    daily = Mock(side_effect=RuntimeError("daily schedule unavailable"))
    index, purge = AsyncMock(), AsyncMock()
    monkeypatch.setattr(maintenance, "async_track_time_change", daily)
    monkeypatch.setattr(integration, "async_refresh_recorder_entity_index", index)
    monkeypatch.setattr(integration, "async_purge_recorder_history", purge)
    before = listeners(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(entry.update_listeners) == 1
    assert listeners(hass) == before + 1
    assert DATA_RECORDER_RETENTION not in hass.data[DOMAIN]
    assert "daily schedule unavailable" in caplog.text
    index.assert_awaited_once_with(hass, entry)
    purge.assert_awaited_once_with(hass, {entry.entry_id})


async def test_reload_and_remove_cancel_pending_maintenance(hass, entry, monkeypatch):
    workers = asyncio.Queue()
    before = listeners(hass)

    async def stalled(*args):
        workers.put_nowait(asyncio.current_task())
        await asyncio.Event().wait()

    monkeypatch.setattr(integration, "async_purge_recorder_history", stalled)
    previous = None
    manager = hass.config_entries
    for operation in (manager.async_setup, manager.async_reload, manager.async_reload):
        async with asyncio.timeout(5):
            assert await operation(entry.entry_id)
            await hass.async_block_till_done()
            current = await workers.get()
        assert not current.done()
        assert previous is None or previous.cancelled()
        assert len(entry.update_listeners) == 1
        assert listeners(hass) == before + 1
        previous = current

    assert not (await manager.async_remove(entry.entry_id))["require_restart"]
    assert current.cancelled()
    assert workers.empty()
    assert not entry.update_listeners
    assert listeners(hass) == before
    assert DATA_RECORDER_RETENTION not in hass.data[DOMAIN]


async def test_no_recorder_still_updates_index(hass, entry, monkeypatch):
    purge = integration.async_purge_recorder_history
    finished = asyncio.Event()

    async def observe(*args, **kwargs):
        await purge(*args, **kwargs)
        finished.set()

    monkeypatch.setattr(integration, "async_purge_recorder_history", observe)
    assert not hass.services.has_service("recorder", "purge_entities")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await asyncio.wait_for(finished.wait(), 5)
    assert await maintenance._index_store(hass, entry.entry_id).async_load() == {"entity_ids": []}


@pytest.mark.parametrize("replace", [False, True])
async def test_daily_run_during_initial_ownership_check(hass, entry, monkeypatch, replace):
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.recorder import DATA_INSTANCE

    registry = er.async_get(hass)
    helper = registry.async_get_or_create("sensor", DOMAIN, "room_history_co2", config_entry=entry)
    key = helper.entity_id
    release = asyncio.Event()
    started = asyncio.Event()
    checks, daily, purges = [], [], []

    async def synchronize():
        checks.append(asyncio.current_task())
        started.set()
        await release.wait()

    async def record(call):
        purges.append(dict(call.data))

    def schedule(_hass, action, **kwargs):
        daily.append(action)
        return lambda: daily.remove(action)

    recorder = Mock(
        async_block_till_done=synchronize,
        async_add_executor_job=AsyncMock(return_value=({key}, set())),
    )
    monkeypatch.setitem(hass.data, DATA_INSTANCE, recorder)
    monkeypatch.setattr(maintenance, "async_track_time_change", schedule)
    monkeypatch.setattr(maintenance, "async_retry_orphaned_recorder_indexes", AsyncMock())
    hass.services.async_register("recorder", "purge_entities", record)

    async with asyncio.timeout(5):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await started.wait()
        assert len(daily) == 1
        daily[0](None)
        state = hass.data[DOMAIN][DATA_RECORDER_RETENTION]
        task = state["task"]
        daily[0](None)
        assert state["task"] is task
        await asyncio.sleep(0)
        assert len(checks) == 1
        if replace:
            registry.async_remove(key)
            new = registry.async_get_or_create(
                "sensor", "template", "foreign", suggested_object_id=key.split(".", 1)[1]
            )
            assert new.entity_id == key
        release.set()
        await asyncio.gather(checks[0], task)

    if replace:
        assert not purges
    else:
        assert purges == [{"entity_id": [key], "keep_days": maintenance.HISTORY_RECORDER_RETENTION_DAYS}] * 2
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not daily
