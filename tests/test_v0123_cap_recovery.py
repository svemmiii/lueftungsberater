"""Only correlated CAP evidence may refine or retire an active warning."""
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lueftungsberater import auto_providers as ap, providers, safety_state
from custom_components.lueftungsberater.auto_polling import AutomaticPolling
from custom_components.lueftungsberater.const import DOMAIN
from test_v0123_region_store import CODE, LOCATION, SHAPE, feed, lab as lab_fixture, run

lab = lab_fixture
URL = "https://feeds.meteoalarm.org/test/document.cap"
HERE = replace(LOCATION, latitude=50, longitude=5, country="NL")
FAR = "<polygon>49,7 49,8 51,8 51,7 49,7</polygon>"
LINK = f'<link type="application/cap+xml" href="{URL}"/>'
CLOSE = "Keep windows closed."


def header(now, ident="A", sender="issuer", age=10):
    sent = (now - timedelta(minutes=age)).isoformat()
    return f"<identifier>{ident}</identifier><sent>{sent}</sent><sender>{sender}</sender>"


def alert(now, ident="A", instruction=CLOSE, extra="", shape=SHAPE):
    return (f"<entry><id>urn:atom:{ident}</id>{header(now, ident)}<msgType>Alert</msgType>"
            f"<event>Storm</event><instruction>{instruction}</instruction>"
            f"<expires>{(now+timedelta(minutes=30)).isoformat()}</expires>{shape}{extra}</entry>")


def withdrawal(now, references="A", extra=""):
    refs = " ".join(f"issuer,{key},{(now-timedelta(minutes=10)).isoformat()}"
                    for key in references)
    return (f"<entry><id>urn:cancel</id>{header(now, 'X', age=1)}<msgType>Cancel</msgType>"
            f"<references>{refs}</references>{extra}</entry>")


def detail(now, ident="A", sender="issuer", age=10, area=SHAPE):
    return (f"<alert>{header(now, ident, sender, age)}<msgType>Alert</msgType><info>"
            f"<headline>Details</headline><event>Storm</event>"
            f"<instruction>{CLOSE}</instruction><area>{area}</area></info></alert>")


def setup_poll(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={"warning_source_mode": "auto"})
    entry.add_to_hass(hass)
    poll = AutomaticPolling(hass, entry, AsyncMock())
    poll.location = HERE
    return poll, entry


async def assess(hass, poll, entry):
    await poll._job("warnings", bootstrap=True)
    choice = providers.warning_assessment(hass, entry)
    await safety_state.async_apply_persistent_safety_state(
        hass, entry, providers.WeatherAssessment(), choice,
    )
    return choice


@pytest.mark.parametrize("sibling", ["bad", "protected", "also_retired", "other_cancel"])
@pytest.mark.parametrize("restart", [False, True])
async def test_partial_withdrawal(hass, lab, monkeypatch, sibling, restart):
    manager, *_ = lab
    await run(hass, manager)
    now = dt_util.utcnow()
    both = sibling in ("protected", "also_retired")
    initial = alert(now) + (alert(now, "B") if both else "")
    target = {"also_retired": "AB", "other_cancel": "B"}.get(sibling, "A")
    second = withdrawal(now, target) + "<entry/>"
    if sibling == "protected":
        second += alert(now, "B")
    mock = AsyncMock(side_effect=[f"<feed>{initial}</feed>", f"<feed>{second}</feed>"])
    monkeypatch.setattr(ap, "_get_text", mock)
    poll, entry = setup_poll(hass)
    try:
        assert (await assess(hass, poll, entry)).official_close_instruction
        if restart:
            ap._bucket(hass).clear()
            safety_state._bucket(hass).clear()
        result = await assess(hass, poll, entry)
        assert not ap._state(hass, entry).warning.available
        assert result.official_close_instruction == (sibling in ("protected", "other_cancel"))
        if sibling == "protected":
            assert result.warning_ids == {"B"}
        if target != "B":
            assert not any(w.warning_id == "A" for w in ap._state(hass, entry).warning.warnings)
    finally:
        await poll.close()
        await manager.task


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("variant", ["identical", "weaker", "cancel", "ambiguous", "invalid",
                                    "contradiction", "future", "expired", "bad_ref"])
