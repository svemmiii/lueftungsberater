"""Optional Home Assistant notifications for Lüftungsassistent."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.components.notify import DATA_COMPONENT as NOTIFY_COMPONENT
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .language_packs import async_prepare_language, async_profile_language, message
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


def _target_members(hass, target, *, unresolved=None):
    """Expand registered groups once per member, including nested groups."""
    registry = er.async_get(hass)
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
            if unresolved is not None and (not state or state.state == "unavailable" or members != []):
                unresolved.add(entity_id)
            continue
        yield entity_id


async def _target_languages(hass: HomeAssistant, target: str) -> dict[str, list[str]]:
    """Resolve the current language of each notification recipient."""
    system = hass.config.language
    registry = er.async_get(hass)
    recipients = {}
    user_languages = {}
    for entity_id in _target_members(hass, target):
        row = registry.async_get(entity_id)
        language = system
        if row and row.platform == "mobile_app" and row.config_entry_id:
            device_entry = hass.config_entries.async_get_entry(row.config_entry_id)
            user_id = device_entry.data.get("user_id") if device_entry and device_entry.domain == "mobile_app" else None
            if isinstance(user_id, str) and user_id:
                if user_id not in user_languages:
                    user_languages[user_id] = await async_profile_language(hass, user_id)
                language = user_languages[user_id]
        code = await async_prepare_language(hass, language)
        recipients.setdefault(code, []).append(entity_id)
    if len(recipients) == 1 and not _entity_dispatch(hass, target):
        return {next(iter(recipients)): [target]}
    return recipients


def _entity_dispatch(hass, target):
    """Native notify entities need individual success and retry tracking."""
    state = hass.states.get(target) if hasattr(hass, "states") else None
    return NOTIFY_COMPONENT in hass.data or bool(state and "supported_features" in state.attributes)


async def _dispatch(batches, send, *, active=None, parallel=True):
    """Bound native calls without queuing a whole group behind one device."""
    pending = iter(batches)

    async def worker():
        success = True
        for batch in pending:
            try:
                async with asyncio.timeout(15):
                    if not await send(*batch):
                        success = False
            except Exception:
                success = False
        return success

    workers = min(8 if parallel else 1, len(batches))
    tasks = [asyncio.create_task(worker()) for _ in range(workers)]
    if active is not None:
        active.extend(tasks)
    results = await asyncio.gather(*tasks, return_exceptions=True)
    return all(result is True for result in results)


async def async_send_test(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Only acknowledge HA service execution. Never update notification memory."""
    target = entry.data.get(CONF_NOTIFY_TARGET)
    if not isinstance(target, str) or not target.startswith("notify.") or target == "notify.all":
        return False
    state = hass.states.get(target)
    if state is None or state.state == "unavailable":
        return False
    try:
        async with asyncio.timeout(15):
            recipients = await _target_languages(hass, target)
            native = _entity_dispatch(hass, target)
            batches = [
                (language, batch)
                for language, entities in recipients.items()
                for batch in ([[e] for e in entities] if native else [entities])
            ]
            accepted = False

            async def send(language, batch):
                nonlocal accepted
                if entry.data.get(CONF_NOTIFY_TARGET) != target:
                    return False
                if native:
                    live = hass.states.get(batch[0])
                    if not live or live.state == "unavailable" or batch[0] not in _target_members(hass, target):
                        return True
                await hass.services.async_call(
                    "notify", "send_message",
                    {"title": message(language, "notify_test_title"),
                     "message": message(language, "notify_test_body")},
                    target={"entity_id": batch[0] if len(batch) == 1 else batch}, blocking=True,
                )
                accepted = True
                return True

            return await _dispatch(batches, send) and accepted
    except Exception:  # Provider failures may include private URLs or tokens.
        return False


def _still_current(hass, entry, room, snapshot):
    from .coordinator import get_room_coordinator
    coordinator = get_room_coordinator(hass, entry, room)
    return coordinator is None or coordinator.data is snapshot


