"""Replay the same typed CAP areas against two release trees in fresh Linux processes."""
from __future__ import annotations

import argparse
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

AUDIT = Path(os.environ["LB_CAPFIX_ROOT"]) / "docs" / "geodata"


def records(name):
    with (AUDIT / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def cases():
    regions = {r["key"]: r for r in records("regions.csv") if r["after_sha256"]}
    stable = {k: k for k, r in regions.items() if r["before_sha256"] == r["after_sha256"]}
    aliases = {r["key"]: r["after"] for r in records("aliases.csv")
               if r["after"] == r["before"] and r["after"] in stable}
    samples = []
    for group in (stable, aliases):
        keys = sorted(group, key=lambda x: sha256(x.encode()).digest())
        samples.append([(key, regions[group[key]]) for key in keys[:96]])
    trace = []
    for pair in zip(*samples, strict=True):
        for key, row in pair:
            scheme, value = key.split("|")
            xml = f"<area><geocode><valueName>{scheme}</valueName><value>{value}</value></geocode></area>"
            trace.append((ET.fromstring(xml), float(row["probe_lat"]), float(row["probe_lon"])))
    return trace


def worker(tree):
    sys.path.insert(0, str(tree.resolve()))
    from custom_components.lueftungsberater import auto_providers as ap, warning_regions as wr

    if hasattr(wr, "Snapshot"):
        from custom_components.lueftungsberater import region_store
        path = Path(os.environ["LB_REGION_DB"]).resolve()
        wr._SELECTED.set(wr.Snapshot(path, region_store._stamp(path)))

    def rss():
        return int(Path("/proc/self/status").read_text().split("VmRSS:")[1].split()[0]) / 1024

    def replay(batch):
        started = time.perf_counter_ns()
        cpu = time.process_time_ns()
        for elem, lat, lon in batch:
            if not ap._cap_area_matches(elem, lat, lon):
                raise ValueError(f"Unexpected exclusion: {ET.tostring(elem)!r}")
        return {"cpu_ms": (time.process_time_ns() - cpu) / 1e6,
                "wall_ms": (time.perf_counter_ns() - started) / 1e6}

    trace = cases()
    wr.geocode_geometry.cache_clear()
    initial = rss()
    cold = replay(trace)
    cold_lru = wr.geocode_geometry.cache_info()
    wr.geocode_geometry.cache_clear()
    replay(trace[:24])
    warm = replay(trace[:24] * 40)
    warm_lru = wr.geocode_geometry.cache_info()
    if cold_lru.misses != 192 or warm_lru.hits != 960 or cold_lru.maxsize != 48:
        raise ValueError((cold_lru, warm_lru))
    return {"cold_cpu_ms": cold["cpu_ms"], "cold_wall_ms": cold["wall_ms"],
            "warm_cpu_ms": warm["cpu_ms"], "warm_wall_ms": warm["wall_ms"],
            "rss_start_mib": initial, "rss_end_mib": rss(),
            "peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trees", nargs="+", type=Path)
    parser.add_argument("--rounds", default=7, type=int)
    args = parser.parse_args()
    if len(args.trees) == 1:
        print(json.dumps(worker(args.trees[0])))
    else:
        results = {str(tree): [] for tree in args.trees}
        for i in range(args.rounds):
            for tree in args.trees[::1 if i % 2 == 0 else -1]:
                result = subprocess.check_output([sys.executable, __file__, str(tree)], text=True)
                results[str(tree)].append(json.loads(result))
        medians = {tree: {k: round(statistics.median(r[k] for r in runs), 3) for k in runs[0]}
                   for tree, runs in results.items()}
        print(json.dumps({"median": medians, "runs": results}, indent=2))

