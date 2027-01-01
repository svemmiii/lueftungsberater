"""Natural-language rendering for Lüftungsassistent recommendations."""
from __future__ import annotations

from contextvars import ContextVar
from typing import Any
from datetime import datetime, timedelta, timezone, tzinfo

from homeassistant.util import dt as dt_util

from .language_packs import message, normalize_language

NNBSP = "\u202f"
# Request-local display conventions. Concurrent language requests never share overrides.
display_formats = ContextVar("lueftungsberater_display_formats", default=None)


def _number(value: Any, language: str, digits: int = 1) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "?"
    if profile := display_formats.get():
        group, decimal, _ = profile
        text = f"{number:,.{digits}f}"
        return text.translate({ord(","): group, ord("."): decimal})
    text = f"{number:.{digits}f}"
    return text.replace(".", message(language, "decimal_separator"))


def _measurement(value: str, unit: str) -> str:
    """Keep a numeric value and its unit together across line wrapping."""
    return f"{value}{NNBSP}{unit}"


def _temperature(value_c: Any, language: str, unit: str) -> str:
    try:
        number = float(value_c)
    except (TypeError, ValueError):
        return "?"
    if str(unit).upper() in {"°F", "F", "FAHRENHEIT"}:
        number = number * 9 / 5 + 32
        unit = "°F"
    else:
        unit = "°C"
    return _measurement(_number(number, language, 1), unit)


def recommendation_text(key: str, language: str | None) -> str:
    return message(language, f"rec_{key}", fallback=key)


def duration_text(key: str, language: str | None) -> str:
    return message(language, f"duration_{key}", fallback=key)


def _join_reason_parts(parts: list[str], lang: str) -> str:
    if len(parts) == 1:
        return parts[0]
    return message(lang, "reason_list", first="; ".join(parts[:-1]), last=parts[-1])

def _continue_reason(args: dict[str, Any], lang: str, unit: str) -> str:
    parts: list[str] = []
    if args.get("continue_co2"):
        ppm = _measurement(_number(args.get("co2"), lang, 0), "ppm")
        target_raw = args.get("co2_target")
        if target_raw is not None:
            target_ppm = _measurement(_number(target_raw, lang, 0), "ppm")
            parts.append(
                message(lang, 'continue_reason_co2_is_still_at', ppm=ppm, target_ppm=target_ppm)
            )
        else:
            parts.append(
                message(lang, 'continue_reason_co2_is_still_at_2', ppm=ppm)
            )
    if args.get("continue_moisture"):
        diff = _measurement(_number(args.get("diff"), lang, 1), "g/m³")
        parts.append(
            message(lang, 'continue_reason_the_outdoor_air_is_about', diff=diff)
        )
    if args.get("continue_cooling"):
        ti = _temperature(args.get("ti"), lang, unit)
        target = _temperature(args.get("target"), lang, unit)
        parts.append(
            message(lang, 'continue_reason_the_room_can_keep_cooling_from', ti=ti, target=target)
        )
    if args.get("continue_warming"):
        ti = _temperature(args.get("ti"), lang, unit)
        target = _temperature(args.get("target"), lang, unit)
        parts.append(
            message(lang, 'continue_reason_the_room_can_keep_warming_from', ti=ti, target=target)
        )
    if args.get("continue_routine"):
        minimum = _number(args.get("routine_min_minutes"), lang, 0)
        if args.get("open_minutes") is None:
            text = message(lang, 'continue_reason_the_routine_airing_should_run_for_at_least', minimum=minimum)
        else:
            text = message(lang, 'continue_reason_the_routine_fresh_air_exchange_is_not_yet', minimum=minimum)
        parts.append(text)

    if not parts:
        return message(lang, 'continue_reason_keep_the_windows_open_a_little_longer_at')

    joined = _join_reason_parts(parts, lang)
    return message(lang, 'continue_reason_keep_the_windows_open_a_little_longer', joined=joined)


def _pollutant_label(value: Any, lang: str) -> str:
    return {
        "pm2_5": "PM2.5",
        "pm10": "PM10",
        "no2": "NO₂",
        "no2_parts": "NO₂",
        "no2_index": message(lang, "pollutant_index", pollutant="NO₂"),
        "voc": "VOC",
        "voc_parts": "VOC",
        "voc_index": message(lang, "pollutant_index", pollutant="VOC"),
        "o3": "O₃",
        "so2": "SO₂",
    }.get(str(value or ""), str(value or "").upper() or "—")


def _air_quality_reason(key: str, a: dict[str, Any], lang: str) -> str:
    pollutant = _pollutant_label(a.get("pollutant"), lang)
    value = a.get("value")
    measured = ""
    if value is not None:
        unit = str(a.get("unit") or "")
        rendered = (
            _measurement(_number(value, lang, 1), unit)
            if unit
            else _number(value, lang, 1)
        )
        measured = f" ({pollutant} {rendered})"
    elif pollutant != "—":
        measured = f" ({pollutant})"

    baseline = a.get("baseline")
    typical = a.get("typical")
    unusual = bool(a.get("unusual"))
    trend = str(a.get("trend") or "unknown")
    context = ""
    if baseline is not None and typical is not None:
        if unusual:
            context = (' ' + message(lang, 'air_quality_reason_that_is_clearly_worse_than_usual_for_this'))
        elif typical:
            context = (' ' + message(lang, 'air_quality_reason_this_is_roughly_typical_for_this_location_but'))
    if trend == "rising":
        context += (' ' + message(lang, 'air_quality_reason_levels_are_rising_right_now'))
    elif trend == "falling":
        context += (' ' + message(lang, 'air_quality_reason_levels_are_falling_right_now'))

    if key == "air_quality_moderate":
        return message(lang, 'air_quality_reason_outdoor_air_quality_is_moderate_right_now', measured=measured, context=context)

    very_poor = key == "air_quality_very_poor"
    level = (message(lang, 'air_quality_reason_very_poor_when') if very_poor else message(lang, 'air_quality_reason_very_poor_otherwise'))
    return message(lang, 'air_quality_reason_outdoor_air_is', level=level, measured=measured, context=context)