def _same_event(previous, latest, trigger):
    """Match the meaning of an in-flight message, not object identity."""
    if latest is None or latest.result is None or previous.result is None:
        return False
    if trigger == NOTIFY_TRIGGER_AIRING_RECOMMENDED:
        return latest.result.recommendation_key == "open_now" and not latest.result.safety_lock
    if trigger == NOTIFY_TRIGGER_AIRING_FINISHED:
        return latest.result.mode == "lueftung_fertig" and not latest.result.safety_lock
    if trigger == NOTIFY_TRIGGER_ALL_CLEAR:
        return (
            latest.warnings.warning_notice_kind == "all_clear"
            and previous.warnings.warning_ids == latest.warnings.warning_ids
            and not latest.result.safety_lock
            and not any(x.get("relevant") for x in latest.warnings.warning_notices)
        )
    return (
        previous.result.safety_lock == latest.result.safety_lock
        and previous.result.mode == latest.result.mode
        and _assistant_warning_fingerprint(previous, trigger)
        == _assistant_warning_fingerprint(latest, trigger)
    )


def _applies_to_windows(trigger, opened, closed, locked):
    if trigger in (
        NOTIFY_TRIGGER_AIR_DANGER, NOTIFY_TRIGGER_AIR_CAUTION,
        NOTIFY_TRIGGER_WEATHER_DANGER, NOTIFY_TRIGGER_WEATHER_CAUTION,
    ):
        return bool(opened)
    if trigger == NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED:
        return closed
    if trigger == "official_warning_unknown":
        return not opened and not closed
    if trigger in (NOTIFY_TRIGGER_ALL_CLEAR, NOTIFY_TRIGGER_AIRING_RECOMMENDED):
        return not locked
    return True


def _cancel_outdated(hass, entry, subentry, snapshot, store):
    """Retire obsolete work before it can delay a newer warning."""
    if not _still_current(hass, entry, subentry, snapshot):
        return
    assistant = store.get(f"assistant:{entry.entry_id}", {}).get("inflight")
    room_key = f"room:{entry.entry_id}:{subentry.subentry_id}"
    if snapshot.result is None:
        pending = store.get(room_key, {}).get("inflight")
        if pending and pending[1] == NOTIFY_TRIGGER_AIRING_RECOMMENDED:
            for task in pending[2]:
                if not task.done():
                    task.cancel()
        return
    if not assistant and not snapshot.result.safety_lock and not store.get(room_key, {}).get("inflight"):
        return
    windows = _room_window_state(hass, entry, subentry, snapshot)
    locked = windows[2]
    if assistant:
        earlier, trigger, tasks = assistant
        if not _applies_to_windows(trigger, *windows) or (
            earlier is not None and not _same_event(earlier, snapshot, trigger)
            and (snapshot.result.safety_lock or not locked)
            # Opaque services acknowledge the current warning as a batch.
            # Keep its receipt for the subsequent all-clear.
            and (locked or trigger == NOTIFY_TRIGGER_ALL_CLEAR
                 or _entity_dispatch(hass, entry.data.get(CONF_NOTIFY_TARGET)))
        ):
            for task in tasks:
                if not task.done():
                    task.cancel()
    room_ids = (subentry.subentry_id,)
    if locked:
        room_ids = getattr(entry, "subentries", room_ids)
    for sid in room_ids:
        pending = store.get(f"room:{entry.entry_id}:{sid}", {}).get("inflight")
        if not pending:
            continue
        earlier, trigger, tasks = pending
        if (trigger == NOTIFY_TRIGGER_AIRING_RECOMMENDED and locked) or (
            sid == subentry.subentry_id and not _same_event(earlier, snapshot, trigger)
        ):
            for task in tasks:
                if not task.done():
                    task.cancel()


