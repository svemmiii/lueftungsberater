"""An edit on disk must not start the grace period while HA still uses the helper."""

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


@pytest.mark.parametrize(
    "expression",
    ["states('sensor.ID')", "states.sensor['ID'].state", "states('sensor' ~ '.ID')"],
)
async def test_active_until_reload(
    recorder_mock, hass, monkeypatch, tmp_path, expression
):
    owner = entry(hass)
    registry = er.async_get(hass)
    metric = "absolute_delta"
    uid = hs.history_sensor_unique_id("room0", metric)
    helper = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        uid,
        config_entry=owner,
        config_subentry_id="room0",
        hidden_by=er.RegistryEntryHider.INTEGRATION,
    ).entity_id
    await hs.async_load_history(hass, owner)
    hs.history_data(hass, owner.entry_id)["room0"] = [metric]
    if not hass.services.has_service("recorder", "purge_entities"):
        async_setup_services(hass)
    attrs = {"history_room": "room0", "history_metric": metric}
    hass.states.async_set(helper, "35", attrs)
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))

    async def write(text):
        data = {"template": [{"sensor": [{"name": "History probe", "state": text}]}]}
        await hass.async_add_executor_job(
            (tmp_path / "configuration.yaml").write_text, yaml.safe_dump(data)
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

    await write("{{ " + expression.replace("ID", helper.split(".", 1)[1]) + " }}")
    assert await async_setup_component(
        hass, "template", await usage.async_hass_config_yaml(hass)
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.history_probe").state == "35"
    board = SimpleNamespace(
        async_load=AsyncMock(return_value={"views": [{"cards": []}]})
    )
    hass.data[LOVELACE_DATA] = SimpleNamespace(
        dashboards={None: board}, yaml_dashboards={}
    )
    now = dt_util.utcnow()
    monkeypatch.setattr(usage, "dt_util", SimpleNamespace(utcnow=lambda: now))
    watcher = usage.HistoryUsage(hass, owner)
    try:
        await write("35")
        await watcher.reconcile(0)
        assert (await watcher.store.async_load())[uid] is None
        now += timedelta(seconds=86401)
        hass.states.async_set(helper, "36", attrs)
        rows = await recorded()
        assert len(rows) >= 2
        assert hass.states.get("sensor.history_probe").state == "36"
        await watcher.reconcile(0)
        assert registry.async_get(helper) and await recorded() == rows
        assert (await watcher.store.async_load())[uid] is None

        await hass.services.async_call("template", "reload", {}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.history_probe").state == "35"
        await watcher.reconcile(0)
        assert (await watcher.store.async_load())[uid] == now.timestamp()
        now += timedelta(seconds=86399)
        await watcher.reconcile(0)
        assert registry.async_get(helper) and await recorded() == rows
        now += timedelta(seconds=2)
        await watcher.reconcile(0)
        assert not registry.async_get(helper)
        assert not await recorded()
    finally:
        watcher.close()


@pytest.mark.parametrize(
    "template,used",
    [
        ("{{ 30 + 5 }}", False),
        ("{{ states('sensor.other') | int(0) }}", False),
        ("{{ states('sensor.helper') | int(0) }}", True),
        ("{{ states('sensor.other') | int(states('sensor.' ~ 'helper')) }}", True),
        ("{{ states('sensor.other') if enabled else states(target) }}", True),
    ],
)
def test_static_reference_checks(template, used):
    assert usage._references(template, "sensor.helper") is used
