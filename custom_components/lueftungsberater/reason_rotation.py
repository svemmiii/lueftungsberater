"""Bounded, presentation-only selection for the two local perspectives."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import math

from .air_sensors import classify_absolute
from .const import DISPLAY_MODE_ROOM_AIR, DISPLAY_MODE_VENTILATION
from .engine import (
    RH_GOOD_LOWER,
    _room_display_urgency,
    _outdoor_co2_general_disadvantage,
)

HOUR = 3600
OPEN = frozenset(
    {
        "open_now",
        "keep_open",
        "room_need",
        "room_urgent",
        "room_keep_brief",
        "short_observation",
    }
)
CLOSE = frozenset(
    {"close_now", "better_close", "keep_closed", "caution_keep_closed", "can_close"}
)
COLORS = ("green", "yellow", "orange", "red")
VIEWS = (DISPLAY_MODE_ROOM_AIR, DISPLAY_MODE_VENTILATION)
FACTORS = {
    "co2": "inside_co2",
    "indoor_air": "inside_air",
    "heat": "temperature",
    "temperature": "temperature",
    "mold": "surface",
    "humidity": "humidity",
    "humidity_low": "dry",
    "humid_heat": "humidity",
}
ORDER = (
    "inside_co2",
    "inside_air",
    "surface",
    "humidity",
    "dry",
    "temperature",
    "pm2_5",
    "pm10",
    "no2",
    "o3",
    "outside_air",
    "outside_co2",
    "outside_humidity",
    "outside_temperature",
)
ACTIONS = OPEN | CLOSE | {"wait", "optional", "room_watch", "room_good"}


def _factor(need):
    if need in FACTORS:
        return FACTORS[need]
    if need.startswith("co2_"):
        return "inside_co2"
    if need in ("indoor_air_urgent", "humidity_urgent", "mold_persistent"):
        return FACTORS[need.rsplit("_", 1)[0]]
    return None


def _pollutant(kind):
    name = (kind or "").removesuffix("_parts")
    return name if name in ("pm2_5", "pm10", "no2", "o3") else "outside_air"


def levels(snapshot, action):
    """Reuse the engine's urgency, action semantics and outdoor bands."""
    result, data = snapshot.result, snapshot.inputs
    bands = snapshot.values["_co2_outdoor_context"]
    scores = {}

    def add(key, level):
        if key and level:
            scores[key] = max(scores.get(key, 0), min(level, 3))

    if action in OPEN or action == "room_watch":
        for need in result.active_reasons:
            if action in OPEN and need not in result.helpful_needs:
                continue
            if need.startswith("co2_") and result.co2_status not in {
                "elevated",
                "high",
                "critical",
            }:
                continue
            if data.humidity_session_exhausted and need in {
                "humidity",
                "humidity_urgent",
            }:
                continue
            add(_factor(need), _room_display_urgency(need, data))
    elif action in CLOSE or action == "wait":
        add("outside_temperature", bands["temperature"])
        if (
            data.indoor_humidity >= RH_GOOD_LOWER
            and "humidity_low" not in result.active_reasons
        ):
            add("outside_humidity", bands["humidity"])
        if _outdoor_co2_general_disadvantage(data):
            add("outside_co2", bands["outdoor_co2"])
        if bands["air_quality"]:
            add(_pollutant(data.air_quality_pollutant), bands["air_quality"])
            for name, value in data.outdoor_air_quality_values.items():
                if name == data.air_quality_pollutant:
                    continue
                quality = classify_absolute(name, value)
                add(
                    _pollutant(name),
                    {"moderate": 1, "poor": 2, "very_poor": 3}.get(quality, 0),
                )
    return scores


@dataclass(frozen=True, slots=True)
class Selection:
    color: str
    action: str
    active: str
    order: tuple[str, ...]
    start: float
    # A wording change is still the same category, place in line and dwell.
    # Only a one-way correction or a specific standard variant needs storage.
    variant: str | None = field(default=None, compare=False)


def _restored_variant(raw, active, action):
    """Treat missing or malformed optional wording like a pre-fix store."""
    if not isinstance(raw, str):
        return None
    if active != "standard":
        return "changed" if raw == "changed" else None
    if action in OPEN and raw in {"routine", "opportunity", "useful"}:
        return raw
    if action in CLOSE and raw in {"finish", "closed"}:
        return raw
    return None


def restore(raw):
    """Old stores have no presentation state. Ignore malformed optional data."""
    restored = {}
    if isinstance(raw, dict):
        for view in VIEWS:
            item = raw.get(view)
            if not isinstance(item, dict):
                continue
            order = item.get("order")
            start = item.get("start")
            active = item.get("active")
            if (
                item.get("color") not in COLORS
                or not isinstance(item.get("action"), str)
                or item["action"] not in ACTIONS
                or not isinstance(order, (list, tuple))
                or len(order) > 3
                or not all(k in ORDER for k in order)
                or len(set(order)) != len(order)
                or active != (order[0] if order else "standard")
                or type(start) not in (int, float)
                or not 0 < start < 1e12
                or not math.isfinite(start)
            ):
                continue
            restored[view] = Selection(
                item["color"],
                item["action"],
                active,
                tuple(order),
                start,
                _restored_variant(item.get("variant"), active, item["action"]),
            )
    return restored


def serialize(memory):
    stored = {}
    for view, item in memory.items():
        row = asdict(item)
        if item.variant is None:
            row.pop("variant")
        stored[view] = row
    return stored


