"""Geography, protection at the evaluation time and exact revision identity."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.util import dt as dt_util
import pytest

from custom_components.lueftungsberater import (
    auto_providers as auto,
    providers,
    safety_state as safety,
    warning_language as cap,
)
from test_mowas_codes import parameter
from test_mowas_footprints import ORDER
from test_warning_actions import DOMAIN, warning


def block(lang, code="BBK-ISC-025"):
    return dict(
        language=lang,
        instruction=ORDER[lang],
        area=[dict(areaDesc="Stadt")],
        parameter=[parameter(code)],
    )


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "case", ["space", "extra", "text", "time", "part", "missing", "grid", "exclude"]
)
def test_shared_order_has_distinct_geography_and_action(reverse, case):
    now = dt_util.utcnow()
    first, second = block("de"), block("en")
    if case == "space":
        second["area"][0]["areaDesc"] = "\tStadt \u00a0"
    elif case == "extra":
        second["parameter"][0]["value"] += " BBK-ISC-012"
    elif case in {"text", "missing"}:
        second.pop("parameter")
        if case == "missing":
            second["instruction"] = "Read the news."
    elif case == "time":
        second["effective"] = (now + timedelta(seconds=3)).isoformat()
    elif case == "part":
        second["area"][0]["areaDesc"] = "Stadt Süd"
    elif case == "grid":
        for i, item in enumerate([first, second]):
            item["parameter"].append(dict(valueName="GRID", value=str(i)))
    elif case == "exclude":
        second["parameter"].append(dict(valueName="excludeArea", value="South"))
    alert = warning(now, [second, first] if reverse else [first, second])
    assert cap.shared_mowas_order(alert.info_blocks, alert) == (
        case in {"space", "extra", "text"}
    )


@pytest.mark.parametrize(
    "case", ["inside", "above", "below", "future", "expired", "onset", "unknown"]
)
def test_only_effective_local_evidence(case):
    now = dt_util.utcnow()
    supplement = block("en", "BBK-ISC-026")
    area = supplement["area"][0]
    if case == "above":
        area["altitude"] = 5000
    if case == "below":
        area.update(altitude=0, ceiling=10)
    if case == "unknown":
        area["altitude"] = "?"
    if case == "expired":
        supplement["expires"] = now.isoformat()
    if case in {"future", "onset"}:
        supplement["effective" if case == "future" else "onset"] = (
            now + timedelta(minutes=1)
        ).isoformat()
    rec = warning(now - timedelta(minutes=5), [block("de"), supplement])
    actions = cap.protection_evidence(rec, now, elevation=100)
    assert "BBK-ISC-025" in actions
    assert ("BBK-ISC-026" in actions) == (case in {"inside", "onset"})
    if case == "future":
        assert "BBK-ISC-026" in cap.protection_evidence(
            rec, now + timedelta(minutes=1), elevation=100
        )


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("change", ["copy", "code", "text", "clear", "replay"])
async def test_late_predecessor_after_stored_withdrawal(
    hass, monkeypatch, change, reverse
):
    now = dt_util.utcnow()
    prior = warning(now - timedelta(minutes=4), [block("de")])
    prior.warning_id = "mow.old"
    data = block("de", "BBK-ISC-026" if change == "code" else "BBK-ISC-025")
    data.update(headline="Entwarnung", responseType=["AllClear"])
    if change == "text":
        data["instruction"] += " Schalten Sie die Lüftung aus."
    if change == "clear":
        data.pop("parameter")
        data["instruction"] = ""
    update = warning(now, [data], update=True)
    identity = providers._cap_identity_signature(prior.sender, prior.issued_at)
    saved = safety._withdrawal(
        "auto_warning:51:7:" + DOMAIN, prior.warning_id, identity, now, None
    )
    monkeypatch.setattr(
        safety, "_async_state", AsyncMock(return_value={"nina_revisions": [saved]})
    )
    rows = [prior] if change == "replay" else [prior, update]
    feed = auto.AutoWarningData(
        DOMAIN, now, True, "DE", warnings=rows[::-1] if reverse else rows
    )
    entry = SimpleNamespace(entry_id="local")
    hass.data.setdefault(safety.DOMAIN, {})[safety.DATA_AUTO_PROVIDER_CACHE] = {
        entry.entry_id: SimpleNamespace(warning=feed, nina_latest={})
    }
    await safety.async_check_nina_revisions(hass, entry, SimpleNamespace(elevation=100))
    assert (prior in feed.warnings) == (change in {"code", "text"})
