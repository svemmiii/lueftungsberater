"""Regression tests for the rendered explanation, including one-way corrections."""

from dataclasses import replace
from datetime import timedelta
import json
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.lueftungsberater import reason_rotation as rr
from custom_components.lueftungsberater.air_sensors import classify_absolute
from custom_components.lueftungsberater.const import DOMAIN
from custom_components.lueftungsberater.coordinator import (
    LueftungsberaterRoomCoordinator,
)
from custom_components.lueftungsberater.localization import reason_text
from custom_components.lueftungsberater.models import RoomInput
from test_v0123_rotation import snapshot

T = 1720000000
LANGS = ("de", "en", "tr")


def pm_room(value, *, outdoor=15, co2=700, peak=False):
    values = {} if value is None else {"pm2_5": value}
    if peak:
        values["no2"] = 140
    kind = "no2" if peak else "pm2_5" if values else None
    data = RoomInput(
        21,
        50,
        outdoor,
        45,
        co2=co2,
        hours_since_airing=29,
        air_quality=classify_absolute(kind, values[kind]) if kind else "unknown",
        air_quality_value=values.get(kind),
        air_quality_pollutant=kind,
        outdoor_air_quality_values=values,
    )
    return snapshot(data)


def texts(s):
    return tuple(
        reason_text("hourly_reason", s.values["_display_reason"], lang)
        for lang in LANGS
    )


def changes(trace):
    return sum(a != b for a, b in zip(trace, trace[1:]))


@pytest.mark.parametrize("low", [None, 15, 2])
@pytest.mark.parametrize(
    "color,view",
    [
        ("green", "room_air"),
        ("yellow", "room_air"),
        ("orange", "ventilation"),
        ("red", "ventilation"),
    ],
)
def test_actual_engine_traces(color, view, low):
    """Use actual engine decisions, including the reported unmodified profile."""
    memory = {}
    params = dict(co2=1500 if color == "yellow" else 700, peak=color == "red")
    if color == "red":
        # A persistent NO2 peak keeps the red decision. PM2.5 is next in line.
        initial = rr.present(pm_room(44, **params), view, memory, T - 3600)
        assert initial.active == "no2"
    messages = []
    actions = []
    for sec in range(120):
        value = (44, low)[sec % 2]
        s = pm_room(value, **params)
        item = rr.present(s, view, memory, T + sec)
        assert item.start == T and item.color == color
        assert item.active == ("inside_co2" if color == "yellow" else "pm2_5")
        assert s.inputs.outdoor_air_quality_values.get("pm2_5") == value
        if sec == 60:
            memory = rr.restore(json.loads(json.dumps(rr.serialize(memory))))
        actions.append(item.action)
        messages.append(texts(s))
    assert changes(actions) == 0
    for series in zip(*messages):
        assert changes(series) == (0 if color == "yellow" else 1)
        assert all(series[1:]) and len(set(series[1:])) == 1


@pytest.mark.parametrize("view", rr.VIEWS)
@pytest.mark.parametrize("color", rr.COLORS)
@pytest.mark.parametrize("low", [None, 15, 2])
def test_selected_pm_wording_for_every_display_color(view, color, low):
    """Isolate text behaviour for all colours without changing the engine."""
    memory = {}
    trace = []
    for second in range(120):
        s = pm_room((44, low)[second % 2], outdoor=19)
        s.result = replace(s.result, color=color, room_status_color=color)
        selection, due = rr.present_with_deadline(s, view, memory, T + second)
        assert selection.start == T and selection.active == "pm2_5"
        assert due == (T + 3600 if second else None)
        trace.append(texts(s))
    for series in zip(*trace):
        assert changes(series) == 1 and series[0] != series[1]
    still = pm_room(44, outdoor=19)
    still.result = replace(still.result, color=color, room_status_color=color)
    held, due = rr.present_with_deadline(still, view, memory, T + 3599)
    assert texts(still) == trace[-1] and due == T + 3600 and held.start == T
    renewed, due = rr.present_with_deadline(still, view, memory, T + 3600)
    assert texts(still) == trace[0] and due is None and renewed.start == T + 3600


def standard(kind):
    data = RoomInput(
        21, 48, 20, 42, co2=700 if kind == "routine" else 1050, hours_since_airing=29
    )
    s = snapshot(data)
    s.values["air_quality_unusually_low"] = kind == "opportunity"
    return s


