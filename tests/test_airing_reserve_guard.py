"""Independent reports, recovery of all triggers and early window closure."""

from datetime import timedelta

import pytest

from custom_components.lueftungsberater import providers
from test_pollutant_changes import write
from test_v0130_corrections import Lab


@pytest.mark.parametrize("old,new", [(20, 3), (20, "unavailable"), (12, 20)])
async def test_moderate_pollutant_does_not_confirm_co2(
    hass, monkeypatch, freezer, old, new
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    try:
        lab.room.data.update(indoor_pm10="sensor.pm10", indoor_pm25="sensor.pm25")
        write(hass, "pm10", 40)
        write(hass, "pm25", old)
        assert (await lab.tick(1700))[-1]
        assert (await lab.tick(1699))[-1]
        before = lab.c.data
        assert before.values["_confirming"] == "co2"
        freezer.tick(timedelta(seconds=10))
        write(hass, "pm25", new)
        await hass.async_block_till_done()
        lab.c._handle_tracker_change()
        after = lab.c.data
        assert (
            before.inputs.indoor_air_quality_pollutant
            != after.inputs.indoor_air_quality_pollutant
        )
        assert (
            before.inputs.indoor_air_quality
            == after.inputs.indoor_air_quality
            == "moderate"
        )
        assert before.evidence["co2"] == after.evidence["co2"]
        assert lab.b.is_on and after.values["_confirming"] == "co2"
        assert not (await lab.tick(1698))[-1]
    finally:
        await lab.close()


@pytest.mark.parametrize("co2,rh", [(910, 57), (911, 50), (750, 57.1)])
@pytest.mark.parametrize("reading", [3, "unavailable"])
async def test_repeated_optional_close_needs_reserve(
    hass, monkeypatch, freezer, co2, rh, reading
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        hass.states.async_set("sensor.h", str(rh), {"unit_of_measurement": "%"})
        lab.room.data.update(indoor_pm10="sensor.pm10")
        lab.ext.data.weather = providers.WeatherAssessment(
            temperature=20,
            humidity=50,
            air_quality_index="very_good",
            air_quality_pollutant="pm10",
            air_quality_value=4,
            air_quality_values={"pm10": 4},
        )
        write(hass, "pm10", 75)
        assert (await lab.tick(co2))[-1]
        assert lab.c.data.values["humidity_inside"] == rh
        await lab.tick(co2, 1, True)
        await lab.tick(co2, 61)
        write(hass, "pm10", reading)
        await lab.tick(co2, 29)
        for seconds in (35, 0):
            assert (await lab.tick(co2, seconds))[0] != "green"
        ok = co2 <= 910 and rh <= 57
        closed = await lab.tick(co2, 1, False)
        assert (closed[0] == "green") == (ok and reading == 3)
        write(hass, "pm10", 3)
        await lab.tick(co2, 5)
        assert ((await lab.tick(co2, 600))[0] == "green") == ok
        assert (
            lab.tracker.last_session_was_aborted
            and not lab.tracker.last_successful_airing
        )
    finally:
        await lab.close()
