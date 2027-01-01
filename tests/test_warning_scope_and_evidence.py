"""Scope changes in warning updates and the age of manual wind evidence."""

from copy import deepcopy
from datetime import timedelta
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers, providers, safety_state, warning_language
from custom_components.lueftungsberater.const import CONF_WARNING_SOURCE
from test_warning_actions import DOMAIN, manual, warning


@pytest.mark.parametrize("text,release", [
    *[(f"Die Warnung wurde für den Norden aufgehoben. Bitte beachten Sie den folgenden Hinweis{sep}"
       "Im Süden gilt sie weiterhin.", False) for sep in (". ", ": ", ".\n", ":\n", "\n")],
    ("Die Warnung wird mit Ausnahme des Ortsteils Süd ab sofort aufgehoben.", False),
    ("Mit Ausnahme von Süd wird die Warnung aufgehoben.", False),
    ("Die Warnung wird aufgehoben, aber erst morgen.", False),
    ("Die Warnung wird aufgehoben, jedoch erst nach weiteren Messungen.", False),
    ("Die Warnung ist aufgehoben. Beachten Sie die Umleitung. Sie bleibt bis 18 Uhr bestehen.", True),
    ("Die Warnung wurde aufgehoben. Hiervon ausgenommen ist der Süden.", False),
    ("Die Warnung wurde aufgehoben. Ausgenommen von der Straßensperrung sind Einsatzfahrzeuge.", True),
    ("Die Warnung ist aufgehoben. Bitte beachten Sie weiterhin die Straßensperrung. Sie bleibt bestehen.", True),
    ("The warning has been lifted. Except for emergency vehicles, the road remains closed.", True),
    ("The warning has been lifted in the north. Please check the boundaries. It remains in effect in the south.", False),
])
@pytest.mark.parametrize("structured", [False, True])
def test_scope_of_clear(text, release, structured):
    now = dt_util.utcnow()
    block = {"headline": "Entwarnung", "description": text}
    if structured:
        block["responseType"] = ["AllClear"]
    item = warning(now, [block], update=True)
    data = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[item])
    assert bool(safety_state._nina_cancellations(data, now)) is release
    for attrs in (block, {"info": [block]}):
        result = manual(item, attrs)
        assert not result.official_close_instruction
        assert (result.warning_notice_kind == "all_clear") is release


_ORDER = "Die Handlungsempfehlung, Fenster und Türen geschlossen zu halten, "
_LIST = _ORDER + "Lüftungsanlagen auszuschalten und im Haus zu bleiben, "


@pytest.mark.parametrize("text,active", [
    (_ORDER + "gilt nicht mehr nur nachts, sondern ab sofort rund um die Uhr.", True),
    (_ORDER + "gilt inzwischen nicht mehr nur nachts, sondern auch tagsüber.", True),
    (_ORDER + "gilt nicht mehr bis 18 Uhr, sondern bis 22 Uhr.", True),
    (_ORDER + "gilt nicht mehr.", False),
    (_ORDER + "wurde um 08:45 Uhr aufgehoben, tritt aber ab sofort wieder in Kraft.", True),
    (_ORDER + "wurde aufgehoben, tritt aber erst morgen wieder in Kraft.", False),
    (_ORDER + "bleibt bestehen, die Straßensperrung wurde aufgehoben.", True),
    (_LIST + "wurde aufgehoben.", False),
    (_LIST + "wurde aufgehoben. Öffnen Sie keine Fenster.", True),
    (_LIST + "wurde nicht aufgehoben.", True),
    ("The advice to close windows, shut doors and turn off ventilation has been lifted.", False),
    ("The advice to close windows, shut doors and turn off ventilation has not yet been lifted.", True),
])
@pytest.mark.parametrize("update", [False, True])
def test_scope_of_withdrawn_order(text, active, update):
    now = dt_util.utcnow()
    block = {"description": text, "language": "en" if text.startswith("The") else "de"}
    item = warning(now, [block], update=update)
    status, _, _ = warning_language.action_context(item, providers._evaluate_air_warning, now)
    assert (status == "danger") is active
    for attrs in (block, {"info": [block]}):
        assert manual(item, attrs).official_close_instruction is active


@pytest.mark.parametrize("proof", ["id", "unrelated", "new", "direct", "info"])
@pytest.mark.parametrize("expiry", [3200, 8100])
async def test_manual_wind_confirmation(monkeypatch, freezer, proof, expiry):
    start = dt_util.utcnow()
    slot = "binary_sensor.nina"
    details = {
        "id": "dwd.a", "headline": "Amtliche Warnung vor Sturmböen", "severity": "Severe",
        "description": "Böen 110 km/h erwartet.", "sent": start.isoformat(), "sender": "control",
        "expires": (start + timedelta(seconds=expiry)).isoformat(),
    }
    source = SimpleNamespace(domain="nina", entry_id="local")
    owner = SimpleNamespace(entry_id="home", data={CONF_WARNING_SOURCE: source.entry_id})
    state = SimpleNamespace(state="on", attributes={"id": details["id"]})
    service = AsyncMock(return_value={slot: details})
    hass = SimpleNamespace(
        data={}, states={slot: state},
        services=SimpleNamespace(has_service=lambda *_: True, async_call=service),
        config_entries=SimpleNamespace(async_get_entry=lambda _: source),
    )
    disk = {}
    store = SimpleNamespace(
        async_load=AsyncMock(side_effect=lambda: deepcopy(disk)),
        async_save=AsyncMock(side_effect=lambda data: disk.update(deepcopy(data))),
    )
    monkeypatch.setattr(safety_state, "_store", lambda *_: store)
    monkeypatch.setattr(safety_state, "_entry_entity_ids", lambda *_: [slot])
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: [slot])

    renewed = proof in {"new", "direct", "info"}
    stop = min(expiry, 3900 if renewed else 3600)
    for t in (0, 300, 600, stop - 2, stop - 1, stop, stop + 1):
        freezer.move_to(start + timedelta(seconds=t))
        if t > 300 or t == 300 and proof != "new":
            service.side_effect = RuntimeError("offline")
        attrs = {"id": details["id"]}
        if t == 300:
            if proof == "direct":
                attrs["description"] = details["description"]
            elif proof == "info":
                attrs["info"] = [dict(details)]
            elif proof == "unrelated":
                attrs["headline"] = "Sturmböen im Kreis 110"
        state.attributes = MappingProxyType(attrs)
        if t == stop - 1:
            hass.data.clear()
        await providers.async_refresh_nina_details(hass, owner)
        result = providers.warning_assessment(hass, owner)
        await safety_state.async_apply_persistent_safety_state(hass, owner, providers.WeatherAssessment(), result)
        assert result.weather_hard_lock is (t < stop)
        if t < stop:
            confirmed = 300 if renewed and t >= 300 else 0
            saved, = disk["channels"]["warning"]["warning_records"]
            assert dt_util.parse_datetime(saved["last_confirmed_at"]) == start + timedelta(seconds=confirmed)
            assert result.next_transition_at == start + timedelta(seconds=min(expiry, confirmed + 3600))

