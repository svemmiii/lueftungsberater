"""Action scope, CAP withdrawal evidence and NINA slot reassignment."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    auto_providers,
    providers,
    safety_state,
    warning_language,
)
from custom_components.lueftungsberater.const import CONF_WARNING_SOURCE

from test_warning_actions import CLOSE, DOMAIN, manual, warning


@pytest.mark.parametrize("text,expected", [
    ("Schließen Sie alle Fenster, damit kein Rauch eindringt.", True),
    ("Schließen Sie die Fenster, damit Sie den Rauch nicht einatmen.", True),
    ("Schließen Sie die Fenster, um keine Rauchgase einzuatmen.", True),
    ("Verlassen Sie das Gebäude nicht, schließen Sie Fenster und Türen.", True),
    ("Schließen Sie Fenster und Türen\nGehen Sie nicht ins Freie.", True),
    ("Schließen Sie Fenster und Türen, bleiben Sie nicht im Freien.", True),
    ("Schließen Sie alle\nKellerfenster.", True),
    ("Schließen Sie Fenster und Türen.<br>Gehen Sie nicht hinaus.", True),
    ("Schließen Sie bitte das Zeitfenster.", False),
    ("Es ist nicht nötig,\ndie Fenster zu schließen.", False),
    ("Alle Fenster und Türen müssen geschlossen werden.", True),
    ("Es müssen alle Fenster und Türen geschlossen werden.", True),
    ("Fenster sollen geschlossen werden.", True),
    ("Fenster müssen nicht geschlossen werden.", False),
    ("Lüftungsanlagen müssen ausgeschaltet werden.", True),
    ("Lüftungsanlagen müssen nicht ausgeschaltet werden.", False),
    ("Die Aufforderung, Fenster zu schließen, ist aufgehoben.", False),
    ("Die Kellerfenster der Schule sind geschlossen.", False),
    ("Schließen Sie die Fenster nur dann, wenn Sie Rauch wahrnehmen.", False),
    ("Close all open windows.", True),
    ("Do not go outside, keep all windows closed.", True),
    ("The instruction to close the windows has been withdrawn.", False),
    ("You needn't close the windows.", False),
])
def test_action_scope(text, expected):
    now = dt_util.utcnow()
    block = {"instruction": text, "responseType": "Shelter"}
    item = warning(now, [block])
    action, _, _ = warning_language.action_context(item, providers._evaluate_air_warning, now)
    assert (action == "danger") == expected
    for attributes in (block, {"info": [block]}):
        assert manual(item, attributes).official_close_instruction == expected


@pytest.mark.parametrize("order", ["single", "first", "last"])
@pytest.mark.parametrize("language,text,code", [
    ("de", "Die Warnung bleibt in Kraft.", ""),
    ("de", "Die Warnung bleibt in Kraft.", "None"),
    ("de", "Die Gefahr ist noch nicht vorbei.", ""),
    ("de", "Die Gefahr ist noch nicht vorbei.", "AllClear"),
    ("de", "Die Rauchentwicklung hält an.", "AllClear"),
    ("de", "Die Entwarnung wurde widerrufen.", "AllClear"),
    ("de", "Die Warnung wird morgen aufgehoben.", "AllClear"),
    ("de", "Eine Entwarnung erfolgt nach Ende der Löscharbeiten.", "AllClear"),
    ("de", "Im Süden bleibt die Warnung in Kraft.", "AllClear"),
    ("de", "Entwarnung nur für den Norden.", "AllClear"),
    ("en", "The warning remains in effect in the South.", "AllClear"),
    ("en", "The warning is still active.", ""),
    ("en", "The warning is not lifted.", "AllClear"),
    ("en", "The all-clear has not been given.", "AllClear"),
    ("en", "Do not open windows or doors.", "AllClear"),
])
def test_disputed_update_preserves_only_existing_protection(order, language, text, code):
    now = dt_util.utcnow()
    block = dict(language=language, headline="Entwarnung" if language == "de" else "All-clear", description=text)
    if code:
        block["responseType"] = code
    neutral = dict(language="en", headline="All-clear", responseType="AllClear")
    blocks = {"single": [block], "first": [block, neutral], "last": [neutral, block]}[order]
    item = warning(now, blocks, update=True)
    data = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[item])
    pending = set()
    assert not safety_state._nina_cancellations(data, now, unresolved=pending)
    assert pending == {(DOMAIN, "mow.old", "control\x1f" + (now - timedelta(minutes=4)).isoformat())}
    result = manual(item, {"info": blocks})
    assert result.warning_notice_kind != "all_clear"
    assert not result.official_close_instruction


@pytest.mark.parametrize("language,description,text", [
    ("de", "Die Gefahr ist vorüber.", "Halten Sie die Fenster weiterhin geschlossen."),
    ("en", "The warning has been lifted.", "Keep your windows closed until further notice."),
])
@pytest.mark.parametrize("update", [False, True])
def test_continuing_order(language, description, text, update):
    now = dt_util.utcnow()
    block = dict(language=language, description=description, instruction=text)
    item = warning(now, [block], update=update)
    status, _, _ = warning_language.action_context(item, providers._evaluate_air_warning, now)
    assert status == "danger"
    assert manual(item, block).official_close_instruction


@pytest.fixture
def slot(monkeypatch):
    entity = "binary_sensor.nina_1"
    entry = SimpleNamespace(entry_id="advisor", data={CONF_WARNING_SOURCE: "nina_entry"})
    source = SimpleNamespace(entry_id="nina_entry", domain="nina")
    state = SimpleNamespace(state="on", attributes={"id": "a"})
    hass = SimpleNamespace(
        data={}, states={entity: state},
        services=SimpleNamespace(has_service=lambda *_: True, async_call=AsyncMock()),
        config_entries=SimpleNamespace(async_get_entry=lambda _: source),
    )
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: [entity])
    return hass, entry, entity, state


@pytest.mark.parametrize("reply", [
    None, {}, {"id": "b"}, {"id": "a", "recommended_actions": CLOSE},
    {"identifier": "a", "recommended_actions": CLOSE},
    {"id": "b", "identifier": "a", "recommended_actions": CLOSE},
])
async def test_bad_reply_does_not_consume_refresh_interval(slot, reply):
    hass, entry, entity, state = slot
    service = hass.services.async_call
    service.return_value = {entity: {"id": "a", "recommended_actions": CLOSE}}
    await providers.async_refresh_nina_details(hass, entry)
    assert providers._cached_nina_record(hass, entry, entity)["warning_id"] == "a"
    state.attributes = {"id": "b"}
    service.return_value = {entity: reply}
    await providers.async_refresh_nina_details(hass, entry)
    assert not providers._cached_nina_record(hass, entry, entity)
    assert not providers._evaluate_nina_like_entities(hass, entry, [entity]).official_close_instruction
    service.return_value = {entity: {"id": "b", "recommended_actions": CLOSE}}
    await providers.async_refresh_nina_details(hass, entry)
    await providers.async_refresh_nina_details(hass, entry)
    assert service.await_count == 3
    assert providers._evaluate_nina_like_entities(hass, entry, [entity]).warning_ids == {"b"}


@pytest.mark.parametrize("overlap", [False, True])
async def test_reassignment_during_service_call(slot, overlap):
    hass, entry, entity, state = slot

    async def delayed(*args, **kwargs):
        state.attributes = {"id": "b"}
        if overlap:
            hass.services.async_call = AsyncMock(return_value={entity: {"id": "b", "headline": "Hinweis"}})
            await providers.async_refresh_nina_details(hass, entry)
        return {entity: {"id": "a", "recommended_actions": CLOSE}}

    hass.services.async_call.side_effect = delayed
    await providers.async_refresh_nina_details(hass, entry)
    record = providers._cached_nina_record(hass, entry, entity)
    assert record.get("warning_id") == ("b" if overlap else None)
    assert not providers._evaluate_nina_like_entities(hass, entry, [entity]).official_close_instruction


async def test_mismatched_details_are_discarded_on_read(slot):
    hass, entry, entity, _ = slot
    hass.services.async_call.return_value = {entity: {"id": "a", "recommended_actions": CLOSE}}
    await providers.async_refresh_nina_details(hass, entry)
    providers._cached_nina_record(hass, entry, entity)["details"]["id"] = "old"
    assert not providers._evaluate_nina_like_entities(hass, entry, [entity]).official_close_instruction
    assert not providers._cached_nina_record(hass, entry, entity)

