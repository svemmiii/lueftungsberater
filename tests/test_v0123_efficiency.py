"""Guard the shipped geodata and per-refresh evaluation boundaries."""

from contextlib import closing
from datetime import timedelta
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import coordinator, reason_rotation
from custom_components.lueftungsberater.const import DATA_OUTSIDE_COORDINATORS, DOMAIN
from custom_components.lueftungsberater.engine import co2_outdoor_context, evaluate_room
from custom_components.lueftungsberater.models import RoomInput
from custom_components.lueftungsberater.providers import (
    WarningAssessment,
    WeatherAssessment,
)
from custom_components.lueftungsberater.runtime import RoomSnapshot


def test_packaged_geodata_uses_one_intact_database(region_database):
    assets = Path(coordinator.__file__).resolve().parent / "assets"
    with closing(
        sqlite3.connect(
            region_database.as_uri() + "?mode=ro&immutable=1", uri=True
        )
    ) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        unresolved = set(
            db.execute(
                "SELECT alias.key, alias.target FROM alias LEFT JOIN region ON alias.target = region.key "
                "WHERE region.key IS NULL"
            )
        )
    assert not unresolved
    assert {file.name for file in assets.glob("*.sqlite")} == {"countries.sqlite"}
    with closing(sqlite3.connect((assets / "countries.sqlite").as_uri()
                                 + "?mode=ro&immutable=1", uri=True)) as country_db:
        assert country_db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert country_db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("country",)]
        assert country_db.execute("PRAGMA freelist_count").fetchone()[0] == 0
    for legacy in ("countries.json.gz", "meteoalarm_regions.json.gz"):
        assert not (assets / legacy).exists(), (
            f"Remove obsolete packaged asset {legacy}"
        )


def test_observation_deadline_uses_current_scores_once():
    data = RoomInput(21, 70, 18, 30, co2=2100)
    snap = RoomSnapshot(
        evaluate_room(data),
        {"_co2_outdoor_context": co2_outdoor_context(data)},
        WeatherAssessment(),
        WarningAssessment(),
        data,
    )
    now = 1720000000
    memory = {}
    with patch.object(
        reason_rotation,
        "levels",
        side_effect=[
            {"inside_co2": 3},
            {"humidity": 2},
            {"humidity": 2},
        ],
    ) as scores:
        initial, due = reason_rotation.present_with_deadline(
            snap, "room_air", memory, now
        )
        assert due is None and initial.active == "inside_co2"
        held, due = reason_rotation.present_with_deadline(
            snap, "room_air", memory, now + 60
        )
        assert held == initial and due == now + 3600
        updated, due = reason_rotation.present_with_deadline(
            snap, "room_air", memory, now + 3600
        )
        assert due is None and updated.active == "humidity"
        assert scores.call_count == 3


async def test_stability_expiry_and_warning_without_new_room_values(hass, freezer):
    freezer.move_to("2026-10-17T12:00:00+00:00")
    now = dt_util.utcnow()
    for key, value, unit in (("t", 21, "°C"), ("h", 48, "%"), ("c", 640, "ppm")):
        hass.states.async_set(f"sensor.{key}", value, {"unit_of_measurement": unit})
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"warning_source": "controlled-warning-provider"},
        subentries_data=[
            {
                "subentry_type": "room",
                "title": "Zimmer",
                "unique_id": None,
                "data": {
                    "indoor_temperature": "sensor.t",
                    "indoor_humidity": "sensor.h",
                    "co2_entity": "sensor.c",
                },
            }
        ],
    )
    entry.add_to_hass(hass)
    room = next(iter(entry.subentries.values()))
    outside = SimpleNamespace(
        weather=WeatherAssessment(temperature=17, humidity=45),
        warnings=WarningAssessment(),
    )
    hass.data.setdefault(DOMAIN, {}).setdefault(DATA_OUTSIDE_COORDINATORS, {})[
        entry.entry_id
    ] = SimpleNamespace(data=outside)
    local = coordinator.LueftungsberaterRoomCoordinator(hass, entry, room)
    local._memory_store_readonly = True
    pattern = local._air_pattern
    try:
        # The 49th point crosses the 12-hour threshold in this very refresh.
        for index in range(48, 0, -1):
            stamp = now - timedelta(minutes=index * 15)
            assert pattern.observe(
                now=stamp,
                source_stamp=stamp,
                co2=640,
                humidity=48,
                temperature=21,
                window_open=False,
            )
        assert not pattern.stable_good(now=now)
        initial = local._build_snapshot()
        assert initial.values["routine_suppressed_by_good_air"]
        assert initial.values["air_exchange_observation"]["stable_good_air"]
        assert not initial.result.safety_lock
        history = pattern.as_dict()
        with (
            patch.object(
                type(pattern), "stable_good", wraps=pattern.stable_good
            ) as stable,
            patch.object(type(pattern), "summary", wraps=pattern.summary) as summary,
            patch.object(
                coordinator,
                "build_room_snapshot",
                wraps=coordinator.build_room_snapshot,
            ) as build,
        ):
            repeated = local._build_snapshot()
            assert repeated is not initial and repeated.result == initial.result
            assert stable.call_count == summary.call_count == build.call_count == 1
        outside.warnings = WarningAssessment(nina_status="danger")
        locked = local._build_snapshot()
        assert locked.result.safety_lock
        outside.warnings = WarningAssessment()
        freezer.tick(timedelta(minutes=46))
        after = local._build_snapshot()
        assert not after.result.safety_lock
        assert not after.values["routine_suppressed_by_good_air"]
        assert not after.values["air_exchange_observation"]["stable_good_air"]
        assert history == pattern.as_dict()
    finally:
        await local.async_shutdown()
