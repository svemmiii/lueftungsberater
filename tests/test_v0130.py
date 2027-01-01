"""Room hysteresis, notification isolation and conservative history lifecycle."""
from copy import deepcopy
from datetime import timedelta
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components import recorder
from homeassistant.helpers import entity_registry as er

from custom_components.lueftungsberater import (
    api, coordinator, history_support as hs, history_usage as usage, language_packs,
    notifications, providers, sensor,
)
from custom_components.lueftungsberater.binary_sensor import recommendation_state
from custom_components.lueftungsberater.config_flow import LueftungsberaterConfigFlow
from custom_components.lueftungsberater.const import CONF_NOTIFY_TARGET, DATA_AUTO_PROVIDER_CACHE, DOMAIN
from custom_components.lueftungsberater.diagnostics import async_get_config_entry_diagnostics
from custom_components.lueftungsberater.engine import evaluate_room, high_co2_demand
from custom_components.lueftungsberater.models import RoomInput
from test_room_upgrade_integrity import entry
from test_v0123_observed import ROOF, SIDE, change, register, room_setup


@pytest.mark.parametrize("delta", [1, 10, 25, 40, 50])
def test_high_demand_has_one_transition(delta):
    previous = None
    outputs = []
    for value in [1400 - delta, 1400] * 60:
        current = evaluate_room(RoomInput(
            21, 50, 17, 65, co2=value,
            previous_need=previous.decision_need if previous else None,
            previous_mode=previous.mode if previous else None,
        ))
        outputs.append((current.recommendation_key, current.room_recommendation_key,
                        current.color, current.room_status_color, recommendation_state(current)))
        previous = current
    assert outputs[0] != outputs[1] and len(set(outputs[1:])) == 1
    assert outputs[0][-1] is False and outputs[-1][-1] is True


@pytest.mark.parametrize("value,latched,wanted", [
    (899, True, False), (900, True, False), (999, True, False),
    (1000, True, False), (1349.99, True, False), (1350, True, True),
    (1350, False, False), (1399.99, False, False), (1400, False, True),
    (2000, True, True), (2001, False, True),
])
def test_threshold_does_not_change_raw_measurement(value, latched, wanted):
    result = evaluate_room(RoomInput(21, 50, 17, 65, co2=value, co2_high_band=latched))
    assert high_co2_demand(value, latched) is wanted
    assert result.co2_status == sensor.co2_status(value)
    assert (result.decision_need in ("co2_high", "co2_critical")) is wanted
    assert (result.decision_need == "co2_critical") == (value > 2000)
    if wanted:
        assert "co2_in" in sensor._decision_metrics(result, {}, True)


@pytest.mark.parametrize("value", [1350, 1399, 1400, 2001])
def test_lock_still_wins(value):
    result = evaluate_room(RoomInput(21, 50, 17, 65, co2=value, co2_high_band=True, weather_hard_lock=True))
    assert result.safety_lock and recommendation_state(result) is False
    assert sensor._decision_metrics(result, {}, True) == []


async def test_real_room_hysteresis_restart(hass, monkeypatch, freezer):
    owner, room = room_setup(hass, ())
    external = SimpleNamespace(data=SimpleNamespace(
        weather=providers.WeatherAssessment(temperature=17, humidity=65),
        warnings=providers.WarningAssessment(),
    ))
    monkeypatch.setattr(coordinator, "get_outside_coordinator", lambda *_: external)
    language_packs._prepare("de")
    for key, v, unit in (("t", "21", "°C"), ("h", "50", "%"), ("co2", "1400", "ppm")):
        hass.states.async_set("sensor." + key, v, {"unit_of_measurement": unit})
    c = coordinator.LueftungsberaterRoomCoordinator(hass, owner, room)
    try:
        snap = c._build_snapshot()
        assert snap.result.decision_need == "co2_high"
        c._remember_snapshot(snap)
        await c._memory_store.async_save(c._memory_payload())
    finally:
        await c.async_shutdown()
    freezer.tick(timedelta(seconds=30))
    c = coordinator.LueftungsberaterRoomCoordinator(hass, owner, room)
    try:
        await c._restore_memory()
        assert c._co2_high_band
        for v, high in [(1399, True), (1350, True), (1349, False), (1399, False), (1400, True)]:
            hass.states.async_set("sensor.co2", str(v), {"unit_of_measurement": "ppm"})
            state = c._build_snapshot()
            assert (state.result.decision_need == "co2_high") is high
            assert c._co2_high_band is high
    finally:
        await c.async_shutdown()


