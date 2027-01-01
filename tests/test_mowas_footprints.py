"""Auftrag und Format über den automatischen Warnpfad, rein synthetisch und offline."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from homeassistant.util import dt as dt_util
from custom_components.lueftungsberater import auto_providers as auto, providers
from custom_components.lueftungsberater.location import EffectiveLocation

POLYGON = {
    "type": "Polygon",
    "coordinates": [[[6, 50], [8, 50], [8, 52], [6, 52], [6, 50]]],
}
ORDER = {
    "de": "Schließen Sie alle Fenster und Türen.",
    "en": "Close all windows and doors.",
}
CODES = "BBK-ISC-025 BBK-ISC-026"


@pytest.mark.parametrize("standort", ["innen", "aussen", "polygon"])
@pytest.mark.parametrize("sprachen", [["de"], ["en"], ["de", "en"], ["en", "de"]])
@pytest.mark.parametrize(
    "form",
    [
        "normal",
        "leerzeichen",
        "abstand",
        "reihenfolge",
        "freitext",
        "neutral",
        "nur_metadaten",
    ],
)
async def test_auftrag(hass, monkeypatch, standort, sprachen, form):
    now = dt_util.utcnow()
    lat = 53 if standort == "aussen" else 51
    point = EffectiveLocation(lat, 7, 30, "DE", "home", now)
    entry = SimpleNamespace(
        entry_id="lab", data={"warning_source_mode": "auto"}, title="Prüfung"
    )
    state = auto._state(hass, entry)

    def block(lang):
        area = {"areaDesc": "Testgebiet"}
        if standort == "polygon":
            area["polygon"] = ["50,6 52,6 52,8 50,8 50,6"]
        data = dict(
            language=lang,
            event="Rauch" if lang == "de" else "Smoke",
            urgency="Immediate",
            severity="Severe",
            certainty="Observed",
            category=["Safety"],
            area=[area],
        )
        if form == "freitext":
            data["instruction"] = ORDER[lang]
        else:
            codes = CODES
            if lang == "en":
                if form == "leerzeichen":
                    codes += " "
                if form == "abstand":
                    codes = codes.replace(" ", "  ")
                if form == "reihenfolge":
                    codes = " ".join(reversed(codes.split()))
            if form == "neutral":
                codes = "BBK-ISC-012"
            if form == "nur_metadaten":
                codes = "shortCode:BBK-ISC-025"
            data["parameter"] = [{"valueName": "instructionCode", "value": codes}]
        return data

    msg = dict(
        identifier="mow.test",
        sender="demo",
        sent=(now - timedelta(seconds=5)).isoformat(),
        status="Actual",
        msgType="Alert",
        scope="Public",
        info=[block(l) for l in sprachen],
    )

    async def get(_, url, **kw):
        if "/dashboard/" in url:
            return [
                {
                    "id": msg["identifier"],
                    "payload": {
                        "version": "1",
                        "data": {"valid": True, "provider": "mowas"},
                    },
                }
            ]
        return POLYGON if url.endswith(".geojson") else msg

    monkeypatch.setattr(
        auto, "_resolve_nina_region_arses", AsyncMock(return_value=["123456789000"])
    )
    monkeypatch.setattr(auto, "_get_json", get)
    assert auto._nina_contains(POLYGON, lat, 7) == (standort != "aussen")
    state.warning = await auto._fetch_nina_warnings(hass, None, point, state)
    assert state.warning.available
    decision = providers._automatic_warning_assessment(hass, entry)
    expected = standort != "aussen" and form not in ("neutral", "nur_metadaten")
    assert decision.official_close_instruction == expected, (
        form,
        sprachen,
        standort,
        decision.warning_ambiguous_clear,
    )