def _short_term_weather_sentence(
    a: dict[str, Any], lang: str, *, expected_change: str | None = None
) -> str:
    """Render a plain-language next-hour weather hint.

    The minute value points to the next hourly forecast slot showing a change;
    wording intentionally avoids claiming minute-accurate storm timing.
    """
    change = str(a.get("forecast_change") or "")
    if not change or (expected_change is not None and change != expected_change):
        return ""
    kind = str(a.get("forecast_kind") or "weather")
    try:
        minutes = max(0, round(float(a.get("forecast_minutes"))))
    except (TypeError, ValueError):
        minutes = None

    soon = minutes is not None and minutes <= 20
    when = (message(lang, 'short_term_weather_sentence_shortly_when') if soon else message(lang, 'short_term_weather_sentence_shortly_otherwise'))

    if change == "worsening":
        texts = {
            "thunderstorm": message(lang, 'short_term_weather_sentence_a_thunderstorm_is_expected', when=when),
            "hail": message(lang, 'short_term_weather_sentence_hail_or_clearly_worse_weather_is_expected', when=when),
            "wind": message(lang, 'short_term_weather_sentence_much_stronger_wind_is_expected', when=when),
            "heavy_rain": message(lang, 'short_term_weather_sentence_heavy_rain_is_expected', when=when),
            "rain": message(lang, 'short_term_weather_sentence_rain_is_expected', when=when),
        }
        sentence = texts.get(kind, message(lang, 'short_term_weather_sentence_weather_conditions_are_expected_to_become_less_favorable', when=when))
        return sentence[:1].upper() + sentence[1:]

    if change == "improving":
        texts = {
            "thunderstorm": message(lang, 'short_term_weather_sentence_the_thunderstorm_conditions_are_expected_to_ease', when=when),
            "hail": message(lang, 'short_term_weather_sentence_the_hail_severe_weather_situation_is_expected_to', when=when),
            "wind": message(lang, 'short_term_weather_sentence_the_strong_wind_is_expected_to_ease', when=when),
            "heavy_rain": message(lang, 'short_term_weather_sentence_the_heavy_rain_is_expected_to_ease', when=when),
            "rain": message(lang, 'short_term_weather_sentence_the_rain_is_expected_to_ease', when=when),
        }
        return texts.get(kind, message(lang, 'short_term_weather_sentence_weather_conditions_are_expected_to_improve', when=when))

    return ""


def _tradeoff_reason(key: str, a: dict[str, Any], lang: str, unit: str) -> str:
    caution = str(a.get("caution") or "conditions")
    co2 = a.get("co2")
    if key == "co2_tradeoff":
        if caution == "measurement_unknown":
            target_raw = a.get("co2_target")
            if target_raw is not None:
                target_ppm = _measurement(_number(target_raw, lang, 0), "ppm")
                return message(lang, 'tradeoff_reason_the_co2_airing_session_is_still_active_but_2', target_ppm=target_ppm)
            return message(lang, 'tradeoff_reason_the_co2_airing_session_is_still_active_but')
        if caution == "target_confirming":
            ppm = _measurement(_number(co2, lang, 0), "ppm")
            target_raw = a.get("co2_target")
            target = (
                _measurement(_number(target_raw, lang, 0), "ppm")
                if target_raw is not None
                else None
            )
            return (message(lang, 'tradeoff_reason_co2_is_at_2_target', ppm=ppm, target=target) if target else message(lang, 'tradeoff_reason_co2_is_at_2', ppm=ppm))
        ppm = _measurement(_number(co2, lang, 0), "ppm")
        detail_options = {
            "rain": message(lang, 'tradeoff_reason_it_is_raining_or_rain_may_begin_during'),
            "humidity": message(lang, 'tradeoff_reason_the_outdoor_air_is_wetter_and_would_worsen'),
            "temperature": message(lang, 'tradeoff_reason_the_outdoor_temperature_would_noticeably_move_the_room'),
            "combined": message(lang, 'tradeoff_reason_outside_is_also_clearly_worse_for_both_temperature'),
            "outdoor_co2": message(lang, 'tradeoff_reason_outdoor_co2_is_high_as_well_so_airing'),
            "near_target": message(lang, 'tradeoff_reason_the_target_for_this_airing_session_is_almost'),
            "air_quality": message(lang, 'tradeoff_reason_outdoor_air_quality_is_only_moderate'),
            "air_warning": message(lang, 'tradeoff_reason_there_is_also_an_outdoor_air_advisory'),
            "weather": message(lang, 'tradeoff_reason_weather_conditions_are_unfavorable_at_the_same_time'),
        }
        detail = (
            _short_term_weather_sentence(a, lang, expected_change="worsening")
            if caution == "weather_forecast"
            else ""
        ) or detail_options.get(caution, message(lang, 'tradeoff_reason_outdoor_conditions_are_unfavorable_right_now'))
        if caution == "near_target" and a.get("co2_target") is not None:
            target_ppm = _measurement(_number(a.get("co2_target"), lang, 0), "ppm")
            detail = message(lang, 'tradeoff_reason_the_target_of_about', target_ppm=target_ppm)
        return message(lang, 'tradeoff_reason_co2_is_at', ppm=ppm, detail=detail)

    need = str(a.get("need") or "")
    need_text = {
        "humidity": message(lang, 'tradeoff_reason_indoor_humidity_would_benefit_from_airing'),
        "humidity_low": message(lang, 'tradeoff_reason_indoor_air_is_too_dry_outdoor_air_could'),
        "humidity_urgent": message(lang, 'tradeoff_reason_indoor_humidity_is_clearly_elevated'),
        "mold": message(lang, 'tradeoff_reason_the_moisture_situation_at_the_monitored_surface_would'),
        "mold_persistent": message(lang, 'tradeoff_reason_the_critical_surface_humidity_has_persisted_for_a'),
        "heat": message(lang, 'tradeoff_reason_the_room_is_very_warm_and_could_benefit'),
        "humid_heat": message(lang, 'tradeoff_reason_heat_and_high_humidity_are_reducing_comfort'),
        "temperature": message(lang, 'tradeoff_reason_the_outdoor_air_would_move_the_temperature_toward'),
        "routine": message(lang, 'tradeoff_reason_a_short_air_exchange_would_generally_make_sense'),
    }.get(need, message(lang, 'tradeoff_reason_airing_would_have_a_benefit'))
    drawback_options = {
        "rain": message(lang, 'tradeoff_reason_rain_makes_an_open_window_impractical_right_now'),
        "humidity": message(lang, 'tradeoff_reason_the_outdoor_air_would_also_add_moisture'),
        "air_quality": message(lang, 'tradeoff_reason_outdoor_air_quality_is_only_moderate_though'),
        "air_warning": message(lang, 'tradeoff_reason_there_is_an_outdoor_air_advisory_though'),
        "weather": message(lang, 'tradeoff_reason_the_weather_also_argues_against_an_open_window'),
        "temperature": message(lang, 'tradeoff_reason_room_temperature_would_noticeably_worsen_at_the_same'),
        "combined": message(lang, 'tradeoff_reason_outdoor_temperature_and_humidity_would_both_be_a'),
        "outdoor_co2": message(lang, 'tradeoff_reason_outdoor_co2_is_high_as_well_so_the'),
    }
    drawback = (
        _short_term_weather_sentence(a, lang, expected_change="worsening")
        if caution == "weather_forecast"
        else ""
    ) or drawback_options.get(caution, message(lang, 'tradeoff_reason_outside_is_not_a_particularly_good_fit_at'))
    return f"{need_text} {drawback}"



