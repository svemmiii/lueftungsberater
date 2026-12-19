"""Measure the CAP parser in fresh Linux processes. Input stays in memory."""
from __future__ import annotations

import argparse
import gc
import json
from pathlib import Path
import resource
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def measure(folder):
    sys.path.insert(0, str(folder.resolve()))
    from custom_components.lueftungsberater import auto_providers as ap

    cases = [
        (f'<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><identifier>test-geo</identifier>'
         f'<status>Actual</status><scope>Public</scope><msgType>Alert</msgType><info>'
         f'<language>en-GB</language><event>Storm</event><severity>Severe</severity>'
         f'<area><polygon>{p}</polygon></area></info></alert>', x, y)
        for p, x, y in json.load(sys.stdin)
    ]

    def exercise(hit):
        start = time.perf_counter_ns()
        cpu = time.process_time_ns()
        if hit:
            count = sum(ap._parse_cap_document(xml, x, y) is not None for xml, x, y in cases)
        else:
            count = sum(ap._parse_cap_document(xml, -70, -120) is not None for xml, x, y in cases)
        delta = (time.process_time_ns() - cpu) / 1e6
        elapsed = (time.perf_counter_ns() - start) / 1e6
        if count != 417 * hit:
            raise RuntimeError(f"Unexpected result: {count} hits")
        return delta, elapsed

    exercise(True)
    exercise(False)
    result = {}
    for hit, name in ((True, "in"), (False, "out")):
        gc.collect()
        result[name] = exercise(hit)
    result["rss"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    return result


def compare(baseline, feeds):
    from shapely.geometry import Polygon
    from check_cap_geometry import archived

    items = []
    for text in archived(feeds):
        poly = Polygon([tuple(map(float, s.split(","))) for s in text.split()])
        if poly.is_valid and not poly.is_empty:
            point = poly.representative_point()
            items.append((text, point.x, point.y))
    if len(items) != 417:
        raise ValueError(f"Unexpected number of valid polygons: {len(items)}")
    payload = json.dumps(items)
    for position in (0, 1, 1, 0, 0, 1, 1, 0, 0, 1):
        folder = (baseline, ROOT)[position]
        proc = subprocess.run(
            [sys.executable, __file__, "--worker", str(folder)],
            input=payload, text=True, capture_output=True,
        )
        if proc.returncode:
            raise RuntimeError(proc.stderr)
        print(json.dumps({"path": ("geo", "capfix")[position], **json.loads(proc.stdout)}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--feeds", type=Path)
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(measure(args.worker)))
    elif args.baseline and args.feeds:
        compare(args.baseline, args.feeds)
    else:
        parser.error("--baseline and --feeds required")
