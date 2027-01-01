"""Manual NINA detail handoff and action scope."""

import asyncio
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.util import dt as dt_util
import pytest

from custom_components.lueftungsberater import providers, safety_state, warning_language
from custom_components.lueftungsberater.const import CONF_WARNING_SOURCE
from test_warning_actions import manual, warning


@pytest.mark.parametrize("reply", ["danger", "neutral", "wrong", "error", "empty", "cancel"])
@pytest.mark.parametrize("move", [False, True])
async def test_protection_while_details_change(monkeypatch, freezer, move, reply):
    entry = SimpleNamespace(entry_id="home", data={CONF_WARNING_SOURCE: "nina_entry"})
    source = SimpleNamespace(entry_id="nina_entry", domain="nina")
    slots = ["binary_sensor.first", "binary_sensor.second"]
    off = SimpleNamespace(state="off", attributes={})
    first = SimpleNamespace(state="on", attributes={"id": "a"})
    states = {slots[0]: first, slots[1]: off}
    service = AsyncMock(return_value={slots[0]: {"id": "a", "instruction": "Lüften Sie nicht."}})
    hass = SimpleNamespace(
        data={}, states=states,
        services=SimpleNamespace(has_service=lambda *_: True, async_call=service),
        config_entries=SimpleNamespace(async_get_entry=lambda _: source),
    )
    store = SimpleNamespace(async_load=AsyncMock(return_value={}), async_save=AsyncMock())
    monkeypatch.setattr(safety_state, "_store", lambda *_: store)
    monkeypatch.setattr(safety_state, "_entry_entity_ids", lambda *_: slots)
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: slots)

    async def evaluate(ids):
        result = providers.warning_assessment(hass, entry)
        await safety_state.async_apply_persistent_safety_state(
            hass, entry, providers.WeatherAssessment(), result
        )
        assert result.official_close_instruction == bool(ids)
        assert result.warning_ids == ids
        state = await safety_state._async_state(hass, entry)
        record = state["channels"].get("warning", {})
        assert set(record.get("warning_ids", [])) == ids
        return deepcopy(record)

    await providers.async_refresh_nina_details(hass, entry)
    original = await evaluate({"a"})
    writes = store.async_save.await_count
    freezer.tick(timedelta(seconds=65))
    target = slots[int(move)]
    states[slots[0]] = off
    states[target] = SimpleNamespace(state="on", attributes={"id": "c"})
    started = asyncio.Event()
    release = asyncio.Event()

    async def lookup(*args, **kwargs):
        started.set()
        await release.wait()
        if reply == "error":
            raise RuntimeError("offline")
        if reply == "empty":
            return {target: {}}
        instruction = "Öffnen Sie keine Fenster." if reply == "danger" else "Umleitung"
        return {target: {"id": "x" if reply == "wrong" else "c", "instruction": instruction}}

    service.side_effect = lookup
    assert await evaluate({"a"}) == original
    task = asyncio.create_task(providers.async_refresh_nina_details(hass, entry))
    try:
        await asyncio.wait_for(started.wait(), 2)
        for _ in range(3):
            assert await evaluate({"a"}) == original
            assert not providers._cached_nina_details(hass, entry, target)
        assert store.async_save.await_count == writes
    finally:
        if reply == "cancel":
            task.cancel()
        release.set()
        await asyncio.gather(task, return_exceptions=True)
    if reply == "cancel":
        assert task.cancelled()
    else:
        task.result()
    if reply == "neutral":
        await evaluate(set())
    elif reply == "danger":
        await evaluate({"c"})
    else:
        assert await evaluate({"a"}) == original
        freezer.move_to(original["valid_until"])
        await evaluate(set())
    states[target] = off
    await evaluate(set())


@pytest.mark.parametrize("text,expected", [
    ("Halten Sie die Fenster geschlossen bis keine Gefahr mehr droht.", True),
    ("Halten Sie die Fenster geschlossen, bis Sie keinen Rauch mehr riechen.", True),
    ("Halten Sie die Fenster geschlossen bis Sie keinen Rauch mehr riechen.", True),
    ("Keep your windows closed until you can no longer smell smoke.", True),
    ("Bitte lassen Sie Fenster und Türen vorerst geschlossen.", True),
    ("Bitte öffnen Sie weder Türen noch Fenster.", True),
    ("Bitte öffnen Sie weder die Fenster noch die Türen.", True),
    ("Bitte schließen Sie weder Türen noch Fenster.", False),
    ("Lüften Sie weiterhin nicht.", True),
    ("Lüften Sie weiterhin nicht länger als zehn Minuten.", False),
    ("Öffnen Sie die Fenster nicht länger als zehn Minuten.", False),
    ("Halten Sie Fenster bis zum Ende der Löscharbeiten geschlossen.", True),
    ("Schließen Sie die Fenster bis zum Ende der Löscharbeiten nicht.", False),
    ("Schließen Sie die Fenster nicht bis keine Gefahr mehr droht.", False),
    ("Stay indoors until you can no longer smell smoke and close the windows.", True),
    ("Wait until you can no longer smell smoke and do not close the windows.", False),
    ("Do not close your windows until you can no longer smell smoke.", False),
    ("Lüften Sie weiterhin nicht?", False),
    ("Öffnen Sie weder das Tor noch den Schrank.", False),
    ("Die Anweisung, nicht zu lüften, ist aufgehoben.", False),
])
def test_order_and_end_condition(text, expected):
    now = dt_util.utcnow()
    for field in ("description", "instruction"):
        for code in ("", "Shelter"):
            block = {field: text, "responseType": code}
            item = warning(now, [block])
            action, _, _ = warning_language.action_context(item, providers._evaluate_air_warning, now)
            assert (action == "danger") is expected
            for data in (block, {"info": [block]}):
                assert manual(item, data).official_close_instruction is expected


@pytest.mark.parametrize("description,clear", [
    ("Die Warnung gilt nicht länger nur für den Hafen, sondern für die ganze Stadt.", False),
    ("Die Warnung gilt nicht mehr nur für den Hafen.", False),
    ("Die Warnung ist nicht länger auf den Hafen beschränkt.", False),
    ("Die Warnung wurde für Nord, Süd und West nicht aufgehoben.", False),
    ("Die Warnung für Nord, Süd und West wurde nicht aufgehoben.", False),
    ("Die Warnung wurde für Nord, Süd und West aufgehoben.", True),
    ("Die Warnung gilt nicht länger. Die Straße bleibt gesperrt.", True),
    ("Die Rauchwarnung gilt ab sofort als aufgehoben.", True),
    ("Die Rauchwarnung gilt nicht als aufgehoben.", False),
    ("Die Warnung wurde für Nord aufgehoben, die Straße bleibt gesperrt.", True),
])
@pytest.mark.parametrize("code", ["", "AllClear"])
def test_area_and_withdrawal(description, clear, code):
    now = dt_util.utcnow()
    block = dict(headline="Entwarnung", description=description, responseType=code)
    item = warning(now, [block], update=True)
    action, _, uncertain = warning_language.action_context(item, providers._evaluate_air_warning, now)
    assert (action, uncertain) == (("clear", False) if clear else ("none", True))
    for data in (block, {"info": [block]}):
        result = manual(item, data)
        assert (result.warning_notice_kind == "all_clear") is clear
        assert not result.official_close_instruction

