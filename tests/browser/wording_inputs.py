"""Produce real local and exported reason texts for the Chromium replay."""

from argparse import ArgumentParser
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch


async def run(root, folder):
    sys.path[:0] = [str(root), str(Path(__file__).resolve().parents[1])]
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.lueftungsberater import language_packs, sensor
    from custom_components.lueftungsberater.api import _export_attributes
    from custom_components.lueftungsberater.const import DOMAIN
    from custom_components.lueftungsberater.coordinator import (
        LueftungsberaterRoomCoordinator,
    )
    from test_v0123_wording import pm_room, standard, T, LANGS

    assert Path(sensor.__file__).resolve().is_relative_to(root)
    hass = HomeAssistant(folder)
    registry = SimpleNamespace(async_get_entity_id=lambda *_: None)
    frames, indices, traces = [], {}, []
    profiles = [
        (color, low)
        for color in ("green", "yellow", "orange", "red")
        for low in (None, 15, 2)
    ] + [("opportunity", None), ("routine", None)]
    for lang in LANGS:
        language_packs._prepare(lang)
        hass.config.language = lang
        for profile, low in profiles:
            view = "room_air" if profile in ("green", "yellow") else "ventilation"
            entry = MockConfigEntry(domain=DOMAIN, data={"display_mode": view})
            room = SimpleNamespace(subentry_id="test", title="Zimmer", data={})
            local = LueftungsberaterRoomCoordinator(hass, entry, room)
            local._memory_store_readonly = True
            advisor = sensor.RoomAdvisorSensor(entry, room, local)
            advisor.hass = hass

            def prepare(second):
                if profile in ("routine", "opportunity"):
                    s = standard("useful" if second % 2 else profile)
                else:
                    s = pm_room(
                        low if second % 2 else 44,
                        co2=1500 if profile == "yellow" else 700,
                        peak=profile == "red",
                    )
                    s.weather.air_quality_sources = {"pm2_5": "sensor.pm"}
                d = s.inputs
                s.weather.air_quality_values = dict(d.outdoor_air_quality_values)
                s.values.update(
                    temperature_inside=d.indoor_temp,
                    temperature_outside=d.outdoor_temp,
                    humidity_inside=d.indoor_humidity,
                    humidity_outside=d.outdoor_humidity,
                    co2_ppm=d.co2,
                    has_co2=True,
                    window_open=False,
                    open_minutes=None,
                    hours_since_last_airing=d.hours_since_airing,
                    last_confirmed_airing=None,
                    target_temperature=d.target_temp,
                    has_window_contacts=True,
                    window_data_status="current",
                )
                local.data = s
                local._present(s, datetime.fromtimestamp(T + second, tz=timezone.utc))

            try:
                if profile == "red":
                    prepare(-3600)
                ids = []
                with patch.object(sensor.er, "async_get", return_value=registry):
                    for step in range(120):
                        prepare(step)
                        attrs = advisor.extra_state_attributes
                        peer = _export_attributes(attrs, "°C", remote_export=True)
                        assert peer["reason"] == attrs["reason"]
                        assert (
                            attrs["air_quality_values"]
                            == local.data.inputs.outdoor_air_quality_values
                        )
                        # Only pass data the card uses. No local entity IDs in the remote copy.
                        keys = (
                            "status",
                            "display_mode",
                            "mode",
                            "recommendation",
                            "recommendation_key",
                            "reason",
                            "reason_key",
                            "display_reason_args",
                            "display_reason_key",
                            "reason_category",
                            "air_quality_values",
                            "source_pm25_outside",
                            "safety_lock",
                            "perspective_semantics_version",
                            "action_semantics_version",
                        )
                        payload = [
                            {k: v for k, v in row.items() if k in keys}
                            for row in (attrs, peer)
                        ]
                        token = json.dumps(payload, sort_keys=True)
                        if token not in indices:
                            indices[token] = len(frames)
                            frames.append(payload)
                        ids.append(indices[token])
                traces.append(dict(language=lang, profile=profile, low=low, ids=ids))
            finally:
                await local.async_shutdown()
    return dict(frames=frames, traces=traces)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-root", type=Path, default=Path(__file__).resolve().parents[2]
    )
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        print(
            json.dumps(
                asyncio.run(run(args.project_root.resolve(), folder)), allow_nan=False
            )
        )
