"""Guard room-air colours against contact-only transitions."""
from __future__ import annotations

from math import isclose, isfinite
from typing import Any


def _numeric(value: Any) -> float | None:
    try:
        number = float(value)
        return number if isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _fresh_worsening(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """A real independent deterioration is allowed to worsen the colour."""
    # Even a small real change may cross an independently actionable engine
    # threshold. Do not mask that escalation merely because it is smaller than
    # the normal sensor-noise allowance.
    for key, tolerance, boundaries in (
        ("co2_ppm", 15.0, (1000.0, 1400.0, 2000.0)),
        ("humidity_inside", 0.8, (60.0, 65.0, 75.0)),
    ):
        old, new = _numeric(before.get(key)), _numeric(after.get(key))
        if old is not None and new is not None and new > old:
            if new > old + tolerance or any(old < edge <= new for edge in boundaries):
                return True
    old_h, new_h = _numeric(before.get("humidity_inside")), _numeric(after.get("humidity_inside"))
    if old_h is not None and new_h is not None and old_h >= 40 > new_h:
        return True
    old_t, new_t = _numeric(before.get("temperature_inside")), _numeric(after.get("temperature_inside"))
    target = _numeric(after.get("target_temperature"))
    if old_t is not None and new_t is not None and target is not None:
        if abs(new_t - target) > abs(old_t - target) + 0.25:
            return True
    if (after.get("mold_risk") and not before.get("mold_risk")) or (
        after.get("mold_persistent") and not before.get("mold_persistent")
    ):
        return True
    quality_rank = {"very_good": 0, "good": 0, "moderate": 1, "poor": 2, "very_poor": 3}
    old_quality = quality_rank.get(str(before.get("indoor_air_quality")), -1)
    new_quality = quality_rank.get(str(after.get("indoor_air_quality")), -1)
    if new_quality > old_quality and new_quality >= 1:
        return True
    return False


def exceptional_short_airing_good(
    previous: Any, current: Any, *, original_reasons: tuple[str, ...] | None = None
) -> bool:
    """15% reserve *inside* the measurable good interval, not 15% of U.

    CO2: 400–1000 ppm reference good interval -> <=910 ppm.
    Humidity: 40–60% engine good interval -> 43–57%.
    Temperature: room target +/-1 C -> within +/-0.85 C.
    Other reasons must be independently cleared by the ordinary engine.
    """
    result = current.result
    old_result = previous.result if previous else None
    if result is None or (old_result is None and original_reasons is None) or result.safety_lock:
        return False
    if result.room_status_color != "green":
        return False
    if result.mold_risk or result.mold_persistent:
        return False
    if result.active_reasons:
        # Only the pending timer can outlast recovery below the CO2 release point.
        # The normal green verdict and all numeric reserves are still required.
        if not (
            old_result is None and original_reasons
            and set(original_reasons) & {"co2_elevated", "co2_high", "co2_critical"}
            and set(result.active_reasons) == {"co2_elevated"}
            and getattr(getattr(current, "inputs", None), "co2_pending_hold", False)
            and current.values.get("co2_data_status") == "current"
        ):
            return False
    # Do not turn unquantified, medical/PM, stale, safety, routine or unknown
    # reasons into a fictitious successful window session.
    eligible = {"co2_elevated", "co2_high", "co2_critical", "humidity", "humidity_urgent", "temperature"}
    reasons = set(old_result.active_reasons if original_reasons is None else original_reasons)
    if not reasons.issubset(eligible):
        return False
    v = current.values
    co2 = _numeric(v.get("co2_ppm"))
    co2_was_trigger = bool(reasons & {"co2_elevated", "co2_high", "co2_critical"})
    if co2_was_trigger and not v.get("has_co2"):
        return False
    if (v.get("has_co2") or co2_was_trigger) and (co2 is None or co2 > 910):
        return False
    humidity = _numeric(v.get("humidity_inside"))
    # Absent optional sensors do not make their made-up reading "good"; only
    # configured, available values can be verified. If humidity was a trigger
    # for this very attempt, it is mandatory evidence of recovery.
    if reasons & {"humidity", "humidity_urgent"}:
        if humidity is None:
            return False
    if humidity is not None and not (43 <= humidity <= 57):
        return False
    temp = _numeric(v.get("temperature_inside"))
    target = _numeric(v.get("target_temperature"))
    if "temperature" in reasons:
        if temp is None or target is None:
            return False
    if temp is not None and target is not None:
        delta = abs(temp - target)
        # Allow only conversion noise at the inclusive Celsius boundary.
        if delta > 0.85 and not isclose(delta, 0.85, rel_tol=0.0, abs_tol=1e-12):
            return False
    if v.get("indoor_air_quality") in {"moderate", "poor", "very_poor"}:
        return False
    if v.get("window_data_status") == "unavailable":
        return False
    return True


def protect_room_color(
    previous: Any, current: Any, *, short_close: bool, opening: bool,
    closing: bool = False, hold_after_abort: bool = False,
    independent_recovery: bool = False,
    original_reasons: tuple[str, ...] | None = None,
) -> bool:
    """Protect green/non-green on contact transitions and below five minutes.

    Return whether the room presentation was stabilized. No intervention at a
    real safety lock, and worsening raw readings are never concealed.
    """
    if previous is None or previous.result is None or current.result is None:
        return False
    before, after = previous.result, current.result
    if before.safety_lock or after.safety_lock:
        return False
    old_green = before.room_status_color == "green"
    new_green = after.room_status_color == "green"
    if old_green == new_green:
        return False
    if not current.values.get("has_window_contacts") or current.values.get("window_data_status") == "unavailable":
        return False
    window_now_open = bool(current.values.get("window_open"))
    minutes = _numeric(current.values.get("open_minutes"))
    early_open = window_now_open and minutes is not None and minutes < 5
    if not (opening or closing or early_open or hold_after_abort):
        return False
    # A real closing recommendation can become urgent during the minimum
    # airing period (storm, polluted outside air, futile drying). It must win
    # over the contact-colour hold, but the contact action *alone* does not
    # justify this exception. Compare the outside/assessment state rather
    # than treating all green results as proof of successful airing.
    closing_actions = {"close_now", "better_close", "can_close", "keep_closed", "caution_keep_closed"}
    outside_fields = (
        "temperature_outside", "humidity_outside", "weather_danger",
        "weather_caution", "weather_hard_lock", "weather_reason_key",
        "air_quality", "outdoor_air_quality", "nina_status",
        "forecast_data_status", "weather_forecast_worsening",
    )
    outside_changed = any(
        previous.values.get(field) != current.values.get(field)
        for field in outside_fields
    )
    if (closing and not short_close and not getattr(after, "active_reasons", ())
            and getattr(after, "recommendation_key", None) in closing_actions):
        return False
    independent_close = (
        after.room_recommendation_key in closing_actions
        and getattr(after, "recommendation_key", None) in closing_actions
        # A repeated optional close is not an independent reason to end the hold.
        and not (early_open and after.room_recommendation_key == "can_close")
        and (
            getattr(before, "recommendation_key", None) in closing_actions
            or outside_changed
            or not (opening or closing or early_open or short_close)
        )
    )
    independent_open = (
        outside_changed and old_green and not new_green
        and getattr(before, "recommendation_key", None) in closing_actions
        and getattr(after, "recommendation_key", None) in {"open_now", "keep_open"}
    )
    if (independent_close or independent_open or (
        after.room_recommendation_key in closing_actions
        and getattr(after, "room_reason_key", None) == "humidity_stalled"
    )):
        # Stalled drying is a distinct, time-based reason to finish even when
        # closing a window coincides with this refresh.
        return False
    if (short_close or (hold_after_abort and independent_recovery)) and not old_green and new_green and exceptional_short_airing_good(
        previous, current, original_reasons=original_reasons
    ):
        return False
    if old_green and not new_green and (
        _fresh_worsening(previous.values, current.values)
        or (after.mold_risk and not before.mold_risk)
        or (after.mold_persistent and not before.mold_persistent)
    ):
        return False
    if old_green and not new_green and after.mode in {
        "wetter_vorsicht", "wetter_stark_nachteilig", "nina_vorsicht",
    } and after.mode != before.mode:
        return False
    # Keep measured data + the native action as-is; only room-facing advice is
    # stabilized. A closing/finishing action is not proof that air is good.
    after.room_status_color = before.room_status_color
    after.room_recommendation_key = (
        "room_good" if old_green and not window_now_open else
        "can_close" if old_green else
        "room_keep_brief" if window_now_open else "room_need"
    )
    if not old_green:
        after.room_reason_key = "room_perspective"
        args = dict(after.room_reason_args)
        args.update({"need": before.primary_need, "room_color": before.room_status_color})
        after.room_reason_args = args
    return True

# Persist only the handful of raw measurements needed to distinguish a genuine
# later improvement from an otherwise identical recalculation after an abort.
_GUARD_INPUTS = (
    "co2_ppm", "humidity_inside", "temperature_inside", "target_temperature",
    "indoor_air_quality", "indoor_air_quality_values", "mold_risk",
    "mold_persistent", "surface_temperature", "air_quality_unusual",
)


class ShortAiringColorGuard:
    """Remember unresolved closes across coordinator ticks and restarts.

    A short aborted session needs the special 15% release. A time-confirmed
    but unfinished humidity session uses its normal completion criteria.
    Neither guard changes the factual ventilation/session history.
    """

    def __init__(self) -> None:
        self.pollutants: set[str] = set()
        self.open_reasons: tuple[str, ...] = ()
        self.baseline: dict[str, Any] | None = None
        self.reasons: tuple[str, ...] = ()
        self.color = "orange"
        self.humidity_unresolved = False
        self._closed_before_gap = None
        self.gap_reasons: dict[str, str] = {}

    def clear(self) -> None:
        self._closed_before_gap = None
        self.gap_reasons.clear()
        self.pollutants.clear()
        self.baseline = None
        self.open_reasons = ()
        self.reasons = ()
        self.humidity_unresolved = False

    def as_dict(self) -> dict[str, Any] | None:
        if self.baseline is None and not self.open_reasons and not self.pollutants and not self.gap_reasons:
            return None
        return {"baseline": self.baseline, "reasons": list(self.reasons),
                "gap_reasons": dict(self.gap_reasons),
                "open_reasons": list(self.open_reasons), "pollutants": sorted(self.pollutants),
                "color": self.color, "humidity_unresolved": self.humidity_unresolved}

    def restore(self, data: Any) -> None:
        self.clear()
        if not isinstance(data, dict):
            return
        if isinstance(data.get("gap_reasons"), dict):
            self.gap_reasons = {k: v for k, v in data["gap_reasons"].items() if isinstance(v, str) and v}
        if isinstance(data.get("pollutants"), list):
            self.pollutants.update(k for k in data["pollutants"] if isinstance(k, str))
        if isinstance(data.get("open_reasons"), list):
            self.open_reasons = tuple(v for v in data["open_reasons"] if isinstance(v, str))
        color = data.get("color")
        self.color = color if color in {"yellow", "orange", "red"} else "orange"
        if not isinstance(data.get("baseline"), dict):
            return
        baseline = data["baseline"]
        if any(key not in _GUARD_INPUTS for key in baseline):
            return
        self.baseline = {key: baseline.get(key) for key in _GUARD_INPUTS}
        reasons = data.get("reasons")
        self.reasons = tuple(v for v in reasons if isinstance(v, str)) if isinstance(reasons, list) else ()
        self.humidity_unresolved = bool(data.get("humidity_unresolved", False))

    def _reserve_met(self, previous, current, reasons):
        if self.pollutants:
            if not self.pollutants.issubset(current.air_recovered):
                return False
            reasons = tuple(r for r in reasons if r not in {"indoor_air", "indoor_air_urgent"})
        return exceptional_short_airing_good(previous, current, original_reasons=reasons)

    def apply(self, previous: Any, current: Any, *, short_close: bool,
              opening: bool, closing: bool,
              unresolved_humidity_close: bool = False,
              unresolved_humidity_active: bool = False, sources=None) -> bool:
        result = current.result
        opened = current.values.get("window_open")
        if self.gap_reasons:
            matching = {k: v for k, v in self.gap_reasons.items() if (sources or {}).get(k) == v}
            if opening:
                self.open_reasons = tuple(dict.fromkeys((*self.open_reasons, *matching)))
            if matching != self.gap_reasons:
                self._closed_before_gap = None
            self.gap_reasons = matching
        if opening and self._closed_before_gap is not None:
            previous = self._closed_before_gap
        if result is not None or opened or closing:
            self._closed_before_gap = None
            self.gap_reasons.clear()
        elif previous and previous.result and not previous.values.get("window_open"):
            self._closed_before_gap = previous
            self.gap_reasons = {
                reason: sources[reason] for reason in previous.result.active_reasons
                if sources and reason in sources
            }
        if short_close and (result is None or not previous or previous.result is None):
            # The contact can confirm an abort while a required reading is missing.
            if self.open_reasons or self.pollutants:
                self.reasons = self.open_reasons
                self.open_reasons = ()
                self.baseline = {key: current.values.get(key) for key in _GUARD_INPUTS}
                self.humidity_unresolved = False
                if result and self._reserve_met(previous, current, self.reasons):
                    self.clear()
        qualified = opened and (_numeric(current.values.get("open_minutes")) or 0) >= 5
        if opened:
            if result is None:
                # A fresh pollutant reading can establish the opening reason
                # even if no complete climate snapshot survived a reload.
                if triggers := getattr(current, "air_triggers", ()):
                    self.pollutants.update(triggers)
                    if "indoor_air" not in self.open_reasons:
                        self.open_reasons += ("indoor_air",)
            for sample in (previous, current):
                if not sample or not sample.result:
                    continue
                kind = sample.values.get("indoor_air_quality_pollutant")
                if kind and {"indoor_air", "indoor_air_urgent"}.intersection(sample.result.active_reasons):
                    self.pollutants.update(getattr(sample, "air_triggers", ()) or (kind,))
                    if sample.result.room_status_color in {"orange", "red", "yellow"}:
                        self.color = sample.result.room_status_color
            if qualified:
                # The time requirement ends independently of the recovery proof.
                self.open_reasons = self.reasons = ()
                self.baseline = None
                self.humidity_unresolved = False
            else:
                prior_reasons = previous.result.active_reasons if previous and previous.result else ()
                reasons = result.active_reasons if result else ()
                self.open_reasons = tuple(dict.fromkeys(
                    (*self.open_reasons, *prior_reasons, *reasons)
                ))
        if result is None:
            if closing and not short_close and current.values.get("window_data_status") == "current":
                self.clear()
            return False
        if not opened and closing and not short_close:
            self.pollutants.clear()

        # Repeated calculations and unrelated sensors cannot prove recovery.
        if (not qualified and (opened or short_close or self.baseline is not None)
                and not result.safety_lock and not current.values.get("weather_danger")
                and not current.values.get("weather_caution")
                and result.room_status_color == "green"
                and result.room_recommendation_key in {"can_close", "room_good"}
                and ((self.pollutants and not self.pollutants.issubset(current.air_recovered))
                     or (opened and self.open_reasons
                         and not self._reserve_met(previous, current, self.open_reasons)))):
            result.room_status_color = self.color
            result.room_recommendation_key = "room_keep_brief" if opened else "room_need"
            result.room_reason_key = "room_perspective"
            result.room_reason_args = {**result.room_reason_args, "room_color": self.color}
        if (short_close or unresolved_humidity_close) and previous is not None and previous.result is not None:
            prior = previous.result
            original = tuple(dict.fromkeys((*self.open_reasons, *prior.active_reasons)))
            genuine_closing_action = (
                result.room_recommendation_key in {"close_now", "better_close", "keep_closed", "caution_keep_closed"}
                and (getattr(prior, "recommendation_key", None) in {"close_now", "better_close", "keep_closed", "caution_keep_closed"}
                     or result.room_reason_key == "humidity_stalled")
            )
            if genuine_closing_action:
                self.clear()
            elif (prior.room_status_color != "green" or self.open_reasons) and (
                unresolved_humidity_close or not self._reserve_met(previous, current, original)
            ):
                self.baseline = {key: current.values.get(key) for key in _GUARD_INPUTS}
                self.reasons = original
                if prior.room_status_color != "green":
                    self.color = prior.room_status_color
                self.humidity_unresolved = bool(unresolved_humidity_close)
            else:
                self.clear()

        if closing or short_close:
            self.open_reasons = ()

        if self.baseline is not None and self.humidity_unresolved:
            # A completed five-minute duration is not a completed humidity
            # reason. The colour may clear only once the source readings have
            # improved and the *normal* humidity rules release the need.
            current_rh = _numeric(current.values.get("humidity_inside"))
            closing_rh = _numeric(self.baseline.get("humidity_inside"))
            real_resolution = (
                not unresolved_humidity_active
                and current_rh is not None and closing_rh is not None
                and current_rh < 60 and current_rh < closing_rh
                and not ({"humidity", "humidity_urgent"} & set(result.active_reasons))
            )
            if real_resolution:
                self.clear()

        if (self.baseline is not None and not self.humidity_unresolved
                and result.room_status_color == "green"):
            # A second refresh with identical data is NOT new evidence. Even
            # on actual recovery, the ordinary engine and 15% reserve must
            # independently agree and original nonnumeric reasons must clear.
            changed = any(current.values.get(k) != v for k, v in self.baseline.items())
            if changed and self._reserve_met(previous, current, self.reasons):
                self.clear()

        if (previous is None or previous.result is None or previous.result.safety_lock
                or previous.values.get("window_data_status") == "unavailable"):
            if (self.baseline is not None and result.room_status_color == "green"
                    and result.room_recommendation_key not in {"close_now", "better_close", "keep_closed", "caution_keep_closed"}
                    and result.room_reason_key != "humidity_stalled"
                    and not result.safety_lock and current.values.get("has_window_contacts")):
                result.room_status_color = self.color
                result.room_recommendation_key = (
                    "room_keep_brief" if current.values.get("window_open") else "room_need"
                )
                result.room_reason_key = "room_perspective"
                result.room_reason_args = {
                    **result.room_reason_args, "room_color": self.color,
                }
                return True
            return False
        return protect_room_color(
            previous, current, short_close=short_close, opening=opening,
            closing=closing, hold_after_abort=self.baseline is not None,
            original_reasons=self.reasons,
        )
