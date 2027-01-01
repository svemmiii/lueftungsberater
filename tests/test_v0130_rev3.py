"""Regression cases for concurrent updates and time-dependent source selection."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    air_sensors,
    auto_providers as ap,
    location,
    providers,
)
from test_v0130_corrections import Lab


@pytest.mark.parametrize(
    "offset,active", [(-181, False), (-180, False), (-179, True), (0, True), (1, False)]
)
def test_station_age_identical_for_fetch_and_selection(offset, active):
    now = dt_util.utcnow()
    stamp = now + timedelta(minutes=offset)
    row = {"__observation_at": stamp.isoformat()}
    assert ap._dwd_observation_is_fresh(row, now=now) is active


async def test_second_station_wins_at_expiry(hass, freezer):
    owner = SimpleNamespace(entry_id="station-expiry")
    now = dt_util.utcnow()

    def meta(name, age):
        return {
            "station_id": name,
            "station_name": name,
            "provider": "dwd_station",
            "observation_at": (now - timedelta(minutes=age)).isoformat(),
            "fetched_at": now.isoformat(),
        }

    ap._state(hass, owner).weather = ap.AutoWeatherData(
        "dwd_station+dwd_icon",
        now,
        country="DE",
        station_id="A",
        condition="sunny",
        wind_gust_kmh=22,
        measurement_sources={"condition": meta("A", 179), "wind_gust": meta("A", 179)},
        station_fallback={
            "condition": [("hail", meta("B", 60))],
            "wind_gust": [(112, meta("B", 60))],
        },
        model_fallback={
            "condition": (
                "sunny",
                {"provider": "dwd_icon", "fetched_at": now.isoformat()},
            )
        },
    )
    assert ap.auto_weather_data(hass, owner).station_id == "A"
    freezer.tick(timedelta(minutes=1))
    data = ap.auto_weather_data(hass, owner)
    assert (data.station_id, data.condition, data.wind_gust_kmh) == ("B", "hail", 112)
    assert data.measurement_sources["condition"] == meta("B", 60)


@pytest.mark.parametrize(
    "change",
    [
        "older",
        "invalid",
        "sender",
        "test_id",
        "cached",
        "clear",
        "outside_new",
        "outside_older",
        "outside_invalid",
        "outside_empty",
    ],
)
async def test_new_warning_rejects_replayed_detail(hass, monkeypatch, freezer, change):
    state = ap.AutoProviderState()
    now = dt_util.utcnow()
    point = location.EffectiveLocation(50.5, 6.5, 60, "DE", "device_tracker.test", now)
    payload = {
        "identifier": "mow.test",
        "status": "Actual",
        "sent": now.isoformat(),
        "sender": "regional",
        "info": [{"event": "Rauch", "instruction": "Fenster geschlossen halten."}],
    }
    geometry = {
        "type": "Polygon",
        "coordinates": [[[6, 50], [6, 51], [7, 51], [7, 50], [6, 50]]],
    }
    version = "initial"

    async def read(_, url, **kwargs):
        if "/dashboard/" in url:
            return [
                {
                    "id": "mow.test",
                    "payload": {
                        "version": version,
                        "data": {"valid": True, "provider": "mowas"},
                    },
                }
            ]
        return geometry if url.endswith(".geojson") else dict(payload)

    monkeypatch.setattr(ap, "_get_json", read)
    monkeypatch.setattr(
        ap, "_resolve_nina_region_arses", AsyncMock(return_value=["123456789000"])
    )
    state.warning = await ap._fetch_nina_warnings(hass, None, point, state)
    assert state.warning.warnings[0].instruction
    freezer.tick(timedelta(minutes=5))
    version = "changed"
    payload.update(
        sent=dt_util.utcnow().isoformat(),
        info=[{"event": "Verkehr", "headline": "Stau"}],
    )
    if change.startswith("outside_"):
        # A change in the reported footprint can clear a warning when the
        # detail confirms the new revision. Unrelated points stay unaffected.
        geometry = {
            "type": "Polygon",
            "coordinates": [[[8, 50], [8, 51], [9, 51], [9, 50], [8, 50]]],
        }
    if change == "outside_invalid":
        payload.update(info=[{"instruction": ["wrong type"]}])
    if change == "outside_empty":
        payload.clear()
    if change in ("older", "cached", "outside_older"):
        payload["sent"] = (now - timedelta(minutes=15)).isoformat()
    if change == "cached":
        state.nina_cache["mowas:mow.test:changed"] = (now, dict(payload), geometry)
    if change == "invalid":
        payload["sent"] = "?"
    if change == "sender":
        payload["sender"] = "other"
    if change == "test_id":
        payload.update(identifier="other", status="Test")
    current = await ap._fetch_nina_warnings(hass, None, point, state)
    assert current.available is (change in ("clear", "outside_new"))
    if change == "outside_new":
        assert not current.warnings
        return
    if change == "clear":
        assert not current.warnings[0].instruction
    else:
        assert not current.warnings
        assert "mowas:mow.test:changed" not in state.nina_cache


@pytest.mark.parametrize(
    "kind,unit,valid",
    [
        ("volatile_organic_compounds_parts", "ppb", False),
        ("nitrogen_dioxide", "ppm", False),
        ("carbon_dioxide", "µg/m³", False),
        ("carbon_dioxide", "ppm", True),
        ("", "ppm", True),
        ("", "", True),
    ],
)
def test_co2_source_reassignment(kind, unit, valid):
    state = SimpleNamespace(
        attributes={"device_class": kind, "unit_of_measurement": unit}
    )
    assert air_sensors.compatible_gas(state, "co2") is valid


@pytest.mark.parametrize("temp", [17.0, 17.1, 16.9])
@pytest.mark.parametrize(
    "kind,concentration", [("pm2_5", 150), ("pm10", 180), ("o3", 300), ("no2", 300)]
)
async def test_bad_air_overrides_small_temperature_change(
    hass, monkeypatch, freezer, temp, kind, concentration
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer)
    try:
        assert (await lab.tick(1550))[-1] is True
        lab.ext.data.weather = providers.WeatherAssessment(
            temperature=temp,
            humidity=65,
            air_quality_index="very_poor",
            air_quality_pollutant=kind,
            air_quality_value=concentration,
            air_quality_values={kind: concentration},
            air_quality_unit="µg/m³",
        )
        assert (await lab.tick(1550))[-1] is False
        assert not lab.c.data.values.get("_confirming")
    finally:
        await lab.close()


@pytest.mark.parametrize("when", ["first", "last", "never"])
async def test_history_reuse_at_final_recorder_check(
    recorder_mock, hass, monkeypatch, when
):
    """A Lovelace save while verifying rows must prevent the service call."""
    from homeassistant.components.recorder.db_schema import States, StatesMeta
    from homeassistant.components.recorder.services import async_setup_services
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.components.recorder.common import (
        async_recorder_block_till_done,
    )
    from sqlalchemy import select
    from custom_components.lueftungsberater import (
        history_usage as usage,
        history_support as hs,
        recorder_maintenance as maintenance,
    )
    from custom_components.lueftungsberater.const import DOMAIN
    from test_room_upgrade_integrity import entry

    owner = entry(hass)
    sid = "room0"
    uid = hs.history_sensor_unique_id(sid, "o3_out")
    registry = er.async_get(hass)
    eid = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        uid,
        config_entry=owner,
        config_subentry_id=sid,
        hidden_by=er.RegistryEntryHider.INTEGRATION,
    ).entity_id
    await hs.async_load_history(hass, owner)
    settings = hs.history_data(hass, owner.entry_id)
    settings[sid] = ["o3_out", "decision"]
    monkeypatch.setattr(usage, "_dashboards", AsyncMock(return_value=({}, set())))
    monkeypatch.setattr(usage, "async_hass_config_yaml", AsyncMock(return_value={}))
    if not hass.services.has_service("recorder", "purge_entities"):
        async_setup_services(hass)
    hass.states.async_set(eid, "80", {"history_room": sid, "history_metric": "o3_out"})
    watcher = usage.HistoryUsage(hass, owner)
    executor = recorder_mock.async_add_executor_job
    calls = 0

    async def verify_and_save(job, *args, **kwargs):
        nonlocal calls
        result = await executor(job, *args, **kwargs)
        if job is maintenance._verify_history_rows:
            calls += 1
            if (when, calls) in {("first", 1), ("last", 2)}:
                watcher.changed()
        return result

    def rows():
        with recorder_mock.get_session() as session:
            query = (
                select(States.state)
                .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                .where(StatesMeta.entity_id == eid)
            )
            return list(session.scalars(query))

    try:
        await async_recorder_block_till_done(hass)
        assert "80" in await executor(rows)
        monkeypatch.setattr(recorder_mock, "async_add_executor_job", verify_and_save)
        retired = await watcher.retire(sid, "o3_out", uid, watcher.generation)
        await hass.async_block_till_done()
        await async_recorder_block_till_done(hass)
        assert calls == (1 if when == "first" else 2)
        assert retired is (when == "never")
        assert ("80" in await executor(rows)) is (when != "never")
        assert ("o3_out" in settings[sid]) is (when != "never")
        assert (registry.async_get(eid) is None) is retired
        assert not hass.data[DOMAIN].get("history_retirements")
    finally:
        watcher.close()


@pytest.mark.parametrize("update", ["temperature", "gust", "clear", "move"])
async def test_partial_model_preserves_independent_ages(
    hass, freezer, monkeypatch, update
):
    """Losing one current field must never renew or discard a different field."""
    from datetime import UTC
    from dataclasses import replace
    from custom_components.lueftungsberater.auto_polling import AutomaticPolling

    now = dt_util.utcnow()
    owner = SimpleNamespace(entry_id="partial")
    polling = AutomaticPolling(hass, owner, AsyncMock())
    point = location.EffectiveLocation(50.5, 6.5, 60, "DE", "device_tracker.demo", now)
    polling.location = point
    state = ap._state(hass, owner)
    monkeypatch.setattr(ap, "_async_forecast_timezone", AsyncMock(return_value=UTC))
    station = SimpleNamespace(station_id="A", name="A")
    initial = {
        "__observation_at": (now - timedelta(minutes=165)).isoformat(),
        "present_weather": "1",
        "maximum_wind_speed_last_hour": "10",
    }
    state.part_data["observations"] = ([(station, 1)], [(station, 1, initial)])
    state.part_updated_at["observations"] = now

    def model(**fields):
        instant = dt_util.utcnow()
        state.part_data["forecast"] = {
            "current": {
                "time": int(instant.timestamp()),
                "temperature_2m": 12,
                **fields,
            }
        }
        state.part_updated_at["forecast"] = instant

    try:
        model(weather_code=96, wind_gusts_10m=102)
        await polling._compose(state)
        assert ap.auto_weather_data(hass, owner).wind_gust_kmh == 10
        freezer.tick(timedelta(minutes=10))
        if update == "move":
            polling.location = replace(point, latitude=51.0)
            state.part_data.pop("observations")
        model(
            **{
                "temperature": {},
                "gust": {"wind_gusts_10m": 60},
                "clear": {"weather_code": 0},
                "move": {},
            }[update]
        )
        await polling._compose(state)
        freezer.tick(timedelta(minutes=5))
        current = ap.auto_weather_data(hass, owner)
        assert current.condition == {"clear": "sunny", "move": None}.get(update, "hail")
        assert current.wind_gust_kmh == {"gust": 60, "move": None}.get(update, 102)
        if update not in {"move", "clear"}:
            assert (
                current.measurement_sources["condition"]["fetched_at"]
                == now.isoformat()
            )
        freezer.tick(timedelta(minutes=45))
        later = ap.auto_weather_data(hass, owner)
        assert later.condition == ("sunny" if update == "clear" else None)
        assert later.wind_gust_kmh == (60 if update == "gust" else None)
    finally:
        await polling.close()


@pytest.mark.parametrize("count", [1, 2, 3])
@pytest.mark.parametrize("interrupt", ["same_advice", "new_lock"])
async def test_notice_delivery_tracks_each_room_and_language(
    monkeypatch, count, interrupt
):
    """Replay only enabled rooms when the last hazard clears, once per language."""
    from custom_components.lueftungsberater import notifications as n, coordinator

    rooms = [
        SimpleNamespace(
            subentry_type="room",
            subentry_id=str(i),
            title=str(i),
            data={n.CONF_ROOM_NOTIFY_TRIGGERS: [n.NOTIFY_TRIGGER_AIRING_RECOMMENDED]},
        )
        for i in range(count)
    ]
    owner = SimpleNamespace(
        entry_id="one",
        title="Home",
        data={n.CONF_NOTIFY_TARGET: "notify.test", n.CONF_NOTIFY_TRIGGERS: []},
        subentries={r.subentry_id: r for r in rooms},
    )

    def snapshot(locked):
        return SimpleNamespace(
            result=SimpleNamespace(
                mode="nina_aussenluftgefahr" if locked else "co2_lueften",
                safety_lock=locked,
                recommendation_key="keep_closed" if locked else "open_now",
            ),
            values={
                "window_open": False,
                "window_data_status": "current",
                "has_window_contacts": True,
            },
            warnings=providers.WarningAssessment(official_close_instruction=locked),
            weather=providers.WeatherAssessment(temperature=20),
        )

    coordinators = [SimpleNamespace(data=snapshot(True)) for _ in rooms]
    monkeypatch.setattr(
        coordinator,
        "get_room_coordinator",
        lambda h, e, r: coordinators[int(r.subentry_id)],
    )
    languages = ["de", "en", "tr"]
    monkeypatch.setattr(
        n,
        "_target_languages",
        AsyncMock(return_value={k: ["notify." + k] for k in languages}),
    )
    monkeypatch.setattr(n, "_message", lambda lang, title, trigger: (title, trigger))
    sent = []

    async def send(domain, service, data, *, target, blocking):
        assert data["message"] == n.NOTIFY_TRIGGER_AIRING_RECOMMENDED
        assert not any(c.data.result.safety_lock for c in coordinators)
        sent.append((data["title"], target["entity_id"]))
        if len(sent) == 1:
            coordinators[int(data["title"])].data = snapshot(interrupt == "new_lock")

    test_hass = SimpleNamespace(data={}, services=SimpleNamespace(async_call=send))

    async def process(i):
        await n.async_handle_room_notification(
            test_hass, owner, rooms[i], coordinators[i].data
        )

    for i in range(count):
        await process(i)
    for i in range(count):
        assert not sent
        coordinators[i].data = snapshot(False)
        await process(i)
    for i in range(count):
        await process(i)
    expected = [(r.title, "notify." + lang) for r in rooms for lang in languages]
    if interrupt == "new_lock":
        assert sent == [(rooms[-1].title, "notify.de")]
    else:
        assert sorted(sent) == sorted(expected)
