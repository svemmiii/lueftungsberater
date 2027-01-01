"""Confirm small reversals at an action boundary, per room, in memory only."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from datetime import datetime
import math

from homeassistant.util import dt as dt_util

# Width of two small steps, never a new switch-on threshold. Only a genuine
# change of the final decision is eligible. A large movement clears the hold.
_FIELDS = {
    "co2": 2.0,
    "outdoor_co2": 2.0,
    "indoor_temp": 0.2,
    "outdoor_temp": 0.2,
    "indoor_humidity": 0.2,
    "outdoor_humidity": 0.2,
    "surface_temp": 0.2,
    "air_quality_value": 0.2,
    "indoor_air_quality_value": 0.2,
    "wind_speed_kmh": 0.2,
    "wind_gust_kmh": 0.2,
}
_WEATHER = {
    "outdoor_temp": ("source_temperature", "temperature"),
    "outdoor_humidity": ("source_humidity", "humidity"),
    "wind_speed_kmh": ("source_wind", "wind_speed"),
    "wind_gust_kmh": ("source_gust", "wind_gust"),
}
_LOCAL = {
    "co2": "co2_entity",
    "indoor_temp": "indoor_temperature",
    "indoor_humidity": "indoor_humidity",
    "surface_temp": "surface_temperature",
}
_CONTEXT = (
    "window_open",
    "window_data_status",
    "target_temp",
    "rain_now",
    "rain_soon",
    "nina_status",
    "nina_reason_key",
    "weather_hard_lock",
    "short_term_weather_change",
    "humidity_session_exhausted",
    "temperature_session_exhausted",
    "particulate_session_exhausted",
    "co2_minimum_airing_active",
    "co2_finish_ready",
    "co2_measurement_timed_out",
    "mold_persistent",
    "routine_suppressed",
)
_DECISION = (
    "color",
    "mode",
    "recommendation_key",
    "reason_key",
    "reason_args",
    "duration_key",
    "duration_args",
    "original_reason",
    "room_status_color",
    "room_recommendation_key",
    "room_reason_key",
    "room_reason_args",
    "primary_need",
    "decision_need",
    "active_reasons",
    "helpful_needs",
)


def _action(result):
    return (
        result.room_status_color,
        result.room_recommendation_key,
        result.color,
        result.recommendation_key,
        result.decision_need,
    )


def _value(snapshot, key):
    return getattr(snapshot.weather if key.endswith("_kmh") else snapshot.inputs, key)


def _stamp(value, now):
    """Use a real timestamp, rejecting nonfinite, naive, stale and future data."""
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if isinstance(value, datetime) and value.tzinfo is not None:
            value = value.timestamp()
        if type(value) in (float, int) and now - 10800 <= value <= now:
            return value
    except (ValueError, OverflowError, OSError):
        pass
    return None


@dataclass(frozen=True, slots=True)
class Evidence:
    source: str | None
    stamp: float | None
    entity: str | None = None
    # Prefer the source's physical time. A new HA report is only a fallback.
    physical: bool = True
    changed: float | None = None


def _source(hass, room, snapshot, key, now):
    """Never use the time of this calculation or the cache read as evidence."""
    weather = snapshot.weather
    if key in _LOCAL:
        source = room.data.get(_LOCAL[key])
        stamp = None
    elif key in _WEATHER:
        attr, field = _WEATHER[key]
        source = getattr(weather, attr)
        meta = weather.measurement_sources.get(field) or {}
        stamp = meta.get("observation_at")
        if meta.get("provider") and not str(source).startswith(("sensor.", "weather.")):
            # Locality is suitable for the safety lock, not for proving that
            # consecutive readings came from the same measuring station.
            source = f"{source}|{meta['provider']}|{meta.get('station_id', '')}"
        elif not source:
            source = meta.get("provider")
    elif key == "outdoor_co2":
        source = snapshot.values.get("source_outdoor_co2") or weather.outdoor_co2_source
        stamp = weather.sample_times.get("outdoor_co2")
    elif key == "indoor_air_quality_value":
        kind = snapshot.inputs.indoor_air_quality_pollutant or ""
        source = room.data.get(
            "indoor_"
            + kind.replace("pm2_5", "pm25")
            .removesuffix("_parts")
            .removesuffix("_index")
        )
        stamp = None
    else:
        kind = snapshot.inputs.air_quality_pollutant
        source = weather.air_quality_sources.get(kind)
        stamp = weather.sample_times.get(kind)
    if not isinstance(source, str) or not source.startswith(
        ("sensor.", "weather.", "climate.")
    ):
        return Evidence(source, _stamp(stamp, now))
    # The CO₂ tracker already rejects numeric boot codes. A fresh report
    # of 0 ppm cannot be evidence for the last reading held during grace.
    if key == "co2" and snapshot.values.get("co2_data_status") != "current":
        return Evidence(source, None, source)
    state = hass.states.get(source)
    if state is None or state.state in ("unknown", "unavailable"):
        return Evidence(source, None, source)
    if source.startswith("sensor."):
        try:
            if not math.isfinite(float(state.state)):
                return Evidence(source, None, source)
        except (ValueError, TypeError):
            return Evidence(source, None, source)
    for attr in ("observation_at", "observation_time", "measurement_timestamp"):
        if attr in state.attributes:
            return Evidence(source, _stamp(state.attributes[attr], now), source)
    updated = _stamp(state.last_updated, now)
    reported = _stamp(getattr(state, "last_reported", None) or state.last_updated, now)
    return Evidence(source, reported, source, False, updated)


@dataclass(slots=True)
class Confirmation:
    target: tuple
    anchors: dict[str, float]
    evidence: dict[str, Evidence]
    seen: set[str]
    complete: set[str]
    before_gap: object | None = None
    gap_samples: dict[str, tuple[float, Evidence]] = field(default_factory=dict)
    gap_prior: dict[str, float] = field(default_factory=dict)

    @property
    def entities(self):
        return frozenset(
            sample.entity for sample in self.evidence.values() if sample.entity
        ).union(
            sample.entity for _, sample in self.gap_samples.values() if sample.entity
        )


def _small_return(key, anchor, current):
    new = _value(current, key)
    b = current.inputs
    if anchor is None or new is None:
        return False
    width = _FIELDS[key]
    if (
        key == "indoor_air_quality_value"
        and b.indoor_air_quality_pollutant == "formaldehyde"
    ):
        width = 0.002
    if abs(anchor - new) > width + 1e-8:
        return False
    if key in ("indoor_temp", "outdoor_temp"):
        return abs(new - b.target_temp) < abs(anchor - b.target_temp)
    if key == "surface_temp" or (key == "indoor_humidity" and anchor < 45):
        return new > anchor
    return new < anchor


def _air_changes(a, b):
    """Class transitions are independent of incidental temperature changes."""
    changed = []
    if a.air_quality != b.air_quality:
        changed.append("air_quality_value")
    if a.indoor_air_quality != b.indoor_air_quality:
        changed.append("indoor_air_quality_value")
    if a.outdoor_co2 != b.outdoor_co2 and a.co2 is not None and b.co2 is not None:
        # Keep the engine's exact outside-CO₂ tests, including their boundaries.
        from .engine import _co2_outdoor_limited, _outdoor_co2_general_disadvantage

        if any(test(a) != test(b) for test in (
            _co2_outdoor_limited, _outdoor_co2_general_disadvantage,
        )):
            changed.append("outdoor_co2")
    return changed


def _air_fields(a, key):
    if key == "outdoor_co2":
        return {"outdoor_co2": a.outdoor_co2}
    prefix = "indoor_air_quality" if key.startswith("indoor_") else "air_quality"
    result = {f.name: getattr(a, f.name) for f in fields(a) if f.name.startswith(prefix)}
    if key == "air_quality_value":
        result["outdoor_air_quality_values"] = a.outdoor_air_quality_values
    return result


def _decisive_air(previous, current, changes, pending=None):
    """Consider only air measurements that affect the action in a mixed update."""
    from .engine import evaluate_room

    a, b = previous.inputs, current.inputs
    if not changes or (not pending and len(changes) == 1 and not any(
        _value(previous, k) != _value(current, k) for k in _FIELDS if k not in changes
    )):
        return changes

    # Compare both inputs before the window colour guard adjusts the view.
    target = _action(evaluate_room(b))
    decisive = []
    combined = {}
    for key in changes:
        original = _air_fields(a, key)
        combined.update(original)
        if _action(evaluate_room(replace(b, **original))) != target:
            decisive.append(key)
    # Either of two independent obstacles can be sufficient on its own.
    if not decisive and len(changes) > 1 and _action(evaluate_room(replace(b, **combined))) != target:
        return changes
    return decisive


def _joint_release(previous, current, air, weather, *, air_changed):
    """Check small weather reversals against the same target as the air readings."""
    from .engine import evaluate_room

    a, b = previous.inputs, current.inputs
    wind = [k for k in weather if k in ("wind_speed_kmh", "wind_gust_kmh")]
    if not air_changed and not wind:
        return weather
    keys = list(air)
    target = None
    if wind and air_changed:
        target = _action(evaluate_room(b))
        prior_wind = replace(
            b, weather_caution=a.weather_caution, weather_danger=a.weather_danger,
            weather_reason_key=a.weather_reason_key, weather_reason_args=a.weather_reason_args,
            weather_original_reason=a.weather_original_reason,
        )
        if _action(evaluate_room(prior_wind)) == target:
            wind = []
    keys.extend(wind)
    for k in ("outdoor_temp", "outdoor_humidity", "indoor_temp", "indoor_humidity", "surface_temp"):
        old = _value(previous, k)
        if old == _value(current, k) or not _small_return(k, old, current):
            continue
        if target is None:
            target = _action(evaluate_room(b))
        if _action(evaluate_room(replace(b, **{k: old}))) != target:
            keys.append(k)
    return keys


def _release_fields(previous, current, ignored=()):
    """Only the measurements driving a reversal can confirm it."""
    from .providers import (
        WIND_DANGER_KMH,
        GUST_DANGER_KMH,
        WIND_CAUTION_KMH,
        GUST_CAUTION_KMH,
    )

    a, b = previous.inputs, current.inputs
    if a.weather_reason_key in {"weather_wind_caution", "weather_wind_danger"}:
        danger = a.weather_reason_key == "weather_wind_danger"
        crossed = []
        for key, threshold in (
            ("wind_speed_kmh", WIND_DANGER_KMH if danger else WIND_CAUTION_KMH),
            ("wind_gust_kmh", GUST_DANGER_KMH if danger else GUST_CAUTION_KMH),
        ):
            old, new = _value(previous, key), _value(current, key)
            if old is not None and old >= threshold:
                if new is None:
                    return []
                if new < threshold and _small_return(key, old, current):
                    crossed.append(key)
        if crossed or (a.weather_danger, a.weather_caution) != (
            b.weather_danger,
            b.weather_caution,
        ):
            return crossed
    # Do not let a harmless accompanying field override a substantial change
    # in the actual cause, or delay entry into a new risk band.
    if a.co2 is not None and b.co2 is not None:
        for limit in (1700, 1800):
            if (a.co2 >= limit) != (b.co2 >= limit):
                return ["co2"] if _small_return("co2", a.co2, current) else []
    if a.indoor_humidity is not None and b.indoor_humidity is not None:
        for limit in (60, 63):
            if (a.indoor_humidity >= limit) != (b.indoor_humidity >= limit):
                return (
                    ["indoor_humidity"]
                    if _small_return("indoor_humidity", a.indoor_humidity, current)
                    else []
                )
    fields = [
        k
        for k in _FIELDS
        if k not in ignored and k not in ("wind_speed_kmh", "wind_gust_kmh")
        and _value(previous, k) != _value(current, k)
    ]
    if not fields:
        return []
    if len(fields) == 1:
        key = fields[0]
    elif "outdoor_temp" in fields and (
        previous.result.mode.startswith("aussen_")
        or current.result.mode.startswith("aussen_")
    ):
        key = "outdoor_temp"
    else:
        # Prefer an explicit change of the active reason to incidental updates.
        reasons = set(previous.result.active_reasons) ^ set(
            current.result.active_reasons
        )
        keys = {
            "humidity": "indoor_humidity",
            "temperature": "indoor_temp",
            "heat": "indoor_temp",
            "indoor_air": "indoor_air_quality_value",
        }
        key = next(
            (
                v
                for r, v in keys.items()
                if v in fields and any(x.startswith(r) for x in reasons)
            ),
            None,
        )
        if key is None:
            key = next(
                (
                    k
                    for k in (
                        "outdoor_temp",
                        "indoor_temp",
                        "air_quality_value",
                        "indoor_air_quality_value",
                        "surface_temp",
                        "indoor_humidity",
                        "outdoor_humidity",
                        "outdoor_co2",
                        "co2",
                    )
                    if k in fields
                ),
                None,
            )
    return [key] if key and _small_return(key, _value(previous, key), current) else []


def _record(pending, key, previous, current):
    """Advance the evidence for one cause only once per independent report."""
    sample = current.evidence[key]
    last = pending.evidence.get(key)
    if last and last.source != sample.source:
        pending.seen.discard(key)
        pending.complete.discard(key)
        last = None
    if sample.stamp is None:
        pending.seen.discard(key)
        pending.complete.discard(key)
        return
    if last and last.stamp is not None:
        # Do not combine source timestamps with HA-only reports. If an
        # integration stops supplying timestamps, two later independent
        # reports can start and complete a fresh confirmation.
        if last.physical != sample.physical:
            pending.seen.discard(key)
            pending.complete.discard(key)
        elif sample.stamp <= last.stamp:
            return
        if (
            not sample.physical
            and sample.changed != last.changed
            and sample.stamp == sample.changed
            and _value(previous, key) == _value(current, key)
            and previous.evidence.get(key) is not None
            and previous.evidence[key].stamp is not None
        ):
            # An attribute-only change (e.g. battery, wind bearing).
            return
    pending.evidence[key] = sample
    if key in pending.seen:
        pending.complete.add(key)
    pending.seen.add(key)


def _track_reversals(previous, current, air):
    """Retain a first report even while another outdoor obstacle masks it."""
    from .engine import _temperature_band, _temperature_drawback

    b = current.inputs
    for key in ("outdoor_temp", "outdoor_co2", "air_quality_value", "wind_speed_kmh", "wind_gust_kmh"):
        if key == "air_quality_value" and previous.inputs.air_quality_pollutant != b.air_quality_pollutant:
            continue
        prior = getattr(previous, "reversals", {}).get(key)
        if prior:
            _, proof = prior
            if _small_return(key, proof.anchors[key], current):
                _record(proof, key, previous, current)
                if key not in proof.complete:
                    current.reversals[key] = prior
                continue
        old = _value(previous, key)
        if not _small_return(key, old, current):
            continue
        if key == "outdoor_temp":
            start = _temperature_drawback(b.indoor_temp, old, b.target_temp)
            end = _temperature_drawback(b.indoor_temp, b.outdoor_temp, b.target_temp)
            if _temperature_band(end) >= _temperature_band(start):
                continue
        if key in ("outdoor_co2", "air_quality_value") and key not in air:
            continue
        if key.endswith("_kmh") and key not in _release_fields(previous, current):
            continue
        proof = Confirmation((), {key: old}, {key: previous.evidence.get(key)}, set(), set())
        _record(proof, key, previous, current)
        current.reversals[key] = (previous.inputs, proof)


def _merge_reversals(current, pending):
    from .engine import evaluate_room

    target = None
    b = current.inputs
    for key, (a, proof) in current.reversals.items():
        if key in pending.anchors:
            continue
        if key.endswith("_kmh"):
            old = {k: getattr(a, k) for k in (
                "weather_caution", "weather_danger", "weather_reason_key",
                "weather_reason_args", "weather_original_reason",
            )}
        elif key == "outdoor_temp":
            old = {key: a.outdoor_temp}
        else:
            old = _air_fields(a, key)
        if target is None:
            target = _action(evaluate_room(b))
        if _action(evaluate_room(replace(b, **old))) != target:
            pending.anchors.update(proof.anchors)
            pending.seen.update(proof.seen)
            pending.evidence.update(proof.evidence)


def _during_gap(hass, room, previous, current, pending):
    """Keep only consecutive local reports while another input is missing."""
    def interrupt(key):
        pending.gap_samples.pop(key, None)
        pending.gap_prior.pop(key, None)
        pending.seen.discard(key)
        pending.complete.discard(key)

    now = dt_util.utcnow().timestamp()
    for key, name in (
        ("co2", "co2_ppm"), ("indoor_humidity", "humidity_inside"),
        ("indoor_temp", "temperature_inside"), ("surface_temp", "surface_temperature"),
    ):
        value = current.values.get(name)
        anchor = pending.anchors.get(key, _value(previous, key))
        if anchor is None or value is None:
            interrupt(key)
            continue
        sample = _source(hass, room, current, key, now)
        old = previous.evidence.get(key)
        if not old or old.source != sample.source or sample.stamp is None:
            interrupt(key)
            continue
        if old.stamp is not None and sample.stamp <= old.stamp:
            continue
        partial = replace(previous, inputs=replace(previous.inputs, **{key: value}))
        if value != anchor and _small_return(key, anchor, partial):
            pending.gap_samples.setdefault(key, (value, sample))
        else:
            interrupt(key)
            # The next return must be compared with the observed rebound.
            pending.gap_prior[key] = value
    pending.before_gap = previous
    return pending


def confirm(hass, room, previous, current, pending):
    """Preserve the published action only. Keep protection and readings live."""
    if pending and pending.before_gap is not None:
        previous = pending.before_gap
        pending.before_gap = None
    if current.inputs is None or current.result is None:
        if (not previous or not previous.inputs or not previous.result
                or current.result is not None
                or previous.values.get("window_open") != current.values.get("window_open")
                or previous.values.get("window_data_status") != current.values.get("window_data_status")
                or previous.warnings.warning_ids != current.warnings.warning_ids
                or (current.values.get("co2_ppm") or 0) > 2000):
            return None
        return _during_gap(hass, room, previous, current,
                           pending or Confirmation((), {}, {}, set(), set()))
    gap = {}
    gap_prior = {}
    if pending:
        gap, pending.gap_samples = pending.gap_samples, {}
        gap_prior, pending.gap_prior = pending.gap_prior, {}
        if not pending.target:
            pending = None
    now = dt_util.utcnow().timestamp()
    current.evidence = {
        key: _source(hass, room, current, key, now)
        for key in _FIELDS
        if _value(current, key) is not None
    }
    if previous is None or previous.inputs is None or previous.result is None:
        return None
    if pending and any(
        sample.source != current.evidence[key].source
        for key, sample in pending.evidence.items() if key in current.evidence
    ):
        return None
    before, after = previous.result, current.result
    target = _action(after)
    if (
        before.safety_lock
        or after.safety_lock
    ):
        return None
    a, b = previous.inputs, current.inputs
    if (
        any(getattr(a, k) != getattr(b, k) for k in _CONTEXT)
        or any(
            getattr(previous.warnings, k) != getattr(current.warnings, k)
            for k in (
                "warning_ids",
                "warning_notice_kind",
                "warning_notice_text",
                "warning_cap_identities",
                "official_close_instruction",
            )
        )
        or (b.weather_danger and not a.weather_danger)
        or before.mold_risk != after.mold_risk
        or (
            a.co2 != b.co2
            and (
                a.co2 is None
                or b.co2 is None
                or max(a.co2, b.co2) > 2000
                or a.co2_high_band != b.co2_high_band
                or a.co2 >= 1350 > b.co2
                or (b.co2 >= 1400 > a.co2 and not a.co2_high_band)
            )
        )
    ):
        return None
    candidates = _air_changes(a, b)
    _track_reversals(previous, current, candidates)
    switched = a.indoor_air_quality_pollutant != b.indoor_air_quality_pollutant
    # Re-ranking pollutants is not an independent report of a pending value.
    benign = {"unknown", "very_good", "good"}
    if switched and (
        (pending and target == pending.target and "indoor_air_quality_value" not in pending.anchors)
        or (not pending and _small_return("co2", a.co2, current))
    ):
        from .engine import evaluate_room

        prior_air = replace(b, **_air_fields(a, "indoor_air_quality_value"))
        switched = _action(evaluate_room(prior_air)) != _action(evaluate_room(b))
    if switched and (a.indoor_air_quality not in benign or b.indoor_air_quality not in benign):
        # The dominant pollutant is not a new wind observation. Recheck
        # whether the earlier wind alone still changes the current decision.
        if target[3] not in ("open_now", "keep_open", "short_observation"):
            return None
        wind = Confirmation(target, {}, {}, set(), set())
        _merge_reversals(current, wind)
        if not any(k.endswith("_kmh") for k in wind.anchors):
            return None
        pending = wind
    if b.weather_caution and not a.weather_caution and not a.weather_danger:
        return None
    if target == _action(before):
        return None
    if pending and target != pending.target:
        # A new indoor reason is not independent evidence that wind abated.
        wind = any(k in pending.anchors for k in ("wind_speed_kmh", "wind_gust_kmh"))
        if not wind or target[3] != pending.target[3] or target[3] not in (
            "open_now", "keep_open", "short_observation",
        ):
            return None
    air_changes = _decisive_air(previous, current, candidates, pending)
    opening = after.recommendation_key in ("open_now", "keep_open")
    if pending and a.air_quality_pollutant != b.air_quality_pollutant:
        pending.anchors.pop("air_quality_value", None)
    small = []
    if air_changes:
        # A new obstacle or indoor need must take effect on this report,
        # including while an unrelated return is already pending.
        small = [
            k for k in air_changes if _small_return(k, _value(previous, k), current)
            and (k != "air_quality_value" or a.air_quality_pollutant == b.air_quality_pollutant)
        ]
        if len(small) != len(air_changes) and not opening:
            return None
        if pending and any(k not in pending.anchors for k in small):
            pending = None
    if pending is None:
        weather = _release_fields(previous, current, candidates)
        keys = _joint_release(
            previous, current, small, weather, air_changed=bool(air_changes)
        )
        if not keys and (not opening or not current.reversals):
            return None
        pending = Confirmation(
            target,
            {k: _value(previous, k) for k in keys},
            {k: previous.evidence[k] for k in keys if k in previous.evidence},
            set(),
            set(),
        )
        _merge_reversals(current, pending)
    for key, anchor in pending.anchors.items():
        if not _small_return(key, anchor, current):
            if len(pending.anchors) == 1:
                return None
            pending.complete.add(key)
            continue
        prior = previous
        if key in gap_prior:
            prior = replace(previous, inputs=replace(previous.inputs, **{key: gap_prior[key]}))
        if key in gap:
            value, sample = gap[key]
            latest = current.evidence[key]
            if (sample.source == latest.source and latest.stamp is not None
                    and sample.stamp < latest.stamp):
                first = replace(previous, inputs=replace(previous.inputs, **{key: value}),
                                evidence={key: sample})
                _record(pending, key, prior, first)
                prior = first
        _record(pending, key, prior, current)
    if pending.complete >= pending.anchors.keys():
        return None
    active = tuple(k for k in pending.anchors if k not in pending.complete)
    key = active[0]
    values = {name: getattr(before, name) for name in _DECISION}
    # The decision is held, not a previous measurement. Numeric details are
    # rendered from the current input. Do not copy stale nested weather args.
    args = {
        "field": key,
        "value": _value(current, key)
        if current.evidence[key].stamp is not None
        else None,
    }
    values.update(
        reason_key="confirming",
        room_reason_key="confirming",
        reason_args=args,
        room_reason_args=args,
        original_reason=None,
    )
    current.result = replace(after, **values)
    current.values["_confirming"] = key
    current.values["_confirming_fields"] = active
    return pending
