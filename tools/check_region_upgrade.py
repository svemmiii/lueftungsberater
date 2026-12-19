"""Rehearse replacement of custom_components with three isolated HA processes."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from types import MappingProxyType
from unittest.mock import AsyncMock, patch

from homeassistant import bootstrap, loader
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

DOMAIN = "lueftungsberater"


async def boot(folder, sources, stage):
    sys.path.insert(0, str(folder))
    hass = HomeAssistant(str(folder))
    hass.config.skip_pip = True
    loader.async_setup(hass)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = {"homeassistant": {"name": "Test", "latitude": 52.1, "longitude": 5.1,
                               "time_zone": "UTC", "unit_system": "metric"},
              "http": {"server_host": "127.0.0.1", "server_port": port}, "lovelace": {}}
    with patch("homeassistant.components.network.network.async_load_adapters", AsyncMock(return_value=[])):
        try:
            assert await bootstrap.async_from_config_dict(config, hass) is not None
            await hass.async_start()
            hass.states.async_set("weather.fixture", "sunny", {"temperature": 18, "humidity": 40})
            for name, value in (("t", 21), ("h", 64), ("carbon", 1700), ("h2", 53), ("carbon2", 800)):
                hass.states.async_set("sensor." + name, str(value))
            hass.states.async_set("cover.roof", "closed")
            hass.states.async_set("binary_sensor.side", "off")
            if stage == "old":
                rooms = [
                    {"title": "Room " + str(i), "subentry_type": "room", "unique_id": None,
                     "data": {"indoor_temperature": "sensor.t", "indoor_humidity": "sensor.h" + suffix,
                              "co2_entity": "sensor.carbon" + suffix,
                              "window_entities": ["cover.roof", "binary_sensor.side"]}}
                    for i, suffix in enumerate(("", "2"))
                ]
                entry = ConfigEntry(
                    version=1, minor_version=16, domain=DOMAIN, title="Rooms", options={},
                    data={"entry_kind": "local", "weather_source_mode": "manual",
                          "weather_entity": "weather.fixture",
                          "warning_source_mode": "manual", "warning_source": "none"},
                    source="user", unique_id="upgrade-demo", subentries_data=rooms,
                    discovery_keys=MappingProxyType({}),
                )
                await hass.config_entries.async_add(entry)
            await hass.async_block_till_done()
            entries = hass.config_entries.async_entries(DOMAIN)
            assert len(entries) == 1
            entry = entries[0]
            assert entry.state == ConfigEntryState.LOADED, entry.state
            registry = er.async_get(hass)
            output = {
                "entry": entry.entry_id, "uid": entry.unique_id, "data": dict(entry.data),
                "options": dict(entry.options),
                "rooms": {key: [room.title, room.unique_id, dict(room.data)] for key, room in entry.subentries.items()},
                "entities": sorted((e.entity_id, e.unique_id, e.config_subentry_id) for e in
                                   er.async_entries_for_config_entry(registry, entry.entry_id)),
            }
            assert len(output["rooms"]) == 2 and len(output["entities"]) >= 4
            print(stage, entry.state, len(output["rooms"]), len(output["entities"]), flush=True)
            assert "lueftungsberater.region_store" not in hass.data
            if stage != "old":
                from custom_components.lueftungsberater import region_store as store
                from custom_components.lueftungsberater import region_snapshot as data
                import shutil
                calls = []

                async def replay(_hass, temp, release, source):
                    calls.append(source.name)
                    await _hass.async_add_executor_job(shutil.copyfile, sources / source.name, temp / source.name)

                with patch.object(store, "download", replay):
                    shared = store.request_regions(hass)
                    await shared.task
                    assert shared.version == data.CURRENT
                    assert len(calls) == (2 if stage == "upgrade" else 0)
                    assert not shared.legacy.exists()
                    print(stage, "source copies", len(calls), flush=True)
            return output
        finally:
            await hass.async_stop()


def compare(before, sources):
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        after = Path(__file__).resolve().parents[1]
        for stage, tree in (("old", before), ("upgrade", after), ("restart", after)):
            link = folder / "custom_components"
            if link.is_symlink():
                link.unlink()
            link.symlink_to(tree / "custom_components")
            subprocess.run([sys.executable, __file__, str(folder), str(sources), stage], check=True)
        results = [(folder / (s + ".json")).read_bytes() for s in ("old", "upgrade", "restart")]
        assert results[0] == results[1] == results[2]
        print("PASS identical entry, rooms, options, sensor mappings, entity IDs and unique IDs")


if __name__ == "__main__":
    if len(sys.argv) == 3:
        compare(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    else:
        config_dir, source_dir, phase = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
        result = asyncio.run(boot(config_dir, source_dir, phase))
        (config_dir / (phase + ".json")).write_text(json.dumps(result, sort_keys=True))