def _room_perspective_reason(a: dict[str, Any], lang: str, unit: str) -> str:
    """Render the inverted traffic-light perspective without changing decisions."""
    need = str(a.get("need") or "none")
    level = int(a.get("level") or 0)
    room_color = str(a.get("room_color") or "green")
    ventilation_color = str(a.get("ventilation_color") or "yellow")
    mode = str(a.get("mode") or "normal")
    caution = str(a.get("caution") or "")

    co2 = _measurement(_number(a.get("co2"), lang, 0), "ppm")
    humidity = _measurement(_number(a.get("humidity"), lang, 1), "%")
    ti = _temperature(a.get("ti"), lang, unit)
    ta = _temperature(a.get("ta"), lang, unit)
    target = _temperature(a.get("target"), lang, unit)
    hours = _number(a.get("hours"), lang, 0)
    surface = _measurement(_number(a.get("surface_humidity"), lang, 0), "%")

    if need == "co2_critical":
        inside = message(lang, 'room_perspective_reason_co2_is_very_high_at', co2=co2)
    elif need == "co2_high_load_observe":
        inside = message(lang, 'room_perspective_reason_high_room_occupancy_load_detected_co2_is_currently', co2=co2)
    elif need in {"co2_high", "co2_elevated"}:
        if room_color == "green" and level <= 1:
            inside = message(lang, 'room_perspective_reason_co2_is_slightly_elevated_at', co2=co2)
        else:
            inside = message(lang, 'room_perspective_reason_co2_is_at', co2=co2)
    elif need == "humidity_low":
        inside = message(lang, 'room_perspective_reason_indoor_air_is_too_dry_at', humidity=humidity)
    elif need == "humidity_observe":
        inside = message(lang, 'room_perspective_reason_indoor_humidity_remains_clearly_elevated_at', humidity=humidity)
    elif need in {"humidity", "humidity_urgent"}:
        qualifier = (message(lang, 'room_perspective_reason_slightly_elevated_when') if level <= 1 else message(lang, 'room_perspective_reason_slightly_elevated_otherwise'))
        if room_color == "green" and level <= 1:
            inside = message(lang, 'room_perspective_reason_indoor_humidity_is_slightly_elevated_at', humidity=humidity)
        else:
            inside = message(lang, 'room_perspective_reason_indoor_humidity_is', humidity=humidity, qualifier=qualifier)
    elif need == "mold_persistent":
        inside = message(lang, 'room_perspective_reason_relative_humidity_at_the_monitored_surface_has_remained', surface=surface)
    elif need == "mold":
        inside = message(lang, 'room_perspective_reason_humidity_at_the_monitored_surface_is_elevated_at', surface=surface)
    elif need == "heat":
        inside = message(lang, 'room_perspective_reason_the_room_is_at', ti=ti, target=target)
    elif need == "humid_heat":
        inside = message(lang, 'room_perspective_reason_at', ti=ti, humidity=humidity)
    elif need == "temperature":
        if room_color == "green" and level <= 1:
            inside = message(lang, 'room_perspective_reason_room_temperature_is', ti=ti, target=target)
        else:
            inside = message(lang, 'room_perspective_reason_room_temperature_is_2', ti=ti, target=target)
    elif need in {"indoor_air", "indoor_air_urgent"}:
        pollutant = _pollutant_label(a.get("indoor_air_quality_pollutant"), lang)
        value = a.get("indoor_air_quality_value")
        unit = str(a.get("indoor_air_quality_unit") or "")
        if value is not None:
            rendered = (
                _measurement(_number(value, lang, 1), unit)
                if unit
                else _number(value, lang, 1)
            )
            value_text = f" ({rendered})"
        else:
            value_text = ""
        inside = message(lang, 'room_perspective_reason_measured_indoor_air_is_elevated', pollutant=pollutant, value_text=value_text)
    elif need == "routine":
        inside = message(lang, 'room_perspective_reason_no_confirmed_airing_has_been_detected_for_about', hours=hours)
    else:
        inside = message(lang, 'room_perspective_reason_indoor_air_looks_fine_right_now')

    # Keep the front of the card short: add only the outdoor factor that best
    # explains why the same engine judgement looks calmer/stronger in this view.
    outside = ""
    if need != "humidity_low" and (mode in {"aussen_deutlich_feuchter", "feuchte_warten", "schimmel_warten"} or caution == "humidity"):
        if ventilation_color == "green" and level > 0 and caution == "humidity":
            outside = (' ' + message(lang, 'room_perspective_reason_outdoor_air_is_more_humid_but_the_indoor'))
        else:
            outside = (' ' + message(lang, 'room_perspective_reason_it_is_more_humid_outside_avoid_airing_for'))
    elif need == "humidity_low" and mode == "trocken_warten":
        outside = (' ' + message(lang, 'room_perspective_reason_airing_would_add_little_moisture_right_now'))
    elif caution == "temperature":
        if ventilation_color == "green" and level > 0:
            outside = (' ' + message(lang, 'room_perspective_reason_the_outdoor_temperature_is_unfavorable_but_the_indoor'))
        else:
            outside = (' ' + message(lang, 'room_perspective_reason_outdoor_temperature_is_not_suitable_for_long_airing'))
    elif mode == "aussen_zu_warm":
        outside = (' ' + message(lang, 'room_perspective_reason_it_is', ta=ta))
    elif mode == "aussen_zu_kalt":
        outside = (' ' + message(lang, 'room_perspective_reason_it_is_2', ta=ta))
    elif mode in {"luftqualitaet_maessig", "luftqualitaet_schlecht", "luftqualitaet_sehr_schlecht", "luftqualitaet_sehr_schlecht_typisch"} or caution == "air_quality":
        outside = (' ' + message(lang, 'room_perspective_reason_outdoor_air_is_polluted_right_now'))
    elif caution == "weather_forecast":
        forecast = _short_term_weather_sentence(
            a, lang, expected_change="worsening"
        )
        outside = f" {forecast}" if forecast else (' ' + message(lang, 'room_perspective_reason_less_favorable_weather_is_expected_shortly'))
    elif mode in {"regen", "regen_bald"} or caution == "rain":
        if mode == "regen_bald":
            outside = (' ' + message(lang, 'room_perspective_reason_rain_is_expected_shortly_so_an_open_window'))
        else:
            outside = (' ' + message(lang, 'room_perspective_reason_it_is_raining_outside_right_now_so_an'))
    elif mode == "nina_vorsicht" or caution == "air_warning":
        outside = (' ' + message(lang, 'room_perspective_reason_a_current_outdoor_air_advisory_argues_against_unnecessary'))
    elif mode == "wetter_vorsicht" or caution == "weather":
        weather_key = str(a.get("weather_reason_key") or "")
        weather_texts = {
            "weather_thunderstorm_caution": (' ' + message(lang, 'room_perspective_reason_the_current_thunderstorm_conditions_argue_against_an_open')),
            "weather_thunderstorm_danger": (' ' + message(lang, 'room_perspective_reason_there_is_a_thunderstorm_outside_right_now_so')),
            "weather_heavy_rain_current": (' ' + message(lang, 'room_perspective_reason_it_is_raining_heavily_outside_so_an_open')),
            "weather_wind_caution": (' ' + message(lang, 'room_perspective_reason_strong_wind_makes_an_open_window_unfavorable_right')),
            "weather_hail_caution": (' ' + message(lang, 'room_perspective_reason_the_current_hail_conditions_argue_against_an_open')),
        }
        outside = weather_texts.get(weather_key, (' ' + message(lang, 'room_perspective_reason_current_weather_conditions_are_unfavorable_for_ventilation')))
    elif caution == "outdoor_co2":
        outside = (' ' + message(lang, 'room_perspective_reason_the_measured_outdoor_co2_level_is_unfavorable_by'))
    elif caution == "combined":
        outside = (' ' + message(lang, 'room_perspective_reason_outdoor_temperature_and_humidity_are_both_clearly_unfavorable'))
    elif ventilation_color == "green" and level > 0 and room_color != "green":
        outside = (' ' + message(lang, 'room_perspective_reason_outdoor_conditions_are_currently_suitable_enough_for_that'))

    if mode in {"wetter_vorsicht", "regen", "regen_bald"} or caution in {
        "weather",
        "rain",
    }:
        improvement = _short_term_weather_sentence(
            a, lang, expected_change="improving"
        )
        if improvement:
            outside += f" {improvement}"

    if a.get("co2_high_load") and need in {"co2_elevated", "co2_high", "co2_critical"}:
        inside += (' ' + message(lang, 'room_perspective_reason_co2_has_risen_quickly_again_several_times_after'))

    return inside + outside