@pytest.mark.parametrize("keys", [(ROOF,), (SIDE,), (ROOF, SIDE)])
async def test_rapid_windows(hass, keys):
    owner, room = room_setup(hass, keys)
    tracker = await register(hass, owner, room)
    try:
        for _ in range(10):
            for key in keys:
                change(hass, key, True)
            await hass.async_block_till_done()
            assert sensor._window_count(tracker) == len(keys)
            for key in keys:
                change(hass, key, False)
            await hass.async_block_till_done()
            assert sensor._window_count(tracker) == 0
            assert not tracker.current_airing_qualified and tracker.last_confirmed_airing is None
        hass.states.async_set(keys[0], "unavailable")
        await hass.async_block_till_done()
        assert sensor._window_count(tracker) is None
    finally:
        await tracker.async_stop()


def test_no_two_counts_for_one_resolved_contact():
    assert sensor._window_count(SimpleNamespace(windows=[ROOF, ROOF, SIDE], contact=lambda k: k == ROOF)) == 1


@pytest.mark.parametrize("fail", [False, True])
async def test_test_notification_is_explicit_and_isolated(hass, fail):
    language_packs._prepare("de")
    owner = entry(hass, data={CONF_NOTIFY_TARGET: "notify.example"})
    hass.states.async_set("notify.example", "unknown")
    flow = LueftungsberaterConfigFlow()
    flow.hass = hass
    initial = deepcopy(dict(owner.data))
    draft = {"notifications": {"prepare_test": True, CONF_NOTIFY_TARGET: "notify.unconfirmed"}}
    with (patch.object(flow, "_get_reconfigure_entry", return_value=owner),
          patch.object(notifications, "_target_languages", AsyncMock(return_value={"de": ["notify.example"]})),
          patch.object(type(hass.services), "async_call", AsyncMock(side_effect=RuntimeError() if fail else None)) as send):
        first = await flow.async_step_reconfigure(draft)
        assert first["step_id"] == "notification_test" and not send.called
        result = await flow.async_step_send_notification_test()
        assert result["step_id"] == ("test_failed" if fail else "test_accepted")
        assert "Test" in send.call_args.args[2]["message"]
        assert send.call_args.kwargs["target"] == {"entity_id": "notify.example"}
        await flow.async_step_send_notification_test()
        assert send.await_count == 1 and owner.data == initial
        assert flow._test_draft["notifications"][CONF_NOTIFY_TARGET] == "notify.unconfirmed"


async def test_diagnostics_drop_untrusted_keys_and_values(hass):
    owner = entry(hass, remote=True, data={"entry_kind": "remote", "token": "secret", "url": "https://secret"})
    stats = {"requests": 3, "queued": "secret", "sources": {
        "secret": {"last_success": "secret"}, "forecast": {
            "last_attempt": "secret", "error": "secretError", "last_success": "2026-03-01T10:01:00Z"},
    }}
    hass.data[DOMAIN] = {DATA_AUTO_PROVIDER_CACHE: {owner.entry_id: SimpleNamespace(polling_diagnostics=stats)}}
    diag = await async_get_config_entry_diagnostics(hass, owner)
    assert "secret" not in json.dumps(diag) and diag["http_polling"]["requests"] == 3
    assert diag["http_polling"]["sources"]["forecast"]["last_success"].startswith("2026-03-01")


def test_nested_dashboards_and_unknown():
    def card(keys):
        return {"type": usage._CARD, "entity": "sensor.room", "metrics": keys}
    cards, refs = usage._inspect([
        {"views": [{"sections": [{"cards": [{"type": "conditional", "card": card(["co2_in"])}]}]}]},
        {"cards": [{"cards": [card(["o3_out"])]}], "entity": "sensor.other"},
    ])
    assert cards == {"sensor.room": {"co2_in", "o3_out"}} and "sensor.other" in refs
    combined = usage._inspect([card(None), card(["co2_in"])])[0]
    assert combined == {"sensor.room": {"co2_in"}} and combined.implicit == {"sensor.room"}
    for bad in [card(["unknown"]), {"template": "{{ states('sensor.room') }}"}, {"type": usage._CARD}]:
        with pytest.raises(ValueError):
            usage._inspect([bad])


