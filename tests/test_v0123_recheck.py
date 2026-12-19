"""Cold-start and continuity regressions from the LOCALGEO acceptance run."""
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import (
    airing, auto_providers as ap, location, providers, warning_regions as wr,
)
from custom_components.lueftungsberater.auto_polling import AutomaticPolling
from custom_components.lueftungsberater.const import CONF_WINDOWS, DOMAIN
from test_v0123_region_store import CODE, LOCATION, SHAPE, feed, lab as lab_fixture, run

lab = lab_fixture


def test_all_dwd_keys_and_coordinates_without_europe(monkeypatch):
    monkeypatch.setattr(wr, "_DATABASE", None)
    wr.geocode_geometry.cache_clear()
    digest = sha256()
    with closing(sqlite3.connect(wr._DWD.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        rows = db.execute("SELECT code,digest FROM district ORDER BY code").fetchall()
        assert len(rows) == 402
        for code, signature in rows:
            shape = wr.nina_geometry("WARNCELLID", code)
            assert shape["type"] in ("Polygon", "MultiPolygon") and shape["coordinates"]
            digest.update(signature)
    assert digest.hexdigest() == "ae07a8fa984462db3328a3b3aae076beca9743e1bb16ea88437ae25f24525526"
    assert wr.geocode_geometry.cache_info().currsize == 48
    assert wr.nina_geometry("WARNCELLID", "999999999") is None
    assert wr.geocode_geometry("WARNCELLID", "909573999") is None
    wr.geocode_geometry.cache_clear()


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("near", [70, 110])
async def test_two_dwd_areas_no_europe_download(hass, monkeypatch, lab, reverse, near):
    manager, http, *_ = lab
    now = dt_util.utcnow()
    entry = MockConfigEntry(domain=DOMAIN, data={"warning_source_mode": "auto"})
    entry.add_to_hass(hass)
    pos = replace(LOCATION, latitude=49.47, longitude=10.96)
    areas = [("909573999", near), ("909274999", 180 - near)]
    if reverse:
        areas.reverse()

    async def get_json(_, url):
        if url.endswith(".geojson"):
            return {"type": "Polygon", "coordinates": [
                [[10, 48], [14, 48], [14, 51], [10, 51], [10, 48]]]}
        return {"status": "Actual", "sender": "dwd", "info": [
            {"headline": "Sturmböen", "language": "de-DE", "description": f"Böen {speed} km/h erwartet.",
             "effective": (now - timedelta(minutes=10)).isoformat(),
             "onset": (now - timedelta(minutes=1)).isoformat(),
             "expires": (now + timedelta(minutes=40)).isoformat(),
             "area": {"geocode": {"valueName": "WARNCELLID", "value": key}}}
            for key, speed in areas]}

    monkeypatch.setattr(ap, "_get_json", get_json)
    monkeypatch.setattr(ap, "_nina_regional_candidates",
                        AsyncMock(return_value=("1", {"test": ("dwd", "rev", {})})))
    state = ap._state(hass, entry)
    state.warning = await ap._fetch_nina_warnings(hass, None, pos, state)
    assert [b.area_match for b in state.warning.warnings[0].info_blocks] == [not reverse, reverse]
    assert providers.warning_assessment(hass, entry).weather_hard_lock is (near == 110)
    assert not http.calls and manager.task is None and not manager.directory.exists()


async def test_refilter_after_first_fetch_without_http(hass, lab, monkeypatch):
    manager, http, *_ = lab
    http.gate.clear()
    entry = MockConfigEntry(domain=DOMAIN, data={"warning_source_mode": "auto"})
    entry.add_to_hass(hass)
    polling = AutomaticPolling(hass, entry, AsyncMock())
    polling.location = replace(LOCATION, latitude=50, longitude=5, country="NL")
    get_text = AsyncMock(return_value=feed(CODE))
    monkeypatch.setattr(ap, "_get_text", get_text)
    try:
        assert not await polling._job("warnings", bootstrap=True)
        state = ap._state(hass, entry)
        assert not state.warning.available and not state.warning.warnings
        stamp = state.warning.fetched_at
        http.gate.set()
        await manager.task
        await hass.async_block_till_done()
        await polling.tasks["region_recheck"]
        assert state.warning.available and state.warning.fetched_at == stamp
        assert state.warning.warnings[0].evidence_at == stamp
        assert get_text.await_count == 1
    finally:
        http.gate.set()
        await polling.close()


async def test_count_success_toward_limit_and_read_restored_copy(hass, lab):
    manager, http, *_ = lab
    for _ in range(4):
        await run(hass, manager)
        saved = manager.active.read_bytes()
        manager.active.unlink()
    await run(hass, manager)
    assert len(http.calls) == 8 and manager.snapshot is None
    manager.active.write_bytes(saved)
    await run(hass, manager)
    assert manager.version == manager.release and len(http.calls) == 8


async def test_unknown_links_do_not_starve_direct_hits(hass, lab, monkeypatch):
    manager, http, *_ = lab
    http.gate.clear()
    entries = "".join(f'<entry><id>{n}</id>{CODE}<link type="application/cap+xml" '
                      f'href="https://feeds.meteoalarm.org/{n}.cap"/></entry>' for n in range(120))
    get_text = AsyncMock(side_effect=[feed(SHAPE).replace("</feed>", entries + "</feed>")]
                         + [OSError("offline") for _ in range(120)])
    monkeypatch.setattr(ap, "_get_text", get_text)
    try:
        result = await ap._fetch_meteoalarm_warnings(
            hass, None, replace(LOCATION, latitude=50, longitude=5), "NL", ap.AutoProviderState())
        assert not result.available and result.error == "unresolved_warning_areas"
        assert [w.warning_id for w in result.warnings] == ["regional"]
        assert get_text.await_count == 5
    finally:
        http.gate.set()
        await manager.task


@pytest.mark.parametrize("invalid", [
    "<entry/>", "<error>busy</error>", "<entry><title>x</title></entry>",
    "<entry><id>x</id><status>broken</status></entry>",
    "<entry><id>x</id><sent>broken</sent></entry>",
    "<entry><id>x</id><id>y</id></entry>",
])
def test_bad_entry_never_clears_valid_sibling(invalid):
    records, _, errors = ap._parse_atom_entries(feed(SHAPE).replace("</feed>", invalid + "</feed>"), 50, 5)
    assert errors == 1 and len(records) == 1
    assert ap._parse_atom_entries("<feed/>", 50, 5) == ([], [], 0)
    with pytest.raises(ValueError):
        ap._parse_atom_entries("<error/>", 50, 5)


@pytest.mark.parametrize("change", ["Cancel", "Update"])
@pytest.mark.parametrize("wrong", ["sender", "sent", "identifier", "none"])
def test_cap_reference_is_scoped(change, wrong):
    now = dt_util.utcnow()
    record = ap.AutoWarningRecord("id", "meteoalarm_auto", "weather", sender="issuer", issued_at=now)
    sender = "other" if wrong == "sender" else "issuer"
    stamp = now - timedelta(seconds=1) if wrong == "sent" else now
    key = "other" if wrong == "identifier" else "id"
    update = replace(record, msg_type=change, issued_at=now + timedelta(minutes=1),
                     references=f"{sender},{key},{stamp.isoformat()}")
    assert (ap._warning_identity(record) in ap._superseded(update)) is (wrong == "none")


def test_stale_report_is_not_movement():
    now = dt_util.utcnow()
    held = replace(LOCATION, source="device_tracker.rv", updated_at=now - timedelta(minutes=8))
    assert not location.materially_changed(held, held, now=now)
    paused = replace(held, available=False)
    assert location.materially_changed(held, paused, now=now)
    assert not location.materially_changed(paused, paused, now=now)
    assert location.materially_changed(paused, held, now=now)


async def test_partial_outage_and_qualified_pause(hass, freezer):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    room = SimpleNamespace(subentry_id="test", data={CONF_WINDOWS: ["cover.roof", "binary_sensor.side"]})
    hass.states.async_set("binary_sensor.side", "unavailable")
    hass.states.async_set("cover.roof", "open")
    tracker = airing.RoomAiringTracker(hass, entry, room)
    await tracker.async_initialize()
    try:
        assert tracker.is_open and tracker.partial_outage and tracker.data_status == "current"
        hass.states.async_set("binary_sensor.side", "off")
        await hass.async_block_till_done()
        assert not tracker.partial_outage
        freezer.tick(timedelta(seconds=300))
        hass.states.async_set("cover.roof", "unavailable")
        await hass.async_block_till_done()
        freezer.tick(timedelta(seconds=90))
        hass.states.async_set("cover.roof", "open")
        await hass.async_block_till_done()
        assert tracker.current_airing_qualified and tracker.current_open_minutes == 5
    finally:
        await tracker.async_stop()


async def test_bad_small_csv_stops_large_transfer(hass, monkeypatch, lab):
    from custom_components.lueftungsberater import region_store

    manager, http, first, _ = lab
    monkeypatch.setattr(region_store, "CHUNK", first.aliases.size)
    http.files[first.url(first.aliases)] = b"bad"
    await run(hass, manager)
    assert [url for url, _ in http.calls] == [first.url(first.aliases)]
    assert manager.failures == 1 and manager.snapshot is None
