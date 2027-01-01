"""Loaded dependencies remain authoritative until HA replaces them."""

from types import SimpleNamespace

import pytest
import yaml
from homeassistant.setup import async_setup_component

from custom_components.lueftungsberater import history_usage as usage


@pytest.mark.parametrize("kind", ["variables", "conditions", "numeric", "actions"])
async def test_active_definition(hass, monkeypatch, tmp_path, kind):
    helper = "sensor.absolute_delta"
    cfg = {
        "alias": "History",
        "triggers": [{"trigger": "event", "event_type": "history_probe"}],
        "actions": [{"event": "history_result"}],
    }
    clause = {
        "condition": "template",
        "value_template": "{{ states('sensor.absolute_delta') }}",
    }
    if kind == "variables":
        cfg["variables"] = {"stored": clause["value_template"]}
    elif kind == "numeric":
        cfg["conditions"] = [
            {"condition": "numeric_state", "entity_id": helper, "above": 35}
        ]
    elif kind == "actions":
        cfg["actions"].insert(0, clause)
    else:
        cfg["conditions"] = [clause]
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    path = tmp_path / "configuration.yaml"
    await hass.async_add_executor_job(
        path.write_text, yaml.safe_dump({"automation": [cfg]})
    )
    assert await async_setup_component(
        hass, "automation", await usage.async_hass_config_yaml(hass)
    )
    await hass.async_block_till_done()
    before = usage._loaded_templates(hass)
    assert usage._references(before, helper)
    updates = usage._DashboardUpdates(hass)
    updates.record(SimpleNamespace(event_type="automation_reloaded"))
    await hass.async_add_executor_job(path.write_text, "automation: []\n")
    assert usage._templates_unchanged(hass, before)
    await hass.services.async_call("automation", "reload", {}, blocking=True)
    await hass.async_block_till_done()
    assert not usage._templates_unchanged(hass, before)
    assert not usage._references(usage._loaded_templates(hass), helper)
    assert usage._references(updates._loaded_captures, helper)
    state, due = usage._transition({"row": 0}, {"row"}, 200)
    assert not due
    state, due = usage._transition(state, set(), 86300)
    assert not due and state["row"] == 86300
    assert usage._transition(state, set(), 172699)[1] == []
    assert usage._transition(state, set(), 172700)[1] == ["row"]