@pytest.mark.parametrize(
    "first,other",
    [
        ("routine", "useful"),
        ("routine", "opportunity"),
        ("opportunity", "useful"),
        ("opportunity", "routine"),
        ("useful", "opportunity"),
        ("useful", "routine"),
    ],
)
def test_standard_opening_is_stable(first, other):
    memory = {}
    trace = []
    for sec in range(120):
        s = standard((first, other)[sec % 2])
        item = rr.present(s, "ventilation", memory, T + sec)
        assert item.active == "standard" and item.start == T
        assert item.action == "open_now" and item.color == "green"
        assert s.values["_display_reason"]["variant"] == (
            first if sec == 0 else "useful"
        )
        trace.append(texts(s))
        if sec == 54:
            memory = rr.restore(json.loads(json.dumps(rr.serialize(memory))))
    assert changes(trace) == int(first != "useful")
    s = standard("opportunity")
    _, due = rr.present_with_deadline(s, "ventilation", memory, T + 3599)
    assert due == T + 3600 and texts(s) == trace[-1]
    _, due = rr.present_with_deadline(s, "ventilation", memory, T + 3600)
    assert due is None and s.values["_display_reason"]["variant"] == "opportunity"


@pytest.mark.parametrize("start_open", [False, True])
def test_standard_closing_variants(start_open):
    memory = {}
    trace = []
    for sec in range(120):
        s = pm_room(None, outdoor=19)
        # Keep the effective recommendation constant, vary only the contact.
        s.inputs = replace(s.inputs, window_open=(start_open != bool(sec % 2)))
        held = rr.present(s, "room_air", memory, T + sec)
        assert held.active == "standard" and held.start == T
        if sec:
            assert s.values["_display_reason"]["variant"] == "closed"
        trace.append(texts(s))
    assert changes(trace) == int(start_open)


def test_immediate_changes_and_old_or_invalid_store():
    memory = {}
    base = pm_room(44)
    rr.present(base, "room_air", memory, T)
    original = texts(base)
    old = rr.serialize(memory)
    old["room_air"].pop("variant", None)
    for invalid in (["active"], {}, 9, "opportunity", "invented"):
        restored = rr.restore({"room_air": dict(old["room_air"], variant=invalid)})
        assert restored["room_air"].variant is None
    memory = rr.restore(old)
    s = pm_room(None)
    rr.present(s, "room_air", memory, T + 1)
    assert texts(s) != original
    s.values["window_data_status"] = "unavailable"
    assert rr.present(s, "room_air", memory, T + 2).start == T
    assert s.values["window_data_status"] == "unavailable"
    for kw in (
        dict(nina_status="caution"),
        dict(nina_status="danger"),
        dict(nina_status="clear"),
        dict(weather_caution=True),
        dict(weather_danger=True),
        dict(weather_hard_lock=True),
    ):
        direct = snapshot(replace(base.inputs, **kw))
        held = memory.copy()
        assert rr.present_with_deadline(direct, "room_air", held, T + 3) == (None, None)
        assert "_display_reason" not in direct.values and not held
        assert rr.present(base, "room_air", held, T + 4).start == T + 4
        assert texts(base) == original
    notice = pm_room(44)
    notice.warnings.warning_notice_kind = "all_clear"
    assert rr.present(notice, "room_air", memory.copy(), T + 5) is None
    for kwargs in (
        {"room_status_color": "red"},
        {"room_recommendation_key": "room_need"},
    ):
        changed = pm_room(44)
        changed.result = replace(changed.result, **kwargs)
        item = rr.present(changed, "room_air", memory.copy(), T + 7)
        assert item.start == T + 7 and item.variant != "changed"


async def test_real_clock_and_restart_after_correction(hass, freezer):
    entry = MockConfigEntry(domain=DOMAIN, data={"display_mode": "room_air"})
    entry.add_to_hass(hass)
    room = SimpleNamespace(subentry_id="single", title="Zimmer", data={})
    now = dt_util.utcnow()
    first = LueftungsberaterRoomCoordinator(hass, entry, room)
    first._started = True
    try:
        first.data = pm_room(44, outdoor=19)
        first._present(first.data, now)
        original = texts(first.data)
        assert first._reason_due is None
        with patch.object(
            first, "_queue_memory_save", wraps=first._queue_memory_save
        ) as save:
            for sec in range(1, 51):
                first.data = pm_room(None if sec % 2 else 44, outdoor=19)
                first._present(first.data, now + timedelta(seconds=sec))
                assert first._reason_due == now.timestamp() + 3600
            assert save.call_count == 1
        neutral = texts(first.data)
        assert neutral != original
        freezer.tick(timedelta(minutes=30))
    finally:
        await first.async_shutdown()
    assert first._reason_unsub is None
    resumed = LueftungsberaterRoomCoordinator(hass, entry, room)
    try:
        await resumed._restore_memory()
        resumed._started = True
        resumed.data = pm_room(44, outdoor=19)
        resumed._present(resumed.data, dt_util.utcnow())
        assert resumed._reason_due == now.timestamp() + 3600
        assert texts(resumed.data) == neutral
        freezer.tick(timedelta(seconds=1799))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        assert texts(resumed.data) == neutral
        freezer.tick(timedelta(seconds=1))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        assert texts(resumed.data) == original
        assert resumed._reason_unsub is resumed._reason_due is None
    finally:
        await resumed.async_shutdown()