def reason_text(
    key: str,
    args: dict[str, Any] | None,
    language: str | None,
    temperature_unit: str = "°C",
) -> str:
    """Render one natural recommendation reason from semantic engine data."""
    lang = normalize_language(language)
    a = args or {}
    t = lambda value: _temperature(value, lang, temperature_unit)
    n = lambda value, digits=1: _number(value, lang, digits)
    m = lambda value, unit, digits=1: _measurement(n(value, digits), unit)

    if key == "confirming":
        field = a.get("field")
        value = a.get("value")
        label = {
            "co2": "co2_in", "outdoor_co2": "co2_out",
            "indoor_temp": "temp_in", "outdoor_temp": "temp_out",
            "indoor_humidity": "humidity_in", "outdoor_humidity": "humidity_out",
            "surface_temp": "surface_temp", "wind_speed_kmh": "wind_out",
            "wind_gust_kmh": "gust_out",
        }.get(field)
        suffix = message(lang, "reason_confirming")
        if not label:
            return message(lang, "ui_metric_air_quality") + " · " + suffix
        text = message(lang, "ui_history_metric_" + label)
        if isinstance(value, (int,float)):
            if field.endswith("_temp"):
                reading = t(value)
            elif field.endswith("co2"):
                reading = m(value, "ppm", 0)
            else:
                reading = m(value, "%" if field.endswith("_humidity") else "km/h")
            text += " " + reading
        return text + ". " + suffix

    if key == "hourly_reason":
        from .reason_rotation import ORDER
        category, variant = a.get("category"), a.get("variant")
        if category == "inside_co2" and variant == "critical":
            return message(lang, "hourly_critical_co2")
        if category in ORDER:
            if variant == "changed":
                label = {
                    "inside_co2": "ui_history_metric_co2_in", "inside_air": "ui_metric_air_quality",
                    "surface": "ui_history_metric_surface_humidity", "temperature": "ui_history_metric_temp_in",
                    "humidity": "ui_history_metric_humidity_in", "dry": "ui_history_metric_humidity_in",
                    "pm2_5": "ui_history_metric_pm25_out", "pm10": "ui_history_metric_pm10_out",
                    "o3": "ui_history_metric_o3_out", "no2": "ui_history_metric_no2_out",
                    "outside_air": "ui_metric_air_quality", "outside_co2": "ui_history_metric_co2_out",
                    "outside_temperature": "ui_history_metric_temp_out",
                    "outside_humidity": "ui_history_metric_absolute_out",
                }[category]
                return message(lang, label) + " · " + message(lang, "hourly_changed")
            return message(lang, "hourly_" + category)
        if variant in ("routine", "opportunity", "useful", "closed", "finish", "watch"):
            return message(lang, "hourly_" + variant)
        return message(lang, "hourly_neutral")

    if key == "room_perspective":
        return _room_perspective_reason(a, lang, temperature_unit)

    if key == "humidity_observe_close":
        # Keep the unresolved indoor fact visible, even though the recommended
        # WINDOW action is now green/close. Preserve the actual outside reason.
        lead = (message(lang, 'reason_indoor_humidity_is_still_elevated_at', humidity=m(a.get('humidity'), '%', 1)) + ' ')
        closing_key = str(a.get("closing_reason_key") or "")
        if closing_key in {"", "humidity_observe_close", "room_perspective"}:
            return lead + message(lang, 'reason_further_window_airing_is_not_recommended_right_now')
        closing_args = a.get("closing_reason_args")
        return lead + reason_text(
            closing_key, closing_args if isinstance(closing_args, dict) else {},
            lang, temperature_unit,
        )


    if key == "humidity_add_moisture":
        return message(lang, 'reason_indoor_humidity_is_low_at', humidity=m(a.get('humidity'), '%', 0))

    if key == "humidity_dry_wait":
        return message(lang, 'reason_indoor_air_is_too_dry_but_airing_would')

    if key == "humidity_exhausted":
        return message(lang, 'reason_indoor_humidity_is_still_at', humidity=m(a.get('humidity'), '%', 1))

    if key == "humidity_stalled":
        humidity = m(a.get("humidity"), "%", 1)
        window_open = bool(a.get("window_open"))
        return ((message(lang, 'reason_indoor_humidity_is_still_at_2_start', humidity=humidity) + ' ') + (message(lang, 'reason_indoor_humidity_is_still_at_2_end_when') if window_open else message(lang, 'reason_indoor_humidity_is_still_at_2_end_otherwise')))

    if key == "humidity_opportunity":
        return message(lang, 'reason_outdoor_air_is_drier_now_airing_could_help')

    if key in {"indoor_air_ventilate", "indoor_air_tradeoff", "indoor_air_wait"}:
        pollutant = _pollutant_label(a.get("pollutant"), lang)
        value = a.get("value")
        unit = str(a.get("unit") or "")
        if value is not None:
            value_text = (
                _measurement(_number(value, lang, 1), unit)
                if unit
                else _number(value, lang, 1)
            )
        else:
            value_text = ""
        if key == "indoor_air_ventilate":
            return message(lang, 'reason_indoor_air_is_elevated_for', pollutant=pollutant, value=' (' + value_text + ')' if value_text else '')
        if key == "indoor_air_wait":
            return message(lang, 'reason_indoor_2', pollutant=pollutant)
        return message(lang, 'reason_indoor', pollutant=pollutant)

    if key == "co2_minimum_airing":
        ppm = m(a.get("co2"), "ppm", 0) if a.get("co2") is not None else None
        cautious = bool(a.get("cautious"))
        value = ((' ' + message(lang, 'co2_minimum_airing_value', ppm=ppm)) if ppm else '')
        target = ((' ' + message(lang, 'co2_minimum_airing_target', ppm=m(a.get('co2_target'), 'ppm', 0))) if a.get('co2_target') is not None else '')
        tail = ((' ' + message(lang, 'co2_minimum_airing_tail')) if cautious else '')
        return (((message(lang, 'co2_minimum_airing_summary_start_start_start') + value) + target) + tail)

    if key == "continue_airing":
        return _continue_reason(a, lang, temperature_unit)

    if key in {"air_quality_moderate", "air_quality_poor", "air_quality_very_poor"}:
        return _air_quality_reason(key, a, lang)

    if key == "window_state_unknown":
        return message(lang, 'reason_the_configured_window_contact_is_not_reporting_a')

    if key == "co2_measurement_timeout":
        target_raw = a.get("co2_target")
        target = (
            _measurement(_number(target_raw, lang, 0), "ppm")
            if target_raw is not None
            else None
        )
        return (((message(lang, 'reason_the_active_co2_session_is_no_longer_held_start_start') + ' ') + ((message(lang, 'reason_the_active_co2_session_is_no_longer_held_start_end_when', target=target) + ' ') if target else (message(lang, 'reason_the_active_co2_session_is_no_longer_held_start_end_otherwise') + ' '))) + message(lang, 'reason_the_active_co2_session_is_no_longer_held_end'))

    if key in {"co2_tradeoff", "comfort_tradeoff"}:
        return _tradeoff_reason(key, a, lang, temperature_unit)

    if key == "co2_measurement_unknown_close":
        target_raw = a.get("co2_target")
        target = (
            _measurement(_number(target_raw, lang, 0), "ppm")
            if target_raw is not None
            else None
        )
        target_text = ((' ' + message(lang, 'co2_measurement_unknown_close_target_text', target=target)) if target is not None else (' ' + message(lang, 'co2_measurement_unknown_close_target_text_fallback')))
        return ((message(lang, 'co2_measurement_unknown_close_summary_start_start') + target_text) + (' ' + message(lang, 'co2_measurement_unknown_close_summary_end')))

    if key == "co2_ventilate_tradeoff":
        ppm = m(a.get("co2"), "ppm", 0)
        caution = str(a.get("caution") or "conditions")
        detail = {
            "humidity": message(lang, 'reason_outdoor_air_is_a_little_more_humid'),
            "temperature": message(lang, 'reason_the_outdoor_temperature_is_unfavorable_right_now'),
        }.get(caution, message(lang, 'reason_outdoor_conditions_are_unfavorable_right_now'))
        return message(lang, 'reason_co2_is_at', ppm=ppm, detail=detail)

    if key == "outdoor_co2_worse":
        indoor = m(a.get("co2"), "ppm", 0)
        outdoor = m(a.get("outdoor_co2"), "ppm", 0)
        return message(lang, 'reason_indoor_co2_is', indoor=indoor, outdoor=outdoor)

    if key == "outside_strongly_unhelpful":
        return message(lang, 'reason_the_room_is_already_in_a_good_range', ta=t(a.get('ta')))

    if key == "surface_moisture_persistent_ventilate":
        surface = m(a.get("surface_humidity"), "%", 0)
        return message(lang, 'reason_the_monitored_surface_is_at_about', surface=surface)

    if key == "surface_moisture_ventilate":
        return message(lang, 'reason_the_current_moisture_situation_benefits_from_the_drier')

    if key == "surface_moisture_wait":
        persistent = bool(a.get("persistent"))
        if persistent:
            return message(lang, 'reason_the_monitored_surface_has_remained_critically_humid_for')
        return message(lang, 'reason_opening_the_windows_would_not_improve_the_current')

    if key == "surface_moisture_neutral":
        return message(lang, 'reason_indoor_and_outdoor_air_are_nearly_balanced_for')

    if key == "humidity_wait":
        diff = a.get("diff")
        try:
            wetter = float(diff) < -0.5
        except (TypeError, ValueError):
            wetter = False
        if wetter:
            amount = m(abs(float(diff)), "g/m³", 1)
            return message(lang, 'reason_indoor_humidity_is_elevated_but_the_outdoor_air_2', amount=amount)
        return message(lang, 'reason_indoor_humidity_is_elevated_but_the_outdoor_air')

    if key == "humidity_neutral":
        return message(lang, 'reason_indoor_relative_humidity_is', humidity=m(a.get('humidity'), '%', 0))

    if key in {"official_wind_lock", "official_wind_prelock"}:
        speed = str(a.get("gust_text") or m(a.get("gust_kmh"), "km/h", 0)).replace("[", "").replace("]", "")
        if key == "official_wind_prelock":
            return message(lang, 'reason_officially_forecast_severe_gusts', speed=speed)
        return message(lang, 'reason_an_official_warning_forecasts_severe_gusts', speed=speed)

    if key in {"weather_wind_caution", "weather_wind_danger"}:
        speed = a.get("speed_kmh")
        speed_text = f" ({m(speed, 'km/h', 0)})" if speed is not None else ""
        danger = key.endswith("danger")
        if danger:
            return message(lang, 'reason_wind_or_gusts_are_very_strong_right_now', speed_text=speed_text)
        return message(lang, 'reason_it_is_noticeably_windy', speed_text=speed_text)

    if key == "rain_soon" and a.get("minutes") is not None:
        minutes = max(0, round(float(a.get("minutes"))))
        return message(lang, 'reason_precipitation_is_expected_in_about', minutes=minutes)

    if key == "weather_forecast_worsening":
        forecast = _short_term_weather_sentence(
            a, lang, expected_change="worsening"
        )
        if forecast:
            return message(lang, 'reason_if_ventilation_is_not_urgent_it_is_better', forecast=forecast)

    if key == 'co2_critical_rain':
        text = message(lang, 'reason_co2_critical_rain', ppm=m(a.get('co2'), 'ppm', 0))
    elif key == 'co2_critical':
        text = message(lang, 'reason_co2_critical', ppm=m(a.get('co2'), 'ppm', 0))
    elif key == 'co2_ventilate':
        text = message(lang, 'reason_co2_ventilate', ppm=m(a.get('co2'), 'ppm', 0))
    elif key == 'co2_wait':
        text = message(lang, 'reason_co2_wait', ppm=m(a.get('co2'), 'ppm', 0))
    elif key == 'co2_high_load_observe':
        text = message(lang, 'reason_co2_high_load_observe', ppm=m(a.get('co2'), 'ppm', 0))
    elif key == 'mold_prevention':
        text = message(lang, 'reason_mold_prevention', surface_humidity=m(a.get('surface_humidity'), '%', 0))
    elif key == 'mold_wait':
        text = message(lang, 'reason_mold_wait', surface_humidity=m(a.get('surface_humidity'), '%', 0))
    elif key == 'humidity_ventilate':
        text = message(lang, 'reason_humidity_ventilate', humidity=m(a.get('humidity'), '%', 0), diff=m(a.get('diff'), 'g/m³'))
    elif key == 'cooling':
        text = message(lang, 'reason_cooling', ti=t(a.get('ti')), target=t(a.get('target')), ta=t(a.get('ta')))
    elif key == 'warming':
        text = message(lang, 'reason_warming', ti=t(a.get('ti')), target=t(a.get('target')))
    elif key == 'routine_ventilate':
        text = message(lang, 'reason_routine_ventilate', hours=n(a.get('hours'), 1))
    elif key == 'routine_wait':
        text = message(lang, 'reason_routine_wait', hours=n(a.get('hours'), 1))
    elif key == 'outside_too_hot':
        text = message(lang, 'reason_outside_too_hot', ti=t(a.get('ti')), ta=t(a.get('ta')))
    elif key == 'outside_too_cold':
        text = message(lang, 'reason_outside_too_cold', ti=t(a.get('ti')), ta=t(a.get('ta')))
    elif key == 'outside_more_humid':
        text = message(lang, 'reason_outside_more_humid', amount=m(a.get('amount'), 'g/m³'))
    else:
        text = message(lang, f"reason_{key}", fallback=key)
    if a.get("co2_high_load") and key in {
        "co2_critical",
        "co2_ventilate",
        "co2_tradeoff",
        "co2_ventilate_tradeoff",
    }:
        text += (' ' + message(lang, 'reason_co2_has_risen_quickly_again_several_times_after'))
    if key.startswith("weather_") or key in {"rain_now"}:
        improvement = _short_term_weather_sentence(
            a, lang, expected_change="improving"
        )
        if improvement:
            text = f"{text} {improvement}"
    return text



