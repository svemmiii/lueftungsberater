"""Follow-up regressions for the second 0.13.0 Alpha review."""

import asyncio
from homeassistant.config_entries import ConfigEntryState
from custom_components.lueftungsberater.const import (
    CONF_INDOOR_TEMP,
    CONF_INDOOR_HUMIDITY,
    CONF_CO2,
    CONF_ROOM_NOTIFY_TRIGGERS,
    CONF_NOTIFY_TARGET,
    CONF_NOTIFY_TRIGGERS,
    CONF_WARNING_SOURCE_MODE,
    CONF_WINDOWS,
    DATA_OUTSIDE_COORDINATORS,
)
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.recorder.services import async_setup_services
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_recorder_block_till_done,
)
from homeassistant.components.recorder.db_schema import States, StatesMeta
from sqlalchemy import select

from custom_components.lueftungsberater import (
    auto_providers as ap,
    providers,
    history_usage as usage,
    history_support as hs,
    recorder_maintenance as rm,
    notifications as n,
    outside,
    coordinator,
    language_packs as lp,
    localization,
    air_sensors,
    location,
)
from custom_components.lueftungsberater.const import DOMAIN
from test_room_upgrade_integrity import entry, add
from test_v0130_corrections import Lab
import test_v0130_release as release


@pytest.mark.parametrize("delay", [1, 15, 60])
@pytest.mark.parametrize("case", release.CASES)
async def test_two_step_reversal(hass, freezer, delay, case):
    """Reuse the full coordinator checks at twice the original excursion."""
    key, low, high, *rest = case
    width = high - low
    if key in ("co2", "wind", "gust", "h") or (key == "ta" and low > 21):
        low = round(low - width, 5)
    else:
        high = round(high + width, 5)
    await release.test_two_independent_reports(
        hass, freezer, delay, (key, low, high, *rest)
    )


@pytest.mark.parametrize(
    "invalid",
    [
        "unknown",
        "unavailable",
        "abc",
        "nan",
        "invalid_stamp",
        "old",
        "duplicate",
        "future",
    ],
)
async def test_recovery_after_invalid_sample(hass, monkeypatch, freezer, invalid):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    try:
        base = dt_util.utcnow()

        async def sample(value, timestamp):
            freezer.tick(timedelta(seconds=12))
            hass.states.async_set(
                "sensor.co2",
                str(value),
                {"unit_of_measurement": "ppm", "measurement_timestamp": timestamp},
            )
            await hass.async_block_till_done()
            lab.c._handle_tracker_change()
            return lab.b.is_on

        ts = int(base.timestamp())
        assert await sample(1700, ts)
        if invalid in ("unknown", "unavailable", "abc", "nan"):
            assert await sample(1699, ts + 1)
            assert await sample(invalid, ts + 2)
        else:
            assert await sample(
                1699,
                {
                    "invalid_stamp": "bad",
                    "old": ts - 1,
                    "duplicate": ts,
                    "future": ts + 86400,
                }[invalid],
            )
        assert await sample(1699, ts + 3)
        assert lab.c.data.values["_confirming"] == "co2"
        for language in ("de", "en", "tr"):
            lp._prepare(language)
            for args in (
                lab.c.data.result.reason_args,
                lab.c.data.result.room_reason_args,
            ):
                text = localization.reason_text("confirming", args, language)
                assert "1699" in text and "1700" not in text
        assert not await sample(1699, ts + 4)
        assert lab.c._confirmation is None
    finally:
        await lab.close()


async def test_wind_and_gust_require_own_reports(hass, monkeypatch, freezer):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=17)
    try:
        await lab.tick(1500)
        base = dt_util.utcnow()

        def weather(i, j):
            freezer.tick(timedelta(seconds=15))
            w = providers.WeatherAssessment(
                temperature=17 + i / 10,
                humidity=65,
                wind_speed_kmh=49.8 if i else 50,
                wind_gust_kmh=64.8 if j else 65,
            )
            w.measurement_sources = {
                field: {
                    "observation_at": (base + timedelta(seconds=stamp)).isoformat(),
                    "fetched_at": dt_util.utcnow().isoformat(),
                }
                for field, stamp in (("wind_speed", i), ("wind_gust", j))
            }
            providers._apply_live_weather_safety(
                w, "sunny", condition_source="weather.demo"
            )
            lab.ext.data.weather = w
            lab.c._handle_tracker_change()
            return lab.b.is_on

        assert not weather(0, 0)
        assert not weather(1, 1)
        assert not weather(1, 1)
        assert not weather(2, 1)
        assert weather(3, 2)
    finally:
        await lab.close()


