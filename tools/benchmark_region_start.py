"""Time the first two-room config entry on a fresh isolated HA core, Linux."""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import resource
import sys
import tempfile
import time
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntries


async def run(tree):
    spec = importlib.util.spec_from_file_location("smoke", tree / "tools/smoke_homeassistant.py")
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    original = ConfigEntries.async_add
    readings = []

    async def measured(self, entry, *args, **kwargs):
        if entry.domain != "lueftungsberater" or entry.title != "Rooms":
            return await original(self, entry, *args, **kwargs)
        cpu, start = time.process_time_ns(), time.perf_counter_ns()
        result = await original(self, entry, *args, **kwargs)
        readings.append({"wall_ms": (time.perf_counter_ns() - start) / 1e6,
                         "cpu_ms": (time.process_time_ns() - cpu) / 1e6,
                         "peak_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024})
        return result

    with tempfile.TemporaryDirectory() as folder, patch.object(ConfigEntries, "async_add", measured):
        await smoke.run(folder, True)
        if len(readings) != 1 or (Path(folder) / ".storage/lueftungsberater_geodata").exists():
            raise AssertionError("Unexpected setup count or optional storage")
    print(json.dumps(readings[0]))


if __name__ == "__main__":
    asyncio.run(run(Path(sys.argv[1]).resolve()))
