"""Follow-up weather, CAP, notification and source assignment regressions."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers as ap
from custom_components.lueftungsberater import notifications, providers, safety_state
from custom_components.lueftungsberater.auto_polling import _merge_weather_fields
from custom_components.lueftungsberater.const import DATA_AUTO_PROVIDER_CACHE, DOMAIN
from custom_components.lueftungsberater.history_bindings import (
    async_load_bindings,
    async_remove_bindings,
    bindings,
)
from test_room_upgrade_integrity import entry
from test_v0130_corrections import Lab


@pytest.mark.parametrize("first", ["17", "29", "30"])
@pytest.mark.parametrize("next_code", ["26", "27", "28", "8"])
def test_reserve_after_hail(first, next_code):
    now = dt_util.utcnow()

    def sample(station, age, condition):
        meta = {
            "provider": "dwd_station",
            "station_id": station,
            "distance_km": 1 if station == "A" else 2,
            "observation_at": (now - timedelta(minutes=age)).isoformat(),
            "fetched_at": now.isoformat(),
        }
        return ap.AutoWeatherData(
            "dwd_station",
            now,
            condition=condition,
            measurement_sources={"condition": meta},
        )

    previous = sample("A", 120, "sunny")
    danger = sample("B", 60, ap._dwd_current_condition(first))
    _merge_weather_fields(previous, danger, now)
    assert danger.condition in ("hail", "ice-pellets")
    expected = ap._dwd_current_condition(next_code)
    current = sample("B", 0, expected)
    _merge_weather_fields(danger, current, now)
    for _ in range(3):
        repeated = sample("B", 0, expected)
        _merge_weather_fields(current, repeated, now)
        assert repeated.condition == expected
        assert repeated.measurement_sources["condition"]["station_id"] == "B"
        assert (
            repeated.measurement_sources["condition"]["observation_at"]
            == now.isoformat()
        )
        current = repeated
    primary = sample("A", 0, "sunny")
    _merge_weather_fields(current, primary, now)
    assert primary.condition == "sunny"


@pytest.mark.parametrize(
    "sender,offset,valid",
    [("control", 0, True), ("other", 0, False), ("control", 60, False)],
)
def test_cancel_checks_original_message(sender, offset, valid):
    now = dt_util.utcnow()
    sent = now - timedelta(minutes=15)
    domain = "nina_auto_mowas"
    cancel = ap.AutoWarningRecord(
        "mow.clear",
        domain,
        "civil",
        sender="control",
        msg_type="Cancel",
        issued_at=now,
        references=f"{sender},mow.test,{(sent + timedelta(seconds=offset)).isoformat()}",
    )
    feed = ap.AutoWarningData(domain, now, False, "DE", warnings=[cancel])
    identity = (domain, "mow.test", "control\x1f" + sent.isoformat())
    assert (identity in safety_state._nina_cancellations(feed, now)) is valid


@pytest.mark.parametrize(
    "minutes,sender,uncertain",
    [
        (-15, "control", True),
        (0, "control", True),
        (1, "other", True),
        (1, "control", False),
    ],
)
async def test_missing_footprint_after_restart(
    hass, monkeypatch, minutes, sender, uncertain
):
    now = dt_util.utcnow()
    issued = now - timedelta(minutes=5)
    domain = "nina_auto_mowas"
    record = {
        "id": "mow.test",
        "source_key": f"auto_warning:50.5000:6.5000:{domain}",
        "cap": "control\x1f" + issued.isoformat(),
        "valid_until": (now + timedelta(minutes=25)).isoformat(),
        "last_confirmed_at": issued.isoformat(),
    }
    memory = {"channels": {"warning": {"warning_records": [record]}}}
    monkeypatch.setattr(safety_state, "_async_state", AsyncMock(return_value=memory))
    state = ap.AutoProviderState()
    state.warning = ap.AutoWarningData(domain, now, True, "DE")
    revision = ap.AutoWarningRecord(
        "mow.test",
        domain,
        "civil",
        sender=sender,
        issued_at=issued + timedelta(minutes=minutes),
    )
    state.nina_latest[domain, "mow.test"] = "key", revision
    hass.data.setdefault(DOMAIN, {})[DATA_AUTO_PROVIDER_CACHE] = {"test": state}
    point = SimpleNamespace(latitude=50.5001, longitude=6.5, available=True)
    await safety_state.async_check_nina_revisions(
        hass, SimpleNamespace(entry_id="test"), point
    )
    assert state.warning.available is not uncertain
    assert record["last_confirmed_at"] == issued.isoformat()


async def test_group_keeps_available_member(hass, monkeypatch):
    group = SimpleNamespace(platform="group")
    lookup = {"notify.all_phones": group, "notify.unreachable": group}
    monkeypatch.setattr(
        notifications.er, "async_get", lambda _: SimpleNamespace(async_get=lookup.get)
    )
    hass.states.async_set(
        "notify.all_phones",
        "unknown",
        {"entity_id": ["notify.unreachable", "notify.phone", "notify.phone"]},
    )
    hass.states.async_set("notify.unreachable", "unavailable")
    hass.states.async_set("notify.phone", "unknown")
    unresolved = set()
    assert list(
        notifications._target_members(hass, "notify.all_phones", unresolved=unresolved)
    ) == ["notify.phone"]
    assert unresolved == {"notify.unreachable"}


async def test_direct_assignment_preserves_confirmed_initial(hass, freezer):
    owner = entry(hass)
    tracker = bindings(hass, owner)
    registry = er.async_get(hass)
    sensor = "sensor.local_co2"
    hass.states.async_set(sensor, "449")
    initial = int(hass.states.get(sensor).last_updated.timestamp() * 1000)
    freezer.tick(timedelta(minutes=1))
    start = int(dt_util.utcnow().timestamp() * 1000)
    hass.config_entries.async_update_entry(
        owner, data={**owner.data, "manual_outdoor": {"outdoor_co2": sensor}}
    )
    for value in ("449", "450", "unavailable", "451"):
        freezer.tick(timedelta(minutes=1))
        hass.states.async_set(sensor, value)
        hass.config_entries.async_update_entry(owner, title=f"Room {value}")
        metric = {"key": "co2_out"}
        tracker.apply(metric, "room0", sensor, hass.states.get(sensor), registry)
        assert metric["history_initial"] == initial
        assert metric["history_from"] == start


@pytest.mark.parametrize("other", ["o3", "pm2_5"])
async def test_temperature_proof_is_independent(hass, monkeypatch, freezer, other):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=16)
    try:
        now = dt_util.utcnow()
        for step, (temp, stamp, expected) in enumerate(
            [(16, 0, False), (16.1, 1, False), (16.1, 1, False), (16.1, 2, True)]
        ):
            kind = other if step >= 2 else "pm2_5"
            value = 24.1 if kind == "o3" else 5
            weather = providers.WeatherAssessment(
                temperature=temp,
                humidity=65,
                air_quality_index="good",
                air_quality_pollutant=kind,
                air_quality_value=value,
                air_quality_unit="µg/m³",
                air_quality_values={kind: value},
                air_quality_sources={kind: "model"},
            )
            weather.sample_times[kind] = now + timedelta(seconds=step)
            weather.measurement_sources["temperature"] = {
                "provider": "station",
                "observation_at": (now + timedelta(seconds=stamp)).isoformat(),
            }
            lab.ext.data.weather = weather
            assert (await lab.tick(1550, 30))[-1] is expected
    finally:
        await lab.close()


@pytest.mark.parametrize(
    "which", ["unchanged", "newid", "renamed", "removed", "offline"]
)
async def test_storage_fresh(hass, freezer, which):
    owner = entry(hass)
    registry = er.async_get(hass)
    sensor = registry.async_get_or_create(
        "sensor", "demo", "co2_id", suggested_object_id="source"
    ).entity_id
    await async_load_bindings(hass, owner)
    tracker = bindings(hass, owner)

    def row():
        metric = {"key": "co2_out"}
        tracker.apply(metric, "room0", sensor, hass.states.get(sensor), registry)
        return metric

    def move_to(s):
        hass.config_entries.async_update_entry(
            owner, data={**owner.data, "manual_outdoor": {"outdoor_co2": s}}
        )

    hass.states.async_set(sensor, "449")
    freezer.tick(timedelta(minutes=2))
    move_to(sensor)
    freezer.tick(timedelta(minutes=1))
    hass.states.async_set(sensor, "449")
    initial = row()
    assert initial.get("history_initial") and initial.get("history_from")
    await tracker.store.async_save(tracker.rows)
    hass.data[DOMAIN]["history_bindings"].pop(owner.entry_id).unsubscribe()
    freezer.tick(timedelta(minutes=1))
    hass.states.async_set(sensor, "450")
    await async_load_bindings(hass, owner)
    tracker = bindings(hass, owner)
    assert row() == initial
    freezer.tick(timedelta(minutes=2))
    if which == "newid":
        registry.async_remove(sensor)
        hass.states.async_remove(sensor)
        sensor = registry.async_get_or_create(
            "sensor", "demo", "other_co2_id", suggested_object_id="source"
        ).entity_id
        hass.states.async_set(sensor, "700")
        assert (
            "history_initial" not in row()
            and row()["history_from"] > initial["history_from"]
        )
    elif which == "removed":
        move_to(None)
        freezer.tick(timedelta(minutes=1))
        move_to(sensor)
        assert (
            "history_initial" not in row()
            and row()["history_from"] > initial["history_from"]
        )
    else:
        if which == "renamed":
            sensor = registry.async_update_entity(
                sensor, new_entity_id="sensor.other"
            ).entity_id
            move_to(sensor)
        if which == "offline":
            hass.states.async_set(sensor, "unavailable")
        assert row() == initial
    await async_remove_bindings(hass, owner)
    assert owner.entry_id not in hass.data[DOMAIN]["history_bindings"]


@pytest.mark.parametrize("temp, humidity", [(17.1, 65), (17, 64.9)])
async def test_clear_air_with_small_weather_change(
    hass, monkeypatch, freezer, temp, humidity
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer)
    try:
        for t, h, pm, level, expected in (
            (17, 65, 150, "very_poor", False),
            (temp, humidity, 5, "good", True),
        ):
            weather = providers.WeatherAssessment(
                temperature=t,
                humidity=h,
                air_quality_index=level,
                air_quality_pollutant="pm2_5",
                air_quality_value=pm,
                air_quality_unit="µg/m³",
                air_quality_values={"pm2_5": pm},
                air_quality_sources={"pm2_5": "model"},
            )
            weather.sample_times["pm2_5"] = dt_util.utcnow()
            lab.ext.data.weather = weather
            assert (await lab.tick(1550, 30))[-1] is expected
    finally:
        await lab.close()
