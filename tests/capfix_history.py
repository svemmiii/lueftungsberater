"""Extra private comparison with the extracted CAPFIX audit registers (LB_CAPFIX_ROOT)."""
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import sqlite3

import pytest

from custom_components.lueftungsberater import auto_providers as ap, warning_regions as wr
from test_v0123_warning_geodata import alert, area, code, encoded, rows

BASE = Path(os.environ["LB_CAPFIX_ROOT"])
AUDIT = BASE / "docs" / "geodata"
BROKEN = BASE / "tests" / "fixtures" / "geodata_unresolved_v0122.csv"


def test_inventory_and_foreign_keys():
    inventory = rows(AUDIT / "regions.csv")
    aliases = rows(AUDIT / "aliases.csv")
    old = {r["key"] for r in inventory if r["before_sha256"]}
    new = {r["key"] for r in inventory if r["after_sha256"]}
    previous = {r["key"]: r["before"] for r in aliases if r["before"]}
    active = {r["key"]: r["after"] for r in aliases if r["after"]}
    broken = {(r["alias"], r["target"]) for r in rows(BROKEN)}
    assert len(inventory) == len(old | new) == 2080
    assert (len(old), len(new), len(new - old), len(old - new)) == (2054, 2019, 26, 61)
    assert sum(r["before_sha256"] != r["after_sha256"] for r in inventory if r["key"] in old & new) == 107
    assert len(aliases) == len(previous.keys() | active.keys()) == 1889
    assert (len(previous), len(active)) == (758, 1811)
    assert len(previous.items() & active.items()) == 680
    assert {k: v for k, v in previous.items() if v in new} == {
        k: active[k] for k in previous.keys() & active.keys()
    }
    assert len(broken) == 71 and len({target for _, target in broken}) == 68
    assert {(k, v) for k, v in previous.items() if v not in old} == broken
    assert set(active.values()) <= new
    with closing(wr._connect()) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA foreign_key_list(alias)").fetchall()
        assert dict(db.execute("SELECT key, target FROM alias")) == active
        assert {k for (k,) in db.execute("SELECT key FROM region")} == new
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM alias WHERE 0")
    with closing(sqlite3.connect(wr._COUNTRIES.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        h = sha256()
        for *fields, blob in db.execute("SELECT * FROM country ORDER BY id"):
            h.update(encoded(fields))
            h.update(blob)
        assert h.hexdigest() == "f33cb487773671424d137c0b19173144c4bc50a615f4cc4576fa4412bd017eb8"


def test_every_region_alias_and_retired_code():
    """Check all coordinates by digest and actual containment at independent GEOS probes."""
    wr.geocode_geometry.cache_clear()
    inventory = {r["key"]: r for r in rows(AUDIT / "regions.csv")}
    aliases = {r["key"]: r["after"] for r in rows(AUDIT / "aliases.csv")}
    for key, target in [(k, k) for k in inventory] + list(aliases.items()):
        geo = wr.geocode_geometry(*key.split("|"))
        if not target or not inventory[target]["after_sha256"]:
            assert geo is None, key
            with pytest.raises(ap.UnresolvedWarningArea):
                ap._cap_area_matches(area(code(key)), 50, 5.5)
            continue
        row = inventory[target]
        assert geo, key
        raw = {k: v for k, v in geo.items() if k != "_uncertainty"}
        assert sha256(encoded(raw)).hexdigest() == row["after_sha256"], key
        mask = geo.get("_uncertainty")
        assert (sha256(encoded(mask)).hexdigest() if mask else "") == row["mask_sha256"], key
        lat, lon = float(row["probe_lat"]), float(row["probe_lon"])
        footprint = area(code(key))
        assert ap._cap_area_matches(footprint, lat, lon), key
        assert not ap._cap_area_matches(footprint, -60.0, -120.0), key
    assert wr.geocode_geometry.cache_info().currsize == wr.geocode_geometry.cache_info().maxsize == 48
    wr.geocode_geometry.cache_clear()


@pytest.mark.parametrize("alias,target", [(r["alias"], r["target"]) for r in rows(BROKEN)])
def test_orphan_never_proves_lock_or_clear(alias, target):
    for key in (alias, target):
        assert wr.geocode_geometry(*key.split("|")) is None
        with pytest.raises(ap.UnresolvedWarningArea):
            ap._parse_cap_document(alert(code(key)), 50, 5.5)
    # A real footprint still applies independently of an obsolete supplemental code.
    polygon = "<polygon>49,5 49,6 51,6 51,5 49,5</polygon>"
    assert ap._parse_cap_document(alert(code(alias) + polygon), 50, 5.5) is not None
    assert ap._parse_cap_document(alert(code(alias) + polygon), 52, 5.5) is None


def test_source_self_intersections_only_withhold_disputed_parts():
    masks = [r for r in rows(AUDIT / "regions.csv") if r["mask_sha256"]]
    assert len(masks) == 31
    for row in masks:
        key = row["key"]
        mask = wr.geocode_geometry(*key.split("|"))["_uncertainty"]
        for (x1, y1), (x2, y2) in mask["segments"]:
            with pytest.raises(ap.UnresolvedWarningArea):
                ap._cap_area_matches(area(code(key)), (y1 + y2) / 2, (x1 + x2) / 2)
        for poly in mask["polygons"]:
            lon, lat = poly["coordinates"][0][0]
            with pytest.raises(ap.UnresolvedWarningArea):
                ap._cap_area_matches(area(code(key)), lat, lon)
    with pytest.raises(ap.UnresolvedWarningArea):
        ap._cap_area_matches(area(code("EMMA_ID|EI820")), 54.535, -10.87)


def test_country_registry_and_live_code_inventory():
    countries = rows(AUDIT / "countries.csv")
    assert len(countries) == 40
    assert {r["country"] for r in countries} == set(ap._METEOALARM_COUNTRIES) | {"DE", "US"}
    for row in countries:
        cc = row["country"]
        assert wr.coordinate_country(float(row["probe_lat"]), float(row["probe_lon"])) == cc
        if cc in ap._METEOALARM_COUNTRIES:
            assert row["feed"] == "meteoalarm-legacy-atom-" + ap._METEOALARM_COUNTRIES[cc]
        assert not int(row["unresolved_after"] or 0)
    assert sum(int(r["entries"] or 0) for r in countries) == 1991
    assert sum(int(r["unresolved_before"] or 0) for r in countries) == 26
    codes = rows(AUDIT / "feed-codes.csv")
    assert len({r["key"] for r in codes}) == len(codes) == 906
    with closing(wr._connect()) as db:
        aliases = dict(db.execute("SELECT key,target FROM alias"))
    active = {r["key"]: r["country"] for r in rows(AUDIT / "regions.csv") if r["after_sha256"]}
    for item in codes:
        target = aliases.get(item["key"], item["key"])
        assert target == item["target_after"]
        assert active[target] == item["country"]


async def test_surviving_hacs_legacy_database_imported_once(hass, tmp_path, monkeypatch):
    from custom_components.lueftungsberater import region_snapshot as data, region_store as store
    from unittest.mock import Mock

    donor = BASE / "custom_components" / "lueftungsberater" / "assets" / "geodata.sqlite"
    manager = store.Store(tmp_path / "external", donor)
    network = Mock(side_effect=AssertionError("Unexpected network access"))
    monkeypatch.setattr(store, "async_get_clientsession", network)
    hass.data[store.KEY] = manager
    store.request_regions(hass)
    await manager.task
    assert manager.version == data.CURRENT
    assert await hass.async_add_executor_job(data.sha, donor) == data.LEGACY_SHA
    assert await hass.async_add_executor_job(data.inspect_database, manager.active) == data.CURRENT
    stamp = manager.snapshot.stamp
    restarted = store.Store(manager.directory, tmp_path / "removed-by-hacs.sqlite")
    hass.data[store.KEY] = restarted
    store.request_regions(hass)
    await restarted.task
    assert restarted.version == data.CURRENT and restarted.snapshot.stamp == stamp
    assert not network.called
