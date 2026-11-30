"""Regression tests of the shipped registry, NINA, SQLite and diagnostics paths."""
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
import json
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import async_migrate_entry, auto_providers as ap, warning_regions as regions
from custom_components.lueftungsberater.const import DATA_AUTO_PROVIDER_CACHE, DOMAIN
from custom_components.lueftungsberater.diagnostics import async_get_config_entry_diagnostics
from custom_components.lueftungsberater.warning_policy import assess_official_warning
from test_provider_location_regressions import LOCATION, SQUARE
from test_room_upgrade_integrity import entry, add
from test_v0119_polling_warnings import warning, NOW


async def test_remove_only_legacy_station_objects(hass, enable_custom_integrations):
    local = entry(hass, minor=15)
    add(hass, local, "station1", "station", {"hardware_device_id": "old"})
    devices, entities = dr.async_get(hass), er.async_get(hass)
    def device(identifier, sub=None):
        return devices.async_get_or_create(
            config_entry_id=local.entry_id, config_subentry_id=sub,
            identifiers={identifier}, name="Gleicher Anzeigename",
        )
    old = device((DOMAIN, "station:hardware-1"), "station1")
    master = device((DOMAIN, local.entry_id + ":hardware_master"))
    orphan = device((DOMAIN, "station:orphan"))
    room = device((DOMAIN, "room0"), "room0")
    external = device(("esphome", "hardware-1"), "station1")
    regular = entities.async_get_or_create("sensor", DOMAIN, "room0_history_co2_in",
        config_entry=local, config_subentry_id="room0", device_id=room.id)
    kept = entities.async_get_or_create("sensor", DOMAIN, "another_sensor",
        config_entry=local, config_subentry_id="station1", device_id=external.id)
    foreign = MockConfigEntry(domain="esphome")
    foreign.add_to_hass(hass)
    esphome = entities.async_get_or_create("sensor", "esphome", "hardware-1-co2",
        config_entry=foreign, device_id=external.id)
    removed = entities.async_get_or_create("binary_sensor", DOMAIN, "station1_online",
        config_entry=local, config_subentry_id="station1", device_id=old.id)
    assert await async_migrate_entry(hass, local)
    assert await async_migrate_entry(hass, local)
    assert set(local.subentries) == {"room0"} and local.minor_version == 16
    assert all(devices.async_get(d.id) is None for d in (old, master, orphan))
    assert entities.async_get(removed.entity_id) is None
    assert devices.async_get(room.id) and devices.async_get(external.id)
    assert entities.async_get(regular.entity_id) and entities.async_get(esphome.entity_id)
    assert entities.async_get(kept.entity_id).config_subentry_id is None


@pytest.mark.parametrize("method,args", [("geocode_geometry", ("EMMA_ID","BE001")), ("coordinate_country",(50,5.5))])
@pytest.mark.parametrize("fault", [False, True])
def test_sql_handles_close_on_success_and_exception(monkeypatch, method, args, fault):
    connections = []
    original = regions._connect
    def tracked():
        db = original()
        connections.append(db)
        if fault:
            db.set_authorizer(lambda *_args: sqlite3.SQLITE_DENY)
        return db
    monkeypatch.setattr(regions, "_connect", tracked)
    regions.geocode_geometry.cache_clear()
    if fault:
        with pytest.raises(sqlite3.DatabaseError):
            getattr(regions,method)(*args)
    else:
        assert getattr(regions,method)(*args)
    assert connections
    for db in connections:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            db.execute("SELECT 1")
    regions.geocode_geometry.cache_clear()


async def test_nina_cold_cache_many_real_regions_concurrent_and_warm(hass, monkeypatch):
    def smallest():
        with closing(regions._connect()) as db:
            return [r[0].split("|", 1) for r in db.execute("SELECT key FROM region ORDER BY length(geometry), key LIMIT 57")]
    codes = await hass.async_add_executor_job(smallest)
    original = ap.geocode_geometry
    seen = set()
    main = threading.get_ident()
    def checked(scheme, code):
        assert threading.get_ident() != main
        seen.add((scheme, code))
        return original(scheme, code)
    monkeypatch.setattr(ap, "geocode_geometry", checked)
    candidates = {str(i):("dwd","a",{}) for i in range(3)}
    monkeypatch.setattr(ap, "_nina_regional_candidates", AsyncMock(return_value=("1",candidates)))
    async def fetch(_session,url):
        if url.endswith(".geojson"):
            return SQUARE
        i = int(url.split("/")[-1].split(".")[0])
        # Polygon resolves the user's position, each CAP info carries a separate code.
        return {"info":[{"event":"Weather", "area":{"geocode":{"valueName":s,"value":c}}}
                        for s,c in codes[i::3]]}
    http = AsyncMock(side_effect=fetch)
    monkeypatch.setattr(ap,"_get_json",http)
    regions.geocode_geometry.cache_clear()
    state=ap.AutoProviderState()
    for _ in range(2):
        result=await ap._fetch_nina_warnings(hass,None,LOCATION,state)
        assert result.error is None and len(result.warnings)==3
        assert http.await_count==6
    assert len(seen)==57 and regions.geocode_geometry.cache_info().currsize==48
    regions.geocode_geometry.cache_clear()