async def test_envelope_order(hass, lab, monkeypatch, reverse, variant):
    manager, *_ = lab
    await run(hass, manager)
    now = dt_util.utcnow()
    later = (now + timedelta(minutes=4)).isoformat()
    earlier = (now - timedelta(seconds=3)).isoformat()
    extra = {
        "ambiguous": "<message_type>Update</message_type>",
        "contradiction": f"<references>issuer,B,{earlier}</references>",
        "invalid": "<info><effective>broken</effective></info>",
        "future": f"<info><effective>{later}</effective></info>",
        "expired": f"<expires>{earlier}</expires>",
        "cancel": "<message_type>cancel</message_type>",
    }
    one = alert(now)
    two = withdrawal(now, extra=extra.get(variant, ""))
    if variant in ("identical", "weaker"):
        two = alert(now, instruction=CLOSE if variant == "identical" else "Stay informed.")
    if variant == "bad_ref":
        two = two.replace("</references>", " malformed</references>")
    payload = (two + one) if reverse else (one + two)
    monkeypatch.setattr(ap, "_get_text", AsyncMock(return_value=f"<feed>{payload}</feed>"))
    poll, entry = setup_poll(hass)
    try:
        result = await assess(hass, poll, entry)
        data = ap._state(hass, entry).warning
        assert data.available == (variant in ("identical", "cancel"))
        assert len(data.warnings) == 1
        assert result.official_close_instruction == (variant != "cancel")
        assert len(result.warning_notices) <= 1
    finally:
        await poll.close()
        await manager.task


@pytest.mark.parametrize("broken", ["id", "sender", "time", "html", "xml", "network", "missing"])
async def test_cache_only_after_association(hass, lab, monkeypatch, freezer, broken):
    manager, *_ = lab
    await run(hass, manager)
    now = dt_util.utcnow()
    first = {
        "id": detail(now, ident="not_A", area=FAR),
        "sender": detail(now, sender="other", area=FAR),
        "time": detail(now, age=9, area=FAR),
        "html": "<html>error</html>",
        "xml": "<alert>",
        "network": OSError("no connection"),
        "missing": detail(now, area=FAR).replace("<sender>issuer</sender>", ""),
    }[broken]
    atom = "<feed>" + alert(now, extra=LINK) + "</feed>"
    get = AsyncMock(side_effect=[atom, first, atom, detail(now, area=FAR), atom])
    monkeypatch.setattr(ap, "_get_text", get)
    state = ap.AutoProviderState()
    async def read():
        result = await ap._fetch_meteoalarm_warnings(hass, None, HERE, "NL", state)
        await manager.task
        return result
    initial = await read()
    assert not initial.available and initial.warnings[0].instruction == CLOSE
    assert URL not in state.meteoalarm_cache and get.await_count == 2
    freezer.tick(timedelta(seconds=60))
    for _ in range(2):
        result = await read()
        assert result.available and result.warnings == []
    assert URL in state.meteoalarm_cache and get.await_count == 5


@pytest.mark.parametrize("longitude", [5, 7])
@pytest.mark.parametrize("change", ["success", "failed", "move", "new_feed", "closed"])
async def test_map_change_without_network(hass, lab, monkeypatch, longitude, change):
    manager, http, first, second = lab
    await run(hass, manager)
    poll, entry = setup_poll(hass)
    poll.location = replace(HERE, longitude=longitude)
    get = AsyncMock(return_value=feed(CODE))
    monkeypatch.setattr(ap, "_get_text", get)
    try:
        assert await poll._job("warnings", bootstrap=True)
        await manager.task
        state = ap._state(hass, entry)
        initial = state.warning
        assert initial.available and bool(initial.warnings) == (longitude == 5)
        manager.release = second
        http.fault = change == "failed"
        if change == "closed":
            await poll.close()
        if change == "move":
            poll.generation += 1
            poll.location = replace(HERE, longitude=10)
        if change == "new_feed":
            state.warning = None
        await run(hass, manager)
        await hass.async_block_till_done()
        if task := poll.tasks.get("region_recheck"):
            await task
        assert get.await_count == 1
        assert manager.version == (first if change == "failed" else second)
        if change == "success":
            assert state.warning.fetched_at == initial.fetched_at
            assert bool(state.warning.warnings) == (longitude == 7)
        elif change == "new_feed":
            assert state.warning is None
        else:
            assert state.warning is initial
    finally:
        await poll.close()



