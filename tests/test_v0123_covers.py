"""HA contact transitions, including motion and legacy binary contacts."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
import pytest

from custom_components.lueftungsberater.airing import RoomAiringTracker, contact_value
from custom_components.lueftungsberater.const import CONF_WINDOWS, DOMAIN
from custom_components.lueftungsberater.runtime import (
    room_co2_window_values,
    room_window_data_status,
)

SKY = "cover.roof"
DOOR = "binary_sensor.door"


@pytest.mark.parametrize(
    "position", [0, 1, 20, 50, 100, None, -1, 101, True, float("nan")]
)
@pytest.mark.parametrize(
    "state", ["opening", "closing", "open", "closed", "unknown", "unavailable"]
)
def test_position_truth_table(state, position):
    obj = SimpleNamespace(state=state, attributes={"current_position": position})
    valid = type(position) is int and 0 <= position <= 100
    for previous in (None, False, True):
        answer = contact_value(SKY, obj, previous)
        if state in ("unknown", "unavailable"):
            assert answer is None
        elif state in ("opening", "closing"):
            assert answer is (bool(position) if valid else previous)
        elif valid and (state == "open") != bool(position):
            assert answer is None
        else:
            assert answer is (state == "open")


@pytest.mark.parametrize("seconds", [299, 300, 301])
async def test_motion_and_restored_session(hass, freezer, seconds):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    room = SimpleNamespace(subentry_id="roof", data={CONF_WINDOWS: [SKY]})
    with patch.object(
        type(hass.services),
        "async_call",
        side_effect=AssertionError("unexpected control"),
    ) as call:
        hass.states.async_set(SKY, "opening")
        tracker = RoomAiringTracker(hass, entry, room)
        await tracker.async_initialize()
        assert tracker.data_status == "unavailable" and not tracker.is_open
        assert room_window_data_status(hass, entry, room) == "unavailable"
        hass.states.async_set(SKY, "closed")
        hass.states.async_set(SKY, "opening")
        await hass.async_block_till_done()
        assert not tracker.is_open and tracker.data_status == "current"
        start = dt_util.utcnow()
        for state, pos in [
            ("opening", 1),
            ("opening", 20),
            ("open", 20),
            ("closing", 20),
            ("opening", 50),
            ("open", 100),
        ]:
            hass.states.async_set(SKY, state, {"current_position": pos})
            await hass.async_block_till_done()
            assert tracker.is_open and tracker.open_since == start
            assert room_co2_window_values(hass, entry, room)[1]
        freezer.tick(timedelta(seconds=100))
        hass.states.async_set(SKY, "closing")
        await hass.async_block_till_done()
        await tracker.async_stop()
        tracker = RoomAiringTracker(hass, entry, room)
        await tracker.async_initialize()
        assert tracker.is_open and tracker.open_since == start
        freezer.tick(timedelta(seconds=seconds - 100))
        hass.states.async_set(SKY, "closing", {"current_position": 0})
        await hass.async_block_till_done()
        hass.states.async_set(SKY, "closed")
        await hass.async_block_till_done()
        assert tracker.last_session_was_aborted is (seconds < 300)
        assert bool(tracker.last_confirmed_airing) is (seconds >= 300)
        assert not tracker.is_open
        await tracker.async_stop()
        tracker = RoomAiringTracker(hass, entry, room)
        await tracker.async_initialize()
        assert tracker.last_session_was_aborted is (seconds < 300)
        await tracker.async_stop()
        call.assert_not_called()


async def test_mixed_contacts_contradiction_and_unavailable(hass, freezer):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    room = SimpleNamespace(subentry_id="mixed", data={CONF_WINDOWS: [SKY, DOOR]})
    hass.states.async_set(SKY, "open")
    hass.states.async_set(DOOR, "off")
    tracker = RoomAiringTracker(hass, entry, room)
    await tracker.async_initialize()
    try:
        freezer.tick(timedelta(seconds=299))
        hass.states.async_set(SKY, "closed", {"current_position": 100})
        await hass.async_block_till_done()
        assert tracker.data_status == "grace"
        freezer.tick(timedelta(seconds=5))
        hass.states.async_set(SKY, "open")
        await hass.async_block_till_done()
        assert not tracker.current_airing_qualified
        hass.states.async_set(SKY, "closed")
        await hass.async_block_till_done()
        assert tracker.last_confirmed_airing is None
        hass.states.async_set(SKY, "open")
        hass.states.async_set(DOOR, "on")
        await hass.async_block_till_done()
        opened = tracker.open_since
        hass.states.async_set(SKY, "unavailable")
        await hass.async_block_till_done()
        assert tracker.is_open and tracker.open_since == opened
        freezer.tick(timedelta(minutes=6))
        hass.states.async_set(SKY, "closed")
        await hass.async_block_till_done()
        assert tracker.is_open and tracker.open_since == opened
        hass.states.async_set(DOOR, "off")
        await hass.async_block_till_done()
        assert tracker.last_confirmed_airing == dt_util.utcnow()
    finally:
        await tracker.async_stop()
