"""Regression coverage for protection, delivery and history across interruptions."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    auto_providers as ap,
    history_bindings,
    history_usage,
    notifications,
    providers,
    safety_state,
    warning_language,
)
from custom_components.lueftungsberater.auto_polling import _merge_weather_fields
from custom_components.lueftungsberater.const import DOMAIN
from custom_components.lueftungsberater.night import NightAdvice, checked_night_advice
from test_room_upgrade_integrity import entry

CLOSE = "Halten Sie Fenster und Türen geschlossen."


@pytest.mark.parametrize("kind", ["Alert", "Update"])
@pytest.mark.parametrize("text", [
    "Die Gefahr ist vorübergehend erhöht. Es kommt zu starker Rauchentwicklung.",
    "Die Gefahr ist voruebergehend erhoeht.",
    "Die Warnung wird aufgehoben, sobald das Feuer gelöscht ist.",
    "Die Warnung wird aufgehoben am morgigen Tag.",
    "Die Meldung „Die Gefahr ist vorüber“ ist falsch. Die Warnung gilt weiterhin.",
    "Wait until the warning has been lifted.",
    "Wait until\nthe warning has been lifted.",
    "Die Gefahr ist vorüber. Im Süden gilt die Warnung weiterhin.",
])
def test_unconfirmed_clearance(kind, text):
    assert providers._evaluate_air_warning("Rauchentwicklung", text, CLOSE, kind) == "danger"
    assert providers._evaluate_air_warning("Rauchentwicklung", text, "", kind) != "danger"


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("second,clear", [
    ({"headline": "Partial all-clear"}, False),
    ({"instruction": "Keep windows and doors closed."}, False),
    ({"description": "Update"}, False),
    ({"description": "The warning has been lifted.", "language": "zzz"}, False),
    ({"description": "The warning has been lifted."}, True),
    ({"responseType": ["AllClear"]}, True),
    ({"responseType": "Shelter", "description": "The warning has been lifted."}, False),
])
def test_cap_withdrawal_needs_agreement(reverse, second, clear):
    now = dt_util.utcnow()
    sent = now - timedelta(minutes=5)
    domain = "nina_auto_mowas"
    blocks = (
        warning_language.info_block(
            {"language": "de", "event": "Rauch", "headline": "Entwarnung", "description": "Die Gefahr ist vorüber."}, 0
        ),
        warning_language.info_block({"language": "en-GB", "event": "Smoke", **second}, 1),
    )
    record = ap.AutoWarningRecord(
        "mow.new", domain, "civil", sender="control", msg_type="Update",
        issued_at=now, headline="Entwarnung", instruction="Die Gefahr ist vorüber.",
        references=f"control,mow.old,{sent.isoformat()}",
        info_blocks=blocks[::-1] if reverse else blocks,
    )
    feed = ap.AutoWarningData(domain, now, True, "DE", warnings=[record])
    key = domain, "mow.old", "control\x1f" + sent.isoformat()
    unresolved = set()
    assert (key in safety_state._nina_cancellations(feed, now, unresolved=unresolved)) is clear
    assert (key in unresolved) is not clear


def test_shelter_and_severity_alone_do_not_close_windows():
    now = dt_util.utcnow()
    block = warning_language.info_block({
        "language": "de", "severity": "Extreme", "responseType": "Shelter",
        "event": "Bombenentschärfung", "instruction": "Suchen Sie Schutz.",
    }, 0)
    record = ap.AutoWarningRecord(
        "mow.alert", "nina_auto_mowas", "civil", issued_at=now, info_blocks=(block,)
    )
    status, closes, _ = warning_language.action_context(record, providers._evaluate_air_warning, now)
    assert status == "none" and not closes


@pytest.mark.parametrize("initial", ["hail", "ice-pellets"])
def test_primary_has_no_reserve_privilege(initial):
    now = dt_util.utcnow()

    def station(name, age, condition):
        meta = {
            "provider": "dwd_station", "station_id": name,
            "distance_km": 1 if name == "A" else 2,
            "observation_at": (now - timedelta(minutes=age)).isoformat(),
            "fetched_at": now.isoformat(),
        }
        return ap.AutoWeatherData(
            "dwd_station", now, station_id="A", condition=condition,
            measurement_sources={"condition": meta},
        )

    storm = station("A", 60, "lightning")
    _merge_weather_fields(station("A", 75, initial), storm, now)
    assert not storm.condition_reserve
    sun = station("B", 0, "sunny")
    _merge_weather_fields(storm, sun, now)
    assert sun.condition == "lightning"
    urgent = station("B", 0, "hail")
    _merge_weather_fields(storm, urgent, now)
    assert urgent.condition == "hail"


async def test_interim_notice_does_not_replace_close_order(monkeypatch):
    target = "notify.phone"
    send = AsyncMock()
    hass = SimpleNamespace(services=SimpleNamespace(async_call=send), data={})
    owner = SimpleNamespace(data={notifications.CONF_NOTIFY_TARGET: target})
    room = SimpleNamespace(title="Room")
    delivery = {"open_phase": True}
    monkeypatch.setattr(notifications, "_target_languages", AsyncMock(return_value={"de": [target]}))
    monkeypatch.setattr(notifications, "_message", lambda lang, name, trigger: (name, trigger))
    for trigger in ("official_warning_unknown", "official_warning_unknown", "air_danger", "air_danger"):
        assert await notifications._async_send(hass, owner, room, trigger, delivery=delivery)
    assert [call.args[2]["message"] for call in send.await_args_list] == [
        "official_warning_unknown", "air_danger",
    ]


async def test_invalid_result_retires_only_the_affected_opening(monkeypatch):
    monkeypatch.setattr(notifications, "_still_current", lambda *args: True)
    tasks = [asyncio.create_task(asyncio.sleep(60)) for _ in range(3)]
    try:
        trigger = notifications.NOTIFY_TRIGGER_AIRING_RECOMMENDED
        store = {
            "room:e:a": {"inflight": (None, trigger, [tasks[0]])},
            "room:e:b": {"inflight": (None, trigger, [tasks[1]])},
            "assistant:e": {"inflight": (None, "air_danger", [tasks[2]])},
        }
        notifications._cancel_outdated(
            None, SimpleNamespace(entry_id="e"), SimpleNamespace(subentry_id="a"),
            SimpleNamespace(result=None), store,
        )
        assert [t.cancelling() for t in tasks] == [1, 0, 0]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def test_unobserved_interval_invalidates_old_cleanup_time(hass):
    owner = entry(hass)
    store = Store(hass, 1, f"{DOMAIN}.history_usage.{owner.entry_id}")
    start = dt_util.utcnow().timestamp() - 86340
    await store.async_save({"old": start, "active": None})
    await history_usage.async_interrupt_history(hass, owner)
    assert await store.async_load() == {"old": None, "active": None}


@pytest.mark.parametrize("next_state", ["450", "unavailable"])
async def test_first_confirmed_reading_survives_reload(hass, freezer, next_state):
    owner = entry(hass)
    await history_bindings.async_load_bindings(hass, owner)
    registry = er.async_get(hass)
    sensor = registry.async_get_or_create("sensor", "demo", "outside").entity_id
    hass.states.async_set(sensor, "449")
    first = int(hass.states.get(sensor).last_updated.timestamp() * 1000)
    freezer.tick(timedelta(minutes=1))
    hass.config_entries.async_update_entry(
        owner, data={**owner.data, "manual_outdoor": {"outdoor_co2": sensor}}
    )
    await hass.async_block_till_done()
    history_usage.watch_history(hass, owner)
    await owner._async_process_on_unload(hass)
    for value in ("449", next_state):
        freezer.tick(timedelta(milliseconds=100))
        hass.states.async_set(sensor, value)
        await hass.async_block_till_done()
    await history_bindings.async_load_bindings(hass, owner)
    history_usage.finish_history_transfer(hass, owner)
    metric = {"key": "co2_out"}
    history_bindings.bindings(hass, owner).apply(metric, "", sensor, hass.states.get(sensor), registry)
    assert metric["history_initial"] == first < metric["history_from"]
    await history_bindings.async_remove_bindings(hass, owner)


@pytest.mark.parametrize("outdoor,action,rain,expected", [
    (16, "keep_open", False, "now"),
    (15.9, "open_now", False, "not_recommended"),
    (19, "short_observation", False, "not_recommended"),
    (19, "open_now", True, "not_recommended"),
    (28, "keep_open", False, "not_recommended"),
])
def test_saved_night_plan_respects_current_limits(outdoor, action, rain, expected):
    plan = NightAdvice("now", "night_now")
    result = checked_night_advice(
        plan, held=True, recommendation=action, weather_reason=None, air_quality="good",
        indoor=25, outdoor=outdoor, target=21, thermal_need=True, rain_now=rain,
    )
    assert result.status == expected
    assert plan.status == "now"
