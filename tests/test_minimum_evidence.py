"""Ergänzende Prüfung mit angemeldeten HA-Callbacks und echten State-Events."""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util
from custom_components.lueftungsberater import coordinator, providers
from test_v0130_corrections import Lab, change


@pytest.mark.parametrize("fall", ["ausfall", "erholt", "noch_hoch"])
async def test_minutentakt(hass, monkeypatch, freezer, fall):
    freezer.move_to("2026-12-28 12:00:00+00:00")
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        lab.room.data.update(indoor_pm10="sensor.pm10", indoor_pm25="sensor.pm25")
        lab.ext.async_request_refresh = AsyncMock()
        listeners = []

        def subscribe(cb):
            listeners.append(cb)
            return lambda: listeners.remove(cb)

        lab.ext.async_add_listener = subscribe
        monkeypatch.setattr(
            coordinator,
            "async_get_or_create_outside_coordinator",
            AsyncMock(return_value=lab.ext),
        )
        lab.c._started = False
        lab.owner._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)

        def set_value(key, value, unit="µg/m³"):
            hass.states.async_set(
                f"sensor.{key}", str(value), {"unit_of_measurement": unit}
            )

        lab.ext.data.weather = providers.WeatherAssessment(
            temperature=20,
            humidity=50,
            air_quality_index="very_good",
            air_quality_pollutant="pm10",
            air_quality_value=4,
            air_quality_unit="µg/m³",
            air_quality_values={"pm10": 4, "pm2_5": 2},
        )
        set_value("co2", 750, "ppm")
        set_value("pm10", 75)
        set_value("pm25", "unavailable")
        await hass.async_block_till_done()
        await lab.c.async_start()
        assert lab.b.is_on
        freezer.tick(timedelta(seconds=1))
        change(hass, lab.window, True)
        await hass.async_block_till_done()
        assert lab.c.data.values["window_open"]

        async def zeit(delta):
            freezer.tick(timedelta(seconds=delta))
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done()

        await zeit(61)
        freezer.tick(timedelta(seconds=29))
        set_value(
            "pm10", {"ausfall": "unavailable", "erholt": 3, "noch_hoch": 76}[fall]
        )
        await hass.async_block_till_done()
        first = lab.c.data.result.room_status_color
        await zeit(32)
        second = lab.c.data.result.room_status_color
        freezer.tick(timedelta(seconds=3))
        change(hass, lab.window, False)
        await hass.async_block_till_done()
        assert lab.tracker.last_session_was_aborted
        final = lab.c.data.result.room_status_color
        print(
            "MINUTE",
            fall,
            first,
            second,
            final,
            lab.c.data.result.room_recommendation_key,
        )
        assert (final == "green") == (fall == "erholt"), (fall, first, second, final)
    finally:
        await lab.close()
