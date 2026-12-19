"""Simulated-time publication, decision invariance and regression sequences."""

from copy import deepcopy
from dataclasses import replace
import json

import pytest

from custom_components.lueftungsberater import reason_rotation as rr
from custom_components.lueftungsberater.air_sensors import classify_absolute
from custom_components.lueftungsberater.engine import co2_outdoor_context, evaluate_room
from custom_components.lueftungsberater.localization import reason_text
from custom_components.lueftungsberater.models import RoomInput
from custom_components.lueftungsberater.providers import (
    WarningAssessment,
    WeatherAssessment,
)
from custom_components.lueftungsberater.runtime import RoomSnapshot

T = 1720000000


def snapshot(data):
    return RoomSnapshot(
        evaluate_room(data),
        {"_co2_outdoor_context": co2_outdoor_context(data)},
        WeatherAssessment(),
        WarningAssessment(),
        data,
    )


@pytest.mark.parametrize("color", rr.COLORS)
@pytest.mark.parametrize("count", (0, 1, 2, 3, 5))
def test_exact_dwell_and_fairness(color, count):
    scores = dict.fromkeys(rr.ORDER[:count], 2)
    action = "keep_closed" if color == "green" else "room_need"
    first = rr.choose(None, color, action, scores, T)
    assert first.order == rr.ORDER[: min(count, 3)]
    for second in range(1, 3600):
        varying = {k: 2 + (i + second) % 2 for i, k in enumerate(scores)}
        if second > 180:
            varying["pm10"] = 3
            varying.pop(first.active, None)
        assert rr.choose(first, color, action, varying, T + second) is first
    saved = rr.restore(json.loads(json.dumps(rr.serialize({"room_air": first}))))[
        "room_air"
    ]
    assert rr.choose(saved, color, action, {}, T + 1800) == first
    item = saved
    for hour in range(1, 7):
        item = rr.choose(item, color, action, scores, T + 3600 * hour)
        assert item.start == T + 3600 * hour
        assert item.active == (rr.ORDER[hour % min(count, 3)] if count else "standard")
    assert rr.choose(first, color, "keep_open", scores, T + 180).start == T + 180
    other = "red" if color != "red" else "green"
    assert rr.choose(first, other, action, scores, T + 180).start == T + 180
    assert rr.choose(first, color, action, {"pm10": 3}, T + 3600).active == "pm10"


def test_current_facts_and_warning_overrides():
    data = RoomInput(21, 70, 18, 30, co2=2100)
    state, other = {}, {}
    initial = snapshot(data)
    picked = rr.present(initial, "room_air", state, T)
    assert picked.active == "inside_co2"
    assert (
        rr.present(snapshot(replace(data, co2=700)), "room_air", other, T).active
        == "humidity"
    )
    assert "ventilation" not in state
    rr.present(snapshot(data), "ventilation", state, T + 1)
    assert state["room_air"] == picked
    changed = snapshot(replace(data, co2=700, indoor_humidity=76))
    changed.values["window_data_status"] = "unavailable"
    assert rr.present(changed, "room_air", state, T + 180) == picked
    assert changed.values["_display_reason"] == {
        "category": "inside_co2",
        "variant": "changed",
    }
    assert rr.present(changed, "room_air", state, T + 3600).active == "humidity"
    for overrides in ({"nina_status": "danger"}, {"weather_hard_lock": True}):
        white = snapshot(replace(data, **overrides))
        assert rr.present(white, "room_air", state, T + 3700) is None
        assert not state and "_display_reason" not in white.values
        assert rr.present(snapshot(data), "room_air", state, T + 3710).start == T + 3710
    assert rr.restore({"room_air": {"order": [["broken"]]}}) == {}


@pytest.mark.parametrize("pm", [(14.9, 15.1), (29.9, 30.1), (49.9, 50.1), (44, None)])
def test_problem_traces_count_actual_changes(pm):
    memory = {}
    trace = []
    for second in range(120):
        value = pm[second % 2]
        co2 = (999, 1001)[second % 2]
        data = RoomInput(
            21,
            46,
            1,
            85,
            co2=co2,
            hours_since_airing=29,
            air_quality=classify_absolute("pm2_5", value) if value else "unknown",
            air_quality_value=value,
            air_quality_pollutant="pm2_5",
            outdoor_air_quality_values={"pm2_5": value} if value else {},
        )
        s = snapshot(data)
        item = rr.present(s, "room_air", memory, T + second)
        display = s.values["_display_reason"]
        trace.append(
            (
                item.color,
                item.action,
                item.active,
                reason_text("hourly_reason", display, "de"),
            )
        )
    pairs = list(zip(trace, trace[1:]))
    actions = sum(a[:2] != b[:2] for a, b in pairs)
    categories = sum(a[2] != b[2] for a, b in pairs)
    texts = sum(a[3] != b[3] for a, b in pairs)
    assert categories <= actions and texts <= actions, (actions, categories, texts)


