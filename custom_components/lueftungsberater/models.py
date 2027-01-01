"""Pure data models for the ventilation engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


NinaStatus = Literal["none", "caution", "danger", "clear"]


@dataclass(slots=True)
class RoomInput:
    indoor_temp: float
    indoor_humidity: float
    outdoor_temp: float
    outdoor_humidity: float
    target_temp: float = 21.0
    co2: float | None = None
    outdoor_co2: float | None = None
    window_open: bool = False
    # Keep the pure-engine default compatible with historical callers/tests.
    # Runtime passes the actual room capability explicitly.
    has_window_contacts: bool = True
    window_data_status: str = "not_configured"
    open_minutes: float | None = None
    current_airing_qualified: bool = False
    hours_since_airing: float | None = None
    routine_suppressed: bool = False
    rain_now: bool = False
    rain_soon: bool = False
    rain_minutes_until: float | None = None
    weather_caution: bool = False
    weather_danger: bool = False
    # Strongly adverse outside weather can discourage opening without being an
    # absolute safety lock. Only weather_hard_lock may force both cards locked.
    weather_hard_lock: bool = False
    weather_reason_key: str | None = None
    weather_reason_args: dict[str, Any] = field(default_factory=dict)
    weather_original_reason: str | None = None
    short_term_weather_change: str | None = None
    short_term_weather_kind: str | None = None
    short_term_weather_minutes: float | None = None
    short_term_weather_condition: str | None = None
    nina_status: NinaStatus = "none"
    nina_reason_key: str | None = None
    nina_reason_args: dict[str, Any] = field(default_factory=dict)
    nina_original_reason: str | None = None
    surface_temp: float | None = None
    mold_current_critical_minutes: float | None = None
    mold_critical_minutes_24h: float | None = None
    mold_persistent: bool = False
    air_quality: str = "unknown"
    air_quality_pollutant: str | None = None
    air_quality_value: float | None = None
    air_quality_unit: str | None = None
    air_quality_measurement_type: str = "unknown"
    air_quality_baseline_value: float | None = None
    air_quality_typical: bool | None = None
    air_quality_unusual: bool = False
    air_quality_trend: str = "unknown"
    air_quality_history_samples: int = 0
    indoor_air_quality: str = "unknown"
    indoor_air_quality_pollutant: str | None = None
    indoor_air_quality_value: float | None = None
    indoor_air_quality_unit: str | None = None
    indoor_air_quality_measurement_type: str = "unknown"
    indoor_air_quality_baseline_value: float | None = None
    indoor_air_quality_typical: bool | None = None
    indoor_air_quality_unusual: bool = False
    indoor_air_quality_trend: str = "unknown"
    indoor_air_quality_history_samples: int = 0
    outdoor_air_quality_values: dict[str, float] = field(default_factory=dict)
    previous_mode: str | None = None
    previous_need: str | None = None
    co2_pending_hold: bool = False
    co2_airing_active: bool = False
    # Frozen at session start. A strong 1400+/critical CO₂-origin must remain
    # visible for the whole airing session even after the live value falls into
    # the ordinary elevated band; a mild voluntary session must stay calm.
    co2_session_strong_origin: bool = False
    co2_finish_ready: bool = False
    co2_finish_target: float | None = None
    co2_near_target: float | None = None
    co2_rearm_threshold: float | None = None
    co2_minimum_airing_active: bool = False
    co2_minimum_airing_cautious: bool = False
    co2_measurement_timed_out: bool = False
    # Reason-specific humidity memory is owned by the coordinator. The pure
    # engine only consumes these flags so an already-treated moisture problem
    # cannot immediately re-trigger from tiny 59–61 % oscillations.
    humidity_session_active: bool = False
    humidity_session_exhausted: bool = False
    humidity_disarmed: bool = False
    humidity_optional_opportunity: bool = False
    humidity_peak_recovery: bool = False
    # Effectiveness sessions can retire temperature/particle reasons for the
    # current attempt when an open window no longer produces measurable change.
    temperature_session_exhausted: bool = False
    particulate_session_exhausted: bool = False
    # Measured indoor pollutants own a short independent aftercare state. It
    # only suppresses a lingering moderate value after a successful airing;
    # poor/very-poor or a renewed rising trend remains immediately actionable.
    indoor_air_disarmed: bool = False
    # Repeated fast CO2 rebound marks a temporary high-load/occupancy context.
    # In that state the advisor keeps >2000 ppm fully urgent, but handles the
    # ordinary 1400-1800 ppm return more calmly and can re-escalate early from
    # the measured rise rate when 2000 ppm is approaching quickly.
    co2_high_load: bool = False
    co2_trend_ppm_per_min: float | None = None
    co2_minutes_to_2000: float | None = None
    # Separate from raw air quality and from a running airing session.
    co2_high_band: bool | None = None


@dataclass(slots=True)
class VentilationResult:
    color: str
    mode: str
    recommendation_key: str
    reason_key: str
    reason_args: dict[str, Any]
    duration_key: str
    duration_args: dict[str, Any]
    original_reason: str | None
    indoor_absolute_humidity: float | None
    outdoor_absolute_humidity: float | None
    absolute_humidity_difference: float | None
    co2_status: str
    co2_session_target: float | None = None
    co2_session_need: str | None = None
    room_status_color: str = "green"
    room_recommendation_key: str = "room_good"
    room_reason_key: str = "room_perspective"
    room_reason_args: dict[str, Any] = field(default_factory=dict)
    primary_need: str = "none"
    decision_need: str = "none"
    safety_lock: bool = False
    surface_relative_humidity: float | None = None
    mold_risk: bool = False
    mold_persistent: bool = False
    mold_current_critical_minutes: float | None = None
    mold_critical_minutes_24h: float | None = None
    air_quality: str = "unknown"
    air_quality_pollutant: str | None = None
    air_quality_value: float | None = None
    air_quality_unit: str | None = None
    air_quality_measurement_type: str = "unknown"
    outdoor_co2: float | None = None
    co2_difference: float | None = None
    air_quality_baseline_value: float | None = None
    air_quality_typical: bool | None = None
    air_quality_unusual: bool = False
    air_quality_trend: str = "unknown"
    air_quality_history_samples: int = 0
    # All currently active indoor reasons before merge/tie-break selection.
    # Coordinator-owned per-reason session memory uses this so a stronger CO2
    # or pollutant reason cannot accidentally make an independent humidity
    # session look completed.
    active_reasons: tuple[str, ...] = ()
    # Only the existing candidate actions are eligible to explain opening.
    helpful_needs: tuple[str, ...] = ()
