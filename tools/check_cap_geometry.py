"""Offline GEOS cross-check of the CAP ring test. Only this tool needs Shapely."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from hashlib import sha256
import math
from pathlib import Path
import random
import sys
import xml.etree.ElementTree as ET

import shapely
from shapely.geometry import Polygon

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from custom_components.lueftungsberater import auto_providers as ap  # noqa: E402


def synthetic():
    generator = random.Random(20261215)
    for i in range(12000):
        n = generator.randint(4, 30)
        if i % 3 == 0:
            pts = [(generator.randint(-8, 8), generator.randint(-8, 8)) for _ in range(n)]
        else:
            pts = []
            for j in range(n):
                radius = generator.uniform(0.25, 4)
                angle = math.tau * j / n
                pts.append((50 + math.cos(angle) * radius, 6 + math.sin(angle) * radius))
            if i % 3 == 1:
                pts[1], pts[2] = pts[2], pts[1]
            if i % 5 == 0:
                pts.insert(1, pts[0])
        yield " ".join(f"{x},{y}" for x, y in pts + pts[:1])


def archived(folder):
    with (ROOT / "docs" / "geodata" / "countries.csv").open(encoding="utf-8") as file:
        for record in csv.DictReader(file):
            if not record["feed"]:
                continue
            data = (folder / record["feed"]).read_bytes()
            if sha256(data).hexdigest() != record["sha256_feed"]:
                raise ValueError(f"Different feed: {record['country']}")
            for part in ET.fromstring(data).findall(".//{*}polygon"):
                yield part.text


def check(texts):
    counts = Counter()
    for i, text in enumerate(texts):
        points = [tuple(map(float, s.split(","))) for s in text.split()]
        expected = Polygon(points)
        valid = expected.is_valid and not expected.is_empty
        counts["valid" if valid else "invalid"] += 1
        counts["pairs"] += len(points)
        if any(a == b for a, b in zip(points, points[1:])):
            counts["adjacent_duplicates"] += 1
        # The independent reference uses CAP tuple order here (x=lat, y=lon).
        probes = [(-70, -120, False)]
        if valid:
            sample = expected.representative_point()
            probes += [(sample.x, sample.y, True), (*points[0], True)]
        else:
            probes += [(*points[0], False)]
        for lat, lon, inside in probes:
            try:
                hit = ap._cap_polygon_contains(text, lat, lon)
            except ap.UnresolvedWarningArea:
                if valid:
                    raise AssertionError(f"Valid case {i} unresolved") from None
            else:
                if not valid or hit != inside:
                    raise AssertionError(f"Wrong classification in case {i}: {hit}, {valid=}, {inside=}")
            counts["probes"] += 1
    return dict(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feeds", type=Path, help="Local archive matching the hashes in countries.csv")
    args = parser.parse_args()
    print("GEOS", shapely.geos_version_string)
    if args.feeds:
        print("Archived", check(archived(args.feeds)))
    print("Synthetic", check(synthetic()))