@pytest.mark.parametrize("mods,offset,impact", [
    ({"headline":"General bulletin","parameters":{}},0,"information"),
    ({"parameters":{"gusts":"55 km/h"}},-1,"relevant"),
    ({},-1,"upcoming"), ({},0,"active"), ({},30,"active"),
    ({"timing_uncertain":True},0,"uncertain"),
])
def test_old_decisions_and_individual_warning_impact(mods,offset,impact):
    notice = assess_official_warning(warning(**mods), NOW + timedelta(minutes=offset))
    assert notice["safety_impact"] == impact
    assert notice["hard_lock"] is (impact == "active")
    assert bool(notice["safety_impact_from"]) is (impact == "upcoming")
    assert assess_official_warning(warning(**mods), NOW + timedelta(hours=6)) is None


async def test_diagnostics_is_cached_scoped_and_private(hass, monkeypatch):
    stats={"requests":7,"sources":{"weather":{"error":"Failed https://secret.invalid/device?lat=1",
        "last_attempt":"2026-10-01","last_success":None}}}
    hass.data[DOMAIN]={DATA_AUTO_PROVIDER_CACHE:{"a":SimpleNamespace(polling_diagnostics=stats),
        "b":SimpleNamespace(polling_diagnostics={"requests":99})}}
    mock_http=AsyncMock(side_effect=AssertionError("Unexpected network access"))
    monkeypatch.setattr(ap,"_get_json",mock_http)
    before=deepcopy(stats)
    result=await async_get_config_entry_diagnostics(hass,SimpleNamespace(entry_id="a"))
    assert result["http_polling"]["requests"]==7 and "secret" not in json.dumps(result)
    assert stats==before and mock_http.await_count==0


async def test_poll_counter_updates_produce_no_additional_recorder_rows(recorder_mock, hass):
    import logging
    from homeassistant.components.recorder.db_schema import States, StatesMeta
    from sqlalchemy import func, select
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
    from pytest_homeassistant_custom_component.components.recorder.common import async_recorder_block_till_done
    from custom_components.lueftungsberater.engine import evaluate_room
    from custom_components.lueftungsberater.providers import WeatherAssessment, WarningAssessment
    from custom_components.lueftungsberater.runtime import RoomSnapshot
    from custom_components.lueftungsberater.sensor import RoomAdvisorSensor
    from test_room_air_closing_colors import reported_room

    local = entry(hass, minor=16)
    room = local.subentries["room0"]
    coordinator=DataUpdateCoordinator(hass,logging.getLogger(__name__),name="recorder-check",config_entry=local)
    data = reported_room()
    coordinator.async_set_updated_data(RoomSnapshot(result=evaluate_room(data), values={
        "last_confirmed_airing": None, "co2_ppm": data.co2, "has_co2": True,
        "temperature_inside": data.indoor_temp, "temperature_outside": data.outdoor_temp,
        "humidity_inside": data.indoor_humidity, "humidity_outside": data.outdoor_humidity,
        "target_temperature": data.target_temp, "has_window_contacts": True,
        "window_open": data.window_open, "open_minutes": data.open_minutes,
        "hours_since_last_airing": data.hours_since_airing,
    },
        weather=WeatherAssessment(),warnings=WarningAssessment()))
    sensor=RoomAdvisorSensor(local,room,coordinator)
    sensor.hass=hass
    state=ap.AutoProviderState()
    hass.data.setdefault(DOMAIN,{})[DATA_AUTO_PROVIDER_CACHE]={local.entry_id:state}
    entity_id="sensor.v0121_recorder_check"
    from custom_components.lueftungsberater.air_model import MetricEvidence
    for number in range(25):
        state.air_model.metrics["co2"] = MetricEvidence(response="missing" if number % 2 else "provider_error")
        state.polling_diagnostics={"requests":number}
        attrs=sensor.extra_state_attributes
        assert not {"http_polling", "outdoor_air", "cams_greenhouse_gas_run"} & attrs.keys()
        hass.states.async_set(entity_id,sensor.native_value,attrs)
    await hass.async_block_till_done()
    await async_recorder_block_till_done(hass)
    def row_count():
        stmt = select(func.count()).select_from(States).join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
        with recorder_mock.get_session() as session:
            return session.scalar(stmt.where(StatesMeta.entity_id == entity_id))
    assert await recorder_mock.async_add_executor_job(row_count) == 1
    assert (await async_get_config_entry_diagnostics(hass,local))["http_polling"]["requests"]==24
