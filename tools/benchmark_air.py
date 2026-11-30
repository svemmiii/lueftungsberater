"""Replay 72 h of air-model responses in both release trees without contacting providers."""
import argparse
import asyncio
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import resource
import statistics
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch


async def replay(root, entries, missing):
    sys.path.insert(0, str(root))
    from homeassistant.core import HomeAssistant
    from custom_components.lueftungsberater import auto_polling, auto_providers as ap
    from custom_components.lueftungsberater.location import EffectiveLocation

    start = datetime(2026, 11, 23, tzinfo=timezone.utc)
    now = start
    location = EffectiveLocation(51, 9, 100, "DE", "home", now)
    counts = {"full": 0, "target": 0, "metadata": 0}
    hass = HomeAssistant(str(root))
    async def response(session, url, **kwargs):
        if url.endswith("static/meta.json"):
            counts["metadata"] += 1
            return {"last_run_initialisation_time": int(start.timestamp()),
                    "last_run_availability_time": int(start.timestamp()),
                    "data_end_time": int((start + timedelta(days=5)).timestamp()), "update_interval_seconds": 86400}
        keys = kwargs["params"]["current"].split(",")
        counts["full" if len(keys) > 1 else "target"] += 1
        fields = {"pm2_5": 13, "pm10": 16, "ozone": 51, "nitrogen_dioxide": 23,
                  "carbon_dioxide": None if missing else 460}
        return {"current": {"time": int(now.timestamp()), **{k: fields[k] for k in keys}}, "timezone": "UTC"}

    jobs = []
    async def publish():
        pass
    # No sockets: real pacer and composition, with transport replaced by decoded HTTP fixtures.
    with ExitStack() as mock:
        mock.enter_context(patch.object(auto_polling, "async_get_clientsession", return_value=None))
        mock.enter_context(patch.object(ap, "_get_json", response))
        mock.enter_context(patch.object(ap.dt_util, "utcnow", lambda: now))
        if hasattr(auto_polling, "request_metadata"):
            from custom_components.lueftungsberater import air_model
            mock.enter_context(patch.object(air_model, "async_get_clientsession", return_value=None))
        for idx in range(entries):
            config = SimpleNamespace(data={}, title="Benchmark", entry_id=str(idx))
            job = auto_polling.AutomaticPolling(hass, config, publish)
            job.location = location
            jobs.append(job)
        durations = []
        lag = []
        loop = asyncio.get_running_loop()
        def heartbeat(tick):
            lag.append((time.perf_counter_ns() - tick) / 1e6)
        real_sleep = asyncio.sleep
        async def advance(seconds):
            if seconds != 60:
                raise AssertionError(seconds)
            await real_sleep(0)
        await ap._async_forecast_timezone("UTC")
        mock.enter_context(patch.object(asyncio, "sleep", advance))
        start_cpu = time.process_time()
        for _ in range(288):
            start_tick = time.perf_counter_ns()
            loop.call_soon(heartbeat, start_tick)
            for job in jobs:
                await job._job("air_model", bootstrap=True)
                if hasattr(job, "_retry_partial"):
                    await job._retry_partial(ap._state(hass, job.entry))
            await real_sleep(0)
            durations.append((time.perf_counter_ns()-start_tick)/1e6)
            now += timedelta(minutes=15)
        cpu_ms = (time.process_time()-start_cpu)*1e3
        for job in jobs:
            await job.close()
    return {"entries": entries, "missing_co2": missing, "requests": counts, "cycles": 288,
            "cpu_ms": round(cpu_ms, 2), "process_max_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024, 2),
            "heartbeat_p95_ms": round(statistics.quantiles(lag, n=100)[94], 4),
            "event_loop_cycle_p95_ms": round(statistics.quantiles(durations, n=100)[94], 4)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--entries", type=int, choices=(1, 2), default=1)
    parser.add_argument("--missing-co2", action="store_true")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(replay(args.project_root.resolve(), args.entries, args.missing_co2))))
