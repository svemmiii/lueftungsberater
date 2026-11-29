"""Optional Home Assistant notifications for Lüftungsassistent."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .language_packs import async_prepare_language, message
from .const import (
    CONF_NOTIFY_TARGET,
    CONF_NOTIFY_TRIGGERS,
    CONF_ROOM_NOTIFY_TRIGGERS,
    DATA_NOTIFICATION_STATE,
    DATA_NOTIFICATION_LOCKS,
    DEFAULT_NOTIFY_TRIGGERS,
    DEFAULT_ROOM_NOTIFY_TRIGGERS,
    DOMAIN,
    NOTIFY_TRIGGER_AIRING_FINISHED,
    NOTIFY_TRIGGER_AIRING_RECOMMENDED,
    NOTIFY_TRIGGER_AIR_CAUTION,
    NOTIFY_TRIGGER_AIR_DANGER,
    NOTIFY_TRIGGER_WEATHER_CAUTION,
    NOTIFY_TRIGGER_WEATHER_DANGER,
    NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED,
    NOTIFY_TRIGGER_ALL_CLEAR,
    SUBENTRY_TYPE_ROOM,
)
from .runtime import RoomSnapshot

_LOGGER = logging.getLogger(__name__)


def _trigger_for_mode(mode: str) -> str | None:
    if mode in {"nina_aussenluftgefahr", "luftqualitaet_sehr_schlecht"}:
        return NOTIFY_TRIGGER_AIR_DANGER
    if mode in {
        "nina_vorsicht",
        "luftqualitaet_maessig",
        "luftqualitaet_schlecht",
        "luftqualitaet_sehr_schlecht_typisch",
    }:
        return NOTIFY_TRIGGER_AIR_CAUTION
    if mode in {"wettergefahr", "wetter_stark_nachteilig"}:
        return NOTIFY_TRIGGER_WEATHER_DANGER
    if mode == "wetter_vorsicht":
        return NOTIFY_TRIGGER_WEATHER_CAUTION
    return None


def _transition_trigger(
    previous_mode: str | None,
    previous_recommendation: str | None,
    mode: str | None,
    recommendation: str | None,
) -> str | None:
    if recommendation == "open_now" and previous_recommendation != "open_now":
        return NOTIFY_TRIGGER_AIRING_RECOMMENDED
    if mode == "lueftung_fertig" and previous_mode != "lueftung_fertig":
        return NOTIFY_TRIGGER_AIRING_FINISHED
    return None


def _message(language: str | None, room: str, trigger: str) -> tuple[str, str]:
    return (message(language, "notify_title", room=room),
            message(language, f"notify_{trigger}", room=room))


async def _target_languages(hass: HomeAssistant, target: str) -> dict[str, list[str]]:
    """Resolve only official mobile-app ownership and notify-group membership."""
    from homeassistant.components.frontend.storage import async_user_store

    system = hass.config.language
    registry = er.async_get(hass)
    recipients = {}
    user_languages = {}
    pending = [target]
    visited = set()
    while pending:
        entity_id = pending.pop()
        if entity_id in visited:
            continue
        visited.add(entity_id)
        row = registry.async_get(entity_id)
        if row and row.platform == "group":
            state = hass.states.get(entity_id)
            members = state.attributes.get("entity_id") if state else None
            if isinstance(members, (list, tuple)) and members and all(
                isinstance(member, str) and member.startswith("notify.") for member in members
            ):
                pending.extend(reversed(members))
                continue
        language = system
        if row and row.platform == "mobile_app" and row.config_entry_id:
            device_entry = hass.config_entries.async_get_entry(row.config_entry_id)
            user_id = device_entry.data.get("user_id") if device_entry and device_entry.domain == "mobile_app" else None
            if isinstance(user_id, str) and user_id:
                if user_id not in user_languages:
                    store = await async_user_store(hass, user_id)
                    prefs = store.data.get("language")
                    user_languages[user_id] = prefs.get("language") if isinstance(prefs, dict) else None
                language = user_languages[user_id] or system
        code = await async_prepare_language(hass, language)
        recipients.setdefault(code, []).append(entity_id)
    if len(recipients) == 1:
        return {next(iter(recipients)): [target]}
    return recipients or {await async_prepare_language(hass, system): [target]}


async def _async_send(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
    trigger: str,
    *,
    display_name: str | None = None,
) -> bool:
    """Send through Home Assistant's notify entity action."""
    target = entry.data.get(CONF_NOTIFY_TARGET)
    if not isinstance(target, str) or not target:
        return False

    try:
        recipients = await _target_languages(hass, target)
    except Exception:  # A missing frontend profile must not suppress a notification.
        _LOGGER.debug("Unable to resolve notify profile for %s", target, exc_info=True)
        recipients = {await async_prepare_language(hass, hass.config.language): [target]}
    try:
        for language, entities in recipients.items():
            title, body = _message(language, display_name or subentry.title, trigger)
            await hass.services.async_call(
                "notify", "send_message", {"message": body, "title": title},
                target={"entity_id": entities[0] if len(entities) == 1 else entities},
                blocking=True,
            )
        return True
    except Exception:  # noqa: BLE001 - a notification target must not break advice
        _LOGGER.exception("Unable to send Lüftungsassistent notification to %s", target)
        return False