def test_multiple_pollutants_and_profile_languages():
    state = {}
    values = []
    for second in (0, 1, 3599, 3600, 7200, 10800):
        names = ["pm2_5", "pm10", "o3", "no2"]
        if second % 2:
            names.reverse()
        s = snapshot(
            RoomInput(
                21,
                50,
                20,
                45,
                co2=700,
                air_quality="very_poor",
                air_quality_pollutant=names[0],
                air_quality_value=400,
                outdoor_air_quality_values=dict.fromkeys(names, 400),
            )
        )
        picked = rr.present(s, "room_air", state, T + second)
        assert picked.color == "green" and len(picked.order) == 3
        assert "inside_co2" not in picked.order
        phrases = tuple(
            reason_text("hourly_reason", s.values["_display_reason"], lang)
            for lang in ("de", "en", "tr")
        )
        assert len(set(phrases)) == 3
        values.append((picked.active, phrases))
    assert [v[0] for v in values] == ["pm2_5"] * 3 + ["pm10", "no2", "pm2_5"]
    assert sum(a[1] != b[1] for a, b in zip(values, values[1:])) == 3


def test_ten_thousand_decisions_and_time_sequences():
    """Four stations, interleaved trajectories. Compare every original field."""
    states = [{} for _ in range(4)]
    for i in range(10000):
        room = i % 4
        step = i // 4
        k = (step % 30, 29 - step % 30, 15, 29 * (step % 2))[room]
        pollutants = (
            {}
            if room == 2
            else {
                "pm2_5": (14.9, 15.1, 29.9, 30.1, 49.9, 50.1)[step % 6],
                "pm10": 4 * k,
                "o3": 9 * k,
                "no2": 5 * k,
            }
        )
        rank = ("unknown", "very_good", "good", "moderate", "poor", "very_poor")
        kind = max(
            pollutants,
            key=lambda j: rank.index(classify_absolute(j, pollutants[j])),
            default=None,
        )
        data = RoomInput(
            15 + 0.6 * k,
            25 + 2 * k,
            -5 + step % 43,
            20 + (step * 7) % 80,
            co2=None
            if room == 2
            else (700, 999, 1001, 1400, 1800, 2000, 2001, 500 + 65 * k)[step % 8],
            outdoor_co2=(None, 420, 810, 1300)[(step + room) % 4],
            target_temp=18 + step % 7,
            has_window_contacts=room != 2,
            window_open=room != 2 and step % 4 < 2,
            open_minutes=(0, 4.983, 5, 15)[step % 4],
            hours_since_airing=step % 50,
            rain_now=step % 13 == 0,
            rain_soon=step % 17 == 0,
            weather_hard_lock=step % 31 == 0,
            weather_caution=step % 23 == 0,
            weather_danger=step % 29 == 0,
            weather_reason_key=("wind", "hail", "thunder")[step % 3],
            nina_status=("danger", "clear", "caution")[step % 3]
            if step % 37 < 3
            else "none",
            surface_temp=12 if room == 1 else None,
            outdoor_air_quality_values=pollutants,
            air_quality_pollutant=kind,
            air_quality_value=pollutants.get(kind),
            air_quality=classify_absolute(kind, pollutants[kind])
            if kind
            else "unknown",
        )
        s = snapshot(data)
        if i % 109 == 0 and not s.result.safety_lock:
            s.result = None
        before = deepcopy(s.result)
        for mode in rr.VIEWS:
            rr.present(s, mode, states[room], T + step * 180)
            assert s.result == before
            assert len(states[room]) <= 2
        if before and before.safety_lock:
            assert not states[room]


@pytest.mark.parametrize("pair", [(49.9, 50.1), (50.1, 49.9)])
def test_keep_closed_wording_cannot_flicker_a_still_valid_cause(pair):
    state = {}
    seen = []
    for second in range(120):
        value = pair[second % 2]
        s = snapshot(
            RoomInput(
                21,
                46,
                1,
                85,
                co2=700,
                hours_since_airing=29,
                air_quality=classify_absolute("pm2_5", value),
                air_quality_value=value,
                air_quality_pollutant="pm2_5",
                outdoor_air_quality_values={"pm2_5": value},
            )
        )
        item = rr.present(s, "room_air", state, T + second)
        assert item.action == s.result.room_recommendation_key
        assert item.start == T and item.color == "green"
        seen.append(
            (
                item.action,
                item.active,
                reason_text("hourly_reason", s.values["_display_reason"], "de"),
            )
        )
    assert sum(a[0] != b[0] for a, b in zip(seen, seen[1:])) == 119
    assert sum(a[1:] != b[1:] for a, b in zip(seen, seen[1:])) == 0
    assert (
        rr.choose(item, "green", "open_now", {"inside_air": 3}, T + 120).start
        == T + 120
    )