def test_grace_starts_at_last_removal_and_survives_restart():
    assert usage._transition({}, set(), 500000) == ({}, [])
    current = {"active", "removed"}
    state, _ = usage._transition({}, current, 1)
    assert usage._transition(state, current, 500000) == (state, [])
    state, due = usage._transition(state, {"active"}, 500000)
    assert state["removed"] == 500000 and not due
    restored = json.loads(json.dumps(state))
    assert not usage._transition(restored, {"active"}, 586399.999)[1]
    assert usage._transition(restored, {"active"}, 586400)[1] == ["removed"]
    assert usage._transition(restored, current, 586400) == ({"active": None, "removed": None}, [])


@pytest.mark.parametrize("situation", ["removed", "another_card", "external", "stale", "failure", "changed", "yaml"])
async def test_targeted_history_cleanup(hass, monkeypatch, situation):
    owner = entry(hass)
    sid, metric = "room0", "o3_out"
    uid = hs.history_sensor_unique_id(sid, metric)
    registry = er.async_get(hass)
    advisor = registry.async_get_or_create("sensor", DOMAIN, f"{sid}_advisor", config_entry=owner, config_subentry_id=sid)
    row = registry.async_get_or_create("sensor", DOMAIN, uid, config_entry=owner, config_subentry_id=sid,
                                       hidden_by=er.RegistryEntryHider.INTEGRATION)
    eid = row.entity_id
    hass.states.async_set(eid, "34", {"history_room": sid, "history_metric": metric})
    await hs.async_load_history(hass, owner)
    settings = hs.history_data(hass, owner.entry_id)
    settings[sid] = [metric, "decision"]
    watcher = usage.HistoryUsage(hass, owner)
    cards = {advisor.entity_id: {metric}} if situation == "another_card" else {}
    refs = {eid} if situation == "external" else set()
    monkeypatch.setattr(usage, "_dashboards", AsyncMock(return_value=(cards, refs)))
    monkeypatch.setattr(usage, "async_hass_config_yaml", AsyncMock(return_value={"template": eid} if situation == "yaml" else {}))
    monkeypatch.setattr(type(hass.services), "has_service", lambda *_: True)
    purge = AsyncMock(return_value=situation != "failure")
    monkeypatch.setattr(usage, "_async_purge_ids", purge)
    clear = Mock()
    monkeypatch.setattr(recorder, "get_instance", lambda _: SimpleNamespace(async_clear_statistics=clear))
    if situation == "changed":
        registry.async_update_entity(eid, name="Custom")
    if situation == "removed":
        assert usage._owned(hass, owner, sid, metric, uid) == eid, (row, hass.states.get(eid))
        assert not usage._known_use(hass, eid, refs)
        assert not hass.is_stopping
    ok = await watcher.retire(sid, metric, uid, int(situation == "stale"))
    assert ok == (situation == "removed")
    if ok:
        purge.assert_awaited_once_with(hass, [eid], keep_days=0)
        clear.assert_called_once_with([eid])
        assert registry.async_get(eid) is None and settings[sid] == ["decision"]
    else:
        assert not clear.called and (situation == "failure" or not purge.called)
        assert registry.async_get(eid) is not None and metric in settings[sid]
    assert registry.async_get(advisor.entity_id) is not None


@pytest.mark.parametrize("allowed", [True, False])
async def test_recorder_filters_and_permissions(hass, monkeypatch, allowed):
    owner, contact_room = room_setup(hass, ("binary_sensor.window",))
    monkeypatch.setattr(recorder, "get_instance", lambda _: SimpleNamespace(entity_filter=lambda _: allowed))
    assert api._external_history(hass, er.async_get(hass), "sensor.user_co2") == ("direct" if allowed else "excluded")
    assert api._window_history(hass, SimpleNamespace(), owner, contact_room) == []
    conn = SimpleNamespace(user=SimpleNamespace(permissions=SimpleNamespace(check_entity=lambda *_: True)))
    assert api._window_history(hass, conn, owner, contact_room) == (["binary_sensor.window"] if allowed else [])