def _clock(value: Any, lang: str, display_zone: tzinfo | None = None) -> str:
    from datetime import datetime
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return "?"
    if not isinstance(value, datetime):
        return "?"
    if display_zone is not None and value.tzinfo is not None and value.utcoffset() is not None:
        value = value.astimezone(display_zone)
    if (profile := display_formats.get()) and profile[2] == "12":
        return message(lang, "clock_12", hour=value.hour % 12 or 12, minute=f"{value.minute:02d}",
                       period=message(lang, "clock_am" if value.hour < 12 else "clock_pm"))
    return value.strftime("%H:%M")



def night_args_with_requested_end(
    a: dict[str, Any], *, zone: tzinfo | None = None
) -> dict[str, Any]:
    """Attach the source night's exact end instant without resolving a zone.

    Local sensor properties use HA's already-loaded zone. A remote legacy
    payload must receive its asynchronously resolved source zone instead.
    """
    from .night import _local_wall_time

    if "requested_night_end_time" in a:
        return dict(a)
    prepared = dict(a)
    prepared["requested_night_end_time"] = None
    try:
        start = datetime.fromisoformat(str(a["start_time"]))
        parts = str(a["requested_night_end"]).split(":")
        h, m = int(parts[0]), int(parts[1])
        zone = zone if zone is not None else dt_util.get_default_time_zone()
        if zone is None or start.tzinfo is None:
            return prepared
        local = start.astimezone(zone)
        if not (0 <= h < 24 and 0 <= m < 60):
            return prepared
        requested = _local_wall_time(local, h * 60 + m, end_bound=True)
        if requested.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
            requested = _local_wall_time(local + timedelta(days=1), h * 60 + m, end_bound=True)
        prepared["requested_night_end_time"] = requested.isoformat()
    except (KeyError, IndexError, ValueError, TypeError, OverflowError):
        pass
    return prepared


