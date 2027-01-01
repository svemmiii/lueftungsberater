"""Wind evidence and the scope of civilian withdrawals."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers, providers, safety_state, warning_language
from custom_components.lueftungsberater.const import CONF_WARNING_SOURCE
from test_warning_actions import DOMAIN, manual, warning


@pytest.mark.parametrize("lead", [0, 5])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("automatic", [True, False])
def test_open_limit_and_other_wind(monkeypatch, freezer, lead, reverse, automatic):
    now = dt_util.utcnow()

    def gust(identifier, speed, minutes, lifetime):
        block = {
            "headline": "Orkanböen", "event": "Wind",
            "effective": now.isoformat(),
            "onset": (now + timedelta(minutes=minutes)).isoformat(),
            "expires": (now + timedelta(minutes=lifetime)).isoformat(),
            "parameter": [{"valueName": "gusts", "value": speed + " [km/h]"}],
        }
        return replace(warning(now, [block]), warning_id=identifier,
                       category="weather", provider_domain="nina_auto_dwd")

    records = [gust("dwd.a", ">120", lead, 42), gust("dwd.b", "110", 0, 90)]
    if reverse:
        records.reverse()
    if automatic:
        feed = auto_providers.AutoWarningData("nina_auto", now, True, "DE", warnings=records, safety_source_key="local")
        monkeypatch.setattr(providers, "auto_warning_data", lambda *_: feed)
        result = providers.warning_assessment(SimpleNamespace(), SimpleNamespace(data={}))
    else:
        result = providers.WarningAssessment()
        for item in records:
            providers._apply_manual_official_notice(result, item, entity_id=item.warning_id)
        assert result.source_weather_entity == "dwd.a"
    assert result.weather_hard_lock and result.weather_reason_args["gust_kmh"] is None
    assert ">120" in result.weather_reason_args["gust_text"]
    parts = {item["id"]: item for item in result.warning_observations}
    assert parts["dwd.a"]["notice"]["gust_min_kmh"] == 120
    assert parts["dwd.a"]["notice"]["gust_max_kmh"] is None
    assert parts["dwd.a"]["reason_key"] == ("official_wind_prelock" if lead else "official_wind_lock")
    assert parts["dwd.b"]["reason_key"] == "official_wind_lock"
    assert parts["dwd.b"]["reason_args"]["gust_kmh"] == 110
    for name, lifetime in (("dwd.a", 42), ("dwd.b", 90)):
        assert dt_util.parse_datetime(parts[name]["expires"]) == now + timedelta(minutes=lifetime)


@pytest.mark.parametrize("sender", ["DWD  Süd", "alarm&copy@warnung.test", "nord&amp;west"])
@pytest.mark.parametrize("reverse", [False, True])
def test_wind_evidence_uses_original_sender(monkeypatch, freezer, sender, reverse):
    now = dt_util.utcnow()

    def gust(source, value, minutes):
        block = {
            "event": "Orkanböen", "headline": "Amtliche Warnung vor Orkanböen",
            "effective": now.isoformat(), "onset": now.isoformat(),
            "expires": (now + timedelta(minutes=minutes)).isoformat(),
            "parameter": [{"valueName": "gusts", "value": value + " [km/h]"}],
        }
        return replace(warning(now, [block], sender=source), warning_id="dwd.a",
                       category="weather", provider_domain="nina_auto_dwd")

    display = warning_language.plain_text(sender)
    assert sender != display
    records = [gust(sender, ">120", 45), gust(display, "110", 90)]
    if reverse:
        records.reverse()
    feed = auto_providers.AutoWarningData("nina_auto", now, True, "DE", warnings=records, safety_source_key="local")
    monkeypatch.setattr(providers, "auto_warning_data", lambda *_: feed)
    result = providers.warning_assessment(SimpleNamespace(), SimpleNamespace(data={}))
    assert result.weather_hard_lock
    parts = {item["cap"].split("\x1f", 1)[0]: item for item in result.warning_observations}
    assert set(parts) == {sender, display}
    assert parts[sender]["notice"]["gust_min_kmh"] == 120
    assert parts[sender]["notice"]["gust_max_kmh"] is None
    assert parts[sender]["reason_args"] == result.weather_reason_args
    assert parts[display]["reason_args"]["gust_kmh"] == 110
    assert parts[display]["reason_args"]["gust_text"] == "110 [km/h]"
    assert parts[sender]["reason_args"]["gust_text"] == ">120 [km/h]"
    for source, minutes in ((sender, 45), (display, 90)):
        assert dt_util.parse_datetime(parts[source]["expires"]) == now + timedelta(minutes=minutes)



@pytest.mark.parametrize("text,retain", [
    ("Ausgenommen sind die Gebäude östlich der Straßensperrung.", True),
    ("Ausgenommen ist der Ortsteil Süd, wo eine Umleitung eingerichtet wurde.", True),
    ("Ausgenommen von der Straßensperrung sind Einsatzfahrzeuge.", False),
    ("Alle Bewohner sind außer Gefahr.", False),
    ("Bitte beachten Sie das Parkverbot. Es bleibt bis 18 Uhr bestehen.", False),
    ("Folgendes ist zu beachten. Im Süden gilt sie weiterhin.", True),
])
@pytest.mark.parametrize("structured", [False, True])
def test_exception_target(text, retain, structured):
    now = dt_util.utcnow()
    block = {"headline": "Entwarnung", "description": "Die Warnung wurde aufgehoben. " + text}
    if structured:
        block["responseType"] = ["AllClear"]
    rec = warning(now, [block], update=True)
    data = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[rec])
    assert bool(safety_state._nina_cancellations(data, now)) is not retain
    result = manual(rec, block)
    assert not result.official_close_instruction
    assert (result.warning_notice_kind == "all_clear") is not retain


@pytest.mark.parametrize("text,active", [
    ("Die Empfehlung, Fenster geschlossen zu halten, besteht weiterhin, aber die Aufforderung, im Haus zu bleiben, wurde aufgehoben.", True),
    ("Die Empfehlung, Fenster geschlossen zu halten, solange Rauch zu sehen ist, wurde aufgehoben.", False),
    ("Die Empfehlung, Fenster geschlossen zu halten, wird aufgehoben, aber erst morgen.", True),
    ("Die Empfehlung, Fenster geschlossen zu halten, wurde aufgehoben. Sie tritt ab sofort wieder in Kraft.", True),
    ("The advice to keep windows closed while the fire is burning has been lifted.", False),
    ("The advice to keep windows closed still applies, while the evacuation order has been lifted.", True),
])
def test_independent_orders(text, active):
    assert warning_language.has_foreign_close_order(text, include_german=True) is active


async def test_live_headline_survives_detail_outage(monkeypatch, freezer):
    now = dt_util.utcnow()
    entity = "binary_sensor.nina"
    owner = SimpleNamespace(entry_id="home", data={CONF_WARNING_SOURCE: "local"})
    slot = SimpleNamespace(state="on", attributes={"id": "dwd.a"})
    details = dict(id="dwd.a", headline="Sturmböen über 100 km/h", description="Böen 110 km/h erwartet.",
                   sender="control", sent=now.isoformat(), expires=(now + timedelta(hours=2)).isoformat())
    service = AsyncMock(return_value={entity: details})
    hass = SimpleNamespace(
        data={}, states={entity: slot},
        services=SimpleNamespace(has_service=lambda *_: True, async_call=service),
        config_entries=SimpleNamespace(async_get_entry=lambda _: SimpleNamespace(domain="nina", entry_id="local")),
    )
    disk = {}
    storage = SimpleNamespace(async_load=AsyncMock(side_effect=lambda: deepcopy(disk)),
                              async_save=AsyncMock(side_effect=lambda data: disk.update(deepcopy(data))))
    monkeypatch.setattr(safety_state, "_store", lambda *_: storage)
    monkeypatch.setattr(safety_state, "_entry_entity_ids", lambda *_: [entity])
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: [entity])
    for minute in (0, 5, 20, 21, 59, 60, 79, 80):
        freezer.move_to(now + timedelta(minutes=minute))
        if minute == 5:
            service.side_effect = RuntimeError("offline")
            slot.attributes["headline"] = details["headline"]
        if minute == 21:
            slot.state = "unavailable"
        if minute == 60:
            hass.data.clear()
        await providers.async_refresh_nina_details(hass, owner)
        result = providers.warning_assessment(hass, owner)
        await safety_state.async_apply_persistent_safety_state(hass, owner, providers.WeatherAssessment(), result)
        assert result.weather_hard_lock is (minute < 80)
        if 5 <= minute < 80:
            saved, = disk["channels"]["warning"]["warning_records"]
            assert saved["reason_args"] == result.weather_reason_args
            assert saved["reason_args"]["gust_text"] == "über 100 km/h"
            assert saved["notice"]["description"] == ""
            last = now + timedelta(minutes=min(minute, 20))
            assert dt_util.parse_datetime(saved["last_confirmed_at"]) == last
            assert result.next_transition_at == last + timedelta(hours=1)