@pytest.mark.parametrize("offline", [True, False])
async def test_verified_detail_survives_edition_change(hass, lab, monkeypatch, offline):
    """Keep enough evidence for a new map even after transport or detail cache expiry."""
    manager, _, _, second = lab
    await run(hass, manager)
    now = dt_util.utcnow()
    atom = "<feed>" + alert(now, extra=LINK) + "</feed>"
    get = AsyncMock(side_effect=[atom, detail(now, area=CODE), OSError("offline")])
    monkeypatch.setattr(ap, "_get_text", get)
    poll, entry = setup_poll(hass)
    try:
        assert await poll._job("warnings", bootstrap=True)
        await manager.task
        state = ap._state(hass, entry)
        received = state.warning.fetched_at
        assert state.warning.warnings[0].headline == "Details"
        if offline:
            assert not await poll._job("warnings", bootstrap=True)
            await manager.task
        state.meteoalarm_cache.clear()
        manager.release = second
        await run(hass, manager)
        await hass.async_block_till_done()
        if job := poll.tasks.get("region_recheck"):
            await job
        assert state.warning.available is (not offline)
        assert state.warning.fetched_at == received
        assert get.await_count == 2 + int(offline)
        assert state.warning.pending_feed[2] == manager.snapshot
        if not offline:
            assert state.warning.warnings == []
    finally:
        await poll.close()


async def test_future_cancel_activation_and_expiry(hass, lab, monkeypatch, freezer):
    manager, *_ = lab
    await run(hass, manager)
    now = dt_util.utcnow()
    limit = (now + timedelta(minutes=2)).isoformat()
    raw = withdrawal(now, extra=f"<info><effective>{limit}</effective></info>")
    get = AsyncMock(side_effect=[f"<feed>{alert(now)}</feed>", f"<feed>{raw}</feed>",
                                 f"<feed>{raw}</feed>", f"<feed>{alert(now, 'B')}</feed>", "<feed><entry/></feed>"])
    monkeypatch.setattr(ap, "_get_text", get)
    poll, entry = setup_poll(hass)
    try:
        assert (await assess(hass, poll, entry)).official_close_instruction
        assert (await assess(hass, poll, entry)).official_close_instruction
        freezer.tick(timedelta(minutes=2))
        assert not (await assess(hass, poll, entry)).official_close_instruction
        assert (await assess(hass, poll, entry)).official_close_instruction
        freezer.tick(timedelta(minutes=29))
        assert not (await assess(hass, poll, entry)).official_close_instruction
    finally:
        await poll.close()
        await manager.task


@pytest.mark.parametrize("with_identifier", [True, False])
async def test_atom_url_is_not_an_identifier(hass, lab, monkeypatch, with_identifier):
    manager, *_ = lab
    await run(hass, manager)
    now = dt_util.utcnow()
    raw = alert(now, extra=LINK).replace("urn:atom:A", URL + "?index_info=1")
    if not with_identifier:
        raw = raw.replace(header(now), "")
    response = detail(now, area=FAR)
    get = AsyncMock(side_effect=[f"<feed>{raw}</feed>", response])
    monkeypatch.setattr(ap, "_get_text", get)
    state = ap.AutoProviderState()
    result = await ap._fetch_meteoalarm_warnings(hass, None, HERE, "NL", state)
    await manager.task
    assert result.available == with_identifier
    assert bool(result.warnings) == (not with_identifier)
    if not with_identifier:
        assert result.warnings[0].instruction == CLOSE and not state.meteoalarm_cache
