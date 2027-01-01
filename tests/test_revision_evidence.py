"""Location, issuance and observation time of CAP evidence."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.util import dt as dt_util

from custom_components.lueftungsberater import (
    auto_providers as auto,
    providers,
    safety_state as safety,
    warning_language as cap,
)
from test_local_warning_scope import block
from test_warning_actions import DOMAIN, warning


@pytest.mark.parametrize(
    "name,ars,expected",
    [
        ("Ko\u0308ln Süd", "053150000000", True),
        ("Köln\u00a0Süd", " 053150000000 ", True),
        ("Köln  Süd", "053150000000", True),
        ("Koln Süd", "053150000000", False),
        ("Köln-Süd", "053150000000", False),
        ("Köln Süd", "53150000000", False),
        ("Köln Süd", "05315 0000000", False),
        ("Köln Süd", "053150000001", False),
    ],
)
def test_shared_name(name, ars, expected):
    def info(lang, label, key):
        data = block(lang)
        data["area"][0]["areaDesc"] = label
        data["parameter"].append({"valueName": "warnVerwaltungsbereiche", "value": key})
        return data

    record = warning(
        dt_util.utcnow(),
        [info("de", "Köln Süd", "053150000000"), info("en", name, ars)],
    )
    assert cap.shared_mowas_order(record.info_blocks, record) is expected
    assert record.info_blocks[1].data["area"][0]["areaDesc"] == name


@pytest.mark.parametrize("scope", ["local", "higher", "future"])
@pytest.mark.parametrize("addition", ["code", "text", "copy", "empty"])
async def test_late_alert(hass, monkeypatch, freezer, scope, addition):
    now = dt_util.utcnow()
    sent = now - timedelta(minutes=4)
    code = "BBK-ISC-026" if addition == "code" else "BBK-ISC-025"
    extra = block("de", code)
    if addition == "text":
        extra["instruction"] += " Schalten Sie die Lüftung aus."
    original = block("de", code)
    original["instruction"] = extra["instruction"]
    if scope == "higher":
        original["area"][0]["altitude"] = 5000
    if scope == "future":
        original["effective"] = (now + timedelta(seconds=5)).isoformat()
    first = warning(sent, [block("de"), original])
    first.warning_id = "mow.old"
    if addition == "empty":
        extra = {"language": "de"}
    extra.update(headline="Entwarnung", responseType=["AllClear"])
    update = warning(now, [extra], update=True)
    data = auto.AutoWarningData(DOMAIN, now, True, "DE", warnings=[update])
    pending = {}
    cancellations = safety._nina_cancellations(
        data, now, pending=pending, elevation=100
    )
    key = DOMAIN, first.warning_id, providers._cap_identity_signature("control", sent)
    saved = safety._withdrawal(
        "auto_warning:51:7:" + DOMAIN,
        first.warning_id,
        key[-1],
        cancellations[key],
        None,
        pending.get(key),
    )
    state = {"nina_revisions": [saved]}
    monkeypatch.setattr(safety, "_async_state", AsyncMock(return_value=state))
    freezer.tick(timedelta(minutes=1))
    data.warnings = [first]
    provider = SimpleNamespace(warning=data, nina_latest={})
    hass.data.setdefault(safety.DOMAIN, {})[safety.DATA_AUTO_PROVIDER_CACHE] = {
        "local": provider
    }
    await safety.async_check_nina_revisions(
        hass, SimpleNamespace(entry_id="local"), SimpleNamespace(elevation=100)
    )
    assert (first in data.warnings) == (
        scope != "local" and addition in {"code", "text"}
    )


@pytest.mark.parametrize("proof", ["absent", "late", "local", "scoped"])
def test_mixed_predecessor(proof):
    now = dt_util.utcnow()
    extra = "Schalten Sie die Lüftung aus."
    record = block("de")
    record["instruction"] += " " + extra
    actions = set(cap.protection_evidence(warning(now, [record]), now))
    older = dict(
        kind="nina_danger",
        last_confirmed_at=now.isoformat(),
        protection=sorted(actions),
    )
    if proof == "scoped":
        older["protection_local"] = True
    elif proof != "absent":
        t = now + timedelta(minutes=1) if proof == "late" else now
        older["notice"] = {
            "area_verified": True,
            "close_evidence": [
                {
                    "text": block("de")["instruction"],
                    "effective": now.isoformat(),
                    "action": "keep_closed",
                },
                {"text": extra, "effective": t.isoformat(), "action": "keep_closed"},
            ],
        }
    assert cap.adds_protection(actions, older) == (proof in {"absent", "late"})
    assert not cap.adds_protection(set(), older)
