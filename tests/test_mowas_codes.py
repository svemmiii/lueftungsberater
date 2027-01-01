"""CAP action codes, withdrawal scope and manual evidence lifetime."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    auto_providers,
    providers,
    safety_state,
    warning_language,
)
from custom_components.lueftungsberater.const import CONF_WARNING_SOURCE
from test_warning_actions import DOMAIN, manual, warning


def assess(record, now):
    feed = auto_providers.AutoWarningData(
        "nina_auto", now, True, "DE", warnings=[record], safety_source_key="local"
    )
    with patch.object(providers, "auto_warning_data", return_value=feed):
        return providers._automatic_warning_assessment(
            SimpleNamespace(data={}), SimpleNamespace(data={})
        )


def parameter(value):
    return {"valueName": "instructionCode", "value": value}


@pytest.mark.parametrize("value", [
    "BBK-ISC-025", "BBK-ISC-026", "BBK-ISC-027", "BBK-ISC-087", "BBK-ISC-151",
    "BBK-ISC-082 BBK-ISC-151",  # Diepenau, 2026-12-06
    "BBK-ISC-082 BBK-ISC-025 BBK-ISC-026",  # Dortmund, 2026-10-29
    "BBK-ISC-001 BBK-ISC-012 BBK-ISC-083 BBK-ISC-087",  # Lindau, 2026-12-28
])
@pytest.mark.parametrize("language", ["de-DE", "en", "ja-JP", "und"])
def test_orders_without_text(value, language):
    now = dt_util.utcnow()
    block = {"language": language, "parameter": [parameter("BBK-ISC-001"), parameter(value)]}
    record = warning(now, [block])
    for result in (assess(record, now), manual(record, block), manual(record, {"info": [block]})):
        assert result.official_close_instruction
        assert result.warning_notices[0]["hard_lock"]


@pytest.mark.parametrize("value", [
    "BBK-ISC-1510", "BBK-ISC-0250", "BBK-ISC-0025", "xBBK-ISC-025", "BBK-ISC-025x",
    "BBK-ISC-02", "bbk-isc-025", "BBK-ISC-０２５", "BBK-ISC-999", "BBK-ISC-0270",
    "BBK-ISC-025,BBK-ISC-026", "kein BBK-ISC-025", None, 25, True,
])
def test_unresolved_codes_do_not_decide(value):
    now = dt_util.utcnow()
    block = {"language": "de", "parameter": [parameter(value)], "severity": "Extreme",
             "responseType": ["Shelter"], "headline": "Hinweis"}
    record = warning(now, [block])
    for result in (assess(record, now), manual(record, block)):
        assert not result.official_close_instruction
        assert result.warning_ambiguous_clear
        assert result.warning_notices[0]["safety_impact"] == "uncertain"


@pytest.mark.parametrize("block", [
    {"eventCode": [parameter("BBK-ISC-025")]}, {"event": "BBK-ISC-026"},
    {"instruction": "BBK-ISC-087"}, {"severity": "Extreme", "responseType": "Shelter"},
    {"parameter": [{"valueName": "other", "value": "BBK-ISC-025"}]},
    {"parameter": [parameter("BBK-ISC-149")]},
])
def test_unrelated_fields(block):
    now = dt_util.utcnow()
    record = warning(now, [block])
    assert not assess(record, now).official_close_instruction
    assert not manual(record, block).official_close_instruction


@pytest.mark.parametrize("attrs", [
    {"instructionCode": "BBK-ISC-026"}, {"parameters": {"instructionCode": "BBK-ISC-025"}},
    {"parameter": parameter("BBK-ISC-087")},
    {"instruction": "Lüften Sie nicht."},
    {"instructionCode": "BBK-ISC-027", "instruction": "Schließen Sie Fenster und Fensterläden."},
    {"instructionCode": "BBK-ISC-001", "instruction": "Halten Sie die Fenster geschlossen."},
])
def test_flat_and_individual_actions(attrs):
    now = dt_util.utcnow()
    data = {"sent": now.isoformat(), "language": "de", "headline": "Hinweis", **attrs}
    record = auto_providers._nina_record("mow.new", data, observed_at=now)
    assert assess(record, now).official_close_instruction
    assert manual(record, data).official_close_instruction


@pytest.mark.parametrize("kind", ["Cancel", "Update"])
@pytest.mark.parametrize("sender", ["control", "another"])
def test_referenced_clear_with_retained_codes(kind, sender):
    now = dt_util.utcnow()
    block = {"language": "de", "headline": "Entwarnung", "responseType": ["AllClear"],
             "instruction": "Schließen Sie Fenster und Türen.",
             "parameter": [parameter("BBK-ISC-001 BBK-ISC-087")]}
    record = warning(now, [block], update=True, sender=sender)
    record.msg_type = kind
    feed = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[record])
    cleared = safety_state._nina_cancellations(feed, now)
    assert bool(cleared) == (sender == "control")
    assert not assess(record, now).official_close_instruction
    assert not manual(record, {"info": [block]}).official_close_instruction


@pytest.mark.parametrize("description", [
    "Die Warnung wurde aufgehoben. Bitte beachten Sie das Lüftungsverbot. Es gilt weiterhin.",
    "Die Warnung bleibt vorerst in Kraft.",
    "Die Warnung wurde aufgehoben, mit Ausnahme der Regelung für den Ortsteil Süd.",
])
def test_disputed_clear_retains_prior_order(description):
    now = dt_util.utcnow()
    data = {"language": "de", "responseType": ["AllClear"], "description": description,
            "instructionCode": "BBK-ISC-025"}
    record = warning(now, [data], update=True)
    feed = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[record])
    unresolved = set()
    assert not safety_state._nina_cancellations(feed, now, unresolved=unresolved)
    assert unresolved
    assert manual(record, data).warning_ambiguous_clear


@pytest.mark.parametrize("key,offset", [("expires", -1), ("effective", 30)])
def test_code_uses_own_validity(key, offset):
    now = dt_util.utcnow()
    block = {"instructionCode": "BBK-ISC-025", key: (now + timedelta(minutes=offset)).isoformat()}
    record = warning(now, [block, {"headline": "Hinweis"}])
    assert not assess(record, now).official_close_instruction
    assert not manual(record, {"info": [block]}).official_close_instruction


@pytest.mark.parametrize("match", [False, None])
def test_code_cannot_supply_area_evidence(match):
    now = dt_util.utcnow()
    block = {"instructionCode": "BBK-ISC-025"}
    record = warning(now, [block])
    record.info_blocks = (warning_language.info_block(block, 0, area_match=match),)
    assert not assess(record, now).official_close_instruction


@pytest.mark.parametrize("minute", [60, 65])
@pytest.mark.parametrize("identity", ["same", "other", "new_sender", "new_time"])
def test_manual_slot_keeps_deadline_only(minute, identity):
    now = dt_util.utcnow()
    start = now - timedelta(minutes=minute)
    end = (start + timedelta(minutes=75)).isoformat()
    live = {"id": "dwd.a"}
    live.update({"same": {}, "other": {"id": "dwd.b"}, "new_sender": {"sender": "b"},
                 "new_time": {"sent": now.isoformat()}}[identity])
    state = SimpleNamespace(state="on", attributes=live)
    hass = SimpleNamespace(data={}, states={"binary_sensor.n": state})
    entry = SimpleNamespace(entry_id="entry")
    providers._nina_details_bucket(hass)["entry:binary_sensor.n"] = {
        "cached_at": start.isoformat(), "active_seen_at": now.isoformat(), "warning_id": "dwd.a",
        "details": {"id": "dwd.a", "sender": "a", "expires": end, "sent": start.isoformat(),
                    "instructionCode": "BBK-ISC-025", "description": "Böen bis 140 km/h"},
    }
    cached = providers._cached_nina_record(hass, entry, "binary_sensor.n")
    if identity == "same":
        assert cached["details"] == {"id": "dwd.a", "sender": "a", "sent": start.isoformat(), "expires": end}
    else:
        assert not cached


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("via_details", [False, True])
@pytest.mark.parametrize("kind,hold", [
    ("missing", True), ("unknown", True), ("partial", True), ("unrelated", False),
    ("cancel", False), ("all_clear", False), ("wrong_sender", True),
    ("older", True), ("future", True), ("other_id", True),
])
async def test_manual_revision_lifetime(monkeypatch, freezer, nested, via_details, kind, hold):
    entity = "binary_sensor.nina_1"
    entry = SimpleNamespace(entry_id="home", data={CONF_WARNING_SOURCE: "nina_entry"})
    source = SimpleNamespace(entry_id="nina_entry", domain="nina")
    state = SimpleNamespace(state="on", attributes={})
    service = AsyncMock()
    hass = SimpleNamespace(
        data={}, states={entity: state},
        services=SimpleNamespace(has_service=lambda *_: True, async_call=service),
        config_entries=SimpleNamespace(async_get_entry=lambda _: source),
    )
    store = SimpleNamespace(async_load=AsyncMock(return_value={}), async_save=AsyncMock())
    monkeypatch.setattr(safety_state, "_store", lambda *_: store)
    monkeypatch.setattr(safety_state, "_entry_entity_ids", lambda *_: [entity])
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: [entity])

    async def evaluate(message, block):
        data = {**message, **({"info": [block]} if nested else block)}
        state.attributes = {"id": message["id"]} if via_details else data
        if via_details:
            service.return_value = {entity: data}
            await providers.async_refresh_nina_details(hass, entry)
        result = providers.warning_assessment(hass, entry)
        await safety_state.async_apply_persistent_safety_state(
            hass, entry, providers.WeatherAssessment(), result
        )
        return result

    start = dt_util.utcnow()
    first = dict(id="mow.old", sender="control", sent=start.isoformat(), msgType="Alert")
    action = dict(language="de", headline="Rauchentwicklung", parameter=[parameter("BBK-ISC-025")])
    assert (await evaluate(first, action)).official_close_instruction
    freezer.tick(timedelta(minutes=5))
    ident = "mow.other" if kind == "other_id" else "mow.old"
    message = dict(id="mow.new", sender="control", sent=dt_util.utcnow().isoformat(),
                   msgType="Update", references=f"control,{ident},{start.isoformat()}")
    info = dict(language="de", headline="Hinweis", responseType=["Shelter"])
    if kind == "unrelated":
        message.pop("references")
        message["msgType"] = "Alert"
        info["instruction"] = "Umleitung"
    elif kind == "unknown":
        info["instructionCode"] = "BBK-ISC-999"
    elif kind != "missing":
        info.update(action, headline="Entwarnung", responseType=["AllClear"])
        if kind == "partial":
            info["description"] = "Die Warnung bleibt vorerst in Kraft."
        elif kind != "all_clear":
            message["msgType"] = "Cancel"
        if kind == "wrong_sender":
            message["sender"] = "another"
        if kind in {"older", "future"}:
            message["sent"] = (start + timedelta(minutes=-1 if kind == "older" else 10)).isoformat()

    after = await evaluate(message, info)
    assert after.official_close_instruction is hold
    if kind in {"missing", "unknown", "partial", "wrong_sender", "older", "future"}:
        assert any(n.get("interpretation_uncertain") for n in after.warning_notices)
    if hold:
        assert after.warning_ids == {"mow.old"}
        freezer.move_to(start + timedelta(hours=1))
        assert not (await evaluate(message, info)).official_close_instruction


@pytest.mark.parametrize("kind", ["Cancel", "Update"])
@pytest.mark.parametrize("error", ["foreign", "stale", "future"])
def test_clear_matches_sender_and_order(kind, error):
    now = dt_util.utcnow()
    data = {"language": "de", "headline": "Entwarnung", "instructionCode": "BBK-ISC-087",
            "responseType": ["AllClear"]}
    record = warning(now, [data], update=True)
    record.msg_type = kind
    if error == "foreign":
        record.sender = "another"
    else:
        record.issued_at = now + timedelta(minutes=1 if error == "future" else -5)
    for result in (assess(record, now), manual(record, {"info": [data]})):
        assert result.warning_notice_kind != "all_clear"
        assert not result.official_close_instruction
        assert result.warning_ambiguous_clear


@pytest.mark.parametrize("title,label,lock", [
    ("Rauch - Hauptstraße in Neustadt", "Hauptstraße in Neustadt", True),
    ("Rauch durch Feuer in Gewerbegebiet Mitte - Mitte, Ost", "Mitte, Ost", True),
    ("Rauch durch Brand in Stadt - Mitte - Mitte", "Mitte", True),
    ("Rauch durch Brand in West - Mitte", "Mitte", False),
    ("Rauch nur im Harz - Harz", "Harz", False),
    ("Rauch - nur im Harz", "nur im Harz", False),
    ("Rauch in Neustadt - Hauptstraße in Neustadt", "Hauptstraße in Neustadt", False),
    ("Rauch - Hauptstraße in Neustadt", "Altstadt", False),
    ("Rauch - Hauptstraße in Neustadt", "", False),
])
@pytest.mark.parametrize("coded", [True, False])
def test_repeated_area_does_not_replace_scope_check(title, label, lock, coded):
    now = dt_util.utcnow()
    action = {"instructionCode": "BBK-ISC-025"} if coded else {"instruction": "Fenster schließen."}
    block = dict(headline=title, language="de", area=[{"areaDesc": label}], **action)
    record = warning(now, [block])
    flat = dict(headline=title, affected_areas=label, language="de", **action)
    for result in (assess(record, now), manual(record, flat), manual(record, {"info": [block]})):
        assert result.official_close_instruction is lock
        if not lock:
            assert result.warning_ambiguous_clear
            assert result.warning_notices[0]["safety_impact"] == "uncertain"
    record.info_blocks = (warning_language.info_block(block, 0, area_match=None),)
    assert not assess(record, now).official_close_instruction


@pytest.mark.parametrize("extra,lock", [
    ("", False), ("Die Warnung bleibt in Kraft.", True),
    ("Schließen Sie Ihre Fenster.", True), ("Ausgenommen ist der Süden.", True),
])
def test_unlinked_ha_withdrawal_is_not_a_new_order(extra, lock):
    now = dt_util.utcnow()
    data = {
        "msgType": "", "references": "", "headline": "Entwarnung: Rauch - Hafen",
        "description": 'Zur Meldung "Rauch - Hafen" vom 01.05.2026 10:00:00. Die Warnung ist aufgehoben.<br/>' + extra,
        "recommended_actions": "Schließen Sie Fenster und Türen.",
    }
    result = manual(warning(now, []), data)
    assert result.official_close_instruction is lock
    assert result.warning_notice_kind != "all_clear"
    if not lock:
        assert result.warning_ambiguous_clear
        assert result.warning_notices[0]["safety_impact"] == "uncertain"


@pytest.mark.parametrize("title,order", [
    ("Entwarnung: Hochwasser", "Schließen Sie Fenster und Türen."),
    ("Entwarnung: Rauch", "Lüften Sie nicht."),
    ("Entwarnung: Rauch", "Halten Sie Fenster und Türen weiterhin geschlossen."),
])
def test_unlinked_withdrawal_cannot_discard_a_distinct_order(title, order):
    data = {
        "msgType": "", "references": "", "headline": title,
        "description": 'Zur Meldung "Rauch" vom 01.05.2026 10:00:00. Die Warnung ist aufgehoben.',
        "recommended_actions": order,
    }
    assert manual(warning(dt_util.utcnow(), []), data).official_close_instruction


@pytest.mark.parametrize("code", [None, "BBK-ISC-012", "BBK-ISC-999"])
@pytest.mark.parametrize("text,close", [
    ("Lüften Sie nicht.", True),
    ("Schließen Sie die Fenster.", True),
    ("Lüften Sie nicht zu lange.", False),
])
def test_custom_action_alongside_standard_text(code, text, close):
    now = dt_util.utcnow()
    params = [parameter(code)] if code else []
    params.append({"valueName": "instructionText", "value": text})
    block = {"language": "de", "instruction": "Informieren Sie Ihre Nachbarn.", "parameter": params}
    record = warning(now, [block])
    for result in (assess(record, now), manual(record, block), manual(record, {"info": [block]})):
        assert result.official_close_instruction is close


@pytest.mark.parametrize("extra,clear", [
    ("Schließen Sie Fenster und Türen.", True),
    ("Die Warnung bleibt in Kraft.", False),
    ("Das Lüftungsverbot gilt weiterhin.", False),
    ("Lüften Sie nicht.", False),
])
def test_action_supplement_on_withdrawal(extra, clear):
    now = dt_util.utcnow()
    block = {"language": "de", "headline": "Entwarnung", "responseType": ["AllClear"],
             "instruction": "Schließen Sie Fenster und Türen.",
             "parameter": [parameter("BBK-ISC-025"), {"valueName": "instructionText", "value": extra}]}
    record = warning(now, [block], update=True)
    assert warning_language.variants(record)[0].instruction.count(extra) == 1
    feed = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[record])
    assert bool(safety_state._nina_cancellations(feed, now)) is clear
    for result in (assess(record, now), manual(record, block), manual(record, {"info": [block]})):
        assert not result.official_close_instruction
        assert (result.warning_notice_kind == "all_clear") is clear
        assert result.warning_ambiguous_clear is not clear


@pytest.mark.parametrize("language", ["ja-JP", "und"])
@pytest.mark.parametrize("code", [None, "BBK-ISC-025", "BBK-ISC-999"])
def test_textless_referenced_all_clear(language, code):
    now = dt_util.utcnow()
    block = {"language": language, "responseType": ["AllClear"]}
    if code:
        block["parameter"] = [parameter(code)]
    record = warning(now, [block], update=True)
    for result in (assess(record, now), manual(record, block), manual(record, {"info": [block]})):
        assert result.warning_notice_kind == "all_clear"
        assert not result.official_close_instruction
        assert not result.warning_ambiguous_clear