def choose(previous, color, action, scores, now):
    """Keep the current queue head for one hour, then serve survivors fairly."""
    # Both phrases instruct the user to keep a closed window closed. Publish
    # the exact changed wording at once, but retain an independently valid
    # reason when only the strength of the same advice has changed.
    if (
        previous
        and previous.action != action
        and previous.color == color
        and {previous.action, action} == {"keep_closed", "caution_keep_closed"}
        and scores.get(previous.active, 0) >= 2
    ):
        previous = replace(previous, action=action)
    same = bool(
        previous
        and previous.color == color
        and previous.action == action
        and previous.start <= now
    )
    if same and now - previous.start < HOUR:
        return previous
    ranked = sorted(
        (k for k in ORDER if scores.get(k, 0) >= 2), key=lambda key: -scores[key]
    )[:3]
    queue = []
    if same:
        queue = [k for k in previous.order[1:] if k in ranked]
        queue.extend(k for k in ranked if k not in previous.order)
        if previous.active in ranked:
            queue.append(previous.active)
    else:
        queue = ranked
    return Selection(
        color, action, queue[0] if queue else "standard", tuple(queue), now
    )


def _held_variant(selection, current):
    """Never revive a withdrawn claim within the same selected hour."""
    held = selection.variant
    if selection.active != "standard":
        return "changed" if held == "changed" else current
    if held is None or held == current:
        return current
    # A routine or clean-air claim may cease to apply. The generic version
    # fits either situation, including when the specific cause returns.
    if selection.action in OPEN:
        return "useful"
    if selection.action in CLOSE:
        return "closed"
    return current


def present(snapshot, view, memory, now):
    """Select the text without scheduling an update."""
    selection, _ = present_with_deadline(snapshot, view, memory, now)
    return selection


def present_with_deadline(snapshot, view, memory, now):
    """Return the chosen text and its optional deadline from one score pass."""
    snapshot.values.pop("_display_reason", None)
    result = snapshot.result
    data = getattr(snapshot, "inputs", None)
    if result is None:
        return None, None
    if result.safety_lock:
        memory.clear()
        return None, None
    if data is None or view not in VIEWS:
        return None, None
    room = view == DISPLAY_MODE_ROOM_AIR
    color = result.room_status_color if room else result.color
    action = result.room_recommendation_key if room else result.recommendation_key
    reason = result.room_reason_key if room else result.reason_key
    if color not in COLORS or action not in ACTIONS:
        memory.pop(view, None)
        return None, None
    # Keep official notices, direct hazards and time-critical instructions
    # on their existing live rendering path. Technical messages are separate.
    warnings = snapshot.warnings
    if (
        data.nina_status in {"caution", "danger", "clear"}
        or data.weather_caution
        or data.weather_danger
        or warnings.warning_notice_kind == "all_clear"
        or warnings.weather_caution
        or warnings.weather_danger
        or warnings.official_close_instruction
        or warnings.warning_ids
    ):
        memory.pop(view, None)
        return None, None
    if (reason in {"humidity_stalled", "humidity_exhausted", "humidity_observe_close"}
            or snapshot.values.get("_confirming")):
        # Keep the actual time-critical or closing reason, without rotating
        # through competing factors or advancing the saved queue.
        return None, None
    scores = levels(snapshot, action)
    selection = choose(memory.get(view), color, action, scores, now)
    # A single held reason can become ineligible during the dwell time.
    # Check today's scores even for an empty or single-item queue.
    pending = len(selection.order) > 1 or {
        k for k, v in scores.items() if v >= 2
    } != set(selection.order)
    due = selection.start + HOUR if pending else None
    category = selection.active
    if category == "standard":
        # Keep precise contextual advice where a general explanation would
        # lose a deadline, an ineffective attempt or a concrete weather risk.
        if (
            reason in {"humidity_stalled", "humidity_observe_close"}
            or data.co2_measurement_timed_out
            or data.co2_minimum_airing_active
            or data.rain_now
            or data.rain_soon
            or data.short_term_weather_change == "worsening"
        ):
            memory[view] = selection
            return selection, due
        if (
            action in OPEN
            and result.decision_need == "routine"
            and not data.window_open
        ):
            variant = "routine"
        elif (
            action in OPEN
            and snapshot.values.get("air_quality_unusually_low")
            and result.color == "green"
            and result.helpful_needs
            and not any(
                snapshot.values["_co2_outdoor_context"].get(k)
                for k in ("temperature", "humidity", "outdoor_co2", "rain")
            )
        ):
            variant = "opportunity"
        elif action in OPEN:
            variant = "useful"
        elif action in CLOSE:
            variant = "finish" if data.window_open else "closed"
        elif action in {"room_watch", "wait"}:
            variant = "watch"
        else:
            variant = "neutral"
    else:
        # A mild outdoor pollution reading may still be elevated. A held
        # indoor category must not describe a normal reading as a problem.
        active = scores.get(category, 0) >= 2
        if category in {"pm2_5", "pm10", "o3", "no2", "outside_air"}:
            active = scores.get(category, 0) > 0
        variant = "active" if active else "changed"
    shown = _held_variant(selection, variant)
    # A formerly lost single cause may be valid again. Refresh its wording
    # at the original deadline even if there is no other cause to rotate to.
    if shown != variant:
        due = selection.start + HOUR
    remembered = shown if shown not in {"active", "watch", "neutral"} else None
    if remembered != selection.variant:
        selection = replace(selection, variant=remembered)
    memory[view] = selection
    if result.decision_need == "co2_critical" and category == "inside_co2":
        shown = "critical"
    snapshot.values["_display_reason"] = {"category": category, "variant": shown}
    return selection, due
