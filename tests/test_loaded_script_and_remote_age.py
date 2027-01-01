"""Loaded script references and freshness of remote snapshots."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml
from homeassistant.setup import async_setup_component

from custom_components.lueftungsberater import api, history_usage as usage, remote


async def test_script_reload_captures_temporary_usage(hass, monkeypatch, tmp_path):
    helper = "sensor.absolute_delta"
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    path = tmp_path / "configuration.yaml"

    async def write_script(message):
        row = {"event": "history_result", "event_data": {"value": message}}
        cfg = {"script": {"probe": {"sequence": [row]}}}
        await hass.async_add_executor_job(path.write_text, yaml.safe_dump(cfg))

    await write_script("none")
    assert await async_setup_component(
        hass, "script", await usage.async_hass_config_yaml(hass)
    )
    await hass.async_block_till_done()
    updates = usage._DashboardUpdates(hass)
    stop = usage._watch_definitions(hass, updates.record)
    try:
        for message in ("{{ states('sensor.absolute_delta') }}", "none"):
            await write_script(message)
            await hass.services.async_call("script", "reload", {}, blocking=True)
            await hass.async_block_till_done()
        assert not usage._references(usage._loaded_templates(hass), helper)
        assert usage._references(updates._loaded_captures, helper)
        state, due = usage._transition({"row": 0}, {"row"}, 200)
        assert not due
        state, due = usage._transition(state, set(), 86300)
        assert not due
        state, due = usage._transition(state, set(), 172699)
        assert not due
        assert usage._transition(state, set(), 172710)[1]
    finally:
        stop()


@pytest.mark.parametrize(
    "age,success,stale",
    [
        (None, True, True),
        (0, True, False),
        (31, False, True),
        (89, True, False),
        (90, True, True),
        (330, False, True),
    ],
)
def test_local_read_does_not_refresh_remote_snapshot(monkeypatch, age, success, stale):
    entry = SimpleNamespace(entry_id="rv", title="Wohnmobil")
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=Mock(return_value=[entry]))
    )
    room = {"attributes": {"recommendation_key": "open_now"}}
    data = remote.RemoteData(True, ({"name": "Wohnmobil", "rooms": [room]},))
    coordinator = SimpleNamespace(
        data=data, snapshot_age=age, last_update_success=success
    )
    monkeypatch.setattr(api, "entry_kind", lambda _: api.ENTRY_KIND_REMOTE)
    monkeypatch.setattr(api, "get_remote_coordinator", lambda *_: coordinator)
    (group,) = api._remote_instances(hass)
    assert group["cached"] is stale
    assert group["snapshot_age"] == age
    assert group["rooms"] == [room]
