"""HA recommendation projection and listener deduplication."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from custom_components.lueftungsberater.binary_sensor import (
    RoomRecommendationBinarySensor,
    async_setup_entry,
    recommendation_state,
)
from custom_components.lueftungsberater.const import DOMAIN, DATA_COORDINATORS
from custom_components.lueftungsberater.engine import evaluate_room
from custom_components.lueftungsberater.models import RoomInput


@pytest.mark.parametrize(
    "color,action,wanted",
    [
        ("yellow", "room_keep_brief", True),
        ("orange", "room_need", True),
        ("red", "room_urgent", True),
        ("green", "can_close", False),
        ("green", "room_good", False),
        ("green", "keep_closed", False),
        ("yellow", "room_watch", False),
        ("yellow", "unknown", None),
        ("red", "invalid", None),
        ("unknown", "room_need", None),
    ],
)
def test_final_keys(color, action, wanted):
    result = SimpleNamespace(
        room_status_color=color, room_recommendation_key=action, safety_lock=False
    )
    assert recommendation_state(result) is wanted
    assert recommendation_state(result, reliable=False) is None
    result.safety_lock = True
    assert recommendation_state(result, reliable=False) is False
    assert recommendation_state(result) is False


@pytest.mark.parametrize(
    "condition", [{"weather_hard_lock": True}, {"nina_status": "danger"}]
)
async def test_local_sensor_and_only_real_changes(hass, condition):
    entry = SimpleNamespace(
        entry_id="local", data={"warning_source_mode": "none"}, subentries={}
    )
    bucket = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_COORDINATORS, {})
    for key in ("first", "second"):
        entry.subentries[key] = SimpleNamespace(
            subentry_type="room", subentry_id=key, title=key
        )
        bucket["local:" + key] = SimpleNamespace(
            hass=hass,
            config_entry=entry,
            last_update_success=True,
            data=None,
            async_add_listener=Mock(return_value=lambda: None),
        )
    add = Mock()
    await async_setup_entry(hass, entry, add)
    assert add.call_count == 2
    first, second = [call.args[0][0] for call in add.call_args_list]
    assert first.unique_id != second.unique_id
    assert isinstance(first, RoomRecommendationBinarySensor)
    assert first.entity_registry_enabled_default  # New default since 0.13.0
    first.hass = hass
    await first.async_added_to_hass()
    assert not first.available and first.is_on is None
    with patch.object(RoomRecommendationBinarySensor, "async_write_ha_state") as write:
        for i, changes in enumerate(({}, condition, {}, None)):
            result = (
                evaluate_room(RoomInput(21, 46, 19, 48, co2=2200, **changes))
                if changes is not None
                else None
            )
            first.coordinator.data = SimpleNamespace(result=result)
            first._handle_coordinator_update()
            assert first.is_on is (True, False, True, None)[i]
            assert first.available is (changes is not None)
            for _ in range(50):
                first._handle_coordinator_update()
            assert write.call_count == i + 1
            assert not second.available
    entry.data["entry_kind"] = "remote"
    await async_setup_entry(hass, entry, add)
    assert add.call_count == 2
