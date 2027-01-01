"""Station provenance, warning revisions and independent observation evidence."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import auto_providers as ap
from custom_components.lueftungsberater import safety_state as safety
from custom_components.lueftungsberater.auto_polling import _merge_weather_fields
from custom_components.lueftungsberater.co2_hysteresis import Co2HysteresisState
from custom_components.lueftungsberater.const import DATA_AUTO_PROVIDER_CACHE, DOMAIN


@pytest.mark.parametrize("code", ("29", "30"))
@pytest.mark.parametrize("minutes", (-1, 0, 15))
def test_reserve_condition_requires_new_observation(code, minutes):
    now = dt_util.utcnow()

    def station(name, distance, when, condition):
        meta = {
            "provider": "dwd_station",
            "station_id": name,
            "distance_km": distance,
            "fetched_at": now.isoformat(),
            "observation_at": when.isoformat(),
        }
        return ap.AutoWeatherData(
            "dwd_station", now, condition=condition,
            measurement_sources={"condition": meta},
        )

    observed = now - timedelta(minutes=20)
    old = station("A", 1, observed, "sunny")
    new = station("B", 2, observed + timedelta(minutes=minutes), ap._dwd_current_condition(code))
    _merge_weather_fields(old, new, now)
    assert new.condition == ("hail" if minutes > 0 else "sunny")
    assert new.measurement_sources["condition"]["station_id"] == ("B" if minutes > 0 else "A")


def test_sensor_replacement_discards_trend_only():
    now = dt_util.utcnow()
    state = Co2HysteresisState(
        trend_anchor_ppm=1500, trend_anchor_at=now, trend_ppm_per_min=25,
        trend_positive_intervals=3, last_completed_at=now,
    )
    state.reset_trend()
    assert state.trend_anchor_ppm is state.trend_anchor_at is state.trend_ppm_per_min is None
    assert state.trend_positive_intervals == 0
    assert state.last_completed_at == now


@pytest.mark.parametrize("latitude,stale,removed", [
    (50.5001, True, True), (50.5001, False, False), (51.01, True, False)
])
async def test_restored_cap_revision(hass, monkeypatch, latitude, stale, removed):
    now = dt_util.utcnow()
    issued = now - timedelta(minutes=10)
    domain = "nina_auto_mowas"
    identity = (domain, "mow.test")
    record = {
        "id": identity[1], "source_key": f"auto_warning:50.5000:6.5000:{domain}",
        "cap": "control\x1f" + issued.isoformat(),
        "valid_until": (now + timedelta(minutes=30)).isoformat(),
        "last_confirmed_at": issued.isoformat(),
        "area": {"type": "Polygon", "coordinates": [
            [[6, 50], [6, 51], [7, 51], [7, 50], [6, 50]]
        ]},
    }
    mem = {"channels": {"warning": {"warning_records": [record]}}}
    monkeypatch.setattr(safety, "_async_state", AsyncMock(return_value=mem))
    provider = ap.AutoProviderState()
    provider.warning = SimpleNamespace(available=True, warnings=[], source_availability={domain: True})
    incoming = SimpleNamespace(sender="control", issued_at=issued + timedelta(minutes=-1 if stale else 1))
    provider.nina_latest[identity] = "key", incoming
    hass.data.setdefault(DOMAIN, {})[DATA_AUTO_PROVIDER_CACHE] = {"test": provider}
    position = SimpleNamespace(latitude=latitude, longitude=6.5, available=True)
    await safety.async_check_nina_revisions(hass, SimpleNamespace(entry_id="test"), position)
    assert (identity in provider.nina_unresolved) is removed
    assert provider.warning.available is not removed
    assert record["valid_until"] == (now + timedelta(minutes=30)).isoformat()