@pytest.mark.parametrize(
    "bad", [True, False, 0.5, 1.4, 17.1, "1,4", "NaN", "inf", None, {}, []]
)
def test_weather_codes_are_not_rounded(bad):
    for decoder in (
        ap._dwd_current_condition,
        ap._dwd_forecast_condition,
        ap._open_meteo_condition,
    ):
        assert decoder(bad) is None
    assert ap._dwd_current_condition("17.0") == "ice-pellets"
    for code in (27, 28):
        assert ap._dwd_current_condition(code) == "lightning-rainy"
    for code in (29, 30):
        assert ap._dwd_current_condition(code) == "hail"
    assert ap._open_meteo_condition(0) == "sunny"


def test_invalid_hole_and_independent_hit():
    outer = [[6, 50], [6, 51], [7, 51], [7, 50], [6, 50]]

    def polygon(*rings):
        return {"type": "Polygon", "coordinates": list(rings)}

    cut = [[6.3, 50.4], [7.8, 50.4], [7.8, 50.7], [6.3, 50.7], [6.3, 50.4]]
    hole = [[6.3, 50.4], [6.8, 50.4], [6.8, 50.7], [6.3, 50.7], [6.3, 50.4]]
    assert ap._nina_contains(polygon(outer, hole), 50.5, 6.5) is False
    for ring in [outer, cut]:
        assert ap._nina_contains(polygon(outer, ring), 50.5, 6.5) is None
        mixed = {"type": "MultiPolygon", "coordinates": [[outer, ring], [outer]]}
        assert ap._nina_contains(mixed, 50.5, 6.5) is True


@pytest.mark.parametrize(
    "invalid",
    [
        {"identifier": "wrong"},
        {"msgType": "bad"},
        {"info": [{"event": 42}]},
        {"info": [{"event": "  "}]},
        {"info": [{"event": "test", "eventCode": [False]}]},
    ],
)
async def test_nina_recovery_and_neighbour_cache(hass, monkeypatch, freezer, invalid):
    state = ap.AutoProviderState()
    loc = location.EffectiveLocation(
        50.5, 6.5, 60, "DE", "device_tracker.demo", dt_util.utcnow()
    )
    detail = {
        "identifier": "mow.test",
        "msgType": "Alert",
        "status": "Actual",
        "info": [{"event": "Rauch", "instruction": "Fenster geschlossen halten."}],
    }
    current = {**detail, **invalid}
    calls = []

    async def get_json(session, url, **kwargs):
        if "/dashboard/" in url:
            return [
                {
                    "id": "mow.test",
                    "payload": {
                        "version": "2",
                        "data": {"valid": True, "provider": "mowas"},
                    },
                }
            ]
        calls.append(url)
        if url.endswith(".geojson"):
            return {
                "type": "Polygon",
                "coordinates": [[[6, 50], [6, 51], [7, 51], [7, 50], [6, 50]]],
            }
        return current

    monkeypatch.setattr(ap, "_get_json", get_json)
    monkeypatch.setattr(
        ap, "_resolve_nina_region_arses", AsyncMock(return_value=["123456789000"])
    )

    async def read(position):
        result = await ap._fetch_nina_warnings(hass, None, position, state)
        freezer.tick(timedelta(minutes=5))
        return result

    assert not (await read(loc)).available
    assert not state.nina_cache
    current = detail
    other = location.EffectiveLocation(
        50.5, 7.5, 60, "DE", "device_tracker.demo", dt_util.utcnow()
    )
    assert not (await read(other)).warnings
    assert (await read(other)).available
    assert (await read(loc)).warnings
    assert len(calls) == 4


async def test_station_expiry_uses_the_same_model_hour(hass, freezer):
    owner = SimpleNamespace(entry_id="model")
    now = dt_util.utcnow()
    old = {
        "observation_at": (now - timedelta(minutes=178)).isoformat(),
        "provider": "dwd_station",
        "fetched_at": now.isoformat(),
    }
    model = {
        "provider": "dwd_icon",
        "observation_at": now.isoformat(),
        "fetched_at": now.isoformat(),
    }
    ap._state(hass, owner).weather = ap.AutoWeatherData(
        "local",
        now,
        condition="sunny",
        wind_gust_kmh=10,
        measurement_sources={"condition": dict(old), "wind_gust": dict(old)},
        model_fallback={
            "condition": ("hail", dict(model)),
            "wind_gust": (102, dict(model)),
        },
    )
    assert ap.auto_weather_data(hass, owner).condition == "sunny"
    freezer.tick(timedelta(minutes=2))
    result = ap.auto_weather_data(hass, owner)
    assert (result.condition, result.wind_gust_kmh) == ("hail", 102)
    assert result.measurement_sources["wind_gust"] == model
    freezer.tick(timedelta(hours=3))
    assert ap.auto_weather_data(hass, owner).condition is None


