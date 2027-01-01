"""Independent reports, CAP revisions and interrupted ventilation decisions."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    auto_providers as auto,
    providers,
    safety_state,
    warning_language as actions,
)
from custom_components.lueftungsberater.window_colors import ShortAiringColorGuard
from test_local_warning_scope import block
from test_room_reading_gaps import sample
from test_v0130_corrections import Lab
from test_warning_actions import DOMAIN, warning

VENT = "Schalten Sie die Belüftung aus und schließen Sie die Fenster."
CODE = "BBK-ISC-026"


@pytest.mark.parametrize("line", ["<br>", "<br/>", "\n", " "])
@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize(
    "order,added",
    [
        ("Lüften Sie{}nicht!", True),
        ("Schließen Sie{}alle Türen.", True),
        ("Informieren Sie{}Ihre Nachbarn.", False),
    ],
)
def test_additional_order_survives_wrap(line, before, order, added):
    parts = [VENT, order.format(line)]
    if before:
        parts.reverse()
    record = warning(
        dt_util.utcnow(), [dict(block("de", CODE), instruction="<br>".join(parts))]
    )
    assert (
        actions.new_actions(set(actions.protection_evidence(record)), {CODE}) is added
    )


@pytest.mark.parametrize("position", range(1, len(VENT.split())))
def test_label_wrap_alone_does_not_add_protection(position):
    words = VENT.split()
    text = " ".join(words[:position]) + "<br/>" + " ".join(words[position:])
    record = warning(dt_util.utcnow(), [dict(block("de", CODE), instruction=text)])
    assert not actions.new_actions(set(actions.protection_evidence(record)), {CODE})


def test_each_pending_update_preserves_its_evidence():
    now = dt_util.utcnow()
    stamp = providers._cap_identity_signature("control", now)
    pieces = list(actions._VENT_PARTS)
    rows = [["u", stamp, [CODE, *pieces]], ["v", stamp, [CODE, *pieces, "other"]]]
    first, second = safety_state._pending_orders({"pending_updates": rows})
    assert first[:3] == ("u", stamp, now)
    assert second[:3] == ("v", stamp, now)
    assert not actions.new_actions(first[3], {CODE})
    assert actions.new_actions(second[3], {CODE})
    assert actions.legacy_actions(list(first[3])) == list(first[3])
    assert rows[0][2] == [CODE, *pieces]


@pytest.mark.parametrize("later", [None, "BBK-ISC-025", "BBK-ISC-087"])
@pytest.mark.parametrize("include_old", [True, False])
def test_retired_update_and_independent_clearance(later, include_old):
    now = dt_util.utcnow()
    sent = now - timedelta(minutes=16)
    first = warning(sent, [block("de")])
    first.warning_id = "mow.old"
    update = warning(
        sent + timedelta(minutes=4),
        [dict(block("de", CODE), headline="Entwarnung", responseType=["AllClear"])],
        update=True,
    )
    key = DOMAIN, first.warning_id, providers._cap_identity_signature("control", sent)
    data = auto.AutoWarningData(DOMAIN, now, True, "DE", warnings=[update])
    pending = {}
    proof = safety_state._nina_cancellations(data, now, pending=pending, elevation=100)
    saved = safety_state._withdrawal(
        "auto_warning:51:7:" + DOMAIN, key[1], key[2], proof[key], None, pending[key]
    )
    cancel = warning(now - timedelta(minutes=4), [])
    cancel.warning_id = "mow.end"
    cancel.msg_type = "Cancel"
    cancel.references = f"control,mow.new,{update.issued_at.isoformat()}"
    data.warnings = [first, cancel]
    if include_old:
        data.warnings.append(update)
    if later:
        other = warning(
            now,
            [
                dict(
                    block("de", later), headline="Entwarnung", responseType=["AllClear"]
                )
            ],
            update=True,
        )
        other.warning_id = "mow.later"
        other.references = update.references
        data.warnings.append(other)
    cancelled = safety_state._nina_cancellations(
        data, now, revisions=[saved], elevation=100
    )
    assert (key in cancelled) == (later == "BBK-ISC-025")


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize(
    "field,high,first,second",
    [
        ("co2", 1700, 1699, 1698),
        ("h", 63, 62.9, 62.8),
    ],
)
async def test_two_reports_after_rebound(
    hass, monkeypatch, freezer, split, field, high, first, second
):
    lab = Lab()
    await lab.start(
        hass, monkeypatch, freezer, outside=10 if field == "co2" else 17, rh=50
    )
    try:
        await sample(lab, 1, **{field: high})
        await sample(lab, 11, **{field: first})
        assert lab.b.is_on
        await sample(lab, 2, t="unavailable")
        await sample(lab, 2, **{field: high})
        await sample(lab, 1, **{field: first})
        if split:
            await sample(lab, 3, t=21)
            assert lab.b.is_on
            await sample(lab, 4)
            assert lab.b.is_on
            await sample(lab, 2, **{field: second})
        else:
            await sample(lab, 1, **{field: second})
            await sample(lab, 3, t=21)
        assert not lab.b.is_on
    finally:
        await lab.close()


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize(
    "field,initial,final,green",
    [
        ("h", 67, 57.1, False),
        ("h", 67, 57, True),
        ("co2", 2050, 911, False),
        ("co2", 2050, 850, True),
    ],
)
async def test_opening_during_reload_gap(
    hass, monkeypatch, freezer, field, initial, final, green, late
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        await sample(lab, 1, **{field: initial})
        await sample(lab, 6, t="unavailable")
        await lab.reload(3)
        await sample(lab, 1)
        await sample(lab, 2, opened=True)
        await sample(lab, 61)
        await sample(lab, 29, **{field: final})
        if late:
            await sample(lab, 35, opened=False)
            last = await sample(lab, 5, t=21)
        else:
            await sample(lab, 8, t=21)
            last = await sample(lab, 27, opened=False)
        assert lab.tracker.last_session_was_aborted
        assert (last.result.room_status_color == "green") is green
        assert lab.b.is_on is not green
    finally:
        await lab.close()


@pytest.mark.parametrize("source", ["living:sensor.new", "kitchen:sensor.h", None])
def test_closed_gap_is_bound_to_room_and_source(source):
    guard = ShortAiringColorGuard()
    guard.restore({"gap_reasons": {"humidity": "living:sensor.h"}})
    current = SimpleNamespace(values={"window_open": True}, result=None)
    guard.apply(
        None,
        current,
        short_close=False,
        opening=True,
        closing=False,
        sources={"humidity": source},
    )
    assert not guard.open_reasons
    assert guard.baseline is None
