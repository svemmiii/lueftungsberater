"""The return of an unrelated sensor cannot prove recovery."""

from datetime import timedelta

import pytest

from custom_components.lueftungsberater import providers
from test_pollutant_changes import write
from test_v0130_corrections import Lab, change


async def sample(lab, seconds, **values):
    lab.freezer.tick(timedelta(seconds=seconds))
    for key, value in values.items():
        if key == "opened":
            change(lab.hass, lab.window, value)
        elif key == "pm10":
            write(lab.hass, key, value)
        else:
            unit = {"t": "°C", "h": "%", "co2": "ppm"}[key]
            lab.hass.states.async_set(
                f"sensor.{key}", str(value), {"unit_of_measurement": unit}
            )
    await lab.hass.async_block_till_done()
    lab.tracker._sync_timers()
    lab.c._handle_tracker_change()
    return lab.c.data


@pytest.mark.parametrize("missing", ["unavailable", "unknown"])
@pytest.mark.parametrize("second", [None, 1698, 1699])
async def test_reports_during_missing_temperature(
    hass, monkeypatch, freezer, missing, second
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    try:
        assert (await lab.tick(1700))[-1]
        await sample(lab, 11, t=missing)
        assert (await sample(lab, 4, co2=1699)).result is None
        if second is not None:
            await sample(lab, 2, co2=second)
        current = await sample(lab, 1, t=21)
        assert lab.b.is_on is (second is None)
        assert current.values.get("_confirming") == ("co2" if second is None else None)
        await sample(lab, 14, co2=1698)
        assert not lab.b.is_on
    finally:
        await lab.close()


@pytest.mark.parametrize(
    "ppm,reading,green", [(910, 3, True), (911, 3, False), (750, "unavailable", False)]
)
async def test_window_opens_during_gap(hass, monkeypatch, freezer, ppm, reading, green):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        lab.room.data.update(indoor_pm10="sensor.pm10")
        lab.ext.data.weather = providers.WeatherAssessment(
            temperature=20,
            humidity=50,
            air_quality_index="very_good",
            air_quality_pollutant="pm10",
            air_quality_value=4,
            air_quality_values={"pm10": 4},
        )
        await sample(lab, 1, pm10=75, co2=ppm)
        assert lab.b.is_on
        await sample(lab, 6, h="unavailable")
        await sample(lab, 6, opened=True)
        await sample(lab, 90, pm10=reading)
        await sample(lab, 8, h=50)
        end = await sample(lab, 27, opened=False)
        assert lab.tracker.last_session_was_aborted
        assert (end.result.room_status_color == "green") is green
    finally:
        await lab.close()


@pytest.mark.parametrize("temp,success", [(21.5, True), (25, False)])
async def test_temperature_before_closing(hass, monkeypatch, freezer, temp, success):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=17, rh=50)
    try:
        await sample(lab, 1, t=25, co2=750)
        await sample(lab, 1, opened=True)
        await sample(lab, 90, t=21)
        await sample(lab, 220)
        await sample(lab, 7, h="unknown")
        await sample(lab, 1, t=temp)
        await sample(lab, 2, opened=False)
        await sample(lab, 4, h=50)
        assert lab.tracker.last_session_was_aborted is False
        assert bool(lab.tracker.last_successful_airing) is success
    finally:
        await lab.close()