async def test_gas_cannot_be_a_particle_sensor(hass):
    hass.states.async_set(
        "sensor.no2",
        "60",
        {"device_class": "nitrogen_dioxide", "unit_of_measurement": "µg/m³"},
    )
    assert air_sensors.concentration_ugm3(hass, "sensor.no2", kind="pm25").value is None
    assert (
        air_sensors.pollutant_reading(hass, "sensor.no2", pollutant="no2").value == 60
    )


def test_history_durations_are_per_metric():
    cards, _ = usage._inspect(
        [
            {
                "type": usage._CARD,
                "entity": "sensor.room",
                "metrics": [key],
                "hours": hours,
            }
            for key, hours in (("co2_in", 720), ("absolute_in", 24))
        ]
    )
    assert cards.periods["sensor.room"] == {"co2_in": 720, "absolute_in": 24}


@pytest.mark.parametrize("former_owner", ["template", "removed", "different_room"])
async def test_ownership_of_every_stored_row(recorder_mock, hass, former_owner):
    owner = entry(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", "template", "former", suggested_object_id="reused"
    )
    key = old.entity_id
    if not hass.services.has_service("recorder", "purge_entities"):
        async_setup_services(hass)
    attrs = {"unit_of_measurement": "ppm"}
    if former_owner == "different_room":
        attrs.update(history_room="room1", history_metric="o3_out")
    hass.states.async_set(key, "412", attrs)
    await async_recorder_block_till_done(hass)
    # HA reserves entity IDs while the previous live state still exists.
    if former_owner == "removed":
        registry.async_remove(key)
    hass.states.async_remove(key)
    if former_owner != "removed":
        registry.async_remove(key)
    uid = hs.history_sensor_unique_id("room0", "o3_out")
    new = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        uid,
        config_entry=owner,
        config_subentry_id="room0",
        suggested_object_id="reused",
        hidden_by=er.RegistryEntryHider.INTEGRATION,
    )
    assert new.entity_id == key
    hass.states.async_set(
        key, "80", {"history_room": "room0", "history_metric": "o3_out"}
    )
    await async_recorder_block_till_done(hass)
    await rm._async_purge_ids(hass, [key], keep_days=0)
    await async_recorder_block_till_done(hass)

    def rows():
        with recorder_mock.get_session() as session:
            return set(
                session.scalars(
                    select(States.state)
                    .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
                    .where(StatesMeta.entity_id == key)
                )
            )

    assert {"412", "80"} <= await recorder_mock.async_add_executor_job(rows)


def init(hass):
    for k, v, u in [("t", 21, "°C"), ("h", 50, "%")]:
        hass.states.async_set("sensor." + k, str(v), {"unit_of_measurement": u})
    lp._prepare("de")
    return {CONF_INDOOR_TEMP: "sensor.t", CONF_INDOOR_HUMIDITY: "sensor.h"}


