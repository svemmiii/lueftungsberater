"""A helper's origin is stable across repeated reports and source changes."""

import logging
from types import SimpleNamespace

import pytest
from homeassistant.components.recorder.db_schema import States, StatesMeta
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_recorder_block_till_done,
)
from sqlalchemy import select

from custom_components.lueftungsberater.const import DOMAIN
from custom_components.lueftungsberater.sensor import HistoryRoomSensor


@pytest.mark.parametrize("kind", ["temperature", "humidity"])
async def test_independent_helper_without_duplicate_states(recorder_mock, hass, kind):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={},
        subentries_data=[{
            "subentry_type": "room", "title": "Room", "unique_id": None, "data": {},
        }],
    )
    entry.add_to_hass(hass)
    room = next(iter(entry.subentries.values()))
    coordinator = DataUpdateCoordinator(
        hass, logging.getLogger(__name__), name="history", config_entry=entry,
    )
    key = "temp_out" if kind == "temperature" else "humidity_out"
    helper = HistoryRoomSensor(entry, room, coordinator, key)
    helper.hass = hass
    helper_id = "sensor.test_outdoor_helper"
    origins = []
    for provider in ("weather.first", "weather.second", "sensor.local", "weather.second"):
        coordinator.async_set_updated_data(SimpleNamespace(
            values={kind + "_outside": 15},
            weather=SimpleNamespace(**{"source_" + kind: provider}),
        ))
        attrs = helper.extra_state_attributes
        origins.append(attrs)
        value = helper.native_value
        assert value == (None if provider == "sensor.local" else 15)
        hass.states.async_set(helper_id, "unknown" if value is None else str(value), attrs)
    assert origins == [{
        "history_room": room.subentry_id, "history_metric": key,
        "history_source": "room_helper",
    }] * 4

    def recorded():
        with recorder_mock.get_session() as session:
            query = (
                select(States.state)
                .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                .where(StatesMeta.entity_id == helper_id)
                .order_by(States.state_id)
            )
            return list(session.scalars(query))

    await hass.async_block_till_done()
    await async_recorder_block_till_done(hass)
    assert await recorder_mock.async_add_executor_job(recorded) == ["15.0", "unknown", "15.0"]
