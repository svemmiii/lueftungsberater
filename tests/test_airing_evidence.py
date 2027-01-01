"""Measurement evidence, pollutant isolation and completion of an airing session."""

from datetime import timedelta
from types import SimpleNamespace
import pytest
from homeassistant.util import dt as dt_util
from custom_components.lueftungsberater import providers, runtime, auto_providers
from test_v0130_corrections import Lab

WINDS = [
    ("wind_speed", 50, 1400),
    ("wind_speed", 75, 1800),
    ("wind_gust", 65, 1400),
    ("wind_gust", 90, 1800),
]


@pytest.mark.parametrize("kind,limit,ppm", WINDS)
@pytest.mark.parametrize("first,last", [(65, 64.9), (64.9, 65)])
@pytest.mark.parametrize(
    "scenario", ["wechsel", "stabil", "zweiter_wind", "durchgehend_wind"]
)
async def test_wind_evidence(
    hass, monkeypatch, freezer, kind, limit, ppm, first, last, scenario
):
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

        def humidity(rh):
            hass.states.async_set("sensor.h", str(rh), {"unit_of_measurement": "%"})

        wind(limit)
        humidity(first)
        assert not (await lab.tick(ppm))[-1]
        wind(limit if scenario == "durchgehend_wind" else limit - 0.1)
        assert not (await lab.tick(ppm))[-1]
        if scenario != "durchgehend_wind":
            assert lab.c.data.values.get("_confirming") == kind + "_kmh"
        evidence1 = lab.c.data.evidence[kind + "_kmh"]
        freezer.tick(timedelta(seconds=10))
        if scenario != "stabil":
            humidity(last)
        if scenario == "zweiter_wind":
            wind(limit - 0.1)
        await hass.async_block_till_done()
        lab.c._handle_tracker_change()
        evidence2 = lab.c.data.evidence[kind + "_kmh"]
        assert (evidence1 == evidence2) == (scenario != "zweiter_wind")
        assert lab.b.is_on is (scenario == "zweiter_wind"), (
            scenario,
            kind,
            limit,
            first,
            last,
            lab.c.data.result.decision_need,
            lab.c.data.values.get("_confirming"),
        )
    finally:
        await lab.close()


