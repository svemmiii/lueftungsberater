"""MoWaS area, instruction and revision evidence."""

from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    auto_providers as auto,
    providers,
    safety_state,
    warning_language as cap,
)
from test_mowas_codes import assess, parameter
from test_warning_actions import DOMAIN, manual, warning


def order(**kwargs):
    return {
        "language": "de",
        "event": "Rauch",
        "area": [{"areaDesc": "Hafen"}],
        "parameter": [parameter("BBK-ISC-025")],
        **kwargs,
    }


@pytest.mark.parametrize(
    "difference",
    [
        "description",
        "empty",
        "omitted",
        "area",
        "altitude",
        "time",
        "invalid_time",
        "action",
        "grid",
        "response",
        "other_provider",
    ],
)
def test_do_not_share_distinct_footprints(difference):
    now = dt_util.utcnow()
    first = order()
    first["parameter"].append({"valueName": "GRID", "value": "1"})
    second = order(language="en")
    area = second["area"][0]
    if difference == "description":
        area["areaDesc"] = "Umland"
    elif difference == "empty":
        area["areaDesc"] = " "
    elif difference == "omitted":
        del second["area"]
    elif difference == "area":
        area["polygon"] = ["broken"]
    elif difference == "altitude":
        area["altitude"] = 600
    elif difference == "time":
        second["expires"] = (now + timedelta(minutes=1)).isoformat()
    elif difference == "invalid_time":
        second["onset"] = "bad"
    elif difference == "action":
        second["parameter"] = [parameter("BBK-ISC-012")]
    elif difference == "grid":
        second["parameter"].append({"valueName": "GRID", "value": "2"})
    elif difference == "response":
        second["responseType"] = ["AllClear"]
    rec = warning(now, [first, second])
    if difference == "other_provider":
        rec.provider_domain = "nina_auto_dwd"
    assert not cap.shared_mowas_order(rec.info_blocks, rec)


@pytest.mark.parametrize("main", ["", "Informieren Sie Ihre Nachbarn."])
@pytest.mark.parametrize(
    "key", ["instructionText", "recommendedActions", "recommended_actions"]
)
def test_new_action_survives_all_clear(main, key):
    now = dt_util.utcnow()
    block = order(instruction=main, headline="Entwarnung", responseType=["AllClear"])
    block["parameter"].append(
        {"valueName": key, "value": "Schalten Sie die Lüftung aus."}
    )
    rec = warning(now, [block], update=True)
    assert cap.variants(rec)[0].additional_instruction
    for result in (assess(rec, now), manual(rec, {"info": [block]})):
        assert result.warning_ambiguous_clear
        assert result.warning_notice_kind != "all_clear"
    unresolved = set()
    feed = auto.AutoWarningData(DOMAIN, now, True, "DE", warnings=[rec])
    assert not safety_state._nina_cancellations(feed, now, unresolved=unresolved)
    assert unresolved


@pytest.mark.parametrize("kind", ["Alert", "Cancel", "Update"])
@pytest.mark.parametrize("status", ["Test", "Exercise", "Draft", "System"])
def test_exclude_nonactual_manual_messages(kind, status):
    now = dt_util.utcnow()
    rec = warning(now, [], update=kind != "Alert")
    rec.msg_type = kind
    result = manual(rec, {"info": [order()], "status": status})
    assert not result.official_close_instruction
    assert result.warning_notice_kind != "all_clear"


@pytest.mark.parametrize(
    "parameter_name,offset",
    [
        ("effective", 1),
        ("onset", 60),
        ("expires", 0),
        ("expires", -60),
        ("effective", None),
        ("expires", None),
        ("onset", None),
    ],
)
def test_cancel_checks_nested_time(parameter_name, offset):
    now = dt_util.utcnow()
    value = "bad" if offset is None else (now + timedelta(seconds=offset)).isoformat()
    block = order(**{parameter_name: value})
    rec = warning(now, [block], update=True)
    rec.msg_type = "Cancel"
    assert cap.action_context(rec, providers._evaluate_air_warning, now) == (
        "none",
        frozenset(),
        True,
    )
    rec.info_blocks = ()
    assert cap.action_context(rec, providers._evaluate_air_warning, now) == (
        "clear",
        frozenset(),
        False,
    )


@pytest.mark.parametrize("suffix", ["", "+01:00", "Z"])
def test_nina_requires_explicit_zone(suffix):
    rec = auto._nina_record(
        "mow.example", {"info": [order()], "sent": "2026-03-01T10:00:00" + suffix}
    )
    assert bool(rec.issued_at) == bool(suffix)
    if suffix:
        assert rec.issued_at.hour == (9 if suffix == "+01:00" else 10)


@pytest.mark.parametrize(
    "code,wanted",
    [
        ("BBK-ISC-025 shortCode:BBK-ISC-012", True),
        ("shortCode:BBK-ISC-012 BBK-ISC-151", True),
        ("shortCode:BBK-ISC-025", False),
        ("BBK-ISC-012 shortCode:BBK-ISC-025", False),
        ("BBK-ISC-025 shortCode:BBK-ISC-0123", False),
        ("nicht BBK-ISC-025 shortCode:BBK-ISC-012", False),
    ],
)
def test_short_code_is_only_metadata(code, wanted):
    now = dt_util.utcnow()
    block = order(parameter=[parameter(code)])
    rec = warning(now, [block])
    for result in (
        assess(rec, now),
        manual(rec, block),
        manual(rec, {"info": [block]}),
    ):
        assert result.official_close_instruction is wanted


@pytest.mark.parametrize(
    "code,unclear", [("012", False), ("999", True), ("025x", True)]
)
def test_ambiguity_is_local_to_alert(code, unclear):
    now = dt_util.utcnow()
    rec = warning(now, [order(parameter=[parameter("BBK-ISC-" + code)])])
    result = assess(rec, now)
    assert not result.official_close_instruction
    assert result.warning_ambiguous_clear is unclear
    assert result.uncertain_alerts == (
        {("local:" + DOMAIN, rec.warning_id)} if unclear else set()
    )
    rec.msg_type = "Update"
    rec.references = f"control,mow.prior,{(now - timedelta(minutes=1)).isoformat()}"
    assert not assess(rec, now).uncertain_alerts


@pytest.mark.parametrize("delta", [-3, -2, 0, 2, 3])
def test_withdrawal_cannot_change_revision(delta):
    now = dt_util.utcnow()
    prior = now - timedelta(minutes=4)
    rec = warning(now, [], update=True)
    rec.msg_type = "Cancel"
    rec.references = f"control,mow.old,{(prior + timedelta(seconds=delta)).isoformat()}"
    feed = auto.AutoWarningData(DOMAIN, now, True, "DE", warnings=[rec])
    key = (DOMAIN, "mow.old", providers._cap_identity_signature("control", prior))
    assert (key in safety_state._nina_cancellations(feed, now)) == (delta == 0)
