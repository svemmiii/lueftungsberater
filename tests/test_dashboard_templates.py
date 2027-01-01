"""Integration with HA's isolated Recorder database. No live HA or files touched."""

import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from sqlalchemy import select
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.components.recorder.services import async_setup_services
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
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


@pytest.mark.parametrize("kind", ["direct", "expr", "statement", "unreferenced"])
@pytest.mark.parametrize("seconds", [86399, 86401])
async def test_markdown_dashboard(recorder_mock, hass, monkeypatch, kind, seconds):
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
    monkeypatch.setattr(usage, "async_hass_config_yaml", AsyncMock(return_value={}))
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
    expr = "'sensor.' ~ " + repr(helper.split(".", 1)[1])
    check = f"is_state({expr}, '35')"
    text = {
        "expr": "{{ 'aktiv' if " + check + " else 'inaktiv' }}",
        "statement": "{% if " + check + " %}aktiv{% else %}inaktiv{% endif %}",
    }.get(kind)
    if text:
        card = {"type": "markdown", "content": text}
        template = Template(text, hass)
        info = template.async_render_to_info()
        assert info.result() == "aktiv"
        assert helper in info.entities
    else:
        card = {
            "type": "entity",
            "entity": helper if kind == "direct" else "sensor.other",
        }
    config = {"views": [{"cards": [card]}]}
    board = SimpleNamespace(async_load=AsyncMock(return_value=config))
    hass.data[LOVELACE_DATA] = SimpleNamespace(
        dashboards={None: board}, yaml_dashboards={}
    )
    inventory, refs = await usage._dashboards(hass)
    now = dt_util.utcnow()
    await watcher.store.async_save({uid: now.timestamp() - seconds})
    try:
        try:
            await watcher.reconcile(0)
        except ValueError as exc:
            assert inventory.uncertain and str(exc) == "incomplete dashboard evidence"
    finally:
        watcher.close()
    n = await read()
    kept = bool(registry.async_get(helper))
    expected = kind != "unreferenced" or seconds < 86400
    assert (kept, n > 0) == (expected, expected)
