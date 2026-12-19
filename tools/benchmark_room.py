"""Replay room coordinator calculations against one checkout, in an isolated process.

Use the same script for both versions. All inputs are synthetic. Hashing, sensor
injection and preparation of the fixtures are outside the timed interval.
"""

from argparse import ArgumentParser
import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import statistics
import sys
from tempfile import TemporaryDirectory
import time
from types import MappingProxyType, SimpleNamespace
from unittest.mock import patch


async def run(root, folder, count, with_learning, without_presentation=False):
    sys.path.insert(0, str(root))
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.util import dt as dt_util
    from custom_components.lueftungsberater import coordinator, language_packs
    from custom_components.lueftungsberater.airing import (
        RoomAiringTracker,
        _tracker_bucket,
    )
    from custom_components.lueftungsberater.air_quality import OutdoorAirQualityTracker
    from custom_components.lueftungsberater.mold import RoomMoldTracker, _tracker_key
    from custom_components.lueftungsberater.const import (
        DATA_AIR_QUALITY_TRACKERS,
        DATA_MOLD_TRACKERS,
        DOMAIN,
        DATA_OUTSIDE_COORDINATORS,
    )
    from custom_components.lueftungsberater.providers import (
        WarningAssessment,
        WeatherAssessment,
    )

    assert Path(coordinator.__file__).resolve().is_relative_to(root)
    language_packs._prepare("de")
    start = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    clock = start
    profiles = ("minimal", "stable", "changing", "windows")
    metrics = {}
    with (
        patch.object(dt_util, "utcnow", lambda: clock),
        patch.object(dt_util, "now", lambda *a, **kw: clock),
    ):
        for profile in profiles:
            clock = start
            hass = HomeAssistant(folder)
            hass.config.language = "de"
            sensors = {"indoor_temperature": "sensor.t", "indoor_humidity": "sensor.h"}
            if profile != "minimal":
                sensors["co2_entity"] = "sensor.co2"
            if profile == "windows":
                sensors.update(
                    window_entities=["cover.roof", "binary_sensor.side"],
                    indoor_pm25="sensor.pm",
                    surface_temperature="sensor.surface",
                )
            entry = ConfigEntry(
                version=1,
                minor_version=16,
                domain=DOMAIN,
                title=profile,
                options={},
                data={
                    "entry_kind": "local",
                    "weather_source_mode": "manual",
                    "warning_source_mode": "manual",
                    "warning_source": "controlled-warning-provider",
                },
                source="user",
                unique_id=None,
                discovery_keys=MappingProxyType({}),
                subentries_data=[
                    {
                        "title": profile,
                        "subentry_type": "room",
                        "data": sensors,
                        "unique_id": None,
                    }
                ],
            )
            room = next(iter(entry.subentries.values()))
            local = coordinator.LueftungsberaterRoomCoordinator(hass, entry, room)
            # No real Store writes. Compare the complete would-be saved payload below.
            local._memory_store_readonly = True
            local._started = True
            outside = SimpleNamespace(data=SimpleNamespace(weather=None, warnings=None))
            hass.data.setdefault(DOMAIN, {}).setdefault(DATA_OUTSIDE_COORDINATORS, {})[
                entry.entry_id
            ] = outside
            learned = mold = None
            if with_learning:
                outside._accepted_location = SimpleNamespace(
                    available=True, position_valid=True, latitude=51.0, longitude=10.0
                )
                learned = OutdoorAirQualityTracker(hass, entry)
                learned._store_readonly = True
                hass.data[DOMAIN].setdefault(DATA_AIR_QUALITY_TRACKERS, {})[
                    entry.entry_id
                ] = learned
                for index in range(50, 0, -1):
                    learned.observe(
                        {"pm2_5": 35, "pm10": 25},
                        now=start - timedelta(minutes=30 * index),
                    )
                assert learned.context("pm2_5", 7).unusually_low
                if profile == "windows":
                    mold = RoomMoldTracker(hass, entry, room)
                    mold._store_readonly = True
                    hass.data[DOMAIN].setdefault(DATA_MOLD_TRACKERS, {})[
                        _tracker_key(entry, room)
                    ] = mold
            tracker = None
            if profile == "windows":
                tracker = RoomAiringTracker(hass, entry, room)
                tracker._store_readonly = True
                tracker._active = True
                tracker.tracking_started_at = start
                _tracker_bucket(hass, entry.entry_id)[room.subentry_id] = tracker
            if profile == "stable":
                for sample in range(64, 0, -1):
                    stamp = start - timedelta(minutes=15 * sample)
                    local._air_pattern.observe(
                        now=stamp,
                        source_stamp=stamp,
                        co2=600 + sample % 8,
                        humidity=48,
                        temperature=21,
                        window_open=False,
                    )
            wall = []
            cpu = 0
            checks = sha256()
            totals = dict(locks=0, incomplete=0, stable=0, open=0)
            try:
                for i in range(count + 100):
                    clock = start + timedelta(seconds=i * 60)
                    ts = clock.timestamp()
                    variable = profile in ("changing", "windows")
                    ti = 17 + (i % 37) / 3 if variable else 21
                    rh = 30 + i * 7 % 52 if variable else 47 + i % 2
                    co2 = (
                        (700, 999, 1001, 1401, 1699, 1800, 2150, 1020, 760)[i % 9]
                        if variable
                        else 610 + i % 5
                    )
                    for key, value, unit in (
                        ("t", ti, "°C"),
                        ("h", rh, "%"),
                        ("co2", co2, "ppm"),
                        ("pm", i % 45, "µg/m³"),
                        ("surface", 13 + i % 8, "°C"),
                    ):
                        unavailable = variable and key == "h" and i % 113 == 6
                        hass.states.async_set(
                            "sensor." + key,
                            "unavailable" if unavailable else str(value),
                            {"unit_of_measurement": unit},
                            timestamp=ts,
                        )
                    if tracker:
                        offset = i % 32
                        position = 20 if offset < 4 or 10 <= offset < 18 else 0
                        hass.states.async_set(
                            "cover.roof",
                            "open" if position else "closed",
                            {"current_position": position},
                            timestamp=ts,
                        )
                        hass.states.async_set(
                            "binary_sensor.side",
                            "on" if 16 <= offset <= 20 else "off",
                            timestamp=ts,
                        )
                        tracker._async_window_changed(None)
                    outside.data.weather = WeatherAssessment(
                        temperature=(-4 + i % 42) if variable else 16,
                        humidity=(20 + i % 70) if variable else 50,
                        rain_now=variable and i % 17 == 0,
                        weather_danger=variable and i % 73 == 0,
                        weather_hard_lock=variable and i % 73 == 0,
                        air_quality_index="poor" if variable and i % 5 == 1 else "good",
                        air_quality_pollutant="pm2_5",
                        air_quality_value=44 if variable and i % 5 == 1 else 7,
                        air_quality_values={
                            "pm2_5": 44 if variable and i % 5 == 1 else 7,
                            "pm10": 12,
                        },
                    )
                    outside.data.warnings = WarningAssessment(
                        nina_status="danger" if variable and i % 61 == 0 else "none"
                    )
                    if learned:
                        learned.observe(
                            outside.data.weather.air_quality_values, now=clock
                        )
                    before = time.thread_time_ns()
                    tick = time.perf_counter_ns()
                    snapshot = local._build_snapshot()
                    local._remember_snapshot(snapshot)
                    local.data = snapshot
                    elapsed = time.perf_counter_ns() - tick
                    used = time.thread_time_ns() - before
                    if variable and snapshot.result is not None:
                        assert snapshot.result.safety_lock == (
                            i % 61 == 0 or i % 73 == 0
                        )
                    if i >= 100:
                        wall.append(elapsed)
                        cpu += used
                        totals["locks"] += int(
                            bool(snapshot.result and snapshot.result.safety_lock)
                        )
                        totals["incomplete"] += int(snapshot.result is None)
                        totals["stable"] += int(
                            snapshot.values["air_exchange_observation"][
                                "stable_good_air"
                            ]
                        )
                        totals["open"] += int(bool(snapshot.values.get("window_open")))
                        if learned:
                            history = [
                                learned._serialize(),
                                mold._serialize() if mold else None,
                                tracker.last_session_duration_minutes
                                if tracker
                                else None,
                                tracker.last_session_was_aborted if tracker else None,
                                tracker.last_session_closed_at if tracker else None,
                            ]
                            checks.update(
                                json.dumps(
                                    history,
                                    default=str,
                                    sort_keys=True,
                                    allow_nan=False,
                                ).encode()
                            )
                        # The optional comparison only changes the digest. Keep
                        # the complete calculation inside the same timed block.
                        values = snapshot.values
                        stored = local._memory_payload()
                        if without_presentation:
                            values = {
                                k: v
                                for k, v in values.items()
                                if k != "_display_reason"
                            }
                            stored = {
                                k: v
                                for k, v in stored.items()
                                if k != "reason_rotation"
                            }
                        payload = [
                            asdict(snapshot.result) if snapshot.result else None,
                            values,
                            stored,
                            local._humidity_session.samples,
                        ]
                        if not without_presentation:
                            payload.append(getattr(local, "_reason_due", None))
                        checks.update(
                            json.dumps(
                                payload,
                                default=str,
                                sort_keys=True,
                                allow_nan=False,
                                separators=(",", ":"),
                            ).encode()
                        )
                metrics[profile] = dict(
                    totals,
                    n=count,
                    digest=checks.hexdigest(),
                    cpu_us=round(cpu / count / 1000, 3),
                    p95_us=round(statistics.quantiles(wall, n=100)[94] / 1000, 3),
                )
            finally:
                await local.async_shutdown()
                if tracker:
                    await tracker.async_stop()
    return metrics


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--count", type=int, default=2500)
    parser.add_argument(
        "--without-presentation",
        action="store_true",
        help="Exclude only the selected explanation, rotation memory and next text deadline from the digest.",
    )
    parser.add_argument(
        "--with-learning",
        action="store_true",
        help="Also compare outdoor learning, mold history and window sessions.",
    )
    options = parser.parse_args()
    if options.count < 2:
        parser.error("--count must be at least 2")
    with TemporaryDirectory() as folder:
        print(
            json.dumps(
                asyncio.run(
                    run(
                        options.project_root.resolve(),
                        folder,
                        options.count,
                        options.with_learning,
                        options.without_presentation,
                    )
                )
            )
        )
