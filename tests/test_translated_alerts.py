"""GeoJSON location against translated MoWaS instructions."""

from datetime import timedelta
from unittest.mock import AsyncMock
from types import SimpleNamespace
import pytest
from homeassistant.util import dt as dt_util
from custom_components.lueftungsberater import auto_providers as ap, providers as pr
from custom_components.lueftungsberater.location import EffectiveLocation

POLYGON = {
    "type": "Polygon",
    "coordinates": [[[6, 50], [8, 50], [8, 52], [6, 52], [6, 50]]],
}
LANGUAGES = ["de", "de-LS", "en", "ar", "es", "fr", "pl", "ru", "tr"]


@pytest.mark.parametrize("code", ["025", "026", "027", "087", "151", "012"])
@pytest.mark.parametrize("n", [1, 2, 9])
@pytest.mark.parametrize("mode", ["same", "outside", "typed", "part"])
async def test_location(hass, monkeypatch, code, n, mode):
    now = dt_util.utcnow()
    lat = 53 if mode == "outside" else 51
    lon = 7
    coord = EffectiveLocation(lat, lon, 50, "DE", "home", now)
    entry = SimpleNamespace(
        entry_id="site", data={"warning_source_mode": "auto"}, title="Prüfung"
    )
    state = ap._state(hass, entry)

    def block(i):
        local = "50,6 52,6 52,8 50,8 50,6"
        other = "53,8 54,8 54,9 53,9 53,8"
        area = {"areaDesc": "Testgebiet", "polygon": [], "circle": [], "geocode": []}
        if mode == "typed":
            area["polygon"] = [local]
        # Negativkontrolle. Nur der eindeutig andere Teilraum hat den Schließcode.
        if mode == "part":
            area["polygon"] = [other if i == 0 else local]
        action = code if mode != "part" or i == 0 else "012"
        return dict(
            language=LANGUAGES[i],
            event="Hinweis",
            urgency="Immediate",
            severity="Severe",
            category=["Safety"],
            certainty="Observed",
            area=[area],
            parameter=[{"valueName": "instructionCode", "value": "BBK-ISC-" + action}],
        )

    msg = dict(
        identifier="mow.test",
        sender="demo",
        sent=(now - timedelta(seconds=5)).isoformat(),
        status="Actual",
        msgType="Alert",
        scope="Public",
        info=[block(i) for i in range(n)],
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
        ap, "_resolve_nina_region_arses", AsyncMock(return_value=["123456789000"])
    )
    monkeypatch.setattr(ap, "_get_json", get)
    assert ap._nina_contains(POLYGON, lat, lon) == (mode != "outside")
    state.warning = await ap._fetch_nina_warnings(hass, None, coord, state)
    assert state.warning.available
    a = pr._automatic_warning_assessment(hass, entry)
    assert a.official_close_instruction == (mode in ("same", "typed") and code != "012")
