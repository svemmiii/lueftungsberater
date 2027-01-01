"""Compare sequential release trees in fresh processes with a fixed local NINA workload."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from datetime import datetime, timezone
from inspect import signature
import json
import os
from pathlib import Path
import resource
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace


def process_usage():
    status = Path("/proc/self/status").read_text().split("VmRSS:")[1]
    return {"rss_mib": round(int(status.split()[0]) / 1024, 2),
            "fd": len(os.listdir("/proc/self/fd"))}


async def benchmark():
    with TemporaryDirectory() as folder:
        return await _run(Path(folder))


async def _run(folder: Path):
    from custom_components.lueftungsberater import auto_providers as ap, warning_regions as regions
    from custom_components.lueftungsberater.location import EffectiveLocation

    location = EffectiveLocation(50.8, 6.03, None, "DE", "home", datetime.now(timezone.utc))
    if hasattr(regions, "Snapshot"):
        regions._DATABASE = Path(os.environ["LB_REGION_DB"]).resolve()
    with closing(regions._connect()) as db:
        keys = db.execute("SELECT key FROM region ORDER BY length(geometry), key LIMIT 60").fetchall()
    codes = [r[0].split("|", 1) for r in keys]
    square = {"type": "Polygon", "coordinates": [[[5,50], [7,50], [7,51], [5,51], [5,50]]]}
    requests = 0
    async def regional(*_):
        return "1", {str(i): ("dwd", "1", {}) for i in range(6)}
    async def fetch(_session, url):
        nonlocal requests
        requests += 1
        if url.endswith("geojson"):
            return square
        i = int(url.split("/")[-1].split(".")[0])
        return {"info": [{"event": "Weather", "area": {"geocode": {"valueName": scheme, "value": code}}}
                         for scheme, code in codes[i::6]]}
    main = threading.get_ident()
    sql_on_loop = 0
    connect = regions._connect
    def traced():
        nonlocal sql_on_loop
        if threading.get_ident() == main:
            sql_on_loop += 1
        return connect()
    regions._connect, ap._nina_regional_candidates, ap._get_json = traced, regional, fetch
    regions.geocode_geometry.cache_clear()
    state = ap.AutoProviderState()
    hass = SimpleNamespace(
        data={}, config=SimpleNamespace(path=folder.joinpath), async_add_executor_job=asyncio.to_thread,
    )
    args = (None, location, state)
    if "hass" in signature(ap._fetch_nina_warnings).parameters:
        args = (hass, *args)
    before = process_usage()
    cpu = time.process_time()
    await asyncio.sleep(.25)
    idle = (time.process_time() - cpu) * 1000
    runs = []
    for _ in range(8):
        gaps = []
        running = True
        async def heartbeat():
            last = time.perf_counter()
            while running:
                await asyncio.sleep(.002)
                now = time.perf_counter()
                gaps.append(max(0, (now - last - .002) * 1000))
                last = now
        beat = asyncio.create_task(heartbeat())
        await asyncio.sleep(.008)
        start, cpu = time.perf_counter(), time.process_time()
        result = await ap._fetch_nina_warnings(*args)
        duration, cost = time.perf_counter() - start, time.process_time() - cpu
        await asyncio.sleep(.006)
        running = False
        await beat
        assert len(result.warnings) == 6 and result.error is None
        runs.append({"ms": round(duration*1000,2), "cpu_ms": round(cost*1000,2), "loop_lag_ms": round(max(gaps),2)})
    return {"before": before, "after": process_usage(),
            "maxrss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,2),
            "idle_cpu_ms_per_250ms": round(idle,3), "http": requests, "sql_main": sql_on_loop,
            "lru": list(regions.geocode_geometry.cache_info()), "runs": runs}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_tree", type=Path, nargs="?", default=Path(__file__).resolve().parents[1])
    sys.path.insert(0, str(parser.parse_args().source_tree.resolve()))
    print(json.dumps(asyncio.run(benchmark()), indent=2))