async def async_prepare_night_args(a: dict[str, Any]) -> dict[str, Any]:
    """Preserve source semantics; asynchronously support older remote peers."""
    if not a.get("requested_night_end") or "requested_night_end_time" in a:
        return a
    zone = dt_util.get_default_time_zone()
    name = a.get("local_timezone")
    if name is not None and name != getattr(zone, "key", None):
        try:
            zone = await dt_util.async_get_time_zone(name) if isinstance(name, str) else None
        except (OSError, TypeError, ValueError):
            zone = None
    if zone is None:
        # An unknown source zone cannot justify an overnight recommendation.
        return {**a, "requested_night_end_time": None}
    return night_args_with_requested_end(a, zone=zone)


def _night_covers_requested_end(a: dict[str, Any]) -> bool:
    """Only say 'overnight' if the forecast window reaches the user's end.

    Time-zone-aware ISO datetimes are supplied by night.py; compare instants,
    not just displayed clock values (which would fail over midnight).
    """
    raw_end = a.get("requested_night_end")
    if not isinstance(raw_end, str) or not raw_end:
        return False
    try:
        start = datetime.fromisoformat(str(a["start_time"]))
        finish = datetime.fromisoformat(str(a["end_time"]))
        if start.tzinfo is None or finish.tzinfo is None:
            return False
        # New exports carry the absolute end from the source HA, including its
        # DST offset. Synchronous local callers without this metadata use only
        # HA's default zone; no client zone name is resolved on the event loop.
        prepared = a if "requested_night_end_time" in a else night_args_with_requested_end(a)
        requested = datetime.fromisoformat(str(prepared["requested_night_end_time"]))
        if requested.tzinfo is None or requested.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
            return False
        return finish.astimezone(timezone.utc) >= requested.astimezone(timezone.utc) - timedelta(minutes=10)
    except (KeyError, ValueError, TypeError, OverflowError):
        return False


