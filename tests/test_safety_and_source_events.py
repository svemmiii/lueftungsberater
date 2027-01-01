"""Regression coverage for overlapping sensor, weather and dashboard events."""

import asyncio
import sqlite3
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers as ap
from custom_components.lueftungsberater import config_flow as cf
from custom_components.lueftungsberater import (
    notifications,
    region_snapshot,
    runtime,
    safety_state,
)
from custom_components.lueftungsberater.auto_polling import _merge_weather_fields
from custom_components.lueftungsberater.const import DATA_AUTO_PROVIDER_CACHE, DOMAIN
from custom_components.lueftungsberater.history_bindings import (
    async_load_bindings,
    async_remove_bindings,
    bindings,
)
from custom_components.lueftungsberater.history_usage import HistoryUsage
from custom_components.lueftungsberater.night import evaluate_night_ventilation
from test_night import NOW, forecast
from test_room_upgrade_integrity import entry
from test_v0120_pure import colors, snapshot


@pytest.mark.parametrize("repeat", ["A", "C"])
@pytest.mark.parametrize("storm", ["26", "27", "28"])
def test_reserve_weather_handoff(repeat, storm):
    now = dt_util.utcnow()

    def observation(station, age, code):
        source = {
            "provider": "dwd_station",
            "station_id": station,
            "distance_km": "ABC".index(station) + 1,
            "observation_at": (now - timedelta(minutes=age)).isoformat(),
            "fetched_at": now.isoformat(),
        }
        return ap.AutoWeatherData(
            "dwd_station",
            now,
            condition=ap._dwd_current_condition(code),
            measurement_sources={"condition": source},
        )

    current = observation("A", 135, "1")
    for reading in (
        observation("B", 75, "29"),
        observation("B", 15, storm),
        observation("C", 15, storm) if repeat == "C" else observation("A", 135, "1"),
    ):
        _merge_weather_fields(current, reading, now)
        current = reading
    assert current.condition == ap._dwd_current_condition(storm)
    assert (
        current.measurement_sources["condition"]["observation_at"]
        == (now - timedelta(minutes=15)).isoformat()
    )
    recent = observation("A", 0, "1")
    _merge_weather_fields(current, recent, now)
    assert recent.condition == "sunny"


@pytest.mark.parametrize("points", [[], [19]])
@pytest.mark.parametrize(
    "hazard", [{"nina_status": "danger"}, {"weather_hard_lock": True}]
)
def test_night_block_with_insufficient_forecast(points, hazard):
    advice = evaluate_night_ventilation(
        now=NOW,
        indoor_temp=25,
        target_temp=21,
        indoor_humidity=50,
        outdoor_temp=19,
        outdoor_humidity=47,
        hourly_forecast=forecast(temps=points),
        **hazard,
    )
    assert advice.status == "blocked" and advice.safety_block


@pytest.mark.parametrize(
    "temp,good", [(20.14, False), (20.15, True), (21.85, True), (21.86, False)]
)
def test_reserve_includes_both_limits(temp, good):
    before = snapshot(
        green=False, open_window=True, minutes=2, co2=1500, active_reasons=("co2_high",)
    )
    after = snapshot(
        green=True, open_window=False, minutes=None, temperature=temp, target=21
    )
    assert colors.exceptional_short_airing_good(before, after) is good


def test_short_session_after_interruption():
    guard = colors.ShortAiringColorGuard()
    start = snapshot(
        green=False, open_window=True, minutes=2, co2=1500, active_reasons=("co2_high",)
    )
    end = snapshot(green=True, open_window=False, minutes=None, humidity=58)
    guard.apply(start, end, short_close=True, opening=False, closing=True)
    blocked = snapshot(green=False, open_window=False, minutes=None, locked=True)
    blocked.result.room_status_color = "white"
    guard.apply(end, blocked, short_close=False, opening=False, closing=False)
    recovered = snapshot(green=True, open_window=False, minutes=None, humidity=58)
    guard.apply(blocked, recovered, short_close=False, opening=False, closing=False)
    assert recovered.result.room_status_color == "orange"


async def test_climate_loses_target_only_during_outage(hass):
    entity = "climate.living"
    room = SimpleNamespace(
        data={runtime.CONF_CLIMATE: entity, runtime.CONF_TARGET_TEMP: 21}
    )
    for state in ("heat", "unavailable", "unknown", "off", "heat"):
        hass.states.async_set(
            entity, state, {"temperature": 26, "temperature_unit": "°C"}
        )
        expected = (21, None) if state in ("unknown", "unavailable") else (26, entity)
        assert runtime._target_reading(hass, room) == expected


