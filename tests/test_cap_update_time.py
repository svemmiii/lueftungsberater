"""The reference, local scope and issue time of a CAP update stay fixed."""

from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util
from test_local_warning_scope import block
from test_warning_actions import DOMAIN, warning

from custom_components.lueftungsberater import auto_providers as auto
from custom_components.lueftungsberater import providers
from custom_components.lueftungsberater import safety_state as safety
from custom_components.lueftungsberater import warning_language as cap


@pytest.mark.parametrize(
    "codes,valid",
    [
        ("012345678901, 000000000001", True),
        ("012345678901 \t,\u00a0000000000001", True),
        ("000000000001,012345678901", False),
        ("012345678901,,000000000001", False),
        ("012345678901,00000000000１", False),
        ("012345678901,00000000000 1", False),
        ("012345678901,000000000001,000000000001", False),
    ],
)
def test_region_list(codes, valid):
    blocks = [block("de"), block("en")]
    for item, keys in zip(blocks, ["012345678901,000000000001", codes], strict=True):
        item["parameter"].append(
            {"valueName": "warnVerwaltungsbereiche", "value": keys}
        )
    alert = warning(dt_util.utcnow(), blocks)
    assert cap.shared_mowas_order(alert.info_blocks, alert) is valid


@pytest.mark.parametrize("cutoff", ["effective", "expires"])
@pytest.mark.parametrize("original", [True, False])
@pytest.mark.parametrize("minutes", [4, 8, 54])
def test_local_order_at_update(cutoff, original, minutes):
    start = dt_util.utcnow()
    sent = start - timedelta(minutes=4)
    now = start + timedelta(minutes=minutes)
    extra = block("de", "BBK-ISC-026")
    extra[cutoff] = (start + timedelta(minutes=2)).isoformat()
    first = warning(sent, [block("de"), extra])
    first.warning_id = "mow.old"
    first.evidence_at = now
    update = warning(
        start,
        [
            dict(
                block("de", "BBK-ISC-026"),
                headline="Entwarnung",
                responseType=["AllClear"],
            )
        ],
        update=True,
    )
    update.evidence_at = now
    prior = dict(
        id=first.warning_id,
        kind="nina_danger",
        source_key="auto_warning:51:7:" + DOMAIN,
        cap=providers._cap_identity_signature("control", sent),
        last_confirmed_at=now.isoformat(),
        valid_until=(now + timedelta(minutes=1)).isoformat(),
        protection_local=True,
        **cap.protection_evidence(first, now, elevation=100, snapshot=True),
    )
    data = auto.AutoWarningData(
        DOMAIN, now, True, "DE", warnings=[update, first] if original else [update]
    )
    assert bool(
        safety._nina_cancellations(data, now, prior=[prior], elevation=100)
    ) == (cutoff == "expires")


@pytest.mark.parametrize(
    "text,extra",
    [
        ("Close all windows and doors.", True),
        ("Schließen Sie die Fenster. Halten Sie die Türen geschlossen.", True),
        ("Schalten Sie die Belüftung aus und schließen Sie die Fenster.", False),
    ],
)
def test_legacy_local_evidence(text, extra):
    now = dt_util.utcnow()
    labels = ["Schließen Sie alle Fenster und Türen.", text]
    local = [
        {"action": "keep_closed", "text": label, "effective": now.isoformat()}
        for label in labels
    ]
    codes = {"BBK-ISC-025", "BBK-ISC-026"}
    stored = {
        "kind": "nina_danger",
        "protection": sorted(
            codes.union(*(cap._action_fingerprints(s) for s in labels))
        ),
        "last_confirmed_at": now.isoformat(),
        "notice": {"area_verified": True, "close_evidence": local},
    }
    assert cap.adds_protection({"BBK-ISC-026"}, stored) is extra
    assert not cap.adds_protection(set(), stored)


def test_same_label_is_not_a_new_measure():
    code = "BBK-ISC-025"
    evidence = {
        code,
        *cap._action_fingerprints("Schließen Sie alle Fenster und Türen."),
    }
    assert not cap.new_actions(evidence, [code])
    assert cap.new_actions(evidence | {"BBK-ISC-026"}, [code])
    assert cap.new_actions(evidence, ["BBK-ISC-026"])