def _simple_night_text(
    key: str, a: dict[str, Any], lang: str, display_zone: tzinfo | None = None
) -> str | None:
    """Sleep-aware copy; no alarm to open/close a window while asleep.

    The live card keeps responsibility for current, safety-relevant advice.
    Nothing in this function changes the night planner's decisions.
    """
    if not a.get("requested_night_end"):
        return None  # Old callers without the new metadata keep old behavior.
    end = _clock(a.get("end_time"), lang, display_zone)
    covers_night = _night_covers_requested_end(a)
    current_allowed = bool(a.get("live_open_now"))
    co2_soon = False
    try:
        co2_soon = 0 < float(a.get("co2_minutes_to_2000")) <= 45
    except (TypeError, ValueError):
        pass
    note = (' ' + message(lang, 'simple_night_co2_is_rising_fast_check_the_current_advice')) if co2_soon and current_allowed else ""
    if key == "night_now" and covers_night:
        return message(lang, 'simple_night_leaving_the_window_open_overnight_may_work_until', end=end) + note
    if key in {"night_now", "night_later", "night_now_conditional", "night_later_conditional", "night_short_only"}:
        if key == "night_now" or key == "night_short_only":
            return message(lang, 'simple_night_do_not_leave_the_window_open_overnight_if') + note
        return message(lang, 'simple_night_conditions_are_not_suitable_all_night_if_you') + note
    if key == "night_not_recommended":
        direction = str(a.get("temperature_limit_direction") or "")
        if direction == "cold":
            return message(lang, 'simple_night_don_t_leave_the_window_open_overnight_it') + note
        if direction == "warm":
            return message(lang, 'simple_night_don_t_leave_the_window_open_overnight_it_2') + note
        return message(lang, 'simple_night_leaving_a_window_open_overnight_won_t_help') + note
    if key == "night_blocked":
        return message(lang, 'simple_night_keep_the_windows_closed_because_of_the_current')
    if key == "night_air_too_bad":
        return message(lang, 'simple_night_avoid_leaving_the_window_open_overnight_outdoor_air')
    return None


