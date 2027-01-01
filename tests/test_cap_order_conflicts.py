"""Neutral CAP additions, exact withdrawals and changed directives."""

from datetime import timedelta

from homeassistant.util import dt as dt_util
import pytest

from custom_components.lueftungsberater import (
    auto_providers,
    safety_state,
    warning_language,
)
from test_mowas_codes import parameter
from test_mowas_footprints import ORDER
from test_warning_actions import DOMAIN, warning


@pytest.mark.parametrize("code", ["BBK-ISC-012", "BBK-ISC-014"])
@pytest.mark.parametrize("order", [("de", "en"), ("en", "de")])
@pytest.mark.parametrize(
    "change", ["same", "other_area", "other_time", "missing", "supplement"]
)
def test_shared_geojson_order(code, order, change):
    now = dt_util.utcnow()
    blocks = [
        dict(
            area=[{"areaDesc": "Town"}],
            instruction=ORDER[lang],
            language=lang,
            parameter=[parameter(code)],
        )
        for lang in order
    ]
    if change == "other_area":
        blocks[1]["area"][0]["areaDesc"] = "Outskirts"
    if change == "other_time":
        blocks[1]["effective"] = (now + timedelta(seconds=1)).isoformat()
    if change == "missing":
        blocks[1]["instruction"] = ""
    if change == "supplement":
        for block in blocks:
            block["instruction"] = ""
            block["parameter"].append(
                {"valueName": "instructionText", "value": ORDER["de"]}
            )
    alert = warning(now, blocks)
    assert warning_language.shared_mowas_order(alert.info_blocks, alert) is (
        change == "same"
    )


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "change", ["plain", "format", "neutral", "code", "added", "replaced", "separate"]
)
def test_first_fetch_with_update(reverse, change):
    now = dt_util.utcnow()
    code = "BBK-ISC-025"
    base = ORDER["de"]
    extra = "Schalten Sie die Lüftung aus."
    old = warning(
        now - timedelta(minutes=4),
        [{"language": "de", "instruction": base, "parameter": [parameter(code)]}],
    )
    old.warning_id = "mow.old"
    parameters = [parameter("BBK-ISC-026" if change == "code" else code)]
    if change == "separate":
        parameters.append({"valueName": "instructionText", "value": extra})
    instruction = {
        "plain": "",
        "format": base.upper().replace(" ", "   "),
        "neutral": base + "<br>Informieren Sie Ihre Nachbarn.",
        "added": base + "<br/>" + extra,
        "replaced": extra,
    }.get(change, base)
    new = warning(
        now,
        [
            dict(
                language="de",
                headline="Entwarnung",
                responseType=["AllClear"],
                instruction=instruction,
                parameter=parameters,
            )
        ],
        update=True,
    )
    records = [new, old] if reverse else [old, new]
    data = auto_providers.AutoWarningData(DOMAIN, now, True, "DE", warnings=records)
    unresolved = set()
    cleared = safety_state._nina_cancellations(data, now, unresolved=unresolved)
    conflict = change in {"code", "added", "replaced", "separate"}
    assert bool(cleared) != conflict
    assert bool(unresolved) == conflict
    assert {key[1] for key in unresolved | set(cleared)} == {"mow.old"}


@pytest.mark.parametrize(
    "kind", ["copy", "changed", "supplement", "unproven", "new_code"]
)
def test_legacy_code_does_not_cover_extra_orders(kind):
    previous = {"protection": [] if kind == "unproven" else ["BBK-ISC-025"]}
    code = "BBK-ISC-026" if kind == "new_code" else "BBK-ISC-025"
    main = ORDER["de"]
    extra = "Schalten Sie die Lüftung aus."
    if kind == "changed":
        main = extra
    if kind == "supplement":
        main += "<br/>" + extra
    update = warning(
        dt_util.utcnow(),
        [{"instruction": main, "parameter": [parameter(code)], "language": "de"}],
        update=True,
    )
    assert warning_language.adds_protection(set(update.protection), previous) == (
        kind != "copy"
    )
