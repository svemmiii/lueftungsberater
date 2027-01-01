"""Additional independent tests. Use isolated pytest-homeassistant fixture only."""

import pytest
from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.components.recorder.services import async_setup_services
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_recorder_block_till_done,
)
from sqlalchemy import select
from custom_components.lueftungsberater import (
    history_usage as usage,
    history_support as hs,
    recorder_maintenance as rm,
)
from custom_components.lueftungsberater.const import DOMAIN
from test_room_upgrade_integrity import entry


@pytest.mark.parametrize(
    "path", ["reload_control", "uninstall", "retry_after_failure", "orphan_retry"]
)
async def test_reused_id_retains_user_data(recorder_mock, hass, path):
    owner = entry(hass)
    registry = er.async_get(hass)
    sid = "room0"
    uid = hs.history_sensor_unique_id(sid, "o3_out")
    row = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        uid,
        config_entry=owner,
        config_subentry_id=sid,
        hidden_by=er.RegistryEntryHider.INTEGRATION,
    )
    key = row.entity_id
    await rm.async_refresh_recorder_entity_index(hass, owner)
    registry.async_remove(key)
    new = registry.async_get_or_create(
        "sensor",
        "template",
        "my_different_sensor",
        suggested_object_id=key.split(".")[1],
    )
    assert new.entity_id == key and new.platform == "template"
    if not hass.services.has_service("recorder", "purge_entities"):
        async_setup_services(hass)
    hass.states.async_set(key, "412", {"unit_of_measurement": "ppm"})

    def read_rows():
        with recorder_mock.get_session() as session:
            return list(
                session.scalars(
                    select(States.state)
                    .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                    .where(StatesMeta.entity_id == key)
                )
            )

    async def read():
        await hass.async_block_till_done()
        await async_recorder_block_till_done(hass)
        return await recorder_mock.async_add_executor_job(read_rows)

    before = await read()
    assert before == ["412"]
    if path == "reload_control":
        await rm.async_refresh_recorder_entity_index(hass, owner)
    elif path == "uninstall":
        await rm.async_remove_recorder_entity_index(hass, owner.entry_id)
    elif path == "retry_after_failure":
        await rm._async_retry_removed_recorder_index(hass, owner.entry_id, 0)
    elif path == "orphan_retry":
        await rm._remember_orphan_entry_id(hass, owner.entry_id)
        await rm.async_retry_orphaned_recorder_indexes(hass)
    after = await read()
    print(
        "result",
        path,
        key,
        "owner",
        registry.async_get(key).platform,
        "pre",
        before,
        "post",
        after,
    )
    assert after == before, (
        f"Stored history of reassigned {new.platform} entity {key} has been purged"
    )


def make_card(adv, keys=None, hours=24):
    return {
        "type": usage._CARD,
        "entity": adv,
        "hours": hours,
        **({"metrics": keys} if keys is not None else {}),
    }