def _assistant_warning_fingerprint(
    snapshot: RoomSnapshot,
    trigger: str | None,
) -> tuple[Any, ...]:
    """Build a stable, source-specific warning identity.

    Only data belonging to the source that currently owns the engine mode is
    included. This prevents an unrelated air-quality change from making an
    unchanged NINA warning look new (and vice versa). Raw values and mutable
    human-readable warning text remain intentionally excluded.
    """
    warnings = snapshot.warnings
    weather = snapshot.weather
    result = snapshot.result
    mode = result.mode if result is not None else ""

    if mode.startswith("nina_"):
        return (
            trigger,
            "official_warning",
            warnings.provider_domain,
            tuple(sorted(str(item) for item in warnings.warning_ids)),
            warnings.nina_status,
            warnings.nina_reason_key,
            bool(warnings.official_close_instruction),
        )

    if mode.startswith("luftqualitaet_"):
        return (
            trigger,
            "air_quality",
            weather.air_quality_index,
            weather.air_quality_pollutant,
        )

    if mode in {"wettergefahr", "wetter_stark_nachteilig", "wetter_vorsicht"}:
        return (
            trigger,
            "weather_warning",
            warnings.provider_domain,
            tuple(sorted(str(item) for item in warnings.warning_ids)),
            warnings.weather_reason_key,
            bool(warnings.official_close_instruction),
        )

    # Defensive fallback for a future warning mode: keep the identity semantic
    # and stable, but never mix unrelated live air-quality data into it.
    return (
        trigger,
        "warning",
        mode,
        warnings.provider_domain,
        tuple(sorted(str(item) for item in warnings.warning_ids)),
        warnings.nina_status,
        warnings.nina_reason_key,
        warnings.weather_reason_key,
        bool(warnings.official_close_instruction),
    )


def _room_window_state(
    hass: HomeAssistant,
    entry: ConfigEntry,
    current_subentry: ConfigSubentry,
    current_snapshot: RoomSnapshot,
) -> list[str]:
    """Return titles of currently open rooms in one local assistant."""
    # Lazy import avoids notifications.py <-> coordinator.py import recursion.
    from .coordinator import get_room_coordinator

    open_rooms: list[str] = []
    for candidate in entry.subentries.values():
        if candidate.subentry_type != SUBENTRY_TYPE_ROOM:
            continue
        if candidate.subentry_id == current_subentry.subentry_id:
            snapshot = current_snapshot
        else:
            coordinator = get_room_coordinator(hass, entry, candidate)
            snapshot = coordinator.data if coordinator is not None else None
        if snapshot is not None and snapshot.values.get("window_open") is True:
            open_rooms.append(candidate.title)
    return open_rooms


def clear_room_notification_state(
    hass: HomeAssistant, entry_id: str, subentry_id: str
) -> None:
    """Forget transient room-level notification state."""
    domain_data = hass.data.get(DOMAIN, {})
    store = domain_data.get(DATA_NOTIFICATION_STATE, {})
    room_key = f"room:{entry_id}:{subentry_id}"
    store.pop(room_key, None)
    locks = domain_data.get(DATA_NOTIFICATION_LOCKS, {})
    locks.pop(room_key, None)
    # Also clean the old pre-v0.7.1 key shape after an in-place update.
    store.pop(f"{entry_id}:{subentry_id}", None)


def clear_assistant_notification_state(hass: HomeAssistant, entry_id: str) -> None:
    """Forget assistant-level warning state and its transient lock."""
    domain_data = hass.data.get(DOMAIN, {})
    store = domain_data.get(DATA_NOTIFICATION_STATE, {})
    store.pop(f"assistant:{entry_id}", None)
    locks = domain_data.get(DATA_NOTIFICATION_LOCKS, {})
    locks.pop(entry_id, None)


