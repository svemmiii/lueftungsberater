"""Independent reports, minimum airing time and a confirmed success are distinct."""

from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util
from test_measurement_gaps import _start
from test_pollutant_changes import write
from test_v0130_corrections import Lab, change

from custom_components.lueftungsberater.airing import RoomAiringTracker


async def refresh(lab, seconds, emit):
    lab.freezer.tick(timedelta(seconds=seconds))
    emit()
    await lab.hass.async_block_till_done()
    lab.tracker._sync_timers()
    lab.c._handle_tracker_change()
    return lab.c.data


@pytest.mark.parametrize("gap", ["unknown", "unavailable"])
@pytest.mark.parametrize("sensor,value,unit", [("h", 50, "%"), ("t", 21, "°C")])
async def test_other_sensor_does_not_confirm(
    hass, monkeypatch, freezer, gap, sensor, value, unit
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10, rh=50)
    try:
        assert (await lab.tick(1700))[-1]
        assert (await lab.tick(1699, 10))[-1]
        evidence = lab.c.data.evidence["co2"]
        for _ in range(2):
            lost = await refresh(lab, 1, lambda: write(hass, sensor, gap, unit))
            assert lost.result is None
        back = await refresh(lab, 1, lambda: write(hass, sensor, value, unit))
        assert back.evidence["co2"] == evidence
        assert back.values["_confirming"] == "co2" and lab.b.is_on
        assert not (await lab.tick(1698, 3))[-1]
    finally:
        await lab.close()


@pytest.mark.parametrize(
    "co2,rh,release", [(910, 57, True), (911, 50, False), (750, 57.1, False)]
)
async def test_gap_after_particle_recovery(
    hass, monkeypatch, freezer, co2, rh, release
):
    lab = await _start(hass, monkeypatch, freezer, co2)
    try:
        write(hass, "h", rh, "%")
        lost = await refresh(lab, 10, lambda: write(hass, "t", "unknown", "°C"))
        assert lost.result is None
        back = await refresh(lab, 7, lambda: write(hass, "t", 21, "°C"))
        if not release:
            assert back.result.room_status_color != "green"
        assert ((await lab.tick(co2, 18, False))[0] == "green") == release
        assert lab.tracker.last_session_was_aborted
        assert ((await lab.tick(co2, 600))[0] == "green") == release
    finally:
        await lab.close()


@pytest.mark.parametrize(
    "sensor,value,unit,valid",
    [
        ("co2", 900, "ppm", True),
        ("co2", 1400, "ppm", False),
        ("co2", 2100, "ppm", False),
        ("h", 51, "%", True),
        ("h", 80, "%", False),
    ],
)
async def test_recovery_before_close_and_reload(
    hass, monkeypatch, freezer, sensor, value, unit, valid
):
    lab = await _start(hass, monkeypatch, freezer, 750)
    try:
        previous = dt_util.utcnow() - timedelta(hours=4)
        lab.tracker.last_successful_airing = previous
        await lab.tick(750, 226)
        assert lab.tracker.session_successful
        await refresh(lab, 1, lambda: write(hass, "t", "unavailable", "°C"))
        await refresh(lab, 1, lambda: write(hass, sensor, value, unit))
        assert lab.tracker.session_successful is valid
        await refresh(lab, 2, lambda: change(hass, lab.window, False))
        closed = lab.tracker.last_confirmed_airing
        assert closed and not lab.tracker.last_session_was_aborted
        await lab.tracker._async_save()
        restored = RoomAiringTracker(hass, lab.owner, lab.room)
        await restored.async_initialize()
        try:
            assert restored.last_confirmed_airing == closed
            assert restored.last_successful_airing == (closed if valid else previous)
        finally:
            await restored.async_stop()
    finally:
        await lab.close()