@pytest.mark.parametrize("source", ["manual", "auto"])
@pytest.mark.parametrize(
    "value,unit,expected",
    [
        ("125", "°C", 17.0),
        ("unavailable", "°C", 17.0),
        ("18", "°C", 18.0),
        ("68", "°F", 20.0),
        ("21", "%", 17.0),
        ("151", "°C", 17.0),
    ],
)
async def test_temperature_fallback(hass, monkeypatch, source, value, unit, expected):
    entity = "sensor.local"
    hass.states.async_set(entity, value, {"unit_of_measurement": unit})
    hass.states.async_set(
        "weather.demo",
        "sunny",
        {"temperature": 17, "temperature_unit": "°C", "humidity": 65},
    )
    owner = SimpleNamespace(
        entry_id="lab",
        data={
            "weather_source_mode": source,
            "weather_entity": "weather.demo",
            "manual_outdoor": {"outdoor_temperature": entity},
        },
    )
    if source == "auto":
        cached = auto_providers.AutoWeatherData(
            "dwd_station",
            dt_util.utcnow(),
            temperature=17,
            humidity=65,
            condition="sunny",
        )
        monkeypatch.setattr(providers, "auto_weather_data", lambda *_: cached)
        monkeypatch.setattr(providers, "auto_weather_available", lambda *_: True)
    weather = providers.weather_assessment(hass, owner)
    hass.states.async_set("sensor.t", "21", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.h", "65", {"unit_of_measurement": "%"})
    room = SimpleNamespace(
        subentry_id="living",
        data={"indoor_temperature": "sensor.t", "indoor_humidity": "sensor.h"},
    )
    snapshot = runtime.build_room_snapshot(
        hass, owner, room, weather=weather, warnings=providers.WarningAssessment()
    )
    actual = snapshot.values["temperature_outside"]
    assert actual == pytest.approx(expected), (
        value,
        unit,
        weather.source_temperature,
        actual,
        weather.local_fallbacks,
        snapshot.result is None,
    )
    assert snapshot.result is not None
    assert ("temp_out" in weather.local_fallbacks) == (expected == 17.0)


def clean_weather(lab):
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
    "kind,value,strong",
    [
        ("formaldehyde", 0.15, 0.25),
        ("voc", 3500, 12000),
        ("no2", 70, 120),
        ("pm25", 40, 55),
    ],
)
@pytest.mark.parametrize(
    "situation",
    [
        "gleichrangig",
        "pm10_unauffaellig",
        "neuer_wert_sehr_schlecht",
        "ohne_zweiten_stoff",
    ],
)
async def test_independent_pollutant(
    hass, monkeypatch, freezer, kind, value, strong, situation
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        lab.room.data.update(
            {"indoor_pm10": "sensor.pm10", "indoor_" + kind: "sensor.second"}
        )
        clean_weather(lab)

        def pollutants(pm, other):
            hass.states.async_set(
                "sensor.pm10", str(pm), {"unit_of_measurement": "µg/m³"}
            )
            hass.states.async_set(
                "sensor.second",
                str(other),
                {"unit_of_measurement": "mg/m³" if kind == "formaldehyde" else "µg/m³"},
            )

        pollutants(75, 0)
        assert (await lab.tick(750))[-1] is True
        assert (await lab.tick(750, 1, True))[-1] is True
        assert (await lab.tick(750, 901))[-1] is False
        assert lab.c._particulate_session.exhausted
        other = {"neuer_wert_sehr_schlecht": strong, "ohne_zweiten_stoff": 0}.get(
            situation, value
        )
        pollutants(5 if situation == "pm10_unauffaellig" else 75, other)
        line = await lab.tick(750)
        d = lab.c.data
        assert (
            d.values["indoor_air_quality_values"]["pm2_5" if kind == "pm25" else kind]
            == other
        )
        assert line[-1] is (other > 0), (
            kind,
            other,
            line,
            d.values["indoor_air_quality_pollutant"],
            d.result.active_reasons,
        )
    finally:
        await lab.close()


@pytest.mark.parametrize(
    "kind,value,unit",
    [
        ("pm10", 75, "µg/m³"),
        ("no2", 70, "µg/m³"),
        ("formaldehyde", 0.15, "mg/m³"),
        ("voc", 3500, "µg/m³"),
    ],
)
@pytest.mark.parametrize("when", ["vorher", "gleichzeitig", "kein_ausfall"])
async def test_short_abort_missing_pollutant(
    hass, monkeypatch, freezer, kind, value, unit, when
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        lab.room.data["indoor_" + kind] = "sensor.indoor"
        clean_weather(lab)

        def write(raw):
            hass.states.async_set(
                "sensor.indoor", str(raw), {"unit_of_measurement": unit}
            )

        write(value)
        assert (await lab.tick(750))[-1] is True
        assert (await lab.tick(750, 1, True))[-1] is True
        freezer.tick(timedelta(seconds=90))
        if when == "vorher":
            write("unavailable")
        assert (await lab.tick(750, 0))[-1] is True
        freezer.tick(timedelta(seconds=5))
        if when == "gleichzeitig":
            write("unavailable")
        line = await lab.tick(750, 0, False)
        assert (
            lab.tracker.last_session_was_aborted
            and not lab.tracker.last_confirmed_airing
        )
        d = lab.c.data
        assert line[0] != "green", (
            kind,
            line,
            d.values["indoor_air_quality"],
            lab.c._color_guard.reasons,
        )
    finally:
        await lab.close()


@pytest.mark.parametrize(
    "kind,initial,good,unit",
    [("pm10", 75, 4, "µg/m³"), ("pm25", 40, 3, "µg/m³"), ("temperature", 25, 21, "°C")],
)
@pytest.mark.parametrize("end", ["stagnation", "erholung", "erst_fuenf_minuten"])
async def test_measured_success(
    hass, monkeypatch, freezer, kind, initial, good, unit, end
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        entity = "sensor.t" if kind == "temperature" else "sensor.dust"
        lab.room.data["indoor_" + kind] = entity
        clean_weather(lab)

        def write(raw):
            hass.states.async_set(entity, str(raw), {"unit_of_measurement": unit})

        write(initial)
        await lab.tick(750)
        await lab.tick(750, 1, True)
        freezer.tick(timedelta(seconds=300 if end == "erst_fuenf_minuten" else 900))
        write(good if end == "erholung" else initial)
        line = await lab.tick(750, 1)
        marked = lab.tracker.session_successful
        exhausted = (
            lab.c._particulate_session.exhausted
            if kind != "temperature"
            else lab.c._temperature_session.exhausted
        )
        await lab.tick(750, 1, False)
        assert (
            lab.tracker.last_confirmed_airing
            and not lab.tracker.last_session_was_aborted
        )
        assert (marked, bool(lab.tracker.last_successful_airing)) == (
            end == "erholung",
        ) * 2, (kind, initial, end, line, exhausted)
    finally:
        await lab.close()
