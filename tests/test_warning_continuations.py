"""Conditional withdrawals and mixed NINA sources."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.util import dt as dt_util
import pytest

from custom_components.lueftungsberater import auto_providers, providers, safety_state, warning_language
from custom_components.lueftungsberater.const import CONF_WARNING_SOURCE, CONF_WARNING_SOURCE_MODE
from test_warning_actions import DOMAIN, manual, warning


@pytest.mark.parametrize("text,active", [
    ("Die Warnung, Fenster geschlossen zu halten, wird erst morgen aufgehoben.", True),
    ("Die Warnung, Fenster geschlossen zu halten, wird aufgehoben, sobald es sicher ist.", True),
    ("Die Anweisung, Fenster geschlossen zu halten, wird nicht aufgehoben.", True),
    ("Die Warnung, Fenster geschlossen zu halten, wurde soeben aufgehoben.", False),
    ("Die Warnmeldung, Fenster geschlossen zu halten, kann somit widerrufen werden.", False),
    ("Die Warnung, Fenster zu schließen, ist aufgehoben. Schließen Sie jetzt die Fenster.", True),
    ("Halten Sie trotzdem weiterhin die Fenster verschlossen.", True),
    ("Fenster geschlossen halten sowie die Lüftung, sofern möglich, abschalten.", True),
    ("Fenster geschlossen halten und, wenn möglich, die Lüftung abschalten.", True),
    ("Wenn Sie Rauch sehen, halten Sie die Fenster geschlossen.", False),
    ("Lüften Sie nicht für länger als fünf Minuten.", False),
    ("Bitte lüften Sie nicht über längere Zeit.", False),
    ("Lüften Sie bis zur Entwarnung nicht.", True),
    ("Do not ventilate for longer than five minutes.", False),
])
@pytest.mark.parametrize("update", [False, True])
def test_current_instruction(text, active, update):
    block = {"description": text, "responseType": "Shelter"}
    item = warning(dt_util.utcnow(), [block], update=update)
    action, _, _ = warning_language.action_context(item, providers._evaluate_air_warning, dt_util.utcnow())
    assert (action == "danger") is active
    for data in (block, {"info": [block]}):
        assert manual(item, data).official_close_instruction is active


@pytest.mark.parametrize("description,release", [
    ("Die Warnung gilt für den Norden nicht mehr. Im Süden gilt sie weiterhin.", False),
    ("Die Warnung gilt für den Norden nicht mehr, im Süden bleibt sie in Kraft.", False),
    ("Die Warnung gilt für den Norden nicht mehr, für den Süden aber weiterhin.", False),
    ("Die Warnung gilt ab sofort nicht mehr, sofern Sie sich außerhalb befinden.", False),
    ("Die Warnung gilt nicht mehr, sobald die Löscharbeiten beendet sind.", False),
    ("Die Warnung ist nicht mehr auf Nord, Süd und West begrenzt.", False),
    ("Die Warnung gilt ab sofort nicht mehr. Die Straßensperrung bleibt in Kraft.", True),
    ("Die Warnung gilt für das gesamte Stadtgebiet nicht mehr.", True),
    ("The warning has been revoked in the north. It remains in effect in the south.", False),
    ("The warning has been revoked. Emergency services remain on scene.", True),
])
@pytest.mark.parametrize("code", ["", "AllClear"])
def test_scope_of_release(description, release, code):
    now = dt_util.utcnow()
    block = {"headline": "Entwarnung", "description": description, "responseType": code}
    item = warning(now, [block], update=True)
    data = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[item])
    assert bool(safety_state._nina_cancellations(data, now)) is release
    for attrs in (block, {"info": [block]}):
        assert (manual(item, attrs).warning_notice_kind == "all_clear") is release


@pytest.mark.parametrize("description,release", [
    ("Die Warnung wird ab sofort aufgehoben.", True),
    ("Die Warnung, Fenster und Türen geschlossen zu halten, wird ab sofort aufgehoben.", True),
    ("Die Warnung, Fenster geschlossen zu halten, wird mit sofortiger Wirkung aufgehoben.", True),
    ("Die Warnung wird ab morgen aufgehoben.", False),
    ("Die Warnung, Fenster geschlossen zu halten, wird erst morgen aufgehoben.", False),
    ("Die Warnung wird ab sofort aufgehoben, sofern Sie sich außerhalb befinden.", False),
])
@pytest.mark.parametrize("code", ["", "AllClear"])
def test_effective_release(description, release, code):
    now = dt_util.utcnow()
    block = {"headline": "Entwarnung", "description": description, "responseType": code, "language": "de"}
    item = warning(now, [block], update=True)
    data = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[item])
    assert bool(safety_state._nina_cancellations(data, now)) is release
    for attrs in (block, {"info": [block]}):
        assert (manual(item, attrs).warning_notice_kind == "all_clear") is release
    if "Fenster" in description:
        missing = {key: value for key, value in block.items() if key != "language"}
        other = warning(now, [missing], update=True)
        prior = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[other])
        assert not safety_state._nina_cancellations(prior, now)
        assert manual(other, {"info": [missing]}).warning_notice_kind != "all_clear"
        # A legacy slot without CAP fields supplies the text directly.
        assert (manual(other, missing).warning_notice_kind == "all_clear") is (not code and release)


@pytest.mark.parametrize("available", [True, False])
@pytest.mark.parametrize("restart", [True, False])
async def test_mixed_slot_expiry(monkeypatch, freezer, available, restart):
    start = dt_util.utcnow()
    entry = SimpleNamespace(entry_id="home", data={
        CONF_WARNING_SOURCE: "local", CONF_WARNING_SOURCE_MODE: "auto_plus_manual",
    })
    local = SimpleNamespace(entry_id="local", domain="nina")
    slot = "binary_sensor.nina"
    states = {slot: SimpleNamespace(state="on", attributes={"id": "mow.a"})}
    end = start + timedelta(seconds=320)
    service = AsyncMock(return_value={slot: {
        "id": "mow.a", "instruction": "Lüften Sie nicht.", "expires": end.isoformat(),
    }})
    hass = SimpleNamespace(
        data={}, states=states,
        services=SimpleNamespace(has_service=lambda *_: True, async_call=service),
        config_entries=SimpleNamespace(async_get_entry=lambda _: local),
    )
    disk = {}
    store = SimpleNamespace(
        async_load=AsyncMock(side_effect=lambda: deepcopy(disk)),
        async_save=AsyncMock(side_effect=lambda state: disk.update(deepcopy(state))),
    )
    monkeypatch.setattr(safety_state, "_store", lambda *_: store)
    monkeypatch.setattr(safety_state, "_entry_entity_ids", lambda *_: [slot])
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: [slot])

    for second in (0, 240, 319, 320):
        freezer.move_to(start + timedelta(seconds=second))
        if second == 240:
            states[slot] = SimpleNamespace(state="on", attributes={"id": "mow.c"})
            service.side_effect = RuntimeError("offline")
        if second == 319 and restart:
            hass.data.clear()
        if second in (0, 240) or (second == 319 and restart):
            auto_providers._state(hass, entry).warning = auto_providers.AutoWarningData(
                "nina_auto", start, available, "DE", warnings=[],
                safety_source_key="auto_warning:50.5:7.0",
            )
            await providers.async_refresh_nina_details(hass, entry)
        result = providers.warning_assessment(hass, entry)
        await safety_state.async_apply_persistent_safety_state(
            hass, entry, providers.WeatherAssessment(), result
        )
        assert result.official_close_instruction is (second < 320)
        if second < 320:
            assert result.next_transition_at == end