async def test_independent_notification_delivery():
    release = asyncio.Event()
    ready = asyncio.Event()
    delivered = []

    async def send(target):
        if target == "slow":
            await release.wait()
        delivered.append(target)
        if len(delivered) == 2:
            ready.set()
        return True

    task = asyncio.create_task(
        notifications._dispatch([("slow",), ("b",), ("c",)], send)
    )
    try:
        await asyncio.wait_for(ready.wait(), timeout=2)
        assert sorted(delivered) == ["b", "c"]
    finally:
        release.set()
        await task
    assert task.result() and delivered[-1] == "slow"


async def test_only_withdrawn_revision_is_ignored(hass, monkeypatch):
    now = dt_util.utcnow()
    sent = now - timedelta(minutes=90)
    domain = "nina_auto_mowas"
    withdrawal = safety_state._withdrawal(
        f"auto_warning:50.5000:6.5000:{domain}",
        "mow.test",
        "control\x1f" + sent.isoformat(),
        sent + timedelta(minutes=10),
        now + timedelta(minutes=30),
    )
    assert not safety_state._revision_valid(withdrawal, now + timedelta(minutes=30))
    memory = {"nina_revisions": [withdrawal]}
    monkeypatch.setattr(safety_state, "_async_state", AsyncMock(return_value=memory))
    state = ap.AutoProviderState()
    items = [
        ap.AutoWarningRecord(
            "mow.test", domain, "civil", sender=sender, issued_at=stamp
        )
        for sender, stamp in (("control", sent), ("other", sent), ("control", now))
    ]
    state.warning = ap.AutoWarningData(domain, now, True, "DE", warnings=items)
    hass.data.setdefault(DOMAIN, {})[DATA_AUTO_PROVIDER_CACHE] = {"test": state}
    point = SimpleNamespace(latitude=50.5001, longitude=6.5, available=True)
    await safety_state.async_check_nina_revisions(
        hass, SimpleNamespace(entry_id="test"), point
    )
    assert state.warning.warnings == items[1:]


async def test_pending_dashboard_usage_survives_reload(hass):
    owner = entry(hass)
    old = HistoryUsage(hass, owner)
    await old.store.async_save({"sensor": dt_util.utcnow().timestamp() - 86340})
    async with old.lock:
        old._captures.append(asyncio.sleep(0, result=None))
        old.close()
        new = HistoryUsage(hass, owner)
        assert owner.entry_id in new._unverified
        assert old.lock is new.lock
    async with new.lock:
        assert await new.store.async_load() == {"sensor": None}
        assert owner.entry_id not in new._unverified
    new.close()


async def test_unobserved_first_report_after_reassignment(hass, freezer):
    owner = entry(hass)
    await async_load_bindings(hass, owner)
    sensor = "sensor.local_co2"
    hass.states.async_set(sensor, "449")
    initial = int(hass.states.get(sensor).last_updated.timestamp() * 1000)
    freezer.tick(timedelta(minutes=2))
    hass.config_entries.async_update_entry(
        owner, data={**owner.data, "manual_outdoor": {"outdoor_co2": sensor}}
    )
    for reading in ("449", "450"):
        freezer.tick(timedelta(minutes=1))
        hass.states.async_set(sensor, reading)
        await hass.async_block_till_done()
    metric = {"key": "co2_out"}
    bindings(hass, owner).apply(
        metric, "room0", sensor, hass.states.get(sensor), er.async_get(hass)
    )
    assert metric["history_initial"] == initial
    await async_remove_bindings(hass, owner)


async def test_room_order(hass):
    assert [str(key) for key in cf._room_schema(hass).schema] == [
        cf.CONF_AREA_ID,
        cf.CONF_ROOM_NAME,
        cf.SECTION_ROOM_CLIMATE,
        cf.SECTION_ROOM_OPENINGS,
        cf.SECTION_ROOM_SENSORS,
        cf.SECTION_ROOM_NIGHT,
        cf.SECTION_ROOM_NOTIFICATIONS,
        cf.SECTION_ROOM_REMOTE,
    ]


@pytest.mark.parametrize("value", ["6.23", "4.9e-4", "0.001"])
def test_decoders_return_same_geometry(value):
    text = (
        '{"geometry":{"coordinates":[[[6,50],[' + value + ",50],[6,51],[6,50]]],"
        '"type":"Polygon"},"properties":{"code":"BE001","type":"EMMA_ID"},"type":"Feature"}'
    )
    with closing(sqlite3.connect(":memory:")) as db:
        assert region_snapshot._region(text, db) == region_snapshot._region(text, None)
        with pytest.raises(ValueError):
            region_snapshot._region(text.replace("Polygon", "Point"), db)
