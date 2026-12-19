"""Network-free lifecycle tests. Both the HTTP stream and the storage volume are isolated."""
from __future__ import annotations

import asyncio
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.lueftungsberater import (
    auto_providers as ap, region_snapshot as data, region_store as store, warning_regions as wr,
)
from custom_components.lueftungsberater.const import (
    CONF_WARNING_SOURCE_MODE, CONF_WEATHER_SOURCE_MODE, WARNING_SOURCE_AUTO, WEATHER_SOURCE_MANUAL,
)
from test_provider_location_regressions import LOCATION


class Response:
    def __init__(self, http, url):
        self.http = http
        self.url = url
        self.content = self
        self.status = http.status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def iter_chunked(self, size):
        raw = self.http.files[self.url]
        self.http.started.set()
        yield raw[:3]
        await self.http.gate.wait()
        if self.http.fault:
            raise OSError("offline")
        for i in range(3, len(raw), size):
            yield raw[i:i + size]


class HTTP:
    def __init__(self):
        self.started, self.gate = asyncio.Event(), asyncio.Event()
        self.gate.set()
        self.calls = []
        self.files = {}
        self.status = 200
        self.fault = False

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return Response(self, url)


def edition(http, seq=1):
    """Two compatible editions with different, synthetic footprints and the same alias."""
    west = 4 if seq == 1 else 6
    geo = {"type": "Polygon", "coordinates": [
        [[west, 49], [west+2, 49], [west+2, 52], [west, 52], [west, 49]],
    ]}
    feature = {"type": "Feature", "geometry": geo, "properties": {"code": "TEST", "type": "EMMA_ID"}}
    payload = data.encode({
        "crs": {"properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}, "type": "name"},
        "features": [feature], "type": "FeatureCollection",
    })
    aliases = b"CODE,ALIAS_CODE,ALIAS_TYPE\nTEST,00001,LOCAL\n"
    digest = sha256()
    for part in (b"EMMA_ID|TEST", data.encode(geo), b"", b"LOCAL|00001", b"EMMA_ID|TEST"):
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    release = data.Release(
        f"2026-10-0{seq}", str(seq)*40,
        data.Source("synthetic.json", len(payload), sha256(payload).hexdigest()),
        data.Source("synthetic.csv", len(aliases), sha256(aliases).hexdigest()),
        1, 1, sha256(b"{}").hexdigest(), digest.hexdigest(),
    )
    http.files[release.url(release.shapes)] = payload
    http.files[release.url(release.aliases)] = aliases
    return release


@pytest.fixture
def lab(tmp_path, monkeypatch, hass):
    http = HTTP()
    first, second = edition(http), edition(http, 2)
    assets = tmp_path / "components" / "test" / "assets"
    assets.mkdir(parents=True)
    (assets / "topology.json").write_bytes(b"{}")
    monkeypatch.setattr(data, "ASSETS", assets)
    monkeypatch.setattr(wr, "_DATABASE", None)
    monkeypatch.setattr(store, "async_get_clientsession", lambda _: http)
    manager = store.Store(tmp_path / "storage", assets / "geodata.sqlite", first, (first, second))
    hass.data[store.KEY] = manager
    return manager, http, first, second


async def run(hass, manager):
    assert store.request_regions(hass) is manager
    await manager.task


def read(manager):
    return wr.run_at(manager.snapshot, wr.geocode_geometry, "LOCAL", "00001")


def feed(parts):
    return f"<feed><entry><id>regional</id>{parts}</entry></feed>"


CODE = "<geocode><valueName>LOCAL</valueName><value>00001</value></geocode>"
SHAPE = "<polygon>49,4 49,6 51,6 51,4 49,4</polygon>"


async def test_concurrent_entries_nonblocking_explicit_polygon_then_code(hass, lab, monkeypatch):
    manager, http, release, _ = lab
    http.gate.clear()
    loc = replace(LOCATION, latitude=50, longitude=5.5, country="NL")
    monkeypatch.setattr(ap, "_get_text", AsyncMock(return_value=feed(CODE)))
    try:
        results = await asyncio.wait_for(asyncio.gather(*(
            ap._fetch_auto_warning(hass, None, loc, "NL", ap.AutoProviderState()) for _ in range(20)
        )), 5)
        await asyncio.wait_for(http.started.wait(), 5)
        assert not manager.task.done() and len(http.calls) == 1
        assert all(not r.available and not r.warnings and r.error == "unresolved_warning_areas" for r in results)
        monkeypatch.setattr(ap, "_get_text", AsyncMock(return_value=feed(SHAPE)))
        result = await ap._fetch_auto_warning(hass, None, loc, "NL", ap.AutoProviderState())
        assert result.available and len(result.warnings) == 1
        assert await hass.async_add_executor_job(wr.coordinate_country, 50.8, 6.03) == "DE"
    finally:
        http.gate.set()
        if manager.task:
            await manager.task
    assert [url for url, _ in http.calls] == [release.url(release.shapes), release.url(release.aliases)]
    assert all(set(kwargs) == {"allow_redirects", "timeout"} and not kwargs["allow_redirects"]
               for url, kwargs in http.calls)
    assert manager.version == release
    assert read(manager)
    monkeypatch.setattr(ap, "_get_text", AsyncMock(return_value=feed(CODE)))
    result = await ap._fetch_auto_warning(hass, None, loc, "NL", ap.AutoProviderState())
    await manager.task
    assert result.available and len(result.warnings) == 1
    assert len(http.calls) == 2


@pytest.mark.parametrize("country", ("DE", "US", None, "CA"))
async def test_no_meteoalarm_no_database(hass, lab, monkeypatch, country):
    manager, http, _, _ = lab
    monkeypatch.setattr(ap, "_fetch_nina_warnings", AsyncMock(return_value=SimpleNamespace()))
    monkeypatch.setattr(ap, "_fetch_nws_warnings", AsyncMock(return_value=SimpleNamespace()))
    await ap._fetch_auto_warning(hass, None, LOCATION, country, ap.AutoProviderState())
    assert not http.calls and manager.task is None and not manager.directory.exists()


async def test_mobile_country_change_and_invalid_location(hass, lab, monkeypatch):
    manager, http, _, _ = lab
    entry = SimpleNamespace(data={CONF_WARNING_SOURCE_MODE: WARNING_SOURCE_AUTO,
                                 CONF_WEATHER_SOURCE_MODE: WEATHER_SOURCE_MANUAL}, entry_id="rv", title="Camper")
    monkeypatch.setattr(ap, "async_get_clientsession", lambda _: object())
    monkeypatch.setattr(ap, "_get_text", AsyncMock(return_value=feed(CODE)))

    async def nina(_hass, _session, location, state):
        return ap.AutoWarningData("nina_auto", ap.dt_util.utcnow(), True, "DE",
                                  ap._safety_location_key("warning", location))

    monkeypatch.setattr(ap, "_fetch_nina_warnings", nina)

    async def move(lat, lon):
        await ap.async_refresh_auto_providers(
            hass, entry, replace(LOCATION, latitude=lat, longitude=lon, source="device_tracker.rv"), force=True,
        )
        if manager.task:
            await manager.task
        return ap.auto_warning_data(hass, entry)

    assert (await move(50.8, 6.03)).country == "DE" and not http.calls
    await move(52.1, 5.1)
    assert len(http.calls) == 2
    inside = await move(51.5, 5.5)
    assert inside.country == "NL" and len(inside.warnings) == 1
    outside = await move(52.2, 6.5)
    assert outside.country == "NL" and not outside.warnings
    assert outside.safety_source_key != inside.safety_source_key
    assert (await move(50.8, 6.03)).country == "DE"
    assert (await move(51.5, 5.5)).warnings
    await ap.async_refresh_auto_providers(hass, entry, replace(LOCATION, available=False))
    assert ap.auto_warning_data(hass, entry).error == "location_stale"
    assert len(http.calls) == 2


async def test_restart_reuses_db_and_cleans_only_interrupted_temps(hass, lab):
    manager, http, first, _ = lab
    await run(hass, manager)
    original = manager.active.read_bytes()
    interrupted = manager.directory / ".building-crashed"
    interrupted.mkdir()
    (interrupted / store.ACTIVE).write_bytes(b"incomplete")
    keep = manager.directory / "another_file"
    keep.write_text("unchanged")
    http.fault = True
    restarted = store.Store(manager.directory, manager.legacy, first, (first,))
    hass.data[store.KEY] = restarted
    await run(hass, restarted)
    assert restarted.version == first and read(restarted)
    assert not interrupted.exists() and keep.read_text() == "unchanged"
    assert restarted.active.read_bytes() == original and len(http.calls) == 2


async def test_new_release_replaces_only_after_validation_invalidates_lru(hass, lab):
    manager, http, first, second = lab
    await run(hass, manager)
    old = manager.snapshot
    assert read(manager)["coordinates"][0][0][0] == 4
    manager.release = second
    http.started.clear()
    http.gate.clear()
    store.request_regions(hass)
    try:
        await asyncio.wait_for(http.started.wait(), 5)
        assert read(manager)["coordinates"][0][0][0] == 4
        assert data.inspect_database(manager.active, manager.approved) == first
    finally:
        http.gate.set()
        await manager.task
    assert len(http.calls) == 4 and manager.version == second
    assert read(manager)["coordinates"][0][0][0] == 6
    assert wr.run_at(old, wr.geocode_geometry, "LOCAL", "00001") is None
    assert not list(manager.directory.glob(".building-*"))


@pytest.mark.parametrize("problem", (
    "truncated", "checksum", "oversize", "redirect", "offline", "alias", "publish", "structure", "wrong-count",
))
async def test_failed_upgrade_keeps_verified_database(hass, lab, monkeypatch, problem):
    manager, http, first, second = lab
    await run(hass, manager)
    old = manager.active.read_bytes()
    manager.release = second
    shape = second.url(second.shapes)
    if problem == "truncated":
        http.files[shape] = http.files[shape][:-1]
    elif problem == "checksum":
        http.files[shape] = b"x" + http.files[shape][1:]
    elif problem == "oversize":
        http.files[shape] += b"!"
    elif problem == "redirect":
        http.status = 302
    elif problem == "offline":
        http.fault = True
    elif problem == "alias":
        http.files[second.url(second.aliases)] = b"X" * second.aliases.size
    elif problem == "publish":
        def refuse(*_):
            raise OSError("no space")
        monkeypatch.setattr(data, "publish", refuse)
    elif problem == "structure":
        manager.release = replace(second, fingerprint="f"*64)
    else:
        manager.release = replace(second, regions=7)
    await run(hass, manager)
    assert manager.version == first and manager.failures == 1
    assert manager.active.read_bytes() == old and read(manager)
    assert not list(manager.directory.glob(".building-*"))
    task = manager.task
    for _ in range(50):
        assert store.request_regions(hass).task == task


@pytest.mark.parametrize("restart", [False, True])
async def test_corruption_and_deleted_database_are_repaired(hass, lab, restart):
    manager, http, first, _ = lab
    await run(hass, manager)
    assert read(manager)
    if restart:
        with closing(sqlite3.connect(manager.active)) as db, db:
            db.execute("UPDATE region SET geometry = X'00'")
        assert data.inspect_database(manager.active, (first,)) is None
        manager = store.Store(manager.directory, manager.legacy, first, (first,))
        hass.data[store.KEY] = manager
    else:
        manager.active.unlink()
        assert read(manager) is None
    await run(hass, manager)
    assert len(http.calls) == 4 and read(manager)


async def test_cancel_during_incoming_data_then_restart(hass, lab):
    manager, http, first, _ = lab
    http.gate.clear()
    store.request_regions(hass)
    await asyncio.wait_for(http.started.wait(), 5)
    manager.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await manager.task
    assert not manager.active.exists() and not list(manager.directory.glob(".building-*"))
    http.gate.set()
    await run(hass, manager)
    assert manager.version == first and len(http.calls) == 3


async def test_recovery_after_offline_feed(hass, lab, monkeypatch):
    manager, http, first, _ = lab
    http.fault = True
    monkeypatch.setattr(ap, "_get_text", AsyncMock(side_effect=[OSError("offline"), feed(CODE)]))
    with pytest.raises(OSError):
        await ap._fetch_auto_warning(hass, None, LOCATION, "NL", ap.AutoProviderState())
    await manager.task
    assert manager.failures == 1 and manager.snapshot is None
    http.fault = False
    await ap._fetch_auto_warning(hass, None, LOCATION, "NL", ap.AutoProviderState())
    await manager.task
    assert manager.version == first and read(manager) and len(http.calls) == 3


async def test_retries_bounded_without_permanent_timer(hass, lab):
    manager, http, _, _ = lab
    http.fault = True
    for _ in range(30):
        manager.retry_at = 0
        await run(hass, manager)
    assert len(http.calls) == 4 and manager.failures == 4
    manager.attempts = [x - 86401 for x in manager.attempts]
    http.fault = False
    await run(hass, manager)
    assert len(http.calls) == 6 and read(manager)


async def test_io_kept_in_workers_and_handles_read_only(hass, lab, monkeypatch):
    manager, _, _, _ = lab
    thread = threading.get_ident()
    seen = set()

    def tracked(module, name):
        fn = getattr(module, name)

        def invoke(*args, **kwargs):
            assert threading.get_ident() != thread
            seen.add(name)
            return fn(*args, **kwargs)

        monkeypatch.setattr(module, name, invoke)

    for name in ("_local", "_begin", "_end", "_append", "_stamp"):
        tracked(store, name)
    for name in ("build", "publish", "inspect_database"):
        tracked(data, name)
    tracked(wr, "_connect")
    await run(hass, manager)
    assert await hass.async_add_executor_job(read, manager)
    assert seen == {"_local", "_begin", "_end", "_append", "_stamp",
                    "build", "publish", "inspect_database", "_connect"}
    with closing(data._readonly(manager.active)) as db:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM alias")


def test_public_package_has_no_warning_datasets():
    root = Path(__file__).resolve().parents[1]
    assert not (data.ASSETS / "geodata.sqlite").exists()
    assert not (root / "tests" / "fixtures" / "geodata_unresolved_v0122.csv").exists()
    assert not any((root / "docs" / "geodata" / name).exists() for name in (
        "aliases.csv", "regions.csv", "feed-codes.csv", "cases.csv",
    ))
    rules = json.loads((data.ASSETS / "topology.json").read_bytes())
    assert len(rules) == 31
    assert all(len(key) == 64 and int(key, 16) for key in rules)
    assert "." not in json.dumps(rules) and "EMMA" not in json.dumps(rules)
    assert data.sha(wr._COUNTRIES) == "4b743f824a03f257007d75986bfa49df5fcc0ff55f11ed0b115af734693feaac"


async def test_remote_only_never_starts_local_store(hass, monkeypatch):
    from unittest.mock import Mock
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components import lueftungsberater as integration

    entry = MockConfigEntry(domain="lueftungsberater", data={"entry_kind": "remote"})
    entry.add_to_hass(hass)
    coordinator = Mock(data={})
    for name in ("_async_register_frontend", "async_prepare_language"):
        monkeypatch.setattr(integration, name, AsyncMock())
    for name in ("async_register_api", "async_sync_remote_room_devices"):
        monkeypatch.setattr(integration, name, Mock())
    monkeypatch.setattr(integration, "async_get_or_create_remote_coordinator", AsyncMock(return_value=coordinator))
    assert await integration.async_setup_entry(hass, entry)
    coordinator.async_add_listener.assert_called_once()
    assert store.KEY not in hass.data


async def test_cancel_during_local_build_cannot_replace_the_database(hass, lab, monkeypatch):
    manager, http, first, second = lab
    await run(hass, manager)
    start, unblock = threading.Event(), threading.Event()
    real = data.build

    def slow(*args, **kwargs):
        real(*args, **kwargs)
        start.set()
        if not unblock.wait(10):
            raise TimeoutError()

    monkeypatch.setattr(data, "build", slow)
    manager.release = second
    store.request_regions(hass)
    try:
        assert await hass.async_add_executor_job(start.wait, 6)
        manager.task.cancel()
        await asyncio.sleep(0)
    finally:
        unblock.set()
    with pytest.raises(asyncio.CancelledError):
        await manager.task
    assert data.inspect_database(manager.active, manager.approved) == first
    assert len(http.calls) == 4 and not list(manager.directory.glob(".building-*"))


def test_all_active_lookups_and_payloads_match_reviewed_digest(region_database):
    assert data.inspect_database(region_database) == data.CURRENT
    with closing(data._readonly(region_database)) as db:
        assert data._digest(db, canonical=True) == data.CURRENT.fingerprint
        for key, in db.execute("SELECT key FROM region ORDER BY key"):
            assert wr.geocode_geometry(*key.split("|"))["coordinates"]
        for alias, target in db.execute("SELECT key,target FROM alias ORDER BY key"):
            assert wr.geocode_geometry(*alias.split("|")) == wr.geocode_geometry(*target.split("|"))
        assert wr.geocode_geometry.cache_info().currsize == wr.geocode_geometry.cache_info().maxsize == 48
        wr.geocode_geometry.cache_clear()
