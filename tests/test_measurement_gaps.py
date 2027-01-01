"""Independent measurements across sensor and contact events."""

from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.lueftungsberater import providers
from test_pollutant_changes import write
from test_v0130_corrections import Lab, change


@pytest.mark.parametrize("initial,updated", [(27, 27.1), (27.1, 27)])
@pytest.mark.parametrize("together", [True, False])
async def test_class_change_does_not_confirm_co2(
    hass, monkeypatch, freezer, initial, updated, together
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10, rh=50)
    try:
        lab.room.data.update(indoor_pm10="sensor.pm10", indoor_pm25="sensor.pm25")
        write(hass, "pm25", 14)
        write(hass, "pm10", initial)
        assert (await lab.tick(1700))[-1]
        if together:
            write(hass, "pm10", updated)
        assert (await lab.tick(1699, 10))[-1]
        proof = lab.c.data.evidence["co2"]
        if not together:
            freezer.tick(timedelta(seconds=10))
            write(hass, "pm10", updated)
            await hass.async_block_till_done()
            lab.c._handle_tracker_change()
        assert lab.c.data.evidence["co2"] == proof
        assert lab.b.is_on and lab.c.data.values["_confirming"] == "co2"
        assert not (await lab.tick(1698, 10))[-1]
    finally:
        await lab.close()


async def _start(hass, monkeypatch, freezer, co2):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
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
    await lab.tick(co2)
    await lab.tick(co2, 1, True)
    await lab.tick(co2, 61)
    write(hass, "pm10", 3)
    await lab.tick(co2, 29)
    return lab


@pytest.mark.parametrize("temperature,rh", [(19.9, 50), (20, 49), (20.1, 50), (20, 51)])
@pytest.mark.parametrize("co2", [910, 911])
async def test_optional_close(hass, monkeypatch, freezer, temperature, rh, co2):
    lab = await _start(hass, monkeypatch, freezer, co2)
    try:
        lab.ext.data.weather = replace(
            lab.ext.data.weather, temperature=temperature, humidity=rh
        )
        assert (await lab.tick(co2, 15))[0] != "green"
        assert ((await lab.tick(co2, 21, False))[0] == "green") == (co2 == 910)
        assert lab.tracker.last_session_was_aborted
        assert not lab.tracker.last_successful_airing
    finally:
        await lab.close()


@pytest.mark.parametrize("sensor,value,unit", [("h", 50, "%"), ("t", 21, "°C")])
@pytest.mark.parametrize(
    "duration,pm,co2",
    [
        (125, 3, 911),
        (125, 3, 910),
        (125, "unavailable", 750),
        (320, 3, 750),
        (320, 75, 750),
    ],
)
async def test_missing_climate_at_close(
    hass, monkeypatch, freezer, sensor, value, unit, duration, pm, co2
):
    lab = await _start(hass, monkeypatch, freezer, co2)

    async def receive(seconds, emit):
        freezer.tick(timedelta(seconds=seconds))
        emit()
        await hass.async_block_till_done()
        lab.tracker._sync_timers()
        lab.c._handle_tracker_change()

    try:
        await lab.tick(co2, duration - 94)
        qualified = duration >= 300
        assert lab.tracker.session_successful == qualified
        await receive(1, lambda: write(hass, sensor, "unavailable", unit))
        await receive(1, lambda: write(hass, "pm10", pm))
        assert lab.c.data.result is None
        await receive(2, lambda: change(hass, lab.window, False))
        assert bool(lab.tracker.last_confirmed_airing) == qualified
        assert bool(lab.tracker.last_successful_airing) == (qualified and pm == 3)
        await receive(4, lambda: write(hass, sensor, value, unit))
        if not qualified:
            ok = co2 <= 910 and pm == 3
            assert (lab.c.data.result.room_status_color == "green") == ok
            assert ((await lab.tick(co2, 600))[0] == "green") == ok
    finally:
        await lab.close()
