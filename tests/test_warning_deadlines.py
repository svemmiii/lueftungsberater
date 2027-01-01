"""Scope of protection orders and independent NINA expiry times."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.util import dt as dt_util
import pytest

from custom_components.lueftungsberater import providers, safety_state, warning_language
from custom_components.lueftungsberater.const import CONF_WARNING_SOURCE
from test_warning_actions import manual, warning


@pytest.mark.parametrize("text,lock", [
    ("Fenster und Türen geschlossen halten und Lüftungsanlagen, sofern möglich, abschalten.", True),
    ("Fenster geschlossen halten und Lüftungs-sowie Klimaanlagen, falls möglich, abschalten.", True),
    ("Wenn Sie Rauch sehen, schließen Sie alle Fenster.", False),
    ("Schalten Sie Lüftungsanlagen und Klimaanlagen ab.", True),
    ("Continue to follow previous advice of keeping windows and doors closed.", True),
    ("Die Warnmeldung, Fenster geschlossen zu halten, kann nun widerrufen werden.", False),
    ("Bitte lüften Sie weiterhin nicht zu lange.", False),
    ("Lüften Sie vorsorglich nicht zu oft.", False),
    ("Lüften Sie vorsorglich nicht.", True),
    ("Öffnen Sie vorerst keine Fenster.", True),
])
@pytest.mark.parametrize("code", ["", "Shelter"])
def test_scoped_instruction(text, lock, code):
    now = dt_util.utcnow()
    for field in ("description", "instruction"):
        block = {field: text, "responseType": code}
        item = warning(now, [block])
        action, _, _ = warning_language.action_context(item, providers._evaluate_air_warning, now)
        assert (action == "danger") is lock
        for data in (block, {"info": [block]}):
            assert manual(item, data).official_close_instruction is lock


@pytest.mark.parametrize("text,clear", [
    ("Die Warnung ist nicht mehr auf Nord, Süd und West beschränkt.", False),
    ("Die Warnung ist nicht länger auf Ost, West, Süd und Nord beschränkt.", False),
    ("Die Warnung gilt für das Stadtgebiet nicht mehr.", True),
    ("Die Warnung gilt ab sofort nicht mehr.", True),
    ("Die Warnung gilt mit sofortiger Wirkung als aufgehoben.", True),
    ("Die Warnung kann nun widerrufen werden.", False),
    ("Die Warnung gilt als aufgehoben, sobald die Messungen beendet sind.", False),
    ("The warning has been lifted. No danger remains.", True),
    ("The warning has been revoked.", True),
    ("The warning has not been revoked.", False),
    ("The warning will be revoked.", False),
])
@pytest.mark.parametrize("code", ["", "AllClear"])
def test_scope_and_expiry(text, clear, code):
    now = dt_util.utcnow()
    block = {"headline": "Entwarnung", "description": text, "responseType": code}
    item = warning(now, [block], update=True)
    action, _, uncertain = warning_language.action_context(item, providers._evaluate_air_warning, now)
    assert (action, uncertain) == (("clear", False) if clear else ("none", True))
    for data in (block, {"info": [block]}):
        assert (manual(item, data).warning_notice_kind == "all_clear") is clear


@pytest.mark.parametrize("restart", [False, True])
async def test_two_missing_nina_slots_expire_independently(monkeypatch, freezer, restart):
    start = dt_util.utcnow()
    entry = SimpleNamespace(entry_id="home", data={CONF_WARNING_SOURCE: "nina_entry"})
    source = SimpleNamespace(entry_id="nina_entry", domain="nina")
    slots = ["binary_sensor.first", "binary_sensor.second"]
    states = {}
    details = {}
    for slot, ident, end in zip(slots, ("a", "b"), (320, 610), strict=True):
        states[slot] = SimpleNamespace(state="on", attributes={"id": ident})
        details[slot] = {"id": ident, "instruction": "Lüften Sie nicht.",
                         "expires": (start + timedelta(seconds=end)).isoformat()}
    service = AsyncMock(side_effect=lambda *a, **kw: details)
    hass = SimpleNamespace(
        data={}, states=states,
        services=SimpleNamespace(has_service=lambda *_: True, async_call=service),
        config_entries=SimpleNamespace(async_get_entry=lambda _: source),
    )
    disk = {}

    def save(state):
        disk.update(deepcopy(state))

    store = SimpleNamespace(async_load=AsyncMock(side_effect=lambda: deepcopy(disk)),
                            async_save=AsyncMock(side_effect=save))
    monkeypatch.setattr(safety_state, "_store", lambda *_: store)
    monkeypatch.setattr(safety_state, "_entry_entity_ids", lambda *_: slots)
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: slots)

    async def evaluate(second, ids, deadline):
        freezer.move_to(start + timedelta(seconds=second))
        result = providers.warning_assessment(hass, entry)
        await safety_state.async_apply_persistent_safety_state(
            hass, entry, providers.WeatherAssessment(), result
        )
        assert result.warning_ids == ids
        assert result.official_close_instruction == bool(ids)
        if deadline:
            assert result.next_transition_at == start + timedelta(seconds=deadline)

    await providers.async_refresh_nina_details(hass, entry)
    await evaluate(0, {"a", "b"}, 320)
    for slot, ident in zip(slots, ("c", "d"), strict=True):
        states[slot] = SimpleNamespace(state="on", attributes={"id": ident})
    service.side_effect = RuntimeError("offline")
    freezer.tick(timedelta(seconds=240))
    await providers.async_refresh_nina_details(hass, entry)
    await evaluate(240, {"a", "b"}, 320)
    if restart:
        hass.data.clear()
    await evaluate(319, {"a", "b"}, 320)
    await evaluate(320, {"b"}, 610)
    await evaluate(609, {"b"}, 610)
    await evaluate(610, set(), None)
