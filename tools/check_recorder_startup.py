"""Start two isolated HA processes against the same saved dashboard and Recorder."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import ExitStack
from importlib.metadata import version
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from time import monotonic
from types import MappingProxyType
from unittest.mock import AsyncMock, patch

DOMAIN = "lueftungsberater"
ATTRIBUTES = {
    "target_temp": "target_temperature",
    "co2_out": "outdoor_co2_ppm",
    "temp_out": "temperature_outside",
}
METRICS = [*ATTRIBUTES, "decision"]


def local_config():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return {
        "homeassistant": {"name": "Test", "latitude": 52.1, "longitude": 5.1,
                          "time_zone": "UTC", "unit_system": "metric"},
        "http": {"server_host": "127.0.0.1", "server_port": port},
        "lovelace": {},
        "recorder": {"auto_purge": False},
    }


async def add_room(hass):
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.helpers.storage import Store

    entry = ConfigEntry(
        version=1, minor_version=16, domain=DOMAIN, title="Startup",
        options={}, source="user", unique_id="startup",
        data={"entry_kind": "local", "weather_source_mode": "manual",
              "weather_entity": "weather.fixture", "warning_source_mode": "manual",
              "warning_source": "none"},
        subentries_data=[{
            "title": "Room", "subentry_type": "room", "unique_id": None,
            "data": {"indoor_temperature": "sensor.t", "indoor_humidity": "sensor.h",
                     "co2_entity": "sensor.co2", "climate_entity": "climate.master_temperatur"},
        }],
        discovery_keys=MappingProxyType({}),
    )
    store = Store(hass, 1, f"{DOMAIN}.history_enabled.{entry.entry_id}")
    await store.async_save({next(iter(entry.subentries)): METRICS})
    await hass.config_entries.async_add(entry)


def entity_ids(hass, entry):
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    room, = entry.subentries
    ids = {
        key: registry.async_get_entity_id("sensor", DOMAIN, f"{room}_{suffix}")
        for key, suffix in [("advisor", "advisor"), *((k, f"history_{k}") for k in METRICS)]
    }
    assert all(ids.values()), ids
    assert not registry.async_get_entity_id("sensor", DOMAIN, f"{room}_history_humidity_out")
    return ids


def dashboard(advisor):
    return {"views": [{"title": "History", "cards": [{
        "type": "custom:lueftungsberater-history-card", "entity": advisor,
        "metrics": list(ATTRIBUTES), "hours": 24,
    }]}]}


def read_database(recorder, ids):
    from homeassistant.components.recorder.db_schema import States, StatesMeta
    from sqlalchemy import select

    query = (
        select(StatesMeta.entity_id, States.state_id, States.state, States.last_updated_ts)
        .join(StatesMeta, States.metadata_id == StatesMeta.metadata_id)
        .where(StatesMeta.entity_id.in_([ids[k] for k in METRICS]))
        .order_by(States.state_id)
    )
    with recorder.get_session() as session:
        return [list(row) for row in session.execute(query)]


async def observe(hass, ids, expected):
    for _ in range(300):
        advisor = hass.states.get(ids["advisor"])
        live = {k: advisor.attributes.get(attr) for k, attr in ATTRIBUTES.items()}
        helpers = {k: hass.states.get(ids[k]).state for k in METRICS}
        if (tuple(live.values()) == expected
                and helpers["decision"] == advisor.attributes.get("recommendation_key")
                and all(helpers[k] not in ("unknown", "unavailable") for k in METRICS)
                and all(float(helpers[k]) == live[k] for k in ATTRIBUTES)):
            return {"live": live, "helpers": helpers}
        await asyncio.sleep(.1)
    raise AssertionError((expected, live, helpers))


async def boot(folder, seed):
    from homeassistant import bootstrap, loader
    from homeassistant.components.lovelace.const import LOVELACE_DATA
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.core import Recorder
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.core import CoreState, HomeAssistant

    sys.path.insert(0, str(folder))
    hass = HomeAssistant(str(folder))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    import custom_components.lueftungsberater as integration
    from custom_components.lueftungsberater import outside

    assert Path(integration.__file__).resolve().is_relative_to((folder / "custom_components").resolve())
    times = {}
    maintenance = asyncio.Event()
    maintenance_task = None
    premature = asyncio.Event()
    setup = integration.async_setup_entry
    maintain = getattr(integration, "_async_initial_recorder_maintenance", None)
    sync = Recorder.async_block_till_done
    assess = outside.weather_assessment

    async def setup_entry(hass, entry):
        start = monotonic()
        result = await setup(hass, entry)
        times["setup_s"] = monotonic() - start
        return result

    async def maintenance_run(hass, entry):
        nonlocal maintenance_task
        maintenance_task = asyncio.current_task()
        start = monotonic()
        assert hass.state is CoreState.running and entry.state is ConfigEntryState.LOADED
        await maintain(hass, entry)
        times["maintenance_s"] = monotonic() - start
        maintenance.set()

    async def recorder_sync(self):
        if not seed and (hass.state is not CoreState.running or "setup_s" not in times):
            premature.set()
        if asyncio.current_task() is maintenance_task:
            times["sync_at_s"] = monotonic() - origin
        return await sync(self)

    def weather(hass, entry):
        # Stand in for a model reading without a directly recorded HA entity.
        result = assess(hass, entry)
        result.outdoor_co2_ppm = outdoor
        result.outdoor_co2_source = "cams"
        return result

    def supply(target, co2, temp):
        nonlocal outdoor
        outdoor = co2
        hass.states.async_set("climate.master_temperatur", "heat", {
            "temperature": target, "temperature_unit": "°C", "min_temp": 5, "max_temp": 35,
        })
        hass.states.async_set("weather.fixture", "sunny", {"temperature": temp, "humidity": 50})
        hass.states.async_set("sensor.t", "22", {"unit_of_measurement": "°C"})
        hass.states.async_set("sensor.h", "50", {"unit_of_measurement": "%"})
        hass.states.async_set("sensor.co2", "950", {"unit_of_measurement": "ppm"})

    initial = (19, 420, 16) if seed else (21, 450, 18)
    outdoor = None
    supply(*initial)
    with ExitStack() as stack:
        stack.enter_context(patch("homeassistant.components.network.network.async_load_adapters",
                                  AsyncMock(return_value=[])))
        stack.enter_context(patch.object(integration, "async_setup_entry", setup_entry))
        stack.enter_context(patch.object(outside, "weather_assessment", weather))
        if maintain is not None:
            stack.enter_context(patch.object(integration, "_async_initial_recorder_maintenance", maintenance_run))
        stack.enter_context(patch.object(Recorder, "async_block_till_done", recorder_sync))
        config = local_config()
        origin = monotonic()
        startup = asyncio.create_task(bootstrap.async_from_config_dict(config, hass))
        early = asyncio.create_task(premature.wait())
        try:
            await asyncio.wait((startup, early), timeout=120, return_when=asyncio.FIRST_COMPLETED)
            assert not premature.is_set(), "Recorder sync before HA start and entry setup"
            assert startup.done() and startup.result() is not None, "Bootstrap failed"
            times["bootstrap_s"] = monotonic() - origin
            if not seed:
                entry, = hass.config_entries.async_entries(DOMAIN)
                assert entry.state is ConfigEntryState.LOADED, entry.state
            await hass.async_start()
            times["started_s"] = monotonic() - origin
            if seed:
                await add_room(hass)
            entry, = hass.config_entries.async_entries(DOMAIN)
            assert entry.state is ConfigEntryState.LOADED, entry.state
            ids = entity_ids(hass, entry)
            # HA can migrate the default dashboard to a named storage panel on boot.
            boards = hass.data[LOVELACE_DATA].dashboards
            board = boards.get("lovelace", boards[None])
            card = dashboard(ids["advisor"])
            if seed:
                await board.async_save(card)
            assert await board.async_load(False) == card
            snapshots = [await observe(hass, ids, initial)]
            times["first_data_s"] = monotonic() - origin
            if not seed:
                await asyncio.wait_for(maintenance.wait(), timeout=30)
                assert "sync_at_s" in times and not premature.is_set(), times
                changed = (23, 480, 20)
                supply(*changed)
                snapshots.append(await observe(hass, ids, changed))

            recorder = get_instance(hass)
            await recorder.async_block_till_done()
            rows = await recorder.async_add_executor_job(read_database, recorder, ids)
            for snapshot in snapshots:
                for key, expected in snapshot["helpers"].items():
                    assert any(row[0] == ids[key] and row[2] == expected for row in rows), (key, expected, rows)
            return {
                "ha": version("homeassistant"), "timings": {k: round(v, 4) for k, v in times.items()},
                "entry": entry.entry_id, "room": next(iter(entry.subentries)), "ids": ids,
                "card": card, "snapshots": snapshots, "rows": rows,
            }
        finally:
            early.cancel()
            startup.cancel()
            await asyncio.gather(startup, early, return_exceptions=True)
            await hass.async_stop()


def compare(before, product, output):
    with tempfile.TemporaryDirectory(prefix="lb-cold-") as name:
        folder = Path(name)
        runs = {}
        for stage, source in [("seed", before), ("cold", product)]:
            link = folder / "custom_components"
            if link.is_symlink():
                link.unlink()
            link.symlink_to(source.resolve() / "custom_components")
            subprocess.run([sys.executable, "-IB", __file__, "--stage", stage, "--folder", name],
                           check=True, timeout=240)
            runs[stage] = json.loads((folder / f"{stage}.json").read_text())
            print(stage, runs[stage]["ha"], runs[stage]["timings"], flush=True)
        for key in ("entry", "room", "ids", "card"):
            assert runs["seed"][key] == runs["cold"][key], key
        for row in runs["seed"]["rows"]:
            assert row in runs["cold"]["rows"], row
        for key in ATTRIBUTES:
            entity = runs["cold"]["ids"][key]
            expected = [s["helpers"][key] for run in runs.values() for s in run["snapshots"]]
            samples = [(stamp, state) for name, _, state, stamp in runs["cold"]["rows"]
                       if name == entity and state not in (None, "unknown", "unavailable")]
            assert [value for _, value in samples] == expected, (key, samples)
            assert all(t1 < t2 for (t1, _), (t2, _) in zip(samples, samples[1:])), samples
        if output:
            output.write_text(json.dumps(runs, indent=2))
        print("PASS saved card, entry and entity IDs, old SQLite rows, live and recorded readings")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--product", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--stage", choices=("seed", "cold"))
    parser.add_argument("--folder", type=Path)
    args = parser.parse_args()
    if args.stage:
        data = asyncio.run(boot(args.folder, args.stage == "seed"))
        (args.folder / f"{args.stage}.json").write_text(json.dumps(data))
    else:
        compare(args.before or args.product, args.product, args.output)
