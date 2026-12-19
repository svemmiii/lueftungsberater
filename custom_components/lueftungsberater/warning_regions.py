"""Exact on-demand geographic resolution, without materializing the world in RAM.

Both SQLite lookups are read-only; individual geometries retain the
original source coordinates and are decoded only when selected. Calls remain
executor-only, as before. Missing EMMA codes stay unknown rather than being
silently assigned to a whole country.
"""
from __future__ import annotations

from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
import zlib
import lzma
from pathlib import Path
import sqlite3
from typing import Any

_COUNTRIES = Path(__file__).parent / "assets" / "countries.sqlite"
_DWD = _COUNTRIES.parent / "dwd" / "kreise.sqlite"
_DATABASE: Path | None = None  # Standalone offline tools may supply a verified database.


@dataclass(frozen=True)
class Snapshot:
    path: Path
    stamp: tuple[int, int, int, int]


_SELECTED: ContextVar[Snapshot | None] = ContextVar("warning_snapshot", default=None)
_COUNTRY_LOOKUP = ContextVar("country_lookup", default=False)


def run_at(snapshot, target, *args):
    """Make the selected system's database visible only for this executor call."""
    token = _SELECTED.set(snapshot)
    try:
        return target(*args)
    finally:
        _SELECTED.reset(token)


def _connect() -> sqlite3.Connection:
    # A short-lived read-only handle keeps connections out of the event loop,
    # avoids leaked file descriptors and does not retain a multi-MB page cache.
    active = _SELECTED.get()
    path = _COUNTRIES if _COUNTRY_LOOKUP.get() else active.path if active else _DATABASE
    if path is None:
        raise sqlite3.OperationalError("No verified warning database")
    return sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)


def _decode(data: bytes) -> dict[str, Any]:
    return json.loads(lzma.decompress(data))


def geocode_geometry(scheme: str, code: str) -> dict[str, Any] | None:
    """Include the active edition in the key, even across a concurrent atomic swap."""
    selected = _SELECTED.get()
    if selected is None and _DATABASE is None:
        return None
    if selected is not None:
        try:
            stat = selected.path.stat()
        except OSError:
            return None
        if selected.stamp != (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns):
            return None
    return _lookup(selected or _DATABASE, scheme.strip().upper(), code.strip().upper())


def nina_geometry(scheme: str, code: str) -> dict[str, Any] | None:
    """DWD district IDs have their own authoritative, always-local edition."""
    code = code.strip()
    if scheme.strip().upper() == "WARNCELLID" and len(code) == 9 and code.isdigit():
        local = _lookup(_DWD, "WARNCELLID", code)
        if local is not None:
            return local
    return geocode_geometry(scheme, code)


@lru_cache(maxsize=48)
def _lookup(edition, scheme, code):
    if not scheme or not code or "|" in scheme or "|" in code:
        return None
    if edition == _DWD:
        with closing(sqlite3.connect(_DWD.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            row = db.execute("SELECT shape, digest FROM district WHERE code=?", (code,)).fetchone()
        if row is None:
            return None
        try:
            raw = zlib.decompress(row[0])
        except zlib.error as exc:
            raise ValueError("Invalid DWD geometry") from exc
        if sha256(code.encode() + raw).digest() != row[1]:
            raise ValueError("Invalid DWD district checksum")
        return json.loads(raw)
    key = f"{scheme}|{code}"
    query = (
        "SELECT geometry, uncertainty FROM region WHERE key=?"
        if scheme == "EMMA_ID" else
        "SELECT r.geometry, r.uncertainty FROM alias a "
        "JOIN region r ON r.key=a.target WHERE a.key=?"
    )
    with closing(_connect()) as db:
        row = db.execute(query, (key,)).fetchone()
    if row is None:
        return None
    geometry = _decode(row[0])
    if row[1]:
        # Private metadata shares the same 48-slot LRU. The source coordinates
        # stay untouched, even for regions with ambiguous boundary fragments.
        geometry["_uncertainty"] = json.loads(row[1])
    return geometry


geocode_geometry.cache_clear = _lookup.cache_clear
geocode_geometry.cache_info = _lookup.cache_info


def coordinate_country(lat: float, lon: float) -> str | None:
    """The country map is independent of every optional provider."""
    token = _COUNTRY_LOOKUP.set(True)
    try:
        return _country(lat, lon)
    finally:
        _COUNTRY_LOOKUP.reset(token)


def _country(lat: float, lon: float) -> str | None:
    """Return the unique matching country by exact original polygon containment.

    Bounding-box filtering occurs inside SQLite; only nearby candidates are
    inflated. Border/offshore ambiguities correctly remain unknown.
    """
    from .auto_providers import _geojson_contains_point

    with closing(_connect()) as db:
        candidates = db.execute(
            "SELECT code, geometry FROM country "
            "WHERE west <= ? AND east >= ? AND south <= ? AND north >= ?",
            (lon, lon, lat, lat),
        ).fetchall()
    matches = {
        code for code, packed in candidates
        if _geojson_contains_point(_decode(packed), lat, lon)
    }
    return next(iter(matches)) if len(matches) == 1 else None
