"""NINA slot continuity, time modifiers and withdrawal scope."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import outside, providers, warning_language
from custom_components.lueftungsberater.const import CONF_WARNING_SOURCE

from test_warning_actions import manual, warning


@pytest.mark.parametrize("text,expected", [
    ("Halten Sie Fenster/Türen bis 20 Uhr geschlossen.", True),
    ("Halten Sie Fenster und Türen bis morgen früh geschlossen.", True),
    ("Schließen Sie zu Ihrer Sicherheit alle Fenster.", True),
    ("Halten Sie aufgrund starker Rauchentwicklung Fenster/Türen geschlossen.", True),
    ("Halten Sie in diesem Bereich Ihre Fenster geschlossen.", True),
    ("Bleiben Sie bis 20 Uhr im Haus und halten Sie Fenster geschlossen.", True),
    ("Öffnen Sie bis 19:45 Uhr keine Fenster.", True),
    ("Lüften Sie bis 20 Uhr nicht.", True),
    ("Achtung: Nicht lüften!", True),
    ("Bitte weiterhin nicht lüften.", True),
    ("Lüften Sie nicht länger als zehn Minuten.", False),
    ("Lüften Sie nicht länger als drei Minuten. Halten Sie Fenster geschlossen.", True),
    ("Halten Sie Ihre Fenster bis 20 Uhr nicht geschlossen.", False),
    ("Schließen Sie wegen beschädigter Fenster die Schule.", False),
    ("Öffnen Sie zu Ihrer Sicherheit die Fenster.", False),
    ("Falls es brennt, schließen Sie bis 20 Uhr die Fenster.", False),
    ("Die Anweisung, bis 20 Uhr nicht zu lüften, ist aufgehoben.", False),
    ("Stay indoors until further notice and keep your windows closed.", True),
    ("Stay indoors until further notice, do not close your windows.", False),
])
@pytest.mark.parametrize("code", ["", "Shelter"])
def test_scoped_order(text, expected, code):
    now = dt_util.utcnow()
    for field in ("description", "instruction"):
        block = {field: text, "severity": "Severe", "responseType": code}
        record = warning(now, [block])
        action, _, _ = warning_language.action_context(record, providers._evaluate_air_warning, now)
        assert (action == "danger") is expected
        for attrs in (block, {"info": [block]}):
            assert manual(record, attrs).official_close_instruction is expected


@pytest.mark.parametrize("text,clear", [
    ("Die Warnung für Nord, Süd und West gilt weiterhin.", False),
    ("Die Warnung für Nord und die Innenstadt gilt weiterhin.", False),
    ("Die Warnung, die gestern herausgegeben wurde, ist nicht aufgehoben.", False),
    ("Die Warnung, die seit gestern gilt, ist nicht aufgehoben.", False),
    ("Die Warnung, die seit gestern gilt, ist nicht länger gültig.", True),
    ("Die Warnung ist nicht länger gültig.", True),
    ("Die Warnung wurde aufgehoben und die Straße bleibt gesperrt.", True),
    ("Die Warnung ist aufgehoben, die Straßensperrung bleibt in Kraft.", True),
])
@pytest.mark.parametrize("code", ["", "AllClear"])
def test_withdrawal_subject(text, clear, code):
    now = dt_util.utcnow()
    block = dict(headline="Entwarnung", description=text, responseType=code)
    record = warning(now, [block], update=True)
    state, _, uncertain = warning_language.action_context(record, providers._evaluate_air_warning, now)
    assert (state, uncertain) == (("clear", False) if clear else ("none", True))


def _sources(monkeypatch, hass):
    source = SimpleNamespace(domain="nina", entry_id="test_nina")
    entry = SimpleNamespace(entry_id="owner", data={CONF_WARNING_SOURCE: source.entry_id})
    slots = ["binary_sensor.nina_1", "binary_sensor.nina_2"]
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: slots)
    hass.config_entries = SimpleNamespace(async_get_entry=lambda _: source)
    return entry, slots


@pytest.mark.parametrize("swap", [False, True])
@pytest.mark.parametrize("reply", ["valid", "failed", "wrong"])
async def test_moving_warning_during_lookup(monkeypatch, swap, reply):
    hass = SimpleNamespace(data={}, states={})
    entry, slots = _sources(monkeypatch, hass)
    first, second = slots
    smoke = SimpleNamespace(state="on", attributes={"id": "a"})
    other = SimpleNamespace(state="on", attributes={"id": "b"})
    off = SimpleNamespace(state="off", attributes={})
    hass.states.update({first: smoke, second: other if swap else off})
    moved = False
    observed = []

    def assess():
        return providers._evaluate_nina_like_entities(hass, entry, slots)

    async def lookup(*args, target, **kwargs):
        slot = target["entity_id"]
        if moved:
            await asyncio.sleep(0)
            observed.append(assess().warning_ids)
            if reply == "failed":
                raise RuntimeError("offline")
            if reply == "wrong":
                return {slot: {"id": "x", "headline": "Entwarnung"}}
        identity = hass.states[slot].attributes["id"]
        text = "Lüften Sie nicht." if identity == "a" else "Umleitung"
        return {slot: {"id": identity, "instruction": text}}

    hass.services = SimpleNamespace(has_service=lambda *_: True, async_call=lookup)
    await providers.async_refresh_nina_details(hass, entry)
    assert assess().warning_ids == {"a"}
    original = providers._cached_nina_record(hass, entry, first)["cached_at"]
    moved = True
    hass.states.update({first: other, second: smoke})
    assert assess().warning_ids == {"a"}
    await providers.async_refresh_nina_details(hass, entry)
    assert observed and all(ids == {"a"} for ids in observed)
    assert assess().warning_ids == {"a"}
    if reply != "valid":
        assert providers._cached_nina_record(hass, entry, second)["cached_at"] == original
    hass.states[second] = off
    assert not assess().official_close_instruction


@pytest.mark.parametrize("case", ["expiry", "sender", "sent", "identifier", "other_owner"])
def test_no_transfer_to_unrelated_or_expired_warning(monkeypatch, case):
    hass = SimpleNamespace(data={}, states={})
    entry, slots = _sources(monkeypatch, hass)
    first, second = slots
    now = dt_util.utcnow()
    stored = (now - timedelta(hours=1) if case == "expiry" else now).isoformat()
    details = dict(id="a", instruction="Nicht lüften!", sender="A", sent=now.isoformat())
    fields = {"id": "a"}
    if case in {"sender", "identifier", "sent"}:
        fields[case] = "B" if case != "sent" else (now + timedelta(seconds=1)).isoformat()
    owner = "foreign" if case == "other_owner" else entry.entry_id
    providers._nina_details_bucket(hass)[f"{owner}:{first}"] = dict(
        warning_id="a", cached_at=stored, active_seen_at=stored, details=details
    )
    hass.states[first] = SimpleNamespace(state="off", attributes={})
    hass.states[second] = SimpleNamespace(state="on", attributes=fields)
    result = providers._evaluate_nina_like_entities(hass, entry, slots)
    assert not result.official_close_instruction


@pytest.mark.parametrize("shutdown", [False, True])
async def test_only_complete_slot_batch_published(monkeypatch, shutdown):
    hass = SimpleNamespace(loop=asyncio.get_running_loop())
    entry, slots = _sources(monkeypatch, hass)
    cls = outside.LueftungsberaterOutsideCoordinator
    instance = cls.__new__(cls)
    instance.hass = hass
    instance.entry = entry
    instance._started = True
    instance._nina_flush = None
    instance.data = SimpleNamespace(warnings=SimpleNamespace(source_entities=set(slots)))
    updates = []
    instance._queue_manual_refresh = lambda: updates.append("details")
    instance.async_request_refresh = AsyncMock()
    instance._create_background_task = lambda coro, name: asyncio.create_task(coro, eager_start=True)
    for slot in slots:
        instance._handle_source_change(SimpleNamespace(data={"entity_id": slot}))
    assert not updates and instance.async_request_refresh.await_count == 0
    instance._started = not shutdown
    await asyncio.sleep(0)
    assert len(updates) == instance.async_request_refresh.await_count == int(not shutdown)
    assert instance._nina_flush is None


def test_unregistered_source_does_not_read_another_advisors_cache():
    slot = "binary_sensor.nina_1"
    state = SimpleNamespace(state="on", attributes={"id": "a", "instruction": "Nicht lüften!"})
    hass = SimpleNamespace(states={slot: state})
    result = providers._evaluate_nina_like_entities(hass, SimpleNamespace(data={}), [slot])
    assert result.warning_ids == {"a"}
    state.attributes = {"id": "b"}
    assert not providers._evaluate_nina_like_entities(hass, SimpleNamespace(data={}), [slot]).official_close_instruction


@pytest.mark.parametrize("first", ["offline", "wrong_id", "empty", "permanent"])
async def test_new_warning_rechecks_only_failed_local_details(monkeypatch, first):
    hass = SimpleNamespace(data={}, states={})
    entry, slots = _sources(monkeypatch, hass)
    slot = slots[0]
    hass.states[slot] = SimpleNamespace(state="on", attributes={"id": "a"})
    failure = {
        "offline": RuntimeError("offline"),
        "wrong_id": {slot: {"id": "b", "headline": "Umleitung"}},
        "empty": {},
        "permanent": RuntimeError("offline"),
    }[first]
    valid = {slot: {"id": "a", "instruction": "Lüften Sie nicht."}}
    service = AsyncMock(side_effect=[failure, failure if first == "permanent" else valid])
    hass.services = SimpleNamespace(has_service=lambda *_: True, async_call=service)
    await providers.async_refresh_nina_details(hass, entry, retry_new=True)
    assert service.await_count == 2
    assert all(call.args[:2] == ("nina", "get_details") for call in service.await_args_list)
    assert providers._evaluate_nina_like_entities(hass, entry, slots).official_close_instruction == (first != "permanent")
    if first != "permanent":
        await providers.async_refresh_nina_details(hass, entry, retry_new=True)
        assert service.await_count == 2


async def test_no_retry_after_reassignment(monkeypatch):
    hass = SimpleNamespace(data={}, states={})
    entry, slots = _sources(monkeypatch, hass)
    slot = slots[0]
    hass.states[slot] = SimpleNamespace(state="on", attributes={"id": "a"})

    async def replaced(*args, **kwargs):
        hass.states[slot].attributes["id"] = "b"
        raise RuntimeError("slot changed")

    service = AsyncMock(side_effect=replaced)
    hass.services = SimpleNamespace(has_service=lambda *_: True, async_call=service)
    await providers.async_refresh_nina_details(hass, entry, retry_new=True)
    assert service.await_count == 1
    assert not providers._cached_nina_record(hass, entry, slot)


@pytest.mark.parametrize("duration", [
    "bis 20 Uhr", "bis morgen um 20 Uhr", "bis Freitag", "bis spätestens 20 Uhr",
    "bis 20.30 Uhr", "bis 20:30 Uhr", "bis voraussichtlich 20 Uhr",
    "bis zur Entwarnung", "bis auf Widerruf", "bis diese Warnung aufgehoben wird",
])
@pytest.mark.parametrize("template,expected", [
    ("Halten Sie Fenster und Türen {} geschlossen.", True),
    ("Lüften Sie {} nicht.", True),
    ("Schließen Sie die Fenster {} nicht.", False),
    ("Halten Sie Fenster und Türen {} nicht geschlossen.", False),
    ("Öffnen Sie {} keine Fenster.", True),
])
def test_time_modifier_preserves_polarity(duration, template, expected):
    now = dt_util.utcnow()
    block = {"language": "de", "instruction": template.format(duration)}
    record = warning(now, [block])
    action, _, _ = warning_language.action_context(record, providers._evaluate_air_warning, now)
    assert (action == "danger") is expected
    assert manual(record, block).official_close_instruction is expected
