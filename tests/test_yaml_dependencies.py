"""Entsorgung nach Ablauf der Karenz bei einer aktiven HA-Vorlage außerhalb von Lovelace."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
import yaml
import pytest
from sqlalchemy import select
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.components.recorder.services import async_setup_services
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_recorder_block_till_done,
)
from custom_components.lueftungsberater import (
    history_usage as usage,
    history_support as hs,
)
from custom_components.lueftungsberater.const import DOMAIN
from test_room_upgrade_integrity import entry


@pytest.mark.parametrize(
    "kind", ["direct", "expr_dot", "expr_split", "expr_index", "statement", "unrelated"]
)
@pytest.mark.parametrize("seconds", [86399, 86401])
async def test_config_templates(
    recorder_mock, hass, monkeypatch, tmp_path, kind, seconds
):
    owner = entry(hass)
    registry = er.async_get(hass)
    room = "room0"
    metric = "absolute_delta"
    uid = hs.history_sensor_unique_id(room, metric)
    row = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        uid,
        config_entry=owner,
        config_subentry_id=room,
        hidden_by=er.RegistryEntryHider.INTEGRATION,
    )
    helper = row.entity_id
    await hs.async_load_history(hass, owner)
    settings = hs.history_data(hass, owner.entry_id)
    settings[room] = [metric]
    watcher = usage.HistoryUsage(hass, owner)
    if not hass.services.has_service("recorder", "purge_entities"):
        async_setup_services(hass)
    hass.states.async_set(
        helper, "35", {"history_room": room, "history_metric": metric}
    )

    def count():
        with recorder_mock.get_session() as session:
            query = (
                select(States.state_id)
                .select_from(States)
                .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                .where(StatesMeta.entity_id == helper)
            )
            return len(list(session.scalars(query)))

    async def read():
        await hass.async_block_till_done()
        await async_recorder_block_till_done(hass)
        return await recorder_mock.async_add_executor_job(count)

    assert await read() > 0
    slug = helper.split(".", 1)[1]
    text = {
        "direct": "{{ states('" + helper + "') }}",
        "expr_dot": "{{ states('sensor.' ~ '" + slug + "') }}",
        "expr_split": "{{ states('sensor' ~ '." + slug + "') }}",
        "expr_index": "{{ states.sensor['" + slug + "'].state }}",
        "statement": "{% if is_state('sensor' ~ '."
        + slug
        + "', '35') %}35{% else %}30{% endif %}",
        "unrelated": "35",
    }[kind]
    config = {"template": [{"sensor": [{"name": "Probe Messreihe", "state": text}]}]}
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    await hass.async_add_executor_job(
        (tmp_path / "configuration.yaml").write_text, yaml.safe_dump(config)
    )
    loaded = await usage.async_hass_config_yaml(hass)
    assert loaded["template"] == config["template"]
    assert await async_setup_component(hass, "template", loaded)
    await hass.async_block_till_done()
    value = hass.states.get("sensor.probe_messreihe")
    assert value and value.state == "35"
    info = Template(text, hass).async_render_to_info()
    assert (helper in info.entities) == (kind != "unrelated")
    board = SimpleNamespace(
        async_load=AsyncMock(return_value={"views": [{"cards": []}]})
    )
    hass.data[LOVELACE_DATA] = SimpleNamespace(
        dashboards={None: board}, yaml_dashboards={}
    )
    now = dt_util.utcnow()
    await watcher.store.async_save({uid: now.timestamp() - seconds})
    try:
        await watcher.reconcile(0)
    finally:
        watcher.close()
    n = await read()
    kept = bool(registry.async_get(helper))
    expected = kind != "unrelated" or seconds < 86400
    assert (kept, n > 0) == (expected, expected)