@pytest.mark.parametrize(
    "count,blocked,new_hazard",
    [
        (1, False, False),
        (2, False, False),
        (3, False, False),
        (1, True, True),
        (2, True, True),
        (1, False, True),
    ],
)
async def test_delivery_checks_current_room_state(
    hass, monkeypatch, count, blocked, new_hazard
):
    source = init(hass)
    hass.states.async_set("sensor.co2", "1500", {"unit_of_measurement": "ppm"})
    source.update(
        {CONF_CO2: "sensor.co2", CONF_ROOM_NOTIFY_TRIGGERS: ["airing_recommended"]}
    )
    hass.config.language = "de"
    owner = entry(
        hass,
        rooms=0,
        minor=16,
        data={
            CONF_NOTIFY_TARGET: "notify.test",
            CONF_NOTIFY_TRIGGERS: [
                "official_warning_closed",
                "air_danger",
                "all_clear",
            ],
            CONF_WARNING_SOURCE_MODE: "auto",
        },
    )
    owner._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    rooms = []
    for i in range(count):
        key = "binary_sensor.contact_" + str(i)
        hass.states.async_set(key, "off")
        rooms.append(
            add(
                hass,
                owner,
                "suite" + str(i),
                "room",
                dict(source, **{CONF_WINDOWS: [key]}),
            )
        )
    wh = providers.WeatherAssessment(temperature=20, humidity=45)
    ext = outside.LueftungsberaterOutsideCoordinator(hass, owner)
    hass.data.setdefault(DOMAIN, {}).setdefault(DATA_OUTSIDE_COORDINATORS, {})[
        owner.entry_id
    ] = ext
    ext.async_set_updated_data(
        outside.OutsideSnapshot(wh, providers.WarningAssessment())
    )
    started = asyncio.Event()
    release = asyncio.Event()
    actual = []
    cs = []
    advice = []

    async def send(call):
        key = next(
            (
                k
                for k in [
                    "all_clear",
                    "official_warning_closed",
                    "official_warning_unknown",
                    "air_danger",
                ]
                if n._message("de", owner.title, k)[1] == call.data["message"]
            ),
            call.data["message"],
        )
        if key == call.data["message"]:
            key = next(
                (
                    k
                    for c in cs
                    for k in ("airing_recommended", "airing_finished")
                    if n._message("de", rooms[cs.index(c)].title, k)[1]
                    == call.data["message"]
                ),
                call.data["message"],
            )
        if key == "airing_recommended":
            i = next(
                i
                for i, room in enumerate(rooms)
                if n._message("de", room.title, key)[1] == call.data["message"]
            )
            advice.append(
                (
                    rooms[i].title,
                    cs[i].data.result.safety_lock,
                    cs[i].data.result.recommendation_key,
                )
            )
        actual.append([key, [c.data.result.safety_lock for c in cs]])
        if blocked and len(actual) == 1:
            started.set()
            await release.wait()
        return True

    hass.services.async_register("notify", "send_message", send)

    async def finish():
        await asyncio.gather(*(t for c in cs for t in c._notification_tasks.copy()))

    def publish(index):
        hazard = index in (1, 3)
        warnings = providers.WarningAssessment(
            nina_status="danger" if hazard else "clear",
            official_close_instruction=hazard,
            warning_notice_kind=None if hazard else "all_clear",
            warning_ids={"first" if index < 3 else "second"},
            provider_domain="nina",
        )
        ext.async_set_updated_data(outside.OutsideSnapshot(wh, warnings))

    try:
        for room in rooms:
            c = await coordinator.async_get_or_create_room_coordinator(
                hass, owner, room
            )
            cs.append(c)
        for c in cs:
            c.enable_notifications()
        await finish()
        publish(1)
        if blocked:
            await asyncio.wait_for(started.wait(), timeout=2)
        else:
            await finish()
        publish(2)
        if not blocked:
            await finish()
        if new_hazard:
            publish(3)
        release.set()
        await finish()
        keys = [key for key, locks in actual]
        assert keys.count("all_clear") == (0 if blocked else 1)
        assert keys.count("official_warning_closed") == (2 if new_hazard else 1)
        if blocked:
            assert not advice
        assert all(not locked and rec == "open_now" for room, locked, rec in advice)
        if not blocked:
            assert any(key == "airing_recommended" for key, locks in actual)
    finally:
        release.set()
        for c in cs:
            await c.async_shutdown()
        await ext.async_shutdown()


@pytest.mark.parametrize(
    "bad", ["0", "1", "249", "1000001", "-2", "unknown", "unavailable", "bad"]
)
@pytest.mark.parametrize("stamped", [True, False])
async def test_boot_code(hass, monkeypatch, freezer, bad, stamped):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    try:
        log = []
        for value in (1700, 1699, bad, bad, 1699, 1699):
            freezer.tick(timedelta(seconds=5))
            attrs = {"unit_of_measurement": "ppm"}
            if stamped:
                attrs["observation_at"] = dt_util.utcnow().isoformat()
            hass.states.async_set("sensor.co2", str(value), attrs)
            await hass.async_block_till_done()
            lab.c._handle_tracker_change()
            log.append((lab.b.is_on, lab.c.data.values["co2_data_status"]))
        assert [x[0] for x in log] == [True, True, True, True, True, False], log
    finally:
        await lab.close()


async def test_falling_back_on_state_report(hass, monkeypatch, freezer):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    try:
        states = []
        for i, value in enumerate((1700, 1699, 1699, 1699, 1699, 1699)):
            freezer.tick(timedelta(seconds=10))
            attrs = {"unit_of_measurement": "ppm"}
            if i < 2:
                attrs["observation_at"] = dt_util.utcnow().isoformat()
            hass.states.async_set("sensor.co2", str(value), attrs)
            await hass.async_block_till_done()
            lab.c._handle_tracker_change()
            states.append(lab.b.is_on)
        assert states[:3] == [True, True, True]
        assert states[4:] == [False, False], states
    finally:
        await lab.close()
