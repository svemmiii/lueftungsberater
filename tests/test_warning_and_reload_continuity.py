"""Regression tests for interrupted observations and superseded advice."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers as ap
from custom_components.lueftungsberater import history_usage as usage
from custom_components.lueftungsberater import notifications as notify
from custom_components.lueftungsberater import safety_state
from custom_components.lueftungsberater.auto_polling import _merge_weather_fields
from custom_components.lueftungsberater.const import DOMAIN
from custom_components.lueftungsberater.history_bindings import (
    async_load_bindings,
    async_remove_bindings,
    bindings,
)
from custom_components.lueftungsberater.night import NightAdvice, checked_night_advice
from test_room_upgrade_integrity import entry
from test_v0120_pure import colors, snapshot


@pytest.mark.parametrize("first", ["ice-pellets", "hail"])
def test_storm_survives_absence_of_primary(first):
    now = dt_util.utcnow()

    def station(name, age, condition):
        meta = {
            "provider": "dwd_station",
            "station_id": name,
            "distance_km": 1 if name == "A" else 2,
            "observation_at": (now - timedelta(minutes=age)).isoformat(),
            "fetched_at": now.isoformat(),
        }
        return ap.AutoWeatherData(
            "dwd_station", now, condition=condition,
            measurement_sources={"condition": meta},
        )

    storm = station("B", 15, "lightning")
    _merge_weather_fields(station("B", 75, first), storm, now)
    stale = station("A", 60, "sunny")
    _merge_weather_fields(storm, stale, now)
    assert stale.condition == "lightning"
    recent = station("A", 0, "sunny")
    _merge_weather_fields(stale, recent, now)
    assert recent.condition == "sunny"


@pytest.mark.parametrize("sender,clear", [("control", True), ("other", False)])
def test_clear_update_has_to_match(sender, clear):
    now = dt_util.utcnow()
    sent = now - timedelta(minutes=5)
    domain = "nina_auto_mowas"
    record = ap.AutoWarningRecord(
        "mow.release", domain, "civil", sender="control", msg_type="Update",
        issued_at=now, headline="Entwarnung", instruction="Die Gefahr ist vorüber.",
        references=f"{sender},mow.one,{sent.isoformat()}",
    )
    feed = ap.AutoWarningData(domain, now, True, "DE", warnings=[record])
    key = domain, "mow.one", "control\x1f" + sent.isoformat()
    assert (key in safety_state._nina_cancellations(feed, now)) is clear


@pytest.mark.parametrize("delta,allowed", [(0.84, True), (0.85, True), (0.86, False)])
def test_temperature_reserve_after_unit_conversion(delta, allowed):
    before = snapshot(
        green=False, open_window=True, minutes=2, co2=1500, active_reasons=("co2_high",)
    )
    after = snapshot(
        green=True, open_window=False, minutes=None,
        temperature=21 + delta, target=(69.8 - 32) / 1.8,
    )
    assert colors.exceptional_short_airing_good(before, after) is allowed


def test_optional_closing_keeps_the_planned_end():
    plan = NightAdvice("now", "night_now", {"end_time": "2026-07-11T06:30:00+02:00"})
    display = checked_night_advice(
        plan, held=True, recommendation="can_close", weather_reason=None,
        air_quality="good", indoor=25, outdoor=19,
    )
    assert display.reason_key == "night_optional_end"
    assert display.reason_args == plan.reason_args
    assert plan.reason_key == "night_now"


def test_night_plan_can_resume_when_storm_ends():
    plan = NightAdvice("now", "night_now")
    for recommendation, expected in (("close_now", "not_recommended"), ("keep_open", "now")):
        result = checked_night_advice(
            plan, held=True, recommendation=recommendation, weather_reason="weather_thunderstorm_danger",
            air_quality="good", indoor=25, outdoor=19,
        )
        assert result.status == expected


@pytest.mark.parametrize("room", [True, False])
async def test_superseded_delivery_is_cancelled_before_lock(monkeypatch, room):
    owner = SimpleNamespace(entry_id="home", subentries={"r": None})
    current = SimpleNamespace(result=SimpleNamespace(safety_lock=True))
    monkeypatch.setattr(notify, "_still_current", lambda *args: True)
    monkeypatch.setattr(notify, "_room_window_state", lambda *args: (["Room"], False, True))
    task = asyncio.create_task(asyncio.sleep(30))
    try:
        key = "room:home:r" if room else "assistant:home"
        trigger = (notify.NOTIFY_TRIGGER_AIRING_RECOMMENDED if room
                   else notify.NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED)
        store = {key: {"inflight": (None, trigger, [task])}}
        notify._cancel_outdated(None, owner, SimpleNamespace(subentry_id="r"), current, store)
        assert task.cancelling()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_dashboard_saves_pass_to_successor(hass):
    owner = entry(hass)
    watcher = usage.HistoryUsage(hass, owner)
    usage._begin_transfer(hass, owner)
    for _ in range(2):
        hass.bus.async_fire(usage.EVENT_LOVELACE_UPDATED, {"url_path": "unknown"})
    await hass.async_block_till_done()
    usage.finish_history_transfer(hass, owner, watcher)
    assert len(watcher._captures) == 2
    assert (await watcher._recent_use({"helper": 10}))["helper"] is None
    assert not hass.data[DOMAIN]["history_transfers"]
    watcher.close()


@pytest.mark.parametrize("replacement", [True, False])
async def test_reload_recovers_only_confirmed_source(hass, freezer, replacement):
    owner = entry(hass)
    await async_load_bindings(hass, owner)
    registry = er.async_get(hass)
    sensor = registry.async_get_or_create("sensor", "demo", "one").entity_id
    hass.states.async_set(sensor, "449")
    freezer.tick(timedelta(minutes=1))
    hass.config_entries.async_update_entry(
        owner, data={**owner.data, "manual_outdoor": {"outdoor_co2": sensor}}
    )
    await hass.async_block_till_done()
    usage.watch_history(hass, owner)
    await owner._async_process_on_unload(hass)
    freezer.tick(timedelta(seconds=1))
    if replacement:
        registry.async_remove(sensor)
        hass.states.async_remove(sensor)
        registry.async_get_or_create("sensor", "demo", "two", suggested_object_id=sensor[7:])
    stamp = int(dt_util.utcnow().timestamp() * 1000)
    hass.states.async_set(sensor, "700" if replacement else "449")
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=1))
    await async_load_bindings(hass, owner)
    usage.finish_history_transfer(hass, owner)
    hass.states.async_set(sensor, "701")
    metric = {"key": "co2_out"}
    bindings(hass, owner).apply(metric, "", sensor, hass.states.get(sensor), registry)
    assert ("history_initial" in metric) is not replacement
    if replacement:
        assert metric["history_from"] == stamp
    await async_remove_bindings(hass, owner)
