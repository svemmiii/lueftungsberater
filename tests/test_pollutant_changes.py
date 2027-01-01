"""Kombinierte Zustandsänderungen über Raumkoordinator und Fenstertracker."""

from datetime import timedelta

from homeassistant.util import dt as dt_util
import pytest
from custom_components.lueftungsberater import providers
from test_v0130_corrections import Lab


def write(hass, sensor, value, unit="µg/m³"):
    hass.states.async_set("sensor." + sensor, str(value), {"unit_of_measurement": unit})


@pytest.mark.parametrize(
    "kind,limit,ppm",
    [
        ("wind_speed", 50, 1400),
        ("wind_speed", 75, 1800),
        ("wind_gust", 65, 1400),
        ("wind_gust", 90, 1800),
    ],
)
@pytest.mark.parametrize(
    "profile",
    [
        "ausfall",
        "start",
        "tausch",
        "ohne",
        "zweiter_wind",
        "weiter_stark",
        "tausch_stark",
        "tausch_zweiter",
    ],
)
async def test_wind_beleg(hass, monkeypatch, freezer, kind, limit, ppm, profile):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=17, rh=65)
    try:

        def wind(speed):
            w = providers.WeatherAssessment(
                temperature=17,
                humidity=65,
                source_wind="auto",
                source_gust="auto",
                wind_speed_kmh=speed if kind == "wind_speed" else 0,
                wind_gust_kmh=speed if kind == "wind_gust" else 0,
            )
            providers._apply_live_weather_safety(w, "sunny", condition_source="auto")
            w.measurement_sources[kind] = {
                "provider": "dwd_station",
                "station_id": "A",
                "observation_at": dt_util.utcnow().isoformat(),
            }
            lab.ext.data.weather = w

        lab.room.data.update(indoor_pm10="sensor.pm10", indoor_pm25="sensor.pm25")
        tausch = profile.startswith("tausch")
        zwei = profile in ("zweiter_wind", "tausch_zweiter")
        stark = profile in ("weiter_stark", "tausch_stark")
        write(
            hass, "pm10", 12 if tausch else ("unavailable" if profile == "start" else 5)
        )
        write(hass, "pm25", 10 if tausch else "unavailable")
        wind(limit)
        assert not (await lab.tick(ppm))[-1]
        wind(limit if stark else limit - 0.1)
        assert not (await lab.tick(ppm))[-1]
        field = kind + "_kmh"
        if not stark:
            assert lab.c.data.values.get("_confirming") == field
        old = lab.c.data.evidence[field]
        prev = lab.c.data.inputs.indoor_air_quality_pollutant
        prev_quality = lab.c.data.inputs.indoor_air_quality
        freezer.tick(timedelta(seconds=10))
        if profile in ("ausfall", "weiter_stark", "zweiter_wind"):
            write(hass, "pm10", "unavailable")
        if profile == "start":
            write(hass, "pm10", 5)
        if tausch:
            write(hass, "pm25", 3)
        if zwei:
            wind(limit - 0.1)
        await hass.async_block_till_done()
        lab.c._handle_tracker_change()
        d = lab.c.data
        assert (old == d.evidence[field]) is (not zwei)
        if tausch:
            assert (prev_quality, d.inputs.indoor_air_quality) == ("good", "good")
            assert (prev, d.inputs.indoor_air_quality_pollutant) == ("pm2_5", "pm10")
        assert lab.b.is_on is zwei, (
            f"{profile} {kind} {limit} {prev} -> {d.inputs.indoor_air_quality_pollutant}, "
            f"{d.inputs.indoor_air_quality}, {d.result.active_reasons}, "
            f"{d.result.recommendation_key}, confirming={d.values.get('_confirming')}"
        )
    finally:
        await lab.close()


def clean_air(lab):
    lab.ext.data.weather = providers.WeatherAssessment(
        temperature=20,
        humidity=50,
        air_quality_index="very_good",
        air_quality_pollutant="pm10",
        air_quality_value=4,
        air_quality_unit="µg/m³",
        air_quality_values={"pm10": 4, "pm2_5": 2, "no2": 2, "voc": 65},
    )


@pytest.mark.parametrize(
    "kind,initial", [("pm10", 75), ("pm25", 40), ("no2", 70), ("voc", 3500)]
)
@pytest.mark.parametrize(
    "profile",
    ["direkt", "erneut", "reload", "lang", "erholt", "stabil", "erneut_stabil"],
)
async def test_ausfall(hass, monkeypatch, freezer, kind, initial, profile):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        clean_air(lab)
        lab.room.data["indoor_" + kind] = "sensor.stoff"
        write(hass, "stoff", initial)
        assert (await lab.tick(750))[-1]
        assert (await lab.tick(750, 1, True))[-1]
        freezer.tick(timedelta(seconds=90))
        write(
            hass,
            "stoff",
            {"stabil": initial, "erneut_stabil": initial, "erholt": 3}.get(
                profile, "unavailable"
            ),
        )
        first = await lab.tick(750, 0)
        if profile == "reload":
            await lab.reload(3)
            after_reload = await lab.tick(750, 0)
        short = profile in ("direkt", "erneut", "reload", "erneut_stabil")
        line = (
            after_reload
            if profile == "reload"
            else first
            if profile == "direkt"
            else await lab.tick(750, 4 if short else 215)
        )
        successful = lab.tracker.session_successful
        close = await lab.tick(
            750, 5 if profile == "direkt" else 2 if profile == "reload" else 1, False
        )
        assert lab.tracker.last_session_was_aborted is short
        if short:
            assert not lab.tracker.last_confirmed_airing
            assert close[0] != "green", (kind, profile, first[:2], line[:2], close[:2])
        else:
            assert lab.tracker.last_confirmed_airing
            assert (successful, bool(lab.tracker.last_successful_airing)) == (
                profile == "erholt",
            ) * 2, (
                kind,
                profile,
                line,
                close,
                lab.c.data.values["indoor_air_quality"],
                successful,
            )
    finally:
        await lab.close()
