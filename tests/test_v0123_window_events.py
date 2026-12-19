"""Use HA's real state events, holding their delivery across a time boundary."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
import pytest

from custom_components.lueftungsberater import airing
from custom_components.lueftungsberater.const import CONF_WINDOWS, DOMAIN

SKY = "cover.roof"
NEXT = "cover.second"
DOOR = "binary_sensor.door"
OTHER = "binary_sensor.second"
SECOND = timedelta(seconds=1)


def report(hass, key, opened):
    if key.startswith("cover."):
        hass.states.async_set(key, "closing", {"current_position": 30 if opened else 0})
    else:
        hass.states.async_set(key, "on" if opened else "off")


async def start(hass, keys, initially_open=True):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    room = SimpleNamespace(subentry_id="test", data={CONF_WINDOWS: keys})
    for key in keys:
        report(hass, key, key == keys[0] and initially_open)
    await hass.async_block_till_done()
    tracker = airing.RoomAiringTracker(hass, entry, room)
    pending = []

    @callback
    def hold(event):
        pending.append(event)

    with patch.object(
        airing,
        "async_track_state_change_event",
        lambda ha, ids, cb: async_track_state_change_event(ha, ids, hold),
    ):
        await tracker.async_initialize()
    return tracker, pending


def flush(tracker, pending):
    while pending:
        tracker._async_window_changed(pending.pop(0))


@pytest.mark.parametrize("key", [SKY, DOOR])
@pytest.mark.parametrize("seconds", [299, 300, 301])
@pytest.mark.parametrize("timer_first", [False, True])
async def test_delayed_close(hass, freezer, key, seconds, timer_first):
    tracker, pending = await start(hass, [key])
    try:
        freezer.tick(seconds * SECOND)
        end = dt_util.utcnow()
        report(hass, key, False)
        await hass.async_block_till_done()
        freezer.tick(3 * SECOND)
        if timer_first:
            tracker._cancel_minimum()
            tracker._async_minimum_reached(dt_util.utcnow())
            assert tracker.minimum_reached_at is None
        assert len(pending) == 1
        flush(tracker, pending)
        assert tracker.last_session_duration_minutes == seconds / 60
        assert tracker.last_session_closed_at == end
        assert tracker.last_session_was_aborted is (seconds < 300)
        assert tracker.last_confirmed_airing == (end if seconds >= 300 else None)
        assert not tracker.is_open
        await tracker.async_stop()
        tracker = airing.RoomAiringTracker(hass, tracker.entry, tracker.subentry)
        await tracker.async_initialize()
        assert tracker.last_session_was_aborted is (seconds < 300)
        assert tracker.last_session_closed_at == end
    finally:
        await tracker.async_stop()


@pytest.mark.parametrize("a,b", [(SKY, NEXT), (SKY, DOOR), (DOOR, SKY), (DOOR, OTHER)])
@pytest.mark.parametrize("gap", [True, False])
async def test_handoff_in_event_order(hass, freezer, a, b, gap):
    tracker, pending = await start(hass, [a, b])
    try:
        start_time = tracker.open_since
        freezer.tick(299 * SECOND)
        report(hass, a if gap else b, not gap)
        freezer.tick(SECOND)
        report(hass, b if gap else a, gap)
        freezer.tick(2 * SECOND)
        await hass.async_block_till_done()
        assert len(pending) == 2
        tracker._cancel_minimum()
        tracker._async_minimum_reached(dt_util.utcnow())
        assert not tracker.current_airing_qualified
        flush(tracker, pending)
        assert tracker.is_open
        assert tracker.open_since == start_time + (300 if gap else 0) * SECOND
        assert tracker.current_airing_qualified is (not gap)
        assert tracker.last_session_was_aborted is (True if gap else None)
        assert tracker.last_session_closed_at == (
            start_time + 299 * SECOND if gap else None
        )
        if gap:
            assert tracker.last_qualified_airing_seen_at is None
    finally:
        await tracker.async_stop()


@pytest.mark.parametrize("key", [SKY, DOOR])
async def test_open_and_close_both_queued(hass, freezer, key):
    tracker, pending = await start(hass, [key], False)
    try:
        freezer.tick(5 * SECOND)
        report(hass, key, True)
        freezer.tick(300 * SECOND)
        end = dt_util.utcnow()
        report(hass, key, False)
        freezer.tick(3 * SECOND)
        await hass.async_block_till_done()
        flush(tracker, pending)
        assert tracker.last_confirmed_airing == end
        assert tracker.last_session_duration_minutes == 5
    finally:
        await tracker.async_stop()


@pytest.mark.parametrize("key", [SKY, DOOR])
@pytest.mark.parametrize("known", [299, 300, 301])
@pytest.mark.parametrize("outage", [3, 125])
async def test_grace_depends_on_event_times_even_if_timer_is_late(
    hass, freezer, key, known, outage
):
    tracker, pending = await start(hass, [key])
    try:
        freezer.tick(known * SECOND)
        hass.states.async_set(key, "unavailable")
        await hass.async_block_till_done()
        flush(tracker, pending)
        assert tracker.data_status == "grace"
        assert tracker.current_airing_qualified is (known >= 300)
        freezer.tick(outage * SECOND)
        report(hass, key, True)
        await hass.async_block_till_done()
        freezer.tick(126 * SECOND)
        tracker._cancel_unknown_grace()
        tracker._async_unknown_grace_expired(dt_util.utcnow())
        flush(tracker, pending)
        assert tracker.data_status == "current"
        assert tracker.current_airing_qualified is (known >= 300 and outage < 120)
        assert tracker.last_confirmed_airing is None
        report(hass, key, False)
        await hass.async_block_till_done()
        flush(tracker, pending)
        assert bool(tracker.last_confirmed_airing) is (known >= 300 and outage < 120)
    finally:
        await tracker.async_stop()


@pytest.mark.parametrize("key", [SKY, DOOR])
@pytest.mark.parametrize("seconds", [299, 300, 301])
async def test_restart_cannot_earn_first_minimum_offline(hass, freezer, key, seconds):
    tracker, _ = await start(hass, [key])
    freezer.tick(seconds * SECOND)
    await tracker.async_stop()
    freezer.tick(4 * SECOND)
    tracker = airing.RoomAiringTracker(hass, tracker.entry, tracker.subentry)
    await tracker.async_initialize()
    try:
        assert tracker.current_airing_qualified is (seconds >= 300)
        report(hass, key, False)
        await hass.async_block_till_done()
        assert tracker.last_session_was_aborted is (seconds < 300)
        assert bool(tracker.last_confirmed_airing) is (seconds >= 300)
    finally:
        await tracker.async_stop()


@pytest.mark.parametrize("key", [SKY, DOOR])
@pytest.mark.parametrize("invalid", [None, "naive", "future", "past"])
async def test_invalid_time_is_not_evidence(hass, freezer, key, invalid):
    tracker, pending = await start(hass, [key])
    try:
        freezer.tick(299 * SECOND)
        report(hass, key, False)
        await hass.async_block_till_done()
        freezer.tick(5 * SECOND)
        state = pending[0].data["new_state"]
        now = dt_util.utcnow()
        stamp = {
            "naive": now.replace(tzinfo=None),
            "future": now + SECOND,
            "past": now - 900 * SECOND,
        }.get(invalid)
        edge = SimpleNamespace(
            state=state.state, attributes=state.attributes, last_updated=stamp
        )
        tracker._async_window_changed(
            SimpleNamespace(
                data={"entity_id": key, "new_state": edge}, time_fired=stamp
            )
        )
        assert not tracker.current_airing_qualified
        assert tracker.last_confirmed_airing is None
        assert tracker.last_qualified_airing_seen_at is None
        assert tracker.last_session_closed_at is None
    finally:
        await tracker.async_stop()


@pytest.mark.parametrize("key", [SKY, DOOR])
@pytest.mark.parametrize("seconds", [299, 300, 301])
async def test_real_coordinator_and_binary_follow_final_close(
    hass, freezer, key, seconds, monkeypatch
):
    from homeassistant.helpers.dispatcher import async_dispatcher_connect
    from custom_components.lueftungsberater import coordinator, language_packs
    from custom_components.lueftungsberater.binary_sensor import (
        RoomRecommendationBinarySensor,
    )
    from custom_components.lueftungsberater.providers import (
        WeatherAssessment,
        WarningAssessment,
    )
    from custom_components.lueftungsberater.sensor import RoomAdvisorSensor
    from custom_components.lueftungsberater.const import DATA_TRACKERS

    tracker, pending = await start(hass, [key])
    room, entry = tracker.subentry, tracker.entry
    room.title = "Test"
    room.data.update(
        indoor_temperature="sensor.temp",
        indoor_humidity="sensor.hum",
        co2_entity="sensor.carbon",
        indoor_pm10="sensor.optional",
    )
    hass.data.setdefault(DOMAIN, {}).setdefault(entry.entry_id, {})[DATA_TRACKERS] = {
        room.subentry_id: tracker
    }
    for source, value, unit in (
        ("temp", 21, "°C"),
        ("hum", 61, "%"),
        ("carbon", 2200, "ppm"),
    ):
        hass.states.async_set(
            "sensor." + source, str(value), {"unit_of_measurement": unit}
        )
    ext = SimpleNamespace(
        data=SimpleNamespace(
            weather=WeatherAssessment(temperature=19, humidity=42),
            warnings=WarningAssessment(),
        )
    )
    monkeypatch.setattr(coordinator, "get_outside_coordinator", lambda *_: ext)
    language_packs._prepare("en")
    local = coordinator.LueftungsberaterRoomCoordinator(hass, entry, room)
    advisor = RoomAdvisorSensor(entry, room, local)
    binary = RoomRecommendationBinarySensor(entry, room, local)
    binary.hass = advisor.hass = hass
    signal = airing.tracker_signal(entry.entry_id, room.subentry_id)
    unsub = async_dispatcher_connect(hass, signal, local._handle_tracker_change)
    try:
        local._started = True
        local._handle_tracker_change()
        assert local.data.values["window_open"]
        freezer.tick(seconds * SECOND)
        report(hass, key, False)
        await hass.async_block_till_done()
        freezer.tick(3 * SECOND)
        flush(tracker, pending)
        await hass.async_block_till_done()
        attrs = advisor.extra_state_attributes
        assert advisor.snapshot is binary.snapshot is local.data
        assert not attrs["window_open"] and attrs["window_data_status"] == "current"
        assert bool(attrs["last_confirmed_airing"]) is (seconds >= 300)
        assert tracker.last_session_was_aborted is (seconds < 300)
        assert binary.available and binary.is_on is True
        assert attrs["room_recommendation_key"] in {
            "room_need",
            "room_urgent",
            "room_keep_brief",
            "open_now",
        }
    finally:
        unsub()
        await local.async_shutdown()
        await tracker.async_stop()


@pytest.mark.parametrize("key", [SKY, DOOR])
async def test_real_queued_close_just_before_shutdown(hass, freezer, key):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    room = SimpleNamespace(subentry_id="test", data={CONF_WINDOWS: [key]})
    report(hass, key, True)
    tracker = airing.RoomAiringTracker(hass, entry, room)
    await tracker.async_initialize()
    freezer.tick(299 * SECOND)
    end = dt_util.utcnow()
    report(hass, key, False)
    freezer.tick(2 * SECOND)
    await tracker.async_stop()
    tracker = airing.RoomAiringTracker(hass, entry, room)
    await tracker.async_initialize()
    try:
        assert tracker.last_session_was_aborted is True
        assert tracker.last_session_closed_at == end
        assert tracker.last_confirmed_airing is None
    finally:
        await tracker.async_stop()


def test_create_and_edit_mixed_room(hass):
    from custom_components.lueftungsberater import config_flow as cf
    from custom_components.lueftungsberater.const import (
        CONF_INDOOR_TEMP,
        CONF_INDOOR_HUMIDITY,
    )

    selected = [SKY, DOOR, NEXT]
    fields = {
        cf.SECTION_ROOM_CLIMATE: {
            CONF_INDOOR_TEMP: "sensor.t",
            CONF_INDOOR_HUMIDITY: "sensor.h",
        },
        cf.SECTION_ROOM_NIGHT: {},
        cf.SECTION_ROOM_OPENINGS: {CONF_WINDOWS: selected},
    }
    created = cf._normalize_room_input(hass, cf._room_schema(hass)(fields))
    assert created[CONF_WINDOWS] == selected
    edit = cf._room_form_defaults(hass, created)
    assert edit[cf.SECTION_ROOM_OPENINGS][CONF_WINDOWS] == selected
    edit[cf.SECTION_ROOM_OPENINGS][CONF_WINDOWS] = [DOOR, NEXT]
    assert cf._normalize_room_input(hass, cf._room_schema(hass, created)(edit))[
        CONF_WINDOWS
    ] == [DOOR, NEXT]


async def test_registry_rename_does_not_adopt_similar_shade(hass, freezer):
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    sky = registry.async_get_or_create(
        "cover", "test", "window-id", suggested_object_id="roof", original_name="Roof"
    )
    assert sky.entity_id == SKY
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    room = SimpleNamespace(subentry_id="test", data={CONF_WINDOWS: [SKY]})
    report(hass, SKY, True)
    tracker = airing.RoomAiringTracker(hass, entry, room)
    await tracker.async_initialize()
    try:
        start_time = tracker.open_since
        freezer.tick(299 * SECOND)
        shade = registry.async_get_or_create(
            "cover",
            "test",
            "shade-id",
            suggested_object_id="shade",
            original_name="Roof",
        )
        report(hass, shade.entity_id, False)
        await hass.async_block_till_done()
        assert tracker.windows == (SKY,)
        registry.async_update_entity(SKY, new_entity_id=NEXT)
        report(hass, NEXT, True)
        await hass.async_block_till_done()
        assert tracker.windows == (NEXT,)
        assert tracker.open_since == start_time
        assert tracker.last_session_was_aborted is None
        report(hass, NEXT, False)
        await hass.async_block_till_done()
        assert tracker.last_session_was_aborted
    finally:
        await tracker.async_stop()


@pytest.mark.parametrize("key", [SKY, DOOR])
async def test_unknown_seconds_do_not_leak_into_duration_or_color_guard(
    hass, freezer, key
):
    tracker, pending = await start(hass, [key])
    try:
        freezer.tick(299 * SECOND)
        hass.states.async_set(key, "unknown")
        await hass.async_block_till_done()
        flush(tracker, pending)
        freezer.tick(4 * SECOND)
        assert tracker.is_open and tracker.data_status == "grace"
        assert tracker.current_open_minutes == 299 / 60
        assert not tracker.current_airing_qualified
        end = dt_util.utcnow()
        report(hass, key, False)
        await hass.async_block_till_done()
        flush(tracker, pending)
        assert tracker.last_session_closed_at == end
        assert tracker.last_session_duration_minutes == 299 / 60
        assert tracker.last_session_was_aborted is True
        assert tracker.last_confirmed_airing is None
    finally:
        await tracker.async_stop()
