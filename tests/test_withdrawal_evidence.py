"""Replay CAP updates against the persisted revision, including a second hazard."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    auto_providers as auto,
    providers,
    safety_state as safety,
)
from test_mowas_codes import parameter
from test_warning_actions import DOMAIN, warning


@pytest.mark.parametrize("kind", ["Cancel", "Update"])
@pytest.mark.parametrize("timing", ["current", "expired", "onset", "effective"])
def test_clearance_times(kind, timing):
    now = dt_util.utcnow()
    block = {"responseType": ["AllClear"], "language": "de", "headline": "Entwarnung"}
    if timing == "expired":
        block["expires"] = (now - timedelta(seconds=3)).isoformat()
    elif timing != "current":
        block[timing] = (now + timedelta(minutes=15)).isoformat()
    record = warning(now, [block], update=True)
    record.msg_type = kind
    feed = auto.AutoWarningData(DOMAIN, now, True, "DE", warnings=[record])
    unresolved = set()
    clear = safety._nina_cancellations(feed, now, unresolved=unresolved)
    assert bool(clear) == (timing == "current")
    assert bool(unresolved) == (timing != "current")


@pytest.mark.parametrize(
    "name", ["instructionText", "recommendedActions", "recommended_actions"]
)
@pytest.mark.parametrize("change", ["same", "copy", "new", "replace", "extend"])
def test_revision_actions(name, change):
    now = dt_util.utcnow()
    sent = now - timedelta(minutes=4)
    code = "BBK-ISC-025"
    base = "Halten Sie Fenster und Türen geschlossen."
    supplement = {"valueName": name, "value": "Schalten Sie die Lüftung aus."}

    def block(codes, extra):
        return {
            "language": "de",
            "parameter": [parameter(codes)] + ([supplement] if extra else []),
            "instruction": base + ("<br/>" + supplement["value"] if extra else ""),
        }

    first = warning(sent, [block(code, change == "copy")])
    part = dict(
        id="mow.old",
        source_key="auto_warning:51:7:" + DOMAIN,
        cap=providers._cap_identity_signature("control", sent),
        last_confirmed_at=sent.isoformat(),
        valid_until=(sent + timedelta(minutes=55)).isoformat(),
        protection=first.protection,
    )
    codes = {"replace": "BBK-ISC-026", "extend": code + " BBK-ISC-026"}.get(
        change, code
    )
    updated = block(codes, change in ("copy", "new"))
    updated.update(headline="Entwarnung", responseType=["AllClear"])
    rec = warning(now, [updated], update=True)
    feed = auto.AutoWarningData(DOMAIN, now, True, "DE", warnings=[rec])
    unresolved = set()
    clear = safety._nina_cancellations(feed, now, prior=[part], unresolved=unresolved)
    assert bool(clear) == (change in ("same", "copy"))
    assert bool(unresolved) != bool(clear)


@pytest.mark.parametrize("kind", ["Cancel", "Update"])
@pytest.mark.parametrize("offset", [-2, 0])
@pytest.mark.parametrize("restart", [False, True])
async def test_manual_parallel(monkeypatch, freezer, kind, offset, restart):
    t = dt_util.utcnow()
    slots = ["binary_sensor.a", "binary_sensor.b"]
    source = SimpleNamespace(domain="nina", entry_id="source")
    entry = SimpleNamespace(
        entry_id="home", title="Home", data={providers.CONF_WARNING_SOURCE: "source"}
    )
    hass = SimpleNamespace(
        data={},
        states={},
        config_entries=SimpleNamespace(async_get_entry=lambda _: source),
        services=SimpleNamespace(has_service=lambda *_: True),
        config=SimpleNamespace(
            latitude=51.0, longitude=7.0, elevation=100.0, country="DE"
        ),
    )
    store = SimpleNamespace(
        async_load=AsyncMock(return_value=None), async_save=AsyncMock()
    )
    monkeypatch.setattr(safety, "_store", lambda *_: store)
    monkeypatch.setattr(safety, "_entry_entity_ids", lambda *_: slots)
    monkeypatch.setattr(providers, "_config_entry_entities", lambda *_: slots)

    def message(key, minutes):
        return dict(
            id=key,
            identifier=key,
            status="Actual",
            sender="control",
            sent=dt_util.utcnow().isoformat(),
            msgType="Alert",
            info=[
                dict(
                    language="de",
                    headline="Rauch",
                    event="Rauch",
                    expires=(t + timedelta(minutes=minutes)).isoformat(),
                    parameter=[parameter("BBK-ISC-025")],
                )
            ],
        )

    async def read(first, second=None):
        for slot, data in zip(slots, [first, second]):
            hass.states[slot] = SimpleNamespace(
                state="on" if data else "off", attributes=data or {}
            )
        result = providers.warning_assessment(hass, entry)
        await safety.async_apply_persistent_safety_state(
            hass, entry, providers.WeatherAssessment(), result
        )
        return result.official_close_instruction

    assert await read(message("mow.old", 55))
    freezer.tick(timedelta(minutes=4))
    end = message("mow.end", 30)
    end.update(
        msgType=kind,
        references=f"control,mow.old,{(t + timedelta(seconds=offset)).isoformat()}",
        info=[dict(language="de", headline="Entwarnung", responseType=["AllClear"])],
    )
    assert await read(end, message("mow.second", 6))
    if restart:
        store.async_load.return_value = deepcopy(store.async_save.await_args.args[0])
        hass.data.clear()
    freezer.tick(timedelta(minutes=3))
    assert await read(end) == (offset != 0)
    freezer.tick(timedelta(minutes=49))
    assert not await read(end)