def night_advice_text(
    key: str | None,
    args: dict[str, Any] | None,
    language: str | None,
    temperature_unit: str = "°C",
    *,
    display_zone: tzinfo | None = None,
) -> str:
    """Render a short, natural night strategy rather than a technical forecast."""
    if not key:
        return ""
    lang = normalize_language(language)
    a = args or {}
    if key == "night_optional_end":
        return message(lang, "night_optional_end", end=_clock(a.get("end_time"), lang, display_zone))
    if key == "night_current_storm":
        return message(lang, "reason_weather_thunderstorm_danger")
    if key == "night_current_wind":
        return message(lang, "room_perspective_reason_strong_wind_makes_an_open_window_unfavorable_right")
    if key == "night_current_warm":
        return message(lang, "simple_night_don_t_leave_the_window_open_overnight_it_2")
    if key == "night_blocked" and a.get("forecast_max_wind_level") == 2 and not a.get("weather_hard_lock"):
        return message(lang, "night_forecast_wind")
    simpler = _simple_night_text(key, a, lang, display_zone)
    if simpler is not None:
        return simpler
    start = _clock(a.get("start_time"), lang, display_zone)
    end = _clock(a.get("end_time"), lang, display_zone)
    thermal = bool(a.get("thermal_need"))
    humidity = bool(a.get("humidity_need"))
    current_drier = bool(
        a.get("current_humidity_advantage", a.get("humidity_advantage", False))
    )
    forecast_drier = bool(
        a.get("forecast_humidity_advantage", a.get("humidity_advantage", False))
    )
    current_cooler = bool(a.get("current_thermal_advantage", thermal))
    forecast_cooler = bool(a.get("forecast_thermal_advantage", thermal))
    t = lambda value: _temperature(value, lang, temperature_unit)

    def _change(*, current: bool) -> str:
        cooler = current_cooler if current else forecast_cooler
        drier = current_drier if current else forecast_drier
        if cooler and drier:
            return message(lang, 'change_cooler_and_drier')
        if cooler:
            return message(lang, 'change_cooler')
        if drier:
            return message(lang, 'change_drier')
        return message(lang, 'change_better')

    def _drawback_details(scope: str = "both") -> list[str]:
        details: list[str] = []
        include_current = scope in {"current", "both"}
        include_forecast = scope in {"forecast", "both"}
        rain = (include_current and a.get("current_rain_risk", a.get("rain_risk"))) or (
            include_forecast and a.get("forecast_rain_risk", a.get("rain_risk"))
        )
        if rain:
            details.append(message(lang, 'drawback_details_rain_is_possible'))
        humidity_bad = (include_current and a.get("current_humidity_disadvantage")) or (
            include_forecast and a.get("forecast_humidity_disadvantage")
        )
        if humidity_bad:
            details.append(message(lang, 'drawback_details_outdoor_air_is_more_humid'))
        thermal_bad = (include_current and a.get("current_thermal_disadvantage")) or (
            include_forecast and a.get("forecast_thermal_disadvantage")
        )
        if thermal_bad:
            details.append(message(lang, 'drawback_details_outdoor_air_worsens_the_temperature'))
        if a.get("weather_caution"):
            details.append(message(lang, 'drawback_details_a_weather_advisory_is_active'))
        if a.get("air_warning"):
            details.append(message(lang, 'drawback_details_an_outdoor_air_advisory_is_active'))
        wind_level = 0
        if include_current:
            current_wind = a.get("current_wind_level")
            # Backward-compatible fallback for older/localization-only payloads
            # where max_wind_level represented the current drawback. Do not use
            # it when an explicit forecast wind level is present, because that
            # would blur current and future conditions again.
            if current_wind is None and "forecast_max_wind_level" not in a:
                current_wind = a.get("max_wind_level")
            wind_level = max(wind_level, int(current_wind or 0))
        if include_forecast:
            wind_level = max(
                wind_level,
                int(a.get("forecast_max_wind_level", a.get("max_wind_level")) or 0),
            )
        if wind_level == 1:
            details.append(message(lang, 'drawback_details_strong_wind'))
        if str(a.get("air_quality")) in {"moderate", "poor", "very_poor"}:
            details.append(message(lang, 'drawback_details_outdoor_air_is_polluted'))
        if a.get("outdoor_co2_disadvantage"):
            details.append(message(lang, 'drawback_details_outdoor_co2_is_higher_than_indoors'))
        if include_current and a.get("live_restrictive"):
            details.append(message(lang, 'drawback_details_the_main_advisor_currently_recommends_against_opening'))
        return details


    if key == "night_now":
        change = _change(current=True)
        return message(lang, 'night_advice_ventilate_tonight_it_is_already', change=change, end=end)

    if key == "night_later":
        change = _change(current=False)
        if a.get("live_open_now"):
            return message(lang, 'night_advice_the_longer_night_airing_window_is_expected_between', start=start, end=end)
        return message(lang, 'night_advice_air_later_between_around', start=start, end=end, change=change)

    if key in {"night_now_conditional", "night_later_conditional"}:
        details = _drawback_details(
            "forecast" if key == "night_later_conditional" else "both"
        )
        detail = ", ".join(details) or message(lang, 'night_advice_there_are_a_few_drawbacks')
        if key == "night_later_conditional":
            change = _change(current=False)
            live_note = ""
            if a.get("live_open_now"):
                live_note = (' ' + message(lang, 'night_advice_still_follow_the_main_card_s_current_ventilation'))
            return message(lang, 'night_advice_longer_ventilation_may_make_sense_later_between_around', start=start, end=end, change=change, detail=detail, live_note=live_note)
        return message(lang, 'night_advice_ventilation_tonight_may_make_sense_but_there_are', detail=detail)

    if key == "night_short_only":
        direction = str(a.get("temperature_limit_direction") or "")
        limit = _clock(a.get("limit_time"), lang, display_zone)
        has_limit = limit != "?"
        if direction == "cold":
            suffix = ((' ' + message(lang, 'night_advice_the_outdoor_air_is_too_cold_or_the_when', limit=limit)) if has_limit else (' ' + message(lang, 'night_advice_the_outdoor_air_is_too_cold_or_the_otherwise')))
        elif direction == "warm":
            suffix = ((' ' + message(lang, 'night_advice_the_outdoor_air_is_too_warm_or_the_when', limit=limit)) if has_limit else (' ' + message(lang, 'night_advice_the_outdoor_air_is_too_warm_or_the_otherwise')))
        else:
            suffix = (' ' + message(lang, 'night_advice_however_the_forecast_does_not_confirm_a_sufficiently'))

        current_thermal = bool(a.get("current_thermal_advantage"))
        current_drying = bool(a.get("current_humidity_advantage", a.get("humidity_advantage", False)))
        if current_thermal and current_drying:
            lead = message(lang, 'night_advice_a_short_airing_now_can_cool_and_dry')
        elif current_thermal:
            lead = message(lang, 'night_advice_a_short_airing_now_can_cool_the_room')
        elif current_drying:
            lead = message(lang, 'night_advice_a_short_airing_now_can_help_dry_the')
        else:
            lead = message(lang, 'night_advice_a_short_airing_now_can_make_sense')

        details = _drawback_details("current")
        caveat = ""
        if details:
            caveat = (' ' + message(lang, 'night_advice_also_keep_in_mind', value=', '.join(details)))
        return f"{lead}{suffix}{caveat}"

    if key == "night_not_recommended":
        has_helpful = bool(a.get("has_helpful_forecast"))
        direction = str(a.get("temperature_limit_direction") or "")
        if a.get("live_open_now"):
            return message(lang, 'night_advice_there_is_no_reliable_long_night_airing_window')
        if has_helpful and direction == "cold":
            return message(lang, 'night_advice_no_long_night_airing_tonight_the_outdoor_air')
        if has_helpful and direction == "warm":
            return message(lang, 'night_advice_no_long_night_airing_tonight_the_outdoor_air_2')
        if a.get("no_contiguous_window"):
            if thermal and humidity:
                return message(lang, 'night_advice_there_is_no_sufficiently_long_continuous_night_window')
            return message(lang, 'night_advice_there_are_some_helpful_periods_but_no_sufficiently')
        if thermal and humidity:
            return message(lang, 'night_advice_long_night_airing_is_unlikely_to_help_much_2')
        if thermal:
            return message(lang, 'night_advice_long_night_airing_is_unlikely_to_help_much_3', indoor_temp=t(a.get('indoor_temp')))
        return message(lang, 'night_advice_long_night_airing_is_unlikely_to_help_much')

    if key == "night_blocked":
        return message(lang, 'night_advice_better_avoid_long_airing_tonight_wind_weather_or')
    if key == "night_air_too_bad":
        return message(lang, 'night_advice_better_avoid_long_airing_tonight_outdoor_air_is')
    return ""