async def _async_handle_assistant_warning_notification(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
    snapshot: RoomSnapshot,
    enabled: set[str],
) -> None:
    """Handle hazard/all-clear notifications once per assistant, not per room."""
    result = snapshot.result
    if result is None:
        return

    domain_data = hass.data.setdefault(DOMAIN, {})
    store = domain_data.setdefault(DATA_NOTIFICATION_STATE, {})
    locks = domain_data.setdefault(DATA_NOTIFICATION_LOCKS, {})
    lock = locks.setdefault(entry.entry_id, asyncio.Lock())

    async with lock:
        key = f"assistant:{entry.entry_id}"
        stored = store.get(key)
        state: dict[str, Any] = dict(stored) if isinstance(stored, dict) else {}
        initialized = bool(state.get("initialized"))

        open_rooms = _room_window_state(hass, entry, subentry, snapshot)
        any_window_open = bool(open_rooms)
        mode = result.mode
        hazard_trigger = _trigger_for_mode(mode or "")
        all_clear = (snapshot.warnings.warning_notice_kind == "all_clear"
            and not any(notice.get("relevant") for notice in getattr(snapshot.warnings, "warning_notices", [])))
        official_active = bool(snapshot.warnings.official_close_instruction and result.safety_lock)

        # Track whether this assistant actually carried the official warning so
        # an all-clear is not emitted for an unrelated/stale notice.
        previously_official = bool(state.get("official_warning_seen"))
        if official_active:
            state["official_warning_seen"] = True

        # One warning per assistant. While any room remains open, additional
        # rooms do not create duplicate messages. Once every room is closed, a
        # later reopening may warn again during the same ongoing hazard.
        hazard_active = (
            any_window_open
            and hazard_trigger is not None
            and hazard_trigger in enabled
        )
        if hazard_active:
            fingerprint = _assistant_warning_fingerprint(snapshot, hazard_trigger)
            if state.get("hazard_fingerprint") != fingerprint:
                if not await _async_send(
                    hass,
                    entry,
                    subentry,
                    hazard_trigger,
                    display_name=entry.title,
                ):
                    return
            state["hazard_fingerprint"] = fingerprint
            if official_active:
                state["closed_official_fingerprint"] = _assistant_warning_fingerprint(
                    snapshot, NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED
                )
        else:
            # The fingerprint belongs to one *continuous* hazard episode, not
            # to the text forever. As soon as the relevant hazard is gone,
            # clear it even if a window remains open so a later recurrence can
            # notify again.
            state.pop("hazard_fingerprint", None)

        # Optional awareness message while everything is already closed. Send
        # this once per official warning, not once per room.
        if (
            official_active
            and not any_window_open
            and NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED in enabled
        ):
            closed_fp = _assistant_warning_fingerprint(
                snapshot, NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED
            )
            if state.get("closed_official_fingerprint") != closed_fp:
                if not await _async_send(
                    hass,
                    entry,
                    subentry,
                    NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED,
                    display_name=entry.title,
                ):
                    return
                state["closed_official_fingerprint"] = closed_fp
        elif not official_active and not all_clear:
            state.pop("closed_official_fingerprint", None)

        # Entwarnung is an assistant/source event and is therefore also emitted
        # only once, regardless of the number of rooms configured below it.
        if (
            initialized
            and all_clear
            and NOTIFY_TRIGGER_ALL_CLEAR in enabled
            and previously_official
            and not state.get("all_clear_sent")
        ):
            if not await _async_send(
                hass,
                entry,
                subentry,
                NOTIFY_TRIGGER_ALL_CLEAR,
                display_name=entry.title,
            ):
                return
            state["all_clear_sent"] = True
        elif not all_clear:
            state.pop("all_clear_sent", None)
            if not official_active:
                state.pop("official_warning_seen", None)

        state["initialized"] = True
        store[key] = state


async def async_handle_room_notification(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
    snapshot: RoomSnapshot,
) -> None:
    """Send selected notifications without warning duplication across rooms."""
    target = entry.data.get(CONF_NOTIFY_TARGET)
    if not isinstance(target, str) or not target:
        return

    configured = entry.data.get(CONF_NOTIFY_TRIGGERS, DEFAULT_NOTIFY_TRIGGERS)
    if isinstance(configured, str):
        configured = [configured]
    enabled = {str(item) for item in (configured or [])}

    await _async_handle_assistant_warning_notification(
        hass, entry, subentry, snapshot, enabled
    )

    room_configured = subentry.data.get(
        CONF_ROOM_NOTIFY_TRIGGERS, DEFAULT_ROOM_NOTIFY_TRIGGERS
    )
    if isinstance(room_configured, str):
        room_configured = [room_configured]
    room_enabled = {str(item) for item in (room_configured or [])}

    # Ordinary ventilation transitions are explicitly opt-in per room.
    result = snapshot.result
    mode = result.mode if result is not None else None
    recommendation_key = result.recommendation_key if result is not None else None
    key = f"room:{entry.entry_id}:{subentry.subentry_id}"
    domain_data = hass.data.setdefault(DOMAIN, {})
    store = domain_data.setdefault(DATA_NOTIFICATION_STATE, {})
    locks = domain_data.setdefault(DATA_NOTIFICATION_LOCKS, {})
    lock = locks.setdefault(key, asyncio.Lock())

    # Snapshots can be published by several event sources almost at once. Keep
    # the edge-trigger state serial so two tasks cannot both observe the same
    # previous state and emit the same room transition twice.
    async with lock:
        stored = store.get(key)
        state: dict[str, Any] = dict(stored) if isinstance(stored, dict) else {}
        initialized = bool(state.get("initialized"))

        if initialized and result is not None:
            transition_trigger = _transition_trigger(
                state.get("mode"),
                state.get("recommendation_key"),
                mode,
                recommendation_key,
            )
            if transition_trigger is not None and transition_trigger in room_enabled:
                if not await _async_send(hass, entry, subentry, transition_trigger):
                    return

        state["initialized"] = True
        state["mode"] = mode
        state["recommendation_key"] = recommendation_key
        store[key] = state
