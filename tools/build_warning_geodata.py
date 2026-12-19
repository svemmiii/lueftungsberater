"""Historical CAPFIX cross-check, private output only. Requires Shapely.

Inputs and attribution are documented in custom_components/lueftungsberater/assets/SOURCES.md.
For the deployed streaming builder see region_snapshot.py. Never commit generated files.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import csv
from hashlib import sha256
import io
import json
import lzma
from pathlib import Path
import sqlite3

import shapely as geo
from shapely.geometry import mapping, shape

BASE_SHA = "e2ca2516285bd3fcc16ceaa17e410c76d721027ac0bfa436baea22e0291d86b9"
REGIONS = "MeteoAlarm_Geocodes_2026_11_13.json"
ALIASES = "MeteoAlarm_Geocodes-Aliases_2026_11_13.csv"
REGION_SHA = "28a09e1193b55b036c52226b91f225e6fbddb578d8505a1dad5e8991b34c53a6"
ALIAS_SHA = "0a9f7cec4e525118fee2101f453b185359ab08e4747a60c872497ded7e631ff7"


def checked(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"Unexpected SHA-256 for {path}")
    return data


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def typed(scheme, code):
    if any(not value or value != value.strip().upper() or "|" in value for value in (scheme, code)):
        raise ValueError(f"Invalid code {scheme!r} {code!r}")
    return f"{scheme}|{code}"


def load_pair(folder):
    source = json.loads(checked(folder / REGIONS, REGION_SHA))
    if source["crs"]["properties"]["name"] != "urn:ogc:def:crs:OGC:1.3:CRS84":
        raise ValueError("Expected CRS84 longitude, latitude")
    regions = {}
    for feature in source["features"]:
        props = feature["properties"]
        key = typed(props["type"], props["code"])
        if props["type"] != "EMMA_ID" or key in regions:
            raise ValueError(f"Unexpected or duplicate region {key}")
        regions[key] = feature
    aliases = {}
    rows = csv.DictReader(io.StringIO(checked(folder / ALIASES, ALIAS_SHA).decode("utf-8-sig")))
    for item in rows:
        key = typed(item["ALIAS_TYPE"], item["ALIAS_CODE"])
        target = typed("EMMA_ID", item["CODE"])
        if key in aliases or key in regions or target not in regions or key.startswith("EMMA_ID|"):
            raise ValueError(f"Ambiguous or missing assignment {key} -> {target}")
        aliases[key] = target
    return regions, aliases


def ambiguity_mask(polygon):
    """Mark defects, never substitute repaired outlines for official polygons.

    Include junctions, dangling segments and areas where standard interpretations
    of a self-touching/crossing ring differ. Only used to withhold a decision.
    """
    if polygon.is_valid:
        return None
    degree = Counter()
    for line in geo.get_parts(geo.node(polygon.boundary)):
        degree.update((line.coords[0], line.coords[-1]))
    segments = {(p, p) for p, count in degree.items() if count != 2}
    parts = geo.get_parts(geo.make_valid(polygon, method="linework"))
    for part in parts:
        if "LineString" in part.geom_type:
            for line in geo.get_parts(part):
                segments.update(zip(line.coords, list(line.coords)[1:]))
        elif "Polygon" not in part.geom_type:
            raise ValueError(f"Unexpected component: {part.geom_type}")
    fragments = {}
    area = geo.union_all([g for g in parts if "Polygon" in g.geom_type])
    for candidate in (
        geo.make_valid(polygon, method="structure", keep_collapsed=False),
        polygon.buffer(0),
        geo.reverse(polygon).buffer(0),
    ):
        for fragment in geo.get_parts(area.symmetric_difference(candidate)):
            if not fragment.is_empty:
                if fragment.geom_type != "Polygon":
                    raise ValueError(f"Unexpected difference: {fragment.geom_type}")
                item = mapping(geo.normalize(fragment))
                fragments[encode(item)] = item
    if not segments and not fragments:
        raise ValueError(f"Unclassified topology problem: {geo.is_valid_reason(polygon)}")
    return {"segments": sorted(segments), "polygons": [fragments[k] for k in sorted(fragments)]}


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def build(base, folder, dest, audit):
    if dest.exists():
        raise FileExistsError(dest)
    checked(base, BASE_SHA)
    regions, aliases = load_pair(folder)
    with closing(sqlite3.connect(base.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as src:
        old = dict(src.execute("SELECT key, geometry FROM region"))
        previous = dict(src.execute("SELECT key, target FROM alias"))
        countries = src.execute("SELECT * FROM country ORDER BY id").fetchall()

    inventory = []
    with closing(sqlite3.connect(dest)) as db, db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE region (
                key TEXT PRIMARY KEY CHECK(key GLOB 'EMMA_ID|?*'),
                geometry BLOB NOT NULL, uncertainty TEXT
            ) WITHOUT ROWID;
            CREATE TABLE alias (
                key TEXT PRIMARY KEY CHECK(key NOT GLOB 'EMMA_ID|*'),
                target TEXT NOT NULL REFERENCES region(key)
            ) WITHOUT ROWID;
            CREATE TABLE country (id INTEGER PRIMARY KEY, code TEXT NOT NULL,
                west REAL NOT NULL, south REAL NOT NULL, east REAL NOT NULL,
                north REAL NOT NULL, geometry BLOB NOT NULL);
            CREATE INDEX country_bbox ON country (west, east, south, north);
        """)
        db.executemany("INSERT INTO country VALUES(?,?,?,?,?,?,?)", countries)
        for key in sorted(old.keys() | regions.keys()):
            prior = json.loads(lzma.decompress(old[key])) if key in old else None
            before = sha256(encode(prior)).hexdigest() if prior else ""
            if key not in regions:
                country = "IE" if key.startswith("EMMA_ID|EI") else key[8:10]
                inventory.append((key, country, "", before, "", "", "", "", ""))
                continue
            feature = regions[key]
            geom, props = feature["geometry"], feature["properties"]
            poly = shape(geom)
            if poly.geom_type not in {"Polygon", "MultiPolygon"} or poly.is_empty or poly.area <= 0:
                raise ValueError(f"Bad geometry: {key}")
            if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in geo.get_coordinates(poly)):
                raise ValueError(f"Bad coordinate: {key}")
            # Check the literal source rings. GEOS can close a ring on input.
            parts = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
            for part in parts:
                if not part or any(len(ring) < 4 or ring[0] != ring[-1] for ring in part):
                    raise ValueError(f"Missing or unclosed ring: {key}")
            mask = ambiguity_mask(poly)
            point = geo.make_valid(poly).representative_point() if mask else poly.representative_point()
            raw = encode(geom)
            blob = old[key] if geom == prior else lzma.compress(raw)
            db.execute("INSERT INTO region VALUES(?,?,?)",
                       (key, blob, encode(mask).decode() if mask else None))
            inventory.append((key, props["country"], props["name"], before,
                              sha256(raw).hexdigest(), point.x, point.y,
                              geo.is_valid_reason(poly), sha256(encode(mask)).hexdigest() if mask else ""))
        db.executemany("INSERT INTO alias VALUES(?,?)", sorted(aliases.items()))
        if db.execute("PRAGMA foreign_key_check").fetchall() or db.execute(
            "PRAGMA integrity_check"
        ).fetchall() != [("ok",)]:
            raise ValueError("Invalid SQLite file")

    audit.mkdir(exist_ok=True, parents=True)
    write_csv(audit / "regions.csv",
              ("key", "country", "name", "before_sha256", "after_sha256",
               "probe_lon", "probe_lat", "topology", "mask_sha256"), inventory)
    write_csv(audit / "aliases.csv", ("key", "before", "after"),
              ((key, previous.get(key, ""), aliases.get(key, ""))
               for key in sorted(previous.keys() | aliases.keys())))
    print(f"{len(regions)} regions, {len(aliases)} aliases, {len(countries)} country features")
    print(sha256(dest.read_bytes()).hexdigest(), dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "folder", "dest", "audit"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    build(args.base, args.folder, args.dest, args.audit)

