"""Independent time windows and withdrawals of CAP revisions."""

from datetime import timedelta
import json

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers as auto
from custom_components.lueftungsberater import providers, safety_state as safety
from custom_components.lueftungsberater import warning_language as cap
from test_local_warning_scope import block
from test_warning_actions import DOMAIN, warning


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("restore", [False, True])
@pytest.mark.parametrize("expiry", [4, 8, 9])
def test_each_update_uses_its_own_issue_time(reverse, restore, expiry):
    start = dt_util.utcnow()
    now = start + timedelta(minutes=12)
    extra = block("de", "BBK-ISC-026")
    extra["expires"] = (start + timedelta(minutes=expiry)).isoformat()
    first = warning(start, [block("de"), extra])
    first.warning_id = "mow.old"
    first.evidence_at = now
    key = (
        DOMAIN,
        first.warning_id,
        providers._cap_identity_signature("control", start),
    )
    updates = []
    for minute, code in [(4, "BBK-ISC-025"), (8, "BBK-ISC-026")]:
        order = dict(
            block("de", code), headline="Entwarnung", responseType=["AllClear"]
        )
        item = warning(start + timedelta(minutes=minute), [order], update=True)
        item.references = f"control,mow.old,{start.isoformat()}"
        item.warning_id = f"mow.new{minute}"
        item.evidence_at = now
        updates.append(item)
    if reverse:
        updates.reverse()
    data = auto.AutoWarningData(DOMAIN, now, True, "DE", warnings=updates)
    saved = []
    if restore:
        pending, compared = {}, {}
        proof = safety._nina_cancellations(
            data, now, pending=pending, comparisons=compared, elevation=100
        )
        saved = [
            safety._withdrawal(
                "auto_warning:51:7:" + DOMAIN,
                key[1],
                key[2],
                proof[key],
                None,
                pending[key],
                compared[key],
            )
        ]
        saved = json.loads(json.dumps(saved))
        data.warnings = []
    data.warnings.append(first)
    conflicts = set()
    safety._nina_cancellations(
        data, now, elevation=100, revisions=saved, conflicts=conflicts
    )
    assert (key in conflicts) is (expiry <= 8)


@pytest.mark.parametrize("minute", [1, 2, 4, 5])
def test_legacy_proof_uses_local_half_open_interval(minute):
    start = dt_util.utcnow()
    label = "Schalten Sie die Belüftung aus und schließen Sie die Fenster."
    evidence = dict(
        action="keep_closed",
        text=label,
        effective=(start + timedelta(minutes=2)).isoformat(),
        ends=(start + timedelta(minutes=5)).isoformat(),
        provenance=dict(
            info_index=1,
            warning_id="a",
            provider=DOMAIN,
            sender="control",
            issued_at=start.isoformat(),
        ),
    )
    prior = dict(
        id="a",
        protection=["BBK-ISC-025", "BBK-ISC-026"],
        protection_local=True,
        last_confirmed_at=(start + timedelta(minutes=3)).isoformat(),
        notice=dict(
            area_verified=True,
            close_evidence=[evidence],
            sender="control",
            provider=DOMAIN,
            issued_at=start.isoformat(),
        ),
    )
    at = start + timedelta(minutes=minute)
    assert cap.adds_protection({"BBK-ISC-026"}, prior, at=at) == (
        minute < 2 or minute >= 5
    )


def test_matching_label_does_not_hide_an_extra_instruction():
    code = "BBK-ISC-026"
    actions = {code, cap._LABEL_HASH[code]}
    assert not cap.new_actions(actions, {code})
    assert cap.new_actions(actions | {"BBK-ISC-087"}, {code})
    assert cap.new_actions(actions, {"BBK-ISC-025"})
    assert cap.new_actions(actions, {cap._LABEL_HASH[code]})


@pytest.mark.parametrize("both", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_cancel_only_removes_the_referenced_revisions(both, reverse):
    now = dt_util.utcnow()
    sent = now - timedelta(minutes=8)
    original = warning(sent, [block("de")])
    original.warning_id = "mow.old"
    update = warning(
        sent + timedelta(minutes=4),
        [
            dict(
                block("de", "BBK-ISC-026"),
                headline="Entwarnung",
                responseType=["AllClear"],
            )
        ],
        update=True,
    )
    cancel = warning(now, [])
    cancel.warning_id = "mow.end"
    cancel.msg_type = "Cancel"
    cancel.references = f"control,mow.old,{sent.isoformat()}"
    if both:
        cancel.references += f" control,mow.new,{update.issued_at.isoformat()}"
    records = [original, update, cancel]
    if reverse:
        records.reverse()
    data = auto.AutoWarningData(DOMAIN, now, True, "DE", warnings=records)
    cancelled = safety._nina_cancellations(data, now, elevation=100)
    assert {key[1] for key in cancelled} == ({"mow.old", "mow.new"} if both else set())
