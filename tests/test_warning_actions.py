"""Window orders and referenced CAP withdrawals."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    auto_providers,
    providers,
    safety_state,
    warning_language,
)

CLOSE = "Halten Sie Fenster und Türen geschlossen."
CLEAR = "Die Gefahr ist vorüber."
DOMAIN = "nina_auto_mowas"


def warning(now, blocks, *, update=False, sender="control"):
    return auto_providers.AutoWarningRecord(
        "mow.new", DOMAIN, "civil", issued_at=now, evidence_at=now, sender=sender,
        msg_type="Update" if update else "Alert",
        references=f"control,mow.old,{(now - timedelta(minutes=4)).isoformat()}" if update else "",
        info_blocks=warning_language.json_infos({"info": blocks}),
    )


def manual(record, attrs):
    entity = "binary_sensor.warning"
    state = SimpleNamespace(state="on", attributes={
        "id": record.warning_id, "msgType": record.msg_type, "sent": record.issued_at.isoformat(),
        "sender": record.sender, "references": record.references, **attrs,
    })
    hass = SimpleNamespace(states={entity: state})
    return providers._evaluate_nina_like_entities(hass, [entity])


@pytest.mark.parametrize("language,description,order,response,expected", [
    ("de", "", "Öffnen Sie vorsorglich Fenster und Türen.", "Execute", "none"),
    ("de", "Die Fenster der Schule sind geschlossen.", "Meiden Sie den Bereich.", "Avoid", "none"),
    ("de", "", "Kontrollieren Sie vorsorglich Fenster und Türen auf Schäden.", "Assess", "none"),
    ("de", "", "Es ist nicht nötig, die Fenster zu schließen.", "None", "none"),
    ("en", "", "Do not close the windows.", "None", "none"),
    ("de", "", "Suchen Sie Schutz.", "Shelter", "none"),
    ("de", "", CLOSE, "Shelter", "danger"),
    ("de", CLEAR, CLOSE, "Shelter", "danger"),
    ("de", CLEAR, CLOSE, "AllClear", "danger"),
    ("de", f"{CLEAR} Erneut tritt Rauch aus. {CLOSE}", CLOSE, "", "danger"),
    ("en", "The warning has been lifted. Smoke is spreading again.", "Keep windows and doors closed.", "", "danger"),
    ("nl", "Zodra het gevaar is geweken, kunt u de ramen openen.", "Houd ramen en deuren gesloten.", "", "danger"),
    ("fr", "Lorsque l'alerte est levée, vous pouvez ouvrir les fenêtres.", "Gardez les portes et fenêtres fermées.", "", "danger"),
    ("it", "Quando l'allarme è cessato, potrete aprire le finestre.", "Tenete porte e finestre chiuse.", "", "danger"),
])
def test_order_on_both_paths(language, description, order, response, expected):
    now = dt_util.utcnow()
    data = dict(language=language, description=description, instruction=order, severity="Extreme")
    if response:
        data["responseType"] = [response]
    record = warning(now, [data])
    status, indices, _ = warning_language.action_context(record, providers._evaluate_air_warning, now)
    assert status == expected
    assert bool(indices) == (expected == "danger")
    for attrs in (data, {"info": [data]}):
        result = manual(record, attrs)
        assert result.official_close_instruction == (expected == "danger")
        assert result.warning_notice_kind != "all_clear"


@pytest.mark.parametrize("title,description,order,response,clear", [
    ("", "", "", "AllClear", True),
    ("Entwarnung: Rauchentwicklung", "Die Einsatzkräfte haben ihre Arbeit beendet.", "", "AllClear", True),
    ("Entwarnung: Rauchentwicklung", "", "", "AllClear", True),
    ("Entwarnung", CLEAR, "", "AllClear", True),
    ("Rauchentwicklung", CLEAR, CLOSE, "Shelter", False),
    ("Entwarnung", "", "Bitte informieren Sie sich weiter.", "AllClear", True),
    ("Teilentwarnung", "", "", "AllClear", False),
    ("Entwarnung", CLEAR, CLOSE, "AllClear", False),
    ("Rauchentwicklung", "Die Gefahr besteht weiterhin.", "", "AllClear", False),
])
def test_referenced_action(title, description, order, response, clear):
    now = dt_util.utcnow()
    data = dict(language="de", headline=title, description=description, instruction=order, responseType=response)
    record = warning(now, [data], update=True)
    feed = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[record])
    key = DOMAIN, "mow.old", "control\x1f" + (now - timedelta(minutes=4)).isoformat()
    cancelled = safety_state._nina_cancellations(feed, now)
    assert set(cancelled) == ({key} if clear else set())
    for attrs in (data, {"info": [data]}):
        result = manual(record, attrs)
        assert (result.warning_notice_kind == "all_clear") == clear
        assert result.official_close_instruction == (order == CLOSE)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("second", [
    {"language": "en", "headline": "Partial all-clear"},
    {"language": "fr", "headline": "Alerte partiellement levée"},
    {"language": "en", "instruction": "Keep windows closed."},
    {"language": "zzz", "headline": "Update"},
    {"language": "de", "responseType": ["AllClear", "Shelter"]},
])
def test_no_clearance_on_inconsistent_translation(second, reverse):
    now = dt_util.utcnow()
    blocks = [{"language": "de", "responseType": "AllClear", "headline": "Entwarnung"},
              {"responseType": "AllClear", **second}]
    record = warning(now, blocks[::-1] if reverse else blocks, update=True)
    status, _, uncertain = warning_language.action_context(record, providers._evaluate_air_warning, now)
    assert status == ("danger" if second.get("instruction") else "none")
    assert uncertain


@pytest.mark.parametrize("text,expected", [
    ("Fenster schließen sich automatisch.", False),
    ("Schließen Sie die Fenster und gehen Sie nicht nach draußen.", True),
    ("Schalten Sie die Lüftung ein.", False),
    ("Schalten Sie die Lüftung ab.", True),
    ("Do not go outside and close the windows.", True),
    ("Ne gardez pas les fenêtres fermées.", False),
    ("Houd de ramen niet gesloten.", False),
    ("Non tenete le finestre chiuse.", False),
    ("Cierren las ventanas.", True),
    ("No cierren las ventanas.", False),
    ("Pencereleri ve kapıları kapatın.", True),
    ("Pencereleri kapatmayın.", False),
])
def test_action_and_negation(text, expected):
    assert providers._matches_close_instruction(text) is expected



@pytest.mark.parametrize("error", ["sender", "future", "equal", "missing", "incomplete"])
def test_unproven_all_clear_does_not_release(error):
    now = dt_util.utcnow()
    data = {"language": "de", "responseType": "AllClear", "headline": "Entwarnung"}
    record = warning(now, [data], update=True, sender="other" if error == "sender" else "control")
    if error in {"future", "equal"}:
        sent = now + timedelta(minutes=int(error == "future"))
        record.references = f"control,mow.old,{sent.isoformat()}"
    elif error != "sender":
        record.references = "" if error == "missing" else "mow.old"
    status, _, uncertain = warning_language.action_context(record, providers._evaluate_air_warning, now)
    assert status == "none" and uncertain
    assert manual(record, data).warning_notice_kind != "all_clear"
    feed = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[record])
    assert not safety_state._nina_cancellations(feed, now)
