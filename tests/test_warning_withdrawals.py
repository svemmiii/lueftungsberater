"""Location, validity of quoted orders and manual NINA wind transitions."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers, providers, safety_state, warning_language
from custom_components.lueftungsberater.const import CONF_WARNING_SOURCE
from test_warning_actions import DOMAIN, manual, warning


@pytest.mark.parametrize("text,active", [
    ("Die Aufforderung, Fenster geschlossen zu halten, wurde inzwischen aufgehoben.", False),
    ("Die Handlungsempfehlung, Fenster geschlossen zu halten, wurde zwischenzeitlich aufgehoben.", False),
    ("Die Warnung, Fenster geschlossen zu halten, wurde um 08:45 Uhr aufgehoben.", False),
    ("Die Anweisung, Fenster geschlossen zu halten, wurde um 08.45 Uhr nicht aufgehoben.", True),
    ("Die Aufforderung, Fenster geschlossen zu halten, kann erst morgen aufgehoben werden. "
     "Bitte beachten Sie diese Anweisung weiterhin.", True),
    ("Die Warnung, Fenster geschlossen zu halten, kann erst später aufgehoben werden.", True),
    ("Die Aufforderung, Fenster geschlossen zu halten, bleibt bestehen, die Sperrung wurde aufgehoben.", True),
    ("The advice to keep windows closed has now been lifted.", False),
    ("The advice to keep windows closed has not been lifted.", True),
    ("The advice not to keep windows closed has not been lifted.", False),
    ("The advice to keep windows closed will be lifted tomorrow.", True),
])
@pytest.mark.parametrize("update", [False, True])
def test_embedded_order(text, active, update):
    now = dt_util.utcnow()
    block = {"description": text, "language": "en" if text.startswith("The") else "de"}
    message = warning(now, [block], update=update)
    status, _, _ = warning_language.action_context(message, providers._evaluate_air_warning, now)
    assert (status == "danger") is active
    for data in (block, {"info": [block]}):
        assert manual(message, data).official_close_instruction is active


@pytest.mark.parametrize("de,en,release", [
    ("Die Warnung wird ab sofort aufgehoben, mit Ausnahme des Ortsteils Süd.",
     "The warning has been lifted.", False),
    ("Die Warnung wird ab sofort aufgehoben. Ausgenommen sind die Ortsteile Nord und Süd.",
     "The warning has been lifted.", False),
    ("Die Warnung wird ab sofort aufgehoben.",
     "The warning is no longer in force in the north. It remains in effect in the south.", False),
    ("Die Warnung wird ab sofort aufgehoben.",
     "The warning has been lifted, except for the south.", False),
    ("Die Warnung ist aufgehoben. Bitte beachten Sie die Straßensperrung. Sie bleibt bestehen.",
     "The warning has been lifted. Please observe the road closure. It remains in effect.", True),
    ("Die Warnung wird ab sofort aufgehoben.", "The warning has been lifted.", True),
])
@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("response", ["AllClear", ""])
def test_scope_in_both_languages(de, en, release, reverse, response):
    now = dt_util.utcnow()
    blocks = [
        dict(language="de", headline="Entwarnung", description=de, responseType=response),
        dict(language="en", headline="All-clear", description=en, responseType=response),
    ]
    if reverse:
        blocks.reverse()
    item = warning(now, blocks, update=True)
    data = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=[item])
    assert bool(safety_state._nina_cancellations(data, now)) is release
    assessment = manual(item, {"info": blocks})
    assert (assessment.warning_notice_kind == "all_clear") is release
    assert not assessment.official_close_instruction


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("gust", [89, 110])
async def test_manual_wind_gap(monkeypatch, freezer, restart, gust):
    start = dt_util.utcnow()
    end = start + timedelta(seconds=320)
    slot = "binary_sensor.nina"
    states = {slot: SimpleNamespace(state="on", attributes={"id": "dwd.a"})}
    source = SimpleNamespace(domain="nina", entry_id="local")
    entry = SimpleNamespace(entry_id="home", data={CONF_WARNING_SOURCE: source.entry_id})
    service = AsyncMock(return_value={slot: {
        "id": "dwd.a", "headline": "Amtliche Warnung vor Windböen", "severity": "Severe",
        "description": f"Böen {gust} km/h erwartet.", "expires": end.isoformat(),
        "sent": start.isoformat(), "sender": "control",
    }})
    hass = SimpleNamespace(
        data={}, states=states,
        services=SimpleNamespace(has_service=lambda *_: True, async_call=service),
        config_entries=SimpleNamespace(async_get_entry=lambda _: source),
    )
    disk = {}
    store = SimpleNamespace(
        async_load=AsyncMock(side_effect=lambda: deepcopy(disk)),
        async_save=AsyncMock(side_effect=lambda state: disk.update(deepcopy(state))),
    )
    monkeypatch.setattr(safety_state, "_store", lambda *_: store)
    monkeypatch.setattr(safety_state, "_entry_entity_ids", lambda *_: [slot])
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: [slot])

    for second in (0, 240, 241, 319, 320, 321):
        freezer.move_to(start + timedelta(seconds=second))
        if second == 240:
            states[slot] = SimpleNamespace(state="on", attributes={"id": "mow.b"})
            service.side_effect = RuntimeError("offline")
        if restart and second == 319:
            hass.data.clear()
        if second in (0, 241):
            await providers.async_refresh_nina_details(hass, entry)
        result = providers.warning_assessment(hass, entry)
        await safety_state.async_apply_persistent_safety_state(
            hass, entry, providers.WeatherAssessment(), result
        )
        assert not result.official_close_instruction
        assert result.weather_hard_lock is (gust == 110 and second < 320)
        if result.weather_hard_lock:
            assert result.warning_ids == {"dwd.a"}
            assert result.next_transition_at == end
