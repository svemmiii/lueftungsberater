"""Pinned, offline construction of the optional MeteoAlarm SQLite snapshot.

All functions touching disk or decoding large inputs run in an executor.
Only accept previously audited pairs. A source change also needs a fresh
review of topology instructions and the canonical digest of the result.
"""
from __future__ import annotations

from contextlib import closing
import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import file_digest, sha256
import json
import lzma
import os
from pathlib import Path
import sqlite3

ASSETS = Path(__file__).parent / "assets"
LEGACY_SHA = "f07a2b3e13db55f0d8dc7409508ff175c1f49b8e655d2dc8c560a0027e2ee0c6"
ROOT = "https://gitlab.com/meteoalarm-pm-group/documents/-/raw/"


@dataclass(frozen=True)
class Source:
    name: str
    size: int
    digest: str


@dataclass(frozen=True)
class Release:
    date: str
    revision: str
    shapes: Source
    aliases: Source
    regions: int
    mappings: int
    topology: str
    fingerprint: str

    @property
    def identity(self) -> str:
        return ":".join(("1", self.date, self.revision, self.shapes.digest,
                         self.aliases.digest, self.topology, self.fingerprint))

    def url(self, source: Source) -> str:
        return ROOT + self.revision + "/" + source.name


CURRENT = Release(
    "2026-11-13", "b6acb3f8de9d2a34692c9409b54c4fae016bdaec",
    Source("MeteoAlarm_Geocodes_2026_11_13.json", 31473299,
           "28a09e1193b55b036c52226b91f225e6fbddb578d8505a1dad5e8991b34c53a6"),
    Source("MeteoAlarm_Geocodes-Aliases_2026_11_13.csv", 39470,
           "0a9f7cec4e525118fee2101f453b185359ab08e4747a60c872497ded7e631ff7"),
    2019, 1811,
    "322724f47b782210ecf680a4170fa92e65a50c12b747d83a66b5bdb05ba3ba34",
    "c2203d8a5fe30ab7a0dae62b4c3237c2ff64a40d561163752ed3651ae4edcdf1",
)
# Retain compatible manifests here when advancing CURRENT. No network discovery.
APPROVED = (CURRENT,)


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def encode(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _points(coords):
    if isinstance(coords[0], (float, int)):
        yield coords
    else:
        for part in coords:
            yield from _points(part)


def _intersection(a, b, c, d):
    """Derive a disputed junction from two source edges without rounding inputs."""
    (x, y), (x2, y2), (u, v), (u2, v2) = [tuple(map(Fraction, p)) for p in (a, b, c, d)]
    dx, dy, du, dv = x2 - x, y2 - y, u2 - u, v2 - v
    t = ((u - x) * dv - (v - y) * du) / (dx * dv - dy * du)
    return [float(x + t * dx), float(y + t * dy)]


def _mask(geometry, instructions):
    # A rule contains only zero-based vertex or edge positions. It cannot
    # produce a point or identify a region without the verified source bytes.
    points = list(_points(geometry["coordinates"]))

    def point(index):
        if isinstance(index, int):
            return points[index]
        i, j = index
        return _intersection(points[i], points[i+1], points[j], points[j+1])

    segments, polygons = instructions
    return encode({
        "segments": [[point(a), point(b)] for a, b in segments],
        "polygons": [{"type": "Polygon", "coordinates": [
            [point(p) for p in ring] for ring in polygon
        ]} for polygon in polygons],
    }).decode()


def _feature_texts(path: Path):
    """Read the exact compact FeatureCollection in bounded windows, one feature at a time."""
    prefix = '{"crs":{"properties":{"name":"urn:ogc:def:crs:OGC:1.3:CRS84"},"type":"name"},"features":['
    suffix = '],"type":"FeatureCollection"}'
    marker = ',"type":"Feature"}'
    with path.open(encoding="utf-8") as file:
        if file.read(len(prefix)) != prefix:
            raise ValueError("Unexpected coordinate system or document format")
        chunk = file.read(131072)
        while True:
            # Avoid building a partial coordinate tree at each read boundary.
            while (at := chunk.find(marker)) < 0:
                more = file.read(131072)
                if len(chunk) >= 1048576 or not more:
                    raise ValueError("Truncated or oversized feature")
                chunk += more
            end = at + len(marker)
            yield chunk[:end]
            chunk = chunk[end:]
            if len(chunk) < len(suffix):
                chunk += file.read(131072)
            if chunk.startswith(","):
                chunk = chunk[1:]
            elif chunk == suffix and not file.read(1):
                return
            else:
                raise ValueError("Incomplete feature collection")


def features(path: Path):
    for text in _feature_texts(path):
        yield json.loads(text)


def _typed(name, code):
    if any(not x or x != x.strip().upper() or "|" in x for x in (name, code)):
        raise ValueError("Malformed area code")
    return f"{name}|{code}"


def _region(text, native):
    # The audited edition is already canonical except for exponent notation.
    # SQLite validates JSON without allocating Python objects for every vertex.
    if native is not None:
        row = native.execute("""
            SELECT json_extract(?1, '$.properties.code'), json_extract(?1, '$.properties.type'),
                   json_extract(?1, '$.geometry.type'), json_extract(?1, '$.geometry')
            WHERE json_valid(?1) AND json_extract(?1, '$.type') = 'Feature'
        """, (text,)).fetchone()
        if not row:
            raise ValueError("Malformed feature")
        code, kind, shape, geometry = row
        if kind != "EMMA_ID" or shape not in ("Polygon", "MultiPolygon"):
            raise ValueError("Unexpected region")
        if "e-" not in geometry and "e+" not in geometry:
            return _typed(kind, code), geometry.encode()

    feature = json.loads(text)
    props, geometry = feature["properties"], feature["geometry"]
    if (feature["type"] != "Feature" or props["type"] != "EMMA_ID"
            or geometry["type"] not in ("Polygon", "MultiPolygon")):
        raise ValueError("Unexpected region")
    return _typed(props["type"], props["code"]), encode(geometry)


def _rows(folder, release, db=None):
    rules = (ASSETS / "topology.json").read_bytes()
    if sha256(rules).hexdigest() != release.topology:
        raise ValueError("Topology review does not match the requested edition")
    rules = json.loads(rules)
    native = None
    if db is not None and release.shapes == CURRENT.shapes:
        try:
            db.execute("SELECT json_valid('{}'), json_extract('{}', '$')").fetchone()
        except sqlite3.OperationalError:
            pass
        else:
            native = db
    for text in _feature_texts(folder / release.shapes.name):
        key, raw = _region(text, native)
        rule = rules.pop(sha256(raw).hexdigest(), None)
        mask = _mask(json.loads(raw), rule) if rule else None
        yield key, lzma.compress(raw, preset=0), mask
    if rules:
        raise ValueError("Missing regions with reviewed topology")


def _aliases(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != ["CODE", "ALIAS_CODE", "ALIAS_TYPE"]:
            raise ValueError("Unexpected alias schema")
        for row in reader:
            yield _typed(row["ALIAS_TYPE"], row["ALIAS_CODE"]), _typed("EMMA_ID", row["CODE"])


def _digest(db, *, canonical=False, legacy=False):
    """Use length prefixes. Verify the canonical payload once, then the packed data at restart."""
    digest = sha256()

    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)

    for key, blob, mask in db.execute("SELECT key, geometry, uncertainty FROM region ORDER BY key"):
        add(key.encode())
        raw = lzma.decompress(blob) if canonical else blob
        add(encode(json.loads(raw)) if legacy else raw)
        add((mask or "").encode())
    for key, target in db.execute("SELECT key, target FROM alias ORDER BY key"):
        add(key.encode())
        add(target.encode())
    return digest.hexdigest()


def _integrity(db, release):
    if (db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchone()
            or not db.execute("PRAGMA foreign_key_list(alias)").fetchone()
            or db.execute("SELECT count(*) FROM region").fetchone()[0] != release.regions
            or db.execute("SELECT count(*) FROM alias").fetchone()[0] != release.mappings):
        raise ValueError("Invalid SQLite geography")


def _readonly(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)


def inspect_database(path: Path, approved=APPROVED) -> Release | None:
    if not path.is_file():
        return None
    try:
        with closing(_readonly(path)) as db:
            meta = db.execute("SELECT identity, checksum FROM snapshot").fetchall()
            if len(meta) != 1:
                return None
            release = next((r for r in approved if r.identity == meta[0][0]), None)
            if release:
                _integrity(db, release)
                if _digest(db) == meta[0][1]:
                    return release
    except (sqlite3.Error, ValueError, TypeError, AttributeError):
        return None
    return None


def build(path: Path, folder: Path, release: Release, *, legacy: Path | None = None):
    """Construct only a private staging file. Never modify a live or packaged DB."""
    if path.exists():
        raise FileExistsError(path)
    if legacy is not None:
        if sha(legacy) != LEGACY_SHA or release != APPROVED[0]:
            raise ValueError("Unrecognised legacy file")
    else:
        for source in (release.shapes, release.aliases):
            original = folder / source.name
            if original.stat().st_size != source.size or sha(original) != source.digest:
                raise ValueError("Source size or SHA-256 mismatch")
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            PRAGMA cache_size=-768;
            CREATE TABLE region (
                key TEXT PRIMARY KEY CHECK(key GLOB 'EMMA_ID|?*'),
                geometry BLOB NOT NULL, uncertainty TEXT
            ) WITHOUT ROWID;
            CREATE TABLE alias (
                key TEXT PRIMARY KEY CHECK(key NOT GLOB 'EMMA_ID|*'),
                target TEXT NOT NULL REFERENCES region(key)
            ) WITHOUT ROWID;
            CREATE TABLE snapshot (identity TEXT NOT NULL, checksum TEXT NOT NULL);
        """)
        if legacy:
            with closing(_readonly(legacy)) as old:
                db.executemany("INSERT INTO region VALUES(?,?,?)",
                               old.execute("SELECT key,geometry,uncertainty FROM region"))
                db.executemany("INSERT INTO alias VALUES(?,?)", old.execute("SELECT key,target FROM alias"))
        else:
            db.executemany("INSERT INTO region VALUES(?,?,?)", _rows(folder, release, db))
            db.executemany("INSERT INTO alias VALUES(?,?)", _aliases(folder / release.aliases.name))
        if _digest(db, canonical=True, legacy=legacy is not None) != release.fingerprint:
            raise ValueError("Snapshot does not match the reviewed geometry, masks and mappings")
        db.execute("INSERT INTO snapshot VALUES(?,?)", (release.identity, _digest(db)))
    if inspect_database(path, (release,)) != release:
        raise ValueError("Failed final readback")


def publish(staged: Path, active: Path):
    """A crash leaves either the previously validated file or the entire new one."""
    with staged.open("rb") as file:
        os.fsync(file.fileno())
    os.replace(staged, active)
    if hasattr(os, "O_DIRECTORY"):
        fd = os.open(active.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