async def _async_send(
    hass: HomeAssistant,
    entry: ConfigEntry,
    subentry: ConfigSubentry,
    trigger: str,
    *,
    display_name: str | None = None,
    snapshot: RoomSnapshot | None = None,
    delivery: dict | None = None,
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
    failed = False
    if delivery is None:
        delivery = {}
    delivered = delivery.setdefault("delivered", set())
    interim = trigger == "official_warning_unknown" and delivery.get("open_phase")
    receipts = delivery.setdefault("interim_delivered", set()) if interim else delivered
    if not interim and delivery.pop("interim_failed", False):
        delivery.pop("retry_at", None)
    if delivery.get("retry_at", 0) > asyncio.get_running_loop().time():
        return False
    if snapshot is not None and snapshot.warnings.official_close_instruction and snapshot.result.safety_lock:
        delivery.setdefault("warned", set())
    warned = delivery.get("warned")
    # Keep a delivery to an opaque service valid if it later resolves by language.
    registry = er.async_get(hass) if hasattr(hass, "states") else None

    def identity(entity):
        row = registry.async_get(entity) if registry else None
        return ("registry", row.id) if row else ("service", entity)

    service_warned = bool(warned and ("service", target) in warned and (not registry or not registry.async_get(target)))
    unresolved = set()
    group = registry.async_get(target) if registry else None
    is_group = bool(group and group.platform == "group")
    if is_group and not recipients:
        return False
    native = _entity_dispatch(hass, target)
    batches = []
    for language, entities in recipients.items():
        members = list(_target_members(hass, target, unresolved=unresolved)) if is_group else entities
        if is_group and entities != [target]:
            members = [entity for entity in members if entity in entities]
        addresses = {entity: identity(entity) for entity in members}
        if native:
            batches.extend((language, [entity], {entity: uid}) for entity, uid in addresses.items())
        else:
            batches.append((language, entities, addresses))

    obsolete = False

    async def send(language, entities, addresses):
        nonlocal snapshot, failed, obsolete
        current = set(_target_members(hass, target, unresolved=unresolved)) if is_group else addresses
        eligible = []
        for entity, recipient in addresses.items():
            if entity not in current or recipient in delivered or recipient in receipts or (
                trigger == NOTIFY_TRIGGER_ALL_CLEAR and warned is not None
                and not service_warned and recipient not in warned
            ):
                continue
            if registry:
                state = hass.states.get(entity)
                if identity(entity) != recipient or (state and state.state == "unavailable") or (
                    not state and (native or recipient[0] == "registry")
                ):
                    unresolved.add(entity)
                    continue
            eligible.append(entity)
        if not eligible:
            return True
        if len(eligible) != len(addresses) or unresolved:
            entities = eligible
        try:
            # Profile lookup and preceding recipient groups can both yield.
            # Never deliver stale advice after a more recent room update.
            if snapshot is not None:
                from .coordinator import get_room_coordinator
                room = get_room_coordinator(hass, entry, subentry)
                if room is not None and room.data is not snapshot:
                    # For an equivalent update continue this locked delivery
                    # from the next language. A new hazard invalidates it.
                    if not _same_event(snapshot, room.data, trigger):
                        obsolete = True
                        return False
                    snapshot = room.data
                if not _applies_to_windows(
                    trigger, *_room_window_state(hass, entry, subentry, snapshot)
                ) or entry.data.get(CONF_NOTIFY_TARGET) != target:
                    obsolete = True
                    return False
            title, body = _message(language, display_name or subentry.title, trigger)
            await hass.services.async_call(
                "notify", "send_message", {"message": body, "title": title},
                target={"entity_id": entities[0] if len(entities) == 1 else entities},
                blocking=True,
            )
            receipts.update(addresses[entity] for entity in eligible)
            if snapshot is not None and snapshot.warnings.official_close_instruction and snapshot.result.safety_lock:
                delivery.setdefault("warned", set()).update(addresses[entity] for entity in eligible)
            return True
        except Exception:
            failed = True
            _LOGGER.debug("Notification delivery failed for %s", language)
            return False

    active = []
    delivery["inflight"] = (snapshot, trigger, active)
    try:
        complete = await _dispatch(batches, send, active=active, parallel=native)
        if obsolete or any(task.cancelled() for task in active):
            return False
        if not complete:
            failed = True
    finally:
        delivery.pop("inflight", None)
    if failed:
        delivery["retry_at"] = asyncio.get_running_loop().time() + 30
        if interim:
            delivery["interim_failed"] = True
    return complete and not failed and not unresolved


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
        # An empty warning feed does not change a station's ongoing hazard.
        has_warning = warnings.warning_ids or warnings.weather_reason_key or warnings.official_close_instruction
        return (
            trigger,
            "weather_warning",
            warnings.provider_domain if has_warning else None,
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
) -> tuple[list[str], bool, bool]:
    """Return titles of currently open rooms in one local assistant."""
    # Lazy import avoids notifications.py <-> coordinator.py import recursion.
    from .coordinator import get_room_coordinator

    open_rooms: list[str] = []
    confirmed = True
    monitored = False
    locked = False
    for candidate in entry.subentries.values():
        if candidate.subentry_type != SUBENTRY_TYPE_ROOM:
            continue
        if candidate.subentry_id == current_subentry.subentry_id:
            snapshot = current_snapshot
        else:
            coordinator = get_room_coordinator(hass, entry, candidate)
            snapshot = coordinator.data if coordinator is not None else None
        if snapshot is None:
            confirmed = False
            continue
        values = snapshot.values
        locked |= bool(snapshot.result and snapshot.result.safety_lock)
        if values.get("window_open") is True and values.get("window_data_status") == "current":
            open_rooms.append(candidate.title)
        monitored |= bool(values.get("has_window_contacts"))
        if values.get("window_data_status") != "current" or values.get("window_open") is not False:
            confirmed = False
    return open_rooms, confirmed and monitored, locked


def clear_room_notification_state(
    hass: HomeAssistant, entry_id: str, subentry_id: str
) -> None:
    """Forget transient room-level notification state."""
    domain_data = hass.data.get(DOMAIN, {})
    store = domain_data.get(DATA_NOTIFICATION_STATE, {})
    room_key = f"room:{entry_id}:{subentry_id}"
    store.pop(room_key, None)
    if pending := store.get(f"pending:{entry_id}"):
        pending.discard(subentry_id)
    locks = domain_data.get(DATA_NOTIFICATION_LOCKS, {})
    locks.pop(room_key, None)
    # Also clean the old pre-v0.7.1 key shape after an in-place update.
    store.pop(f"{entry_id}:{subentry_id}", None)


def clear_assistant_notification_state(hass: HomeAssistant, entry_id: str) -> None:
    """Forget assistant-level warning state and its transient lock."""
    domain_data = hass.data.get(DOMAIN, {})
    store = domain_data.get(DATA_NOTIFICATION_STATE, {})
    store.pop(f"assistant:{entry_id}", None)
    store.pop(f"pending:{entry_id}", None)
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
    domain_data = hass.data.setdefault(DOMAIN, {})
    store = domain_data.setdefault(DATA_NOTIFICATION_STATE, {})
    _cancel_outdated(hass, entry, subentry, snapshot, store)
    if result is None:
        return
    locks = domain_data.setdefault(DATA_NOTIFICATION_LOCKS, {})
    lock = locks.setdefault(entry.entry_id, asyncio.Lock())

    async with lock:
        if not _still_current(hass, entry, subentry, snapshot):
            return
        key = f"assistant:{entry.entry_id}"
        stored = store.get(key)
        state: dict[str, Any] = dict(stored) if isinstance(stored, dict) else {}
        initialized = bool(state.get("initialized"))

        open_rooms, confirmed_closed, locked = _room_window_state(hass, entry, subentry, snapshot)
        any_window_open = bool(open_rooms)
        mode = result.mode
        hazard_trigger = _trigger_for_mode(mode or "")
        all_clear = (not locked and snapshot.warnings.warning_notice_kind == "all_clear"
            and not any(notice.get("relevant") for notice in getattr(snapshot.warnings, "warning_notices", [])))
        official_active = bool(snapshot.warnings.official_close_instruction and result.safety_lock)

        # Track whether this assistant actually carried the official warning so
        # an all-clear is not emitted for an unrelated/stale notice.
        previously_official = bool(state.get("official_warning_seen"))
        if official_active:
            identity = _assistant_warning_fingerprint(snapshot, NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED)
            if identity != state.get("official_identity"):
                state["official_identity"] = identity
                state.pop("warned", None)
                state.pop("closed_official_fingerprint", None)
            state["official_warning_seen"] = True
            state.pop("all_clear_sent", None)
        store[key] = state

        def progress(event):
            if state.get("event") != event:
                state["event"] = event
                state.pop("interim_delivered", None)
                state.pop("interim_failed", None)
                state["delivered"] = set()
                state.pop("retry_at", None)
            return state

        # One warning per assistant. While any room remains open, additional
        # rooms do not create duplicate messages. Once every room is closed, a
        # later reopening may warn again during the same ongoing hazard.
        hazard_active = (
            any_window_open
            and hazard_trigger is not None
            and hazard_trigger in enabled
        )
        if hazard_active:
            state["open_phase"] = True
            state.setdefault("warning_rooms", set()).add(subentry.subentry_id)
            fingerprint = _assistant_warning_fingerprint(snapshot, hazard_trigger)
            if state.get("hazard_fingerprint") != fingerprint:
                if not await _async_send(
                    hass,
                    entry,
                    subentry,
                    hazard_trigger,
                    display_name=entry.title, snapshot=snapshot, delivery=progress(fingerprint),
                ):
                    return
            state["hazard_fingerprint"] = fingerprint
            if official_active:
                state["closed_official_fingerprint"] = _assistant_warning_fingerprint(
                    snapshot, NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED
                )
        elif confirmed_closed or hazard_trigger is None:
            rooms = state.get("warning_rooms", set())
            rooms.discard(subentry.subentry_id)
            if (confirmed_closed or not locked or not rooms) and state.pop("open_phase", False):
                state.pop("warning_rooms", None)
                state.pop("hazard_fingerprint", None)
                state.pop("event", None)
                state.pop("delivered", None)
                state.pop("retry_at", None)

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
                if not state.get("open_phase"):
                    progress(closed_fp)["delivered"].update(state.get("warned", ()))
                if not await _async_send(
                    hass,
                    entry,
                    subentry,
                    NOTIFY_TRIGGER_OFFICIAL_WARNING_CLOSED if confirmed_closed else "official_warning_unknown",
                    display_name=entry.title, snapshot=snapshot,
                    delivery=state if (
                        state.get("open_phase") and state.get("event", ())[1:] == closed_fp[1:]
                    ) else progress(closed_fp),
                ):
                    return
                state["closed_official_fingerprint"] = closed_fp
        elif not official_active and not locked:
            state.pop("closed_official_fingerprint", None)

        # Entwarnung is an assistant/source event and is therefore also emitted
        # only once, regardless of the number of rooms configured below it.
        if (
            (initialized or state.get("warned"))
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
                display_name=entry.title, snapshot=snapshot, delivery=progress(("clear",)),
            ):
                return
            state["all_clear_sent"] = True
            state.pop("warned", None)
        elif not all_clear:
            state.pop("all_clear_sent", None)
            # The first room may already have the new weather data while
            # the other rooms are still processing the same all-clear.
            if not official_active and snapshot.warnings.warning_notice_kind != "all_clear":
                state.pop("official_warning_seen", None)
                state.pop("warned", None)
                if not hazard_active:
                    state.pop("event", None)
                    state.pop("official_identity", None)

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

    await _room_transition(hass, entry, subentry, snapshot)
    store = hass.data.get(DOMAIN, {}).get(DATA_NOTIFICATION_STATE, {})
    waiting = store.get(f"pending:{entry.entry_id}")
    if not waiting or _room_window_state(hass, entry, subentry, snapshot)[2]:
        return
    # The last room to process a shared clear can now deliver earlier
    # rooms' transitions. Per-room locks serialize any concurrent replay.
    from .coordinator import get_room_coordinator
    for sid in tuple(waiting):
        candidate = entry.subentries.get(sid)
        room = get_room_coordinator(hass, entry, candidate) if candidate else None
        if room is not None and room.data is not None:
            await _room_transition(hass, entry, candidate, room.data)
        else:
            waiting.discard(sid)


async def _room_transition(hass, entry, subentry, snapshot):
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
        if not _still_current(hass, entry, subentry, snapshot):
            return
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
                if (transition_trigger == NOTIFY_TRIGGER_AIRING_RECOMMENDED
                        and _room_window_state(hass, entry, subentry, snapshot)[2]):
                    store.setdefault(f"pending:{entry.entry_id}", set()).add(subentry.subentry_id)
                    return
                if state.get("event") != transition_trigger:
                    state["event"] = transition_trigger
                    state["delivered"] = set()
                    state.pop("retry_at", None)
                store[key] = state
                if not await _async_send(hass, entry, subentry, transition_trigger, snapshot=snapshot, delivery=state):
                    return

        waiting = store.get(f"pending:{entry.entry_id}")
        if waiting:
            waiting.discard(subentry.subentry_id)
        state["initialized"] = True
        state.pop("event", None)
        state.pop("delivered", None)
        state["mode"] = mode
        state["recommendation_key"] = recommendation_key
        store[key] = state
