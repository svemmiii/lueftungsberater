"""Retain local evidence across partial updates, reloads and missing input."""

from datetime import timedelta

from homeassistant.util import dt as dt_util
import pytest
import yaml

from custom_components.lueftungsberater import (
    auto_providers as auto,
    history_usage,
    providers,
    safety_state,
    warning_language as actions,
)
from homeassistant.setup import async_setup_component
from test_local_warning_scope import block
from test_room_reading_gaps import sample
from test_v0130_corrections import Lab
from test_warning_actions import DOMAIN, warning


@pytest.mark.parametrize("both", [False, True])
@pytest.mark.parametrize("code", ["BBK-ISC-025", "BBK-ISC-026"])
def test_provisional_withdrawal_with_cancelled_update(both, code):
    now = dt_util.utcnow()
    sent = now - timedelta(minutes=16)
    first = warning(sent, [block("de")])
    first.warning_id = "mow.old"
    update = warning(
        sent + timedelta(minutes=4),
        [dict(block("de", code), headline="Entwarnung", responseType=["AllClear"])],
        update=True,
    )
    key = DOMAIN, first.warning_id, providers._cap_identity_signature("control", sent)
    data = auto.AutoWarningData(DOMAIN, now, True, "DE", warnings=[update])
    pending = {}
    proof = safety_state._nina_cancellations(data, now, pending=pending, elevation=100)
    saved = safety_state._withdrawal(
        "auto_warning:51:7:" + DOMAIN, key[1], key[2], proof[key], None, pending[key]
    )
    cancel = warning(now, [])
    cancel.warning_id = "mow.end"
    cancel.msg_type = "Cancel"
    cancel.references = f"control,mow.new,{update.issued_at.isoformat()}"
    if both:
        cancel.references += f" control,mow.old,{sent.isoformat()}"
    data.warnings = [cancel, first, update]
    conflicts = set()
    retired = safety_state._nina_cancellations(
        data, now, revisions=[saved], conflicts=conflicts, elevation=100
    )
    assert (key in conflicts) == (not both and code == "BBK-ISC-026")
    assert (key in retired) == both


@pytest.mark.parametrize("prefix", [True, False])
@pytest.mark.parametrize(
    "extra", ["Informieren Sie Ihre Nachbarn.", "Schalten Sie Klimaanlagen aus."]
)
def test_standard_part_of_instruction(prefix, extra):
    code = "BBK-ISC-026"
    label = "Schalten Sie die Belüftung aus und schließen Sie die Fenster."
    parts = [extra, label] if prefix else [label, extra]
    alert = warning(
        dt_util.utcnow(), [dict(block("de", code), instruction="<br/>".join(parts))]
    )
    evidence = set(actions.protection_evidence(alert))
    assert actions.new_actions(evidence, {code}) == ("Klimaanlagen" in extra)


def test_partial_legacy_label_is_not_proof():
    code = "BBK-ISC-026"
    pieces = list(actions._action_fingerprints(actions._VENT_LABEL))
    assert len(pieces) == 2
    assert actions.new_actions(set(actions.legacy_actions([code, pieces[0]])), {code})
    assert not actions.new_actions(set(actions.legacy_actions([code, *pieces])), {code})
    assert actions.new_actions(
        set(actions.legacy_actions([code, *pieces, "other"])), {code}
    )


async def test_template_in_use_between_watchers(hass, monkeypatch, tmp_path):
    monkeypatch.setattr(hass.config, "config_dir", str(tmp_path))
    path = tmp_path / "configuration.yaml"

    async def write(value):
        sensor = {"name": "Usage", "state": value}
        cfg = {"template": [{"sensor": [sensor]}]}
        await hass.async_add_executor_job(path.write_text, yaml.safe_dump(cfg))

    await write("0")
    assert await async_setup_component(
        hass, "template", await history_usage.async_hass_config_yaml(hass)
    )
    await hass.async_block_till_done()
    updates = history_usage._DashboardUpdates(hass)
    stop = history_usage._watch_definitions(hass, updates.record)
    try:
        for value in ("{{ states('sensor.room_delta') }}", "0"):
            await write(value)
            await hass.services.async_call("template", "reload", {}, blocking=True)
            await hass.async_block_till_done()
        assert history_usage._references(updates._loaded_captures, "sensor.room_delta")
        assert not history_usage._references(updates._loaded_captures, "sensor.other")
    finally:
        stop()


@pytest.mark.parametrize("rebound", [1700, 1701])
@pytest.mark.parametrize("second", [False, True])
async def test_confirmation_restarts_after_rebound(
    hass, monkeypatch, freezer, rebound, second
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=10)
    try:
        assert (await lab.tick(1700))[-1]
        await sample(lab, 11, co2=1699)
        await sample(lab, 2, t="unavailable")
        await sample(lab, 2, co2=rebound)
        await sample(lab, 2, co2=1698)
        if second:
            await sample(lab, 1, co2=1699)
        await sample(lab, 2, t=21)
        assert lab.b.is_on is not second
        await sample(lab, 11, co2=1697)
        assert not lab.b.is_on
    finally:
        await lab.close()


def configure_particles(lab):
    lab.room.data.update(indoor_pm10="sensor.pm10")
    lab.ext.data.weather = providers.WeatherAssessment(
        temperature=20,
        humidity=50,
        air_quality_index="very_good",
        air_quality_pollutant="pm10",
        air_quality_value=4,
        air_quality_values={"pm10": 4},
    )


@pytest.mark.parametrize("ppm,green", [(910, True), (911, False)])
async def test_short_airing_started_after_reload(
    hass, monkeypatch, freezer, ppm, green
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=20, rh=50)
    try:
        configure_particles(lab)
        await sample(lab, 1, pm10=75, co2=ppm)
        await sample(lab, 6, h="unavailable")
        await lab.reload(3)
        await sample(lab, 3, opened=True)
        await sample(lab, 90, pm10=3)
        await sample(lab, 8, h=50)
        end = await sample(lab, 27, opened=False)
        assert lab.tracker.last_session_was_aborted
        assert (end.result.room_status_color == "green") is green
    finally:
        await lab.close()


@pytest.mark.parametrize(
    "surface,success", [(13.3, False), (13.5, False), (13.6, True), (14, True)]
)
async def test_surface_risk_before_closing(
    hass, monkeypatch, freezer, surface, success
):
    lab = Lab()
    await lab.start(hass, monkeypatch, freezer, outside=17, rh=50)
    try:
        lab.room.data["surface_temperature"] = "sensor.wall"
        hass.states.async_set("sensor.wall", "13.7", {"unit_of_measurement": "°C"})
        configure_particles(lab)
        await sample(lab, 1, co2=750, pm10=75)
        await sample(lab, 1, opened=True)
        await sample(lab, 90, pm10=3)
        await sample(lab, 220)
        lab.ext.data.weather.temperature = None
        await sample(lab, 7)
        hass.states.async_set(
            "sensor.wall", str(surface), {"unit_of_measurement": "°C"}
        )
        partial = await sample(lab, 1)
        assert partial.recovery_contradicted is not success
        await sample(lab, 2, opened=False)
        assert not lab.tracker.last_session_was_aborted
        assert bool(lab.tracker.last_successful_airing) is success
    finally:
        await lab.close()
