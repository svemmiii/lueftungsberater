"""Replay v0.12.2 and v0.12.3 in separate processes, no HA server or network.

Pass --project-root pointing at the tree under test. Compare the digest of
the original result fields, including both actions, colours and safety lock.
"""

from argparse import ArgumentParser
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import resource
import statistics
import sys
import time

START = 1720000000


def run(root):
    sys.path.insert(0, str(root))
    from custom_components.lueftungsberater import language_packs
    from custom_components.lueftungsberater.air_sensors import classify_absolute
    from custom_components.lueftungsberater.engine import (
        co2_outdoor_context,
        evaluate_room,
    )
    from custom_components.lueftungsberater.localization import reason_text
    from custom_components.lueftungsberater.models import RoomInput
    from custom_components.lueftungsberater.providers import (
        WarningAssessment,
        WeatherAssessment,
    )
    from custom_components.lueftungsberater.runtime import RoomSnapshot

    assert Path(language_packs.__file__).resolve().is_relative_to(root)
    rotation = None
    if Path(language_packs.__file__).with_name("reason_rotation.py").exists():
        from custom_components.lueftungsberater import reason_rotation as rotation
    language_packs._prepare("de")
    rank = ("unknown", "very_good", "good", "moderate", "poor", "very_poor")

    def build(i):
        step, room = divmod(i, 4)
        k = (step % 30, 29 - step % 30, 15, 29 * (step % 2))[room]
        pollutants = (
            {}
            if room == 2 or step % 71 == 4
            else {
                "pm2_5": (14.9, 15.1, 29.9, 30.1, 49.9, 50.1)[step % 6],
                "pm10": 4 * k,
                "o3": 9 * k,
                "no2": 5 * k,
            }
        )
        kind = max(
            pollutants,
            key=lambda p: rank.index(classify_absolute(p, pollutants[p])),
            default=None,
        )
        return RoomInput(
            15 + k * 0.6,
            25 + k * 2,
            -5 + step % 43,
            20 + step * 7 % 80,
            co2=None
            if room == 2
            else (700, 999, 1001, 1400, 1800, 2000, 2001, 500 + 65 * k)[step % 8],
            outdoor_co2=(None, 420, 810, 1300)[(step + room) % 4],
            target_temp=18 + step % 7,
            has_window_contacts=room != 2,
            window_open=room != 2 and step % 4 < 2,
            open_minutes=(4.983, 5, 0, 0)[step % 4],
            current_airing_qualified=room != 2 and step % 4 == 1,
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

    def compute(data, memory, stamp):
        result = evaluate_room(data)
        values = {"_co2_outdoor_context": co2_outdoor_context(data)}
        snap = RoomSnapshot(result, values, WeatherAssessment(), WarningAssessment())
        if rotation:
            snap.inputs = data
            if hasattr(rotation, "present_with_deadline"):
                rotation.present_with_deadline(snap, "room_air", memory, stamp)
            else:
                selected = rotation.present(snap, "room_air", memory, stamp)
                if selected:
                    rotation.pending(snap, selected)
        return result, values.get("_display_reason")

    for i in range(250):
        compute(build(i), {}, START)
    digest = hashlib.sha256()
    latency = []
    memory = [{} for _ in range(4)]
    cpu_ns = 0
    locks = 0
    for i in range(10000):
        data = build(i)
        cpu = time.process_time_ns()
        start = time.perf_counter_ns()
        result, description = compute(data, memory[i % 4], START + i // 4 * 180)
        latency.append(time.perf_counter_ns() - start)
        cpu_ns += time.process_time_ns() - cpu
        fields = asdict(result)
        fields.pop("helpful_needs", None)
        digest.update(json.dumps(fields, sort_keys=True, allow_nan=False).encode())
        locks += int(result.safety_lock)
    metrics = dict(
        cases=len(latency),
        locks=locks,
        digest=digest.hexdigest(),
        cpu_ms=round(cpu_ns / 1e6, 2),
        p95_us=round(statistics.quantiles(latency, n=100)[94] / 1e3, 2),
        rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2),
    )
    changes = {}
    for case, pair in {
        "PM15": (14.9, 15.1),
        "PM30": (29.9, 30.1),
        "PM50": (49.9, 50.1),
        "outage": (44, None),
        "CO2": (44, 44),
        "rank": (100, 100),
        "constant": (44, 44),
    }.items():
        state = {}
        trace = []
        for tick in range(120):
            value = pair[tick % 2]
            co2 = (999, 1001)[tick % 2] if case == "CO2" else 700
            name = "pm10" if case == "rank" and tick % 2 else "pm2_5"
            values = {name: value} if value is not None else {}
            if case == "rank":
                values.update({"pm10" if name == "pm2_5" else "pm2_5": 70, "no2": 350})
            data = RoomInput(
                21,
                46,
                1,
                85,
                co2=co2,
                hours_since_airing=29,
                air_quality=classify_absolute(name, value)
                if value is not None
                else "unknown",
                air_quality_value=value,
                air_quality_pollutant=name,
                outdoor_air_quality_values=values,
            )
            r, display = compute(data, state, START + tick)
            category = (
                r.room_reason_key,
                r.room_reason_args.get("need"),
                r.room_reason_args.get("caution"),
            )
            text = reason_text(r.room_reason_key, r.room_reason_args, "de")
            if display:
                category = display["category"]
                text = reason_text("hourly_reason", display, "de")
            trace.append(
                ((r.room_status_color, r.room_recommendation_key), category, text)
            )
        changes[case] = [
            sum(a[n] != b[n] for a, b in zip(trace, trace[1:])) for n in range(3)
        ]
    metrics["changes_action_category_text"] = changes
    if rotation:
        memory = [{} for _ in range(4)]
        lengths = {}
        for hour in range(180 * 24):
            for room, state in enumerate(memory):
                data = RoomInput(21, 70, 19, 40, co2=2200 + room)
                snap = RoomSnapshot(
                    evaluate_room(data),
                    {"_co2_outdoor_context": co2_outdoor_context(data)},
                    WeatherAssessment(),
                    WarningAssessment(),
                    data,
                )
                for view in rotation.VIEWS:
                    rotation.present(snap, view, state, START + 3600 * hour)
                assert (
                    len(state) == 2 and max(len(v.order) for v in state.values()) <= 3
                )
            if hour + 1 in (24, 720, 4320):
                lengths[(hour + 1) // 24] = len(
                    json.dumps(
                        [rotation.serialize(s) for s in memory], separators=(",", ":")
                    ).encode()
                )
                memory = [
                    rotation.restore(json.loads(json.dumps(rotation.serialize(s))))
                    for s in memory
                ]
        metrics["4_rooms_serialized_bytes"] = lengths
    print(json.dumps(metrics))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project-root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    run(parser.parse_args().project_root.resolve())
