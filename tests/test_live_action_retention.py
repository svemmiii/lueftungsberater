"""Loaded actions must stop using a history helper before its grace period starts."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.recorder.services import async_setup_services
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    history_usage as usage,
    history_support as hs,
)
from custom_components.lueftungsberater.const import DOMAIN
from test_room_upgrade_integrity import entry


@pytest.mark.parametrize("kind", ["automation", "script"])
@pytest.mark.parametrize("constructed", [False, True])
async def test_live_action_reload(
    recorder_mock, hass, monkeypatch, tmp_path, kind, constructed
):
    owner = entry(hass)
    registry = er.async_get(hass)
    uid = hs.history_sensor_unique_id("room0", "absolute_delta")
    helper = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        uid,
        config_entry=owner,
        config_subentry_id="room0",
        hidden_by=er.RegistryEntryHider.INTEGRATION,
    ).entity_id
    await hs.async_load_history(hass, owner)
    hs.history_data(hass, owner.entry_id)["room0"] = ["absolute_delta"]
    if not hass.services.has_service("recorder", "purge_entities"):
        async_setup_services(hass)
    hass.states.async_set(
        helper, "35", {"history_room": "room0", "history_metric": "absolute_delta"}
    )
    board = SimpleNamespace(async_load=AsyncMock(return_value={"views": []}))
    hass.data[LOVELACE_DATA] = SimpleNamespace(
        dashboards={None: board}, yaml_dashboards={}
    )
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))

    async def write(value):
        sequence = [{"event": "history_probe", "event_data": {"value": value}}]
        if kind == "script":
            config = {"script": {"history_probe": {"sequence": sequence}}}
        else:
            trigger = {"trigger": "event", "event_type": "history_test"}
            config = {
                "automation": [
                    {"alias": "test", "triggers": [trigger], "actions": sequence}
                ]
            }
        await hass.async_add_executor_job(
            (tmp_path / "configuration.yaml").write_text, yaml.safe_dump(config)
        )

    arg = repr(helper) if not constructed else "'sensor' ~ " + repr(helper[6:])
    await write("{{ states(" + arg + ") }}")
    assert await async_setup_component(
        hass, kind, await usage.async_hass_config_yaml(hass)
    )
    await hass.async_block_till_done()
    now = dt_util.utcnow()
    monkeypatch.setattr(usage, "dt_util", SimpleNamespace(utcnow=lambda: now))
    watcher = usage.HistoryUsage(hass, owner)
    try:
        captured = usage._loaded_templates(hass)
        await write("35")
        for _ in range(2):
            await watcher.reconcile(0)
            assert registry.async_get(helper)
            assert (await watcher.store.async_load())[uid] is None
            now += timedelta(days=1, seconds=1)
        await hass.services.async_call(kind, "reload", {}, blocking=True)
        await hass.async_block_till_done()
        assert not usage._templates_unchanged(hass, captured)
        await watcher.reconcile(0)
        assert (await watcher.store.async_load())[uid] == now.timestamp()
        now += timedelta(seconds=86399)
        await watcher.reconcile(0)
        assert registry.async_get(helper)
        now += timedelta(seconds=2)
        await watcher.reconcile(0)
        assert registry.async_get(helper) is None
    finally:
        watcher.close()
