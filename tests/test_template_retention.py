"""Live YAML dependencies and the grace period after a real template reload."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.components.recorder.services import async_setup_services
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_recorder_block_till_done,
)
from sqlalchemy import select

from custom_components.lueftungsberater import (
    history_usage as usage,
    history_support as hs,
)
from custom_components.lueftungsberater.const import DOMAIN
from test_room_upgrade_integrity import entry


@pytest.mark.parametrize("kind", ["domain", "inactive", "trigger"])
async def test_live_template_retains_recorder_rows(
    recorder_mock, hass, monkeypatch, tmp_path, kind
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
    attrs = {"history_room": "room0", "history_metric": "absolute_delta"}
    hass.states.async_set(helper, "35", attrs)
    hass.states.async_set("binary_sensor.gate", "off")
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    board = SimpleNamespace(
        async_load=AsyncMock(return_value={"views": [{"cards": []}]})
    )
    hass.data[LOVELACE_DATA] = SimpleNamespace(
        dashboards={None: board}, yaml_dashboards={}
    )

    async def write(text, trigger=False):
        section = {"sensor": [{"name": "Retained helper", "state": text}]}
        if trigger:
            section["triggers"] = [
                {"trigger": "state", "entity_id": "binary_sensor.gate"}
            ]
        await hass.async_add_executor_job(
            (tmp_path / "configuration.yaml").write_text,
            yaml.safe_dump({"template": [section]}),
        )

    def ids():
        with recorder_mock.get_session() as session:
            query = (
                select(States.state_id)
                .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                .where(StatesMeta.entity_id == helper)
            )
            return set(session.scalars(query))

    async def recorded():
        await hass.async_block_till_done()
        await async_recorder_block_till_done(hass)
        return await recorder_mock.async_add_executor_job(ids)

    expression = {
        "domain": "states.sensor | selectattr('entity_id','equalto','ID') | map(attribute='state') | first | default('0')",
        "trigger": "states('ID')",
        "inactive": "states('ID') if is_state('binary_sensor.gate','on') else 0",
    }[kind]
    await write("{{ " + expression.replace("ID", helper) + " }}", kind == "trigger")
    assert await async_setup_component(
        hass, "template", await usage.async_hass_config_yaml(hass)
    )
    assert await recorded()
    watcher = usage.HistoryUsage(hass, owner)
    now = dt_util.utcnow()
    monkeypatch.setattr(usage, "dt_util", SimpleNamespace(utcnow=lambda: now))
    try:
        await write("35")
        await watcher.reconcile(0)
        assert (await watcher.store.async_load())[uid] is None
        now += timedelta(seconds=86399)
        hass.states.async_set(helper, "36", attrs)
        hass.states.async_set("binary_sensor.gate", "on")
        rows = await recorded()
        assert len(rows) >= 2
        if kind != "domain":
            assert hass.states.get("sensor.retained_helper").state == "36"
        await hass.services.async_call("template", "reload", {}, blocking=True)
        await hass.async_block_till_done()
        await watcher.reconcile(0)
        assert (await watcher.store.async_load())[uid] == now.timestamp()
        for delta in [2, 86397]:
            now += timedelta(seconds=delta)
            await watcher.reconcile(0)
            assert registry.async_get(helper) and await recorded() == rows
        now += timedelta(seconds=2)
        await watcher.reconcile(0)
        assert registry.async_get(helper) is None
        assert not await recorded()
    finally:
        watcher.close()
