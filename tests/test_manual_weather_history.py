"""Access checks and binding cutoffs during manual weather fallback."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.lueftungsberater import api, outside
from custom_components.lueftungsberater.history_bindings import bindings
from custom_components.lueftungsberater.providers import WeatherAssessment

from test_startup_sources import _room_entry


@pytest.mark.parametrize("access", ["allowed", "denied", "excluded", "removed"])
@pytest.mark.parametrize(
    ("key", "field"), [("temp_out", "outdoor_temperature"), ("humidity_out", "outdoor_humidity")]
)
async def test_manual_weather_history_permissions(hass, monkeypatch, access, key, field):
    weather, local = "weather.fixture", "sensor.local"
    entry = _room_entry(hass, {
        "weather_entity": weather,
        "manual_outdoor": {} if access == "removed" else {field: local},
    })
    room = next(iter(entry.subentries.values()))
    entity = "sensor.advisor"
    hass.states.async_set(entity, "unknown", {"_local_history": {key: "sensor.unrelated"}})
    hass.states.async_set(local, "unavailable")
    current = WeatherAssessment(
        temperature=19, humidity=57, source_temperature=weather, source_humidity=weather,
    )
    coord = SimpleNamespace(data=SimpleNamespace(weather=current))
    monkeypatch.setattr(outside, "get_outside_coordinator", lambda *_: coord)
    monkeypatch.setattr(api, "_resolve_history_room", lambda *_: (entry, room))
    monkeypatch.setattr(api, "get_room_coordinator", lambda *_: None)
    monkeypatch.setattr(
        api, "_recording_status",
        lambda _, source: ("excluded" if access == "excluded" else "direct") if source == local else None,
    )
    connection = Mock()
    connection.user.permissions.check_entity.side_effect = (
        lambda source, policy: source != local or access != "denied"
    )
    try:
        cutoff = 1780000000000
        bindings(hass, entry).rows[f"/{key}"] = {"source": local, "since": cutoff}
        api.websocket_history_metrics(hass, connection, {"entity": entity, "id": 8})
        metrics = connection.send_result.call_args.args[1]
        metric = next(m for m in metrics if m["key"] == key)
        assert metric["source"] == weather
        if access == "allowed":
            assert metric["history_source"] == local
            assert metric["history_from"] == cutoff
        else:
            assert "history_source" not in metric
            assert "history_from" not in metric
        assert "sensor.unrelated" not in str(metrics)
    finally:
        await entry._async_process_on_unload(hass)
