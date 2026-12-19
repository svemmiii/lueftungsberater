"""Pin every typed lookup and exercise the real CAP/SQLite path, entirely offline."""
from __future__ import annotations

from contextlib import closing
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock
import xml.etree.ElementTree as ET

import pytest

from custom_components.lueftungsberater import auto_providers as ap, providers
from custom_components.lueftungsberater import warning_regions as wr
from custom_components.lueftungsberater.location import EffectiveLocation

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / "docs" / "geodata"


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def encoded(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def code(key):
    scheme, value = key.split("|")
    return f"<geocode><valueName>{scheme}</valueName><value>{value}</value></geocode>"


def area(parts):
    return ET.fromstring(f"<area>{parts}</area>")


def alert(parts, parameters=""):
    return (
        '<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><identifier>test-geo</identifier>'
        '<status>Actual</status><scope>Public</scope><msgType>Alert</msgType><info>'
        '<language>en-GB</language><event>Storm</event><severity>Severe</severity>'
        '<instruction>Keep windows closed.</instruction>'
        f'{parameters}<area>{parts}</area></info></alert>'
    )


def test_real_shared_boundary_and_enclave():
    for value in ("EMMA_ID|BE001", "NUTS2|BE34", "EMMA_ID|BE006", "NUTS2|BE35"):
        assert ap._cap_area_matches(area(code(value)), 50.3827588158689, 5.394578964999567)
    assert not ap._cap_area_matches(area(code("EMMA_ID|DE405")), 49.2040143948582, 8.109596618818465)


def test_alias_schemes_and_exact_keys():
    for alias, target in (
        ("NUTS3|HR063", "HR016"), ("WARNCELLID|909573999", "DE020"),
        ("WARNCELL|909573999", "DE020"), ("CISORP|5215", "CZ05215"),
        ("NUTS2|BE34", "BE001"), ("NUTS3|FR412", "FR002"),
    ):
        scheme, value = alias.split("|")
        assert wr.geocode_geometry(" " + scheme.lower(), value.lower() + " ") == wr.geocode_geometry("EMMA_ID", target)
        assert wr.geocode_geometry("OTHER", value) is None
    assert wr.geocode_geometry("EMMA_ID", "HR063") is None
    assert wr.geocode_geometry("EMMA_ID|HR", "016") is None
    assert wr.geocode_geometry("NUTS3", "AT11") is None


@pytest.mark.parametrize("bad", [
    "", "<areaDesc>Luxembourg</areaDesc>", "<geocode/>", code("EMMA_ID|NEW999"),
    code("NUTS2|AT11") + code("EMMA_ID|NL015"),
    code("EMMA_ID|BE001").replace("</geocode>", "<value>NL015</value></geocode>"),
    code("EMMA_ID|BE001").replace("</geocode>", "<valueName>NUTS3</valueName></geocode>"),
    "<polygon>50,5.5 50,5.5 50,5.5 50,5.5</polygon>",
    "<polygon>50,5 50,5.5 50,6 50,5</polygon>",
    "<polygon>49,5 51,6 51,5 49,6 49,5</polygon>",
])
def test_unresolved_and_conflicting_fields(bad):
    with pytest.raises(ap.UnresolvedWarningArea):
        ap._parse_cap_document(alert(bad), 50, 5.5)


def test_verified_independent_area_survives_unknown_area_in_both_orders():
    known = code("EMMA_ID|BE001")
    unknown = code("EMMA_ID|NEW999")
    for first, second in [(unknown, known), (known, unknown)]:
        assert ap._parse_cap_document(alert(first + "</area><area>" + second), 50, 5.5)
        with pytest.raises(ap.UnresolvedWarningArea):
            ap._parse_cap_document(alert(first + "</area><area>" + second), 40, -10)
    assert ap._parse_cap_document(alert(code("EMMA_ID|NL015") + known), 50, 5.5)


def test_explicit_meteoalarm_polygon_preference_and_contradiction():
    flag = "<parameter><valueName>use_polygon_over_geocode</valueName><value>{}</value></parameter>"
    parts = code("EMMA_ID|BE001") + "<polygon>50,6 50,7 51,7 51,6 50,6</polygon><altitude>100</altitude>"
    for params in ("", flag.format("True")):
        assert ap._parse_cap_document(alert(parts, params), 50.5, 6.5)
        assert ap._parse_cap_document(alert(parts, params), 50, 5.5) is None
    doc = alert(parts, flag.format("False"))
    assert ap._parse_cap_document(doc, 50, 5.5).area_altitude == 100
    assert ap._parse_cap_document(doc, 50.5, 6.5) is None
    for params in (flag.format("False") + flag.format("True"), flag.format("invalid")):
        with pytest.raises(ap.UnresolvedWarningArea):
            ap._parse_cap_document(alert(parts, params), 50, 5.5)


def test_read_failure_and_missing_geometry(monkeypatch, tmp_path):
    wr.geocode_geometry.cache_clear()
    monkeypatch.setattr(wr, "_DATABASE", tmp_path / "absent.sqlite")
    with pytest.raises(ap.UnresolvedWarningArea):
        ap._parse_cap_document(alert(code("EMMA_ID|BE001")), 50, 5.5)
    assert not wr._DATABASE.exists()
    for payload in (None, {}, {"type": "Polygon", "coordinates": []}, {"type": "Point", "coordinates": [0, 0]}):
        monkeypatch.setattr(ap, "geocode_geometry", lambda *_: payload)
        with pytest.raises(ap.UnresolvedWarningArea):
            ap._parse_cap_document(alert(code("EMMA_ID|BE001")), 50, 5.5)


async def test_real_executor_and_provider_uncertainty(hass, monkeypatch, installed_regions):
    main = threading.get_ident()
    sql = []
    original = wr._connect

    def traced():
        sql.append(threading.get_ident())
        return original()

    wr.geocode_geometry.cache_clear()
    monkeypatch.setattr(wr, "_connect", traced)
    loc = EffectiveLocation(46.11788, 16.780381002506267, None, "HR", "home", datetime.now(timezone.utc))
    feed = '<feed><entry><id>warning</id><instruction>Keep windows closed.</instruction>{}</entry></feed>'
    get = AsyncMock(side_effect=[feed.format(code(key)) for key in ("NUTS2|HR03", "NUTS3|HR063")])
    monkeypatch.setattr(ap, "_get_text", get)
    state = ap.AutoProviderState()
    first = await ap._fetch_meteoalarm_warnings(hass, None, loc, "HR", state)
    assert first.error == "unresolved_warning_areas" and not first.available and not first.warnings
    monkeypatch.setattr(providers, "auto_warning_data", lambda *_: first)
    outcome = providers._automatic_warning_assessment(hass, SimpleNamespace())
    assert outcome.provider_error == first.error
    assert outcome.provider_availability[first.safety_source_key] is False
    assert not outcome.warning_notices and outcome.nina_status != "danger"
    second = await ap._fetch_meteoalarm_warnings(hass, None, loc, "HR", state)
    assert second.available and not second.error and len(second.warnings) == 1
    assert get.await_count == 2 and sql and main not in sql
    wr.geocode_geometry.cache_clear()



def test_conflicting_or_dangling_mappings_cannot_be_imported():
    with closing(wr._connect()) as source, closing(sqlite3.connect(":memory:")) as test:
        source.backup(test)
        test.execute("PRAGMA foreign_keys=ON")
        for key, target in [
            ("NUTS2|BE34", "EMMA_ID|BE006"),
            ("EMMA_ID|BE001", "EMMA_ID|BE006"),
            ("NUTS2|AT11", "EMMA_ID|AT008"),
        ]:
            with pytest.raises(sqlite3.IntegrityError):
                test.execute("INSERT INTO alias VALUES (?,?)", (key, target))


async def test_area_warning_is_display_only_and_stable_in_recorder(recorder_mock, hass):
    import logging

    from homeassistant.components.recorder.db_schema import States, StatesMeta
    from homeassistant.helpers.entity_component import EntityComponent
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.components.recorder.common import async_recorder_block_till_done
    from sqlalchemy import func, select

    from custom_components.lueftungsberater import language_packs, safety_state
    from custom_components.lueftungsberater.api import _export_attributes
    from custom_components.lueftungsberater.const import DOMAIN
    from custom_components.lueftungsberater.coordinator import LueftungsberaterRoomCoordinator
    from custom_components.lueftungsberater.sensor import RoomAdvisorSensor
    from test_v0123_transport import measured

    language_packs._prepare("en")
    entry = MockConfigEntry(domain=DOMAIN, data={}, subentries_data=[
        {"subentry_type": "room", "title": "Room", "unique_id": None, "data": {}}])
    entry.add_to_hass(hass)
    room = next(iter(entry.subentries.values()))
    local = LueftungsberaterRoomCoordinator(hass, entry, room)
    advisor = RoomAdvisorSensor(entry, room, local)
    advisor.hass = hass
    entity_id = advisor.entity_id = "sensor.location_test"
    platform = EntityComponent(logging.getLogger(__name__), "sensor", hass)
    source = "auto_warning:50.0000:5.5000"
    try:
        local.data = measured()
        local._present(local.data, dt_util.utcnow())
        initial = advisor.native_value
        warnings = local.data.warnings
        warnings.safety_source_key = source
        warnings.provider_availability = {source: False}
        warnings.provider_error = "unresolved_warning_areas"
        assert safety_state._warning_provider_availability(
            hass, entry, warnings, {"source_key": source}
        ) == ("unknown", source)
        await platform.async_add_entities([advisor])
        for _ in range(25):
            advisor._handle_coordinator_update()
            await hass.async_block_till_done()
            attrs = advisor.extra_state_attributes
            assert attrs["warning_notices"] == [{
                "provider": "meteoalarm_auto", "area_verified": False,
                "safety_impact": "uncertain", "hard_lock": False,
            }]
            assert _export_attributes(attrs, "°C", remote_export=True)["warning_notices"] == attrs["warning_notices"]
            assert not warnings.warning_notices and not warnings.official_close_instruction
            assert advisor.native_value == initial
        await async_recorder_block_till_done(hass)

        def count():
            query = select(func.count()).select_from(States).join(
                StatesMeta, States.metadata_id == StatesMeta.metadata_id
            ).where(StatesMeta.entity_id == entity_id)
            with recorder_mock.get_session() as session:
                return session.scalar(query)

        assert await recorder_mock.async_add_executor_job(count) == 1
        warnings.provider_error = "meteoalarm_auto:unresolved_warning_areas;be_alert_auto:unavailable"
        warnings.warning_notices = [{"id": "confirmed", "hard_lock": True}]
        assert advisor.extra_state_attributes["warning_notices"] == [*warnings.warning_notices, *attrs["warning_notices"]]
        warnings.provider_error = None
        assert advisor.extra_state_attributes["warning_notices"] == warnings.warning_notices
    finally:
        await advisor.async_remove()
        await local.async_shutdown()


def test_country_registry_without_any_optional_database(monkeypatch):
    monkeypatch.setattr(wr, "_DATABASE", None)
    countries = rows(AUDIT / "countries.csv")
    assert len(countries) == 40
    assert {r["country"] for r in countries} == set(ap._METEOALARM_COUNTRIES) | {"DE", "US"}
    for row in countries:
        assert wr.coordinate_country(float(row["probe_lat"]), float(row["probe_lon"])) == row["country"]
