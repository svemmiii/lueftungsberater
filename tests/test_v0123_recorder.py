"""A display change alone must not create another SQL row."""

from datetime import timedelta
import logging
from unittest.mock import Mock
from custom_components.lueftungsberater import api
from homeassistant.helpers.entity_component import EntityComponent

from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_recorder_block_till_done,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry
from sqlalchemy import func, select

from custom_components.lueftungsberater.const import DOMAIN
from custom_components.lueftungsberater.coordinator import (
    LueftungsberaterRoomCoordinator,
)
from custom_components.lueftungsberater.sensor import RoomAdvisorSensor
from custom_components.lueftungsberater import language_packs

from test_v0123_transport import measured


async def test_display_only_changes_do_not_create_rows(
    recorder_mock, hass, monkeypatch
):
    language_packs._prepare("en")
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={},
        subentries_data=[
            {"subentry_type": "room", "title": "Room", "unique_id": None, "data": {}}
        ],
    )
    entry.add_to_hass(hass)
    room = next(iter(entry.subentries.values()))
    local = LueftungsberaterRoomCoordinator(hass, entry, room)
    advisor = RoomAdvisorSensor(entry, room, local)
    advisor.hass = hass
    entity_id = advisor.entity_id = "sensor.reason_test"
    now = dt_util.utcnow()
    seen = []
    connection = Mock(subscriptions={})
    connection.user.permissions.check_entity.return_value = True
    monkeypatch.setattr(api, "_resolve_history_room", lambda *_: (entry, room))
    monkeypatch.setattr(api, "get_room_coordinator", lambda *_: local)
    monkeypatch.setattr(api, "_advisor_entity_id", lambda *_: entity_id)
    platform = EntityComponent(logging.getLogger(__name__), "sensor", hass)
    try:
        for i in range(25):
            local.data = measured()
            local._present(local.data, now + timedelta(hours=i))
            seen.append(advisor.extra_state_attributes["reason"])
            if not i:
                await platform.async_add_entities([advisor])
                assert hass.states.get(entity_id)
                api.websocket_reason(hass, connection, {"id": 8, "entity": entity_id})
            else:
                advisor._handle_coordinator_update()
            await hass.async_block_till_done()
            exported = api._local_instances(hass, "°C", remote_export=True)
            attrs = exported[0]["rooms"][0]["attributes"]
            assert attrs["reason"] == seen[-1]
            assert (
                connection.send_event.call_args.args[1]["attributes"]["reason"]
                == seen[-1]
            )
        assert connection.send_event.call_count == len(seen)
        connection.user.permissions.check_entity.return_value = False
        api.websocket_reason(hass, connection, {"id": 9, "entity": entity_id})
        assert 9 not in connection.subscriptions
        connection.send_error.assert_called_once()
        assert sum(a != b for a, b in zip(seen, seen[1:])) == 24
        await hass.async_block_till_done()
        await async_recorder_block_till_done(hass)

        def row_count():
            stmt = (
                select(func.count())
                .select_from(States)
                .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
            )
            with recorder_mock.get_session() as session:
                return session.scalar(stmt.where(StatesMeta.entity_id == entity_id))

        assert await recorder_mock.async_add_executor_job(row_count) == 1
        local.data.values["co2_ppm"] = 2222
        advisor._handle_coordinator_update()
        assert hass.states.get(entity_id).attributes["co2_ppm"] == 2222
        local.data.result = None
        local._present(local.data, now + timedelta(hours=25))
        advisor._handle_coordinator_update()
        assert hass.states.get(entity_id).state in {"unknown", "unavailable"}
    finally:
        if 8 in connection.subscriptions:
            connection.subscriptions.pop(8)()
        await advisor.async_remove()
        await local.async_shutdown()
