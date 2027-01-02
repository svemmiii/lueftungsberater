"""A damaged dashboard does not stop recording for healthy dashboards."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from homeassistant.components import recorder
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.dashboard import LovelaceYAML
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest

from custom_components.lueftungsberater import history_usage as usage
from custom_components.lueftungsberater.const import DOMAIN
from custom_components.lueftungsberater.history_support import (
    async_load_history,
    history_data,
    history_sensor_unique_id,
)
from test_room_upgrade_integrity import entry


def _dashboard(entity, metrics):
    return {"views": [{"cards": [{
        "type": usage._CARD, "entity": entity, "metrics": metrics,
    }]}]}


@pytest.mark.parametrize("fault", ["missing", "include", "invalid", "transient", "unregistered"])
async def test_partial_recording_and_repair(hass, monkeypatch, tmp_path, caplog, fault):
    owner = entry(hass, rooms=2)
    advisor = er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, "room0_advisor", config_entry=owner, config_subentry_id="room0"
    ).entity_id
    await async_load_history(hass, owner)
    history_data(hass, owner.entry_id).update(
        room0=["target_temp", "decision", "co2_out", "temp_out"], room1=["temp_out"]
    )
    plans = hass.data[DOMAIN].setdefault("history_plan", {})
    plans[owner.entry_id] = {"room0": ({"co2_out", "target_temp"}, {"co2_out": 48, "target_temp": 48})}
    old = history_sensor_unique_id("room1", "temp_out")
    now = dt_util.utcnow().timestamp()
    monkeypatch.setattr(usage, "async_hass_config_yaml", AsyncMock(return_value={}))
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    retry = Mock(return_value=Mock())
    monkeypatch.setattr(usage, "async_call_later", retry)
    path = "other-dashboard"
    yaml = LovelaceYAML(hass, path, {"filename": "other.yaml"})
    boards = {path: yaml, None: SimpleNamespace(
        async_load=AsyncMock(return_value=_dashboard(advisor, ["target_temp"]))
    )}
    hass.data[LOVELACE_DATA] = SimpleNamespace(dashboards=boards, yaml_dashboards={path: {}})
    if fault == "include":
        await hass.async_add_executor_job(
            (tmp_path / "other.yaml").write_text, "views: !include missing.yaml\n"
        )
    elif fault == "invalid":
        await hass.async_add_executor_job((tmp_path / "other.yaml").write_text, "views: null\n")
    elif fault == "transient":
        boards[path] = SimpleNamespace(async_load=AsyncMock(side_effect=OSError("private-content")))
    elif fault == "unregistered":
        del boards[path]

    watcher = usage.HistoryUsage(hass, owner)
    monkeypatch.setattr(watcher, "retire", AsyncMock())
    await watcher.store.async_save({old: now - 90000})
    try:
        await watcher.run()
        assert path in caplog.text and "private-content" not in caplog.text
        assert watcher.uncertain
        assert plans[owner.entry_id]["room0"] == (
            {"target_temp", "co2_out", "decision"},
            {"target_temp": 48, "co2_out": 48, "decision": 24},
        )
        assert (await watcher.store.async_load())[old] is None
        watcher.retire.assert_not_called()
        assert retry.call_count == 1
        _, delay, tick = retry.call_args.args
        assert 0 < delay < 60

        boards[path] = yaml
        await hass.async_add_executor_job(
            (tmp_path / "other.yaml").write_text,
            f"views:\n- cards:\n  - type: {usage._CARD}\n    entity: {advisor}\n    metrics: [temp_out]\n",
        )
        await tick(dt_util.utcnow())
        assert not watcher.uncertain
        assert plans[owner.entry_id]["room0"][0] == {"target_temp", "temp_out", "decision"}
        assert (await watcher.store.async_load())[old] >= now
        watcher.retire.assert_not_called()
        assert retry.call_args.args[1] > 86300
    finally:
        watcher.close()


async def test_only_read_failures_retry_and_unload_cancels(hass, monkeypatch, caplog):
    owner = entry(hass)
    board = SimpleNamespace(async_load=AsyncMock(side_effect=OSError("private-content")))
    hass.data[LOVELACE_DATA] = SimpleNamespace(dashboards={"private-board": board}, yaml_dashboards={})
    watcher = usage.HistoryUsage(hass, owner)
    timer = Mock(side_effect=lambda *_: Mock())
    monkeypatch.setattr(usage, "async_call_later", timer)
    try:
        for _ in range(12):
            await watcher.run()
        intervals = [call.args[1] for call in timer.call_args_list]
        assert intervals[1] > intervals[0] > 0
        assert intervals[-1] == intervals[-2] <= 900
        assert caplog.text.count("private-board") == 1
        assert "private-content" not in caplog.text
        board.async_load = AsyncMock(return_value={"template": "{{ states('sensor.test') }}"})
        await watcher.run()
        assert timer.call_count == len(intervals)
        board.async_load = AsyncMock(side_effect=OSError())
        await watcher.run()
        assert timer.call_args.args[1] == intervals[0]
        cancel = watcher.cancel
    finally:
        watcher.close()
    cancel.assert_called_once()


async def test_failed_final_inventory_prevents_retirement(hass, monkeypatch):
    owner = entry(hass)
    metric = "temp_out"
    uid = history_sensor_unique_id("room0", metric)
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        "sensor", DOMAIN, uid, config_entry=owner, config_subentry_id="room0",
        hidden_by=er.RegistryEntryHider.INTEGRATION,
    ).entity_id
    hass.states.async_set(entity, "8", {"history_room": "room0", "history_metric": metric})
    await async_load_history(hass, owner)
    history_data(hass, owner.entry_id)["room0"] = [metric]
    monkeypatch.setattr(usage, "async_hass_config_yaml", AsyncMock(return_value={}))
    monkeypatch.setattr(type(hass.services), "has_service", lambda *_: True)
    monkeypatch.setattr(recorder, "get_instance", lambda _: SimpleNamespace(async_clear_statistics=Mock()))
    purge = AsyncMock()
    monkeypatch.setattr(usage, "_async_purge_ids", purge)
    board = SimpleNamespace(async_load=AsyncMock(side_effect=[{"views": []}, OSError()]))
    hass.data[LOVELACE_DATA] = SimpleNamespace(dashboards={None: board}, yaml_dashboards={})
    watcher = usage.HistoryUsage(hass, owner)
    try:
        await watcher.store.async_save({uid: dt_util.utcnow().timestamp() - 90000})
        await watcher.run()
        assert board.async_load.await_count == 2
        assert watcher.uncertain and watcher.cancel is not None
        assert (await watcher.store.async_load())[uid] is None
        assert registry.async_get(entity)
        purge.assert_not_awaited()
    finally:
        watcher.close()


async def test_dashboard_scan_propagates_cancellation(hass):
    board = SimpleNamespace(async_load=AsyncMock(side_effect=asyncio.CancelledError()))
    hass.data[LOVELACE_DATA] = SimpleNamespace(dashboards={None: board}, yaml_dashboards={})
    with pytest.raises(asyncio.CancelledError):
        await usage._dashboards(hass)


async def test_registration_during_scan_retries(hass, monkeypatch):
    owner = entry(hass)
    boards = {}

    async def load(_force):
        boards["other"] = other
        return {"views": []}

    other = SimpleNamespace(async_load=AsyncMock(return_value={"views": []}))
    boards[None] = SimpleNamespace(async_load=load)
    hass.data[LOVELACE_DATA] = SimpleNamespace(dashboards=boards, yaml_dashboards={})
    watcher = usage.HistoryUsage(hass, owner)
    retry = Mock(return_value=Mock())
    monkeypatch.setattr(usage, "async_call_later", retry)
    try:
        await watcher.run()
        assert watcher.uncertain
        other.async_load.assert_not_called()
        await retry.call_args.args[2](dt_util.utcnow())
        assert not watcher.uncertain
        other.async_load.assert_awaited_once()
        assert retry.call_count == 1
    finally:
        watcher.close()
