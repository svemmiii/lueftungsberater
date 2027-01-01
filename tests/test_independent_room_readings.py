"""An unrelated report cannot establish recovery or satisfy a pending reversal."""

from datetime import timedelta

from homeassistant.util import dt as dt_util
import pytest

from custom_components.lueftungsberater import providers
from test_pollutant_changes import write
from test_v0130_corrections import Lab


@pytest.mark.parametrize("kind,limit", [("wind_speed", 50), ("wind_gust", 65)])
async def test_high_band_is_not_wind_evidence(hass, monkeypatch, freezer, kind, limit):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=17)

    def weather(speed):
        report = providers.WeatherAssessment(
            temperature=17,
            humidity=65,
            source_wind="auto",
            source_gust="auto",
            wind_speed_kmh=speed if kind == "wind_speed" else 0,
            wind_gust_kmh=speed if kind == "wind_gust" else 0,
        )
        providers._apply_live_weather_safety(report, "sunny", condition_source="auto")
        report.measurement_sources[kind] = {
            "provider": "dwd_station",
            "station_id": "A",
            "observation_at": dt_util.utcnow().isoformat(),
        }
        lab.ext.data.weather = report

    try:
        weather(limit)
        assert not (await lab.tick(1400))[-1]
        assert not (await lab.tick(1399, 10))[-1]
        weather(limit - 0.1)
        assert not (await lab.tick(1399, 10))[-1]
        assert lab.c.data.values["_confirming"] == kind + "_kmh"
        assert not (await lab.tick(1400, 10))[-1]
        assert lab.c.data.inputs.co2_high_band
        weather(limit - 0.1)
        assert (await lab.tick(1400, 10))[-1]
    finally:
        await lab.close()


@pytest.mark.parametrize("change", ["switch", "loss", "concurrent"])
async def test_air_display_change_is_not_co2_evidence(
    hass, monkeypatch, freezer, change
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    try:
        lab.room.data.update(indoor_pm10="sensor.pm10", indoor_pm25="sensor.pm25")
        write(hass, "pm10", 12)
        write(hass, "pm25", 10)
        assert (await lab.tick(1700))[-1]
        if change == "concurrent":
            write(hass, "pm25", 3)
        assert (await lab.tick(1699))[-1]
        before = lab.c.data.evidence["co2"]
        freezer.tick(timedelta(seconds=4))
        write(hass, "pm25", "unavailable" if change == "loss" else 3)
        await hass.async_block_till_done()
        lab.c._handle_tracker_change()
        assert lab.c.data.inputs.indoor_air_quality_pollutant == "pm10"
        assert before == lab.c.data.evidence["co2"]
        assert lab.b.is_on and lab.c.data.values["_confirming"] == "co2"
        assert not (await lab.tick(1699))[-1]
    finally:
        await lab.close()


@pytest.mark.parametrize("kind,level", [("pm10", 75), ("no2", 70), ("voc", 3500)])
@pytest.mark.parametrize("recover,high", [(True, True), (False, True), (False, False)])
@pytest.mark.parametrize("seconds", [125, 305])
async def test_each_trigger_needs_recovery(
    hass, monkeypatch, freezer, kind, level, recover, high, seconds
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        lab.ext.data.weather = providers.WeatherAssessment(
            temperature=20,
            humidity=50,
            air_quality_index="very_good",
            air_quality_pollutant="pm10",
            air_quality_value=4,
            air_quality_unit="µg/m³",
            air_quality_values={"pm10": 4, "pm2_5": 2, "no2": 2, "voc": 65},
        )
        lab.room.data.update(indoor_pm25="sensor.pm25")
        lab.room.data["indoor_" + kind] = "sensor." + kind
        write(hass, "pm25", 40)
        write(hass, kind, level if high else 3)
        assert (await lab.tick(750))[-1]
        assert (await lab.tick(750, 1, True))[-1]
        assert lab.c.data.values["indoor_air_quality_pollutant"] == "pm2_5"
        assert (kind in lab.c._color_guard.pollutants) == high
        freezer.tick(timedelta(seconds=60))
        write(hass, kind, "unavailable")
        await lab.tick(750, 0)
        await lab.reload(3)
        await lab.tick(750, 0)
        freezer.tick(timedelta(seconds=27))
        if recover:
            write(hass, kind, 3)
        write(hass, "pm25", 3)
        await lab.tick(750, 0)
        before = await lab.tick(750, seconds - 90)
        success = lab.tracker.session_successful
        after = await lab.tick(750, 1, False)
        eligible = recover or not high
        if seconds < 300:
            assert lab.tracker.last_session_was_aborted
            if not eligible:
                assert before[0] != "green"
            assert (after[0] == "green") == eligible
        expected = seconds >= 300 and eligible
        assert success == expected
        assert bool(lab.tracker.last_successful_airing) == expected
    finally:
        await lab.close()
