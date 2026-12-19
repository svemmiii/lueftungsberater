"""Internal airing-session tracking for rooms with window contacts."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .time_utils import clamp_not_future

from .const import (
    CONF_WINDOWS,
    DATA_TRACKERS,
    DOMAIN,
    MIN_CONFIRMED_AIRING,
    STORAGE_VERSION,
    WINDOW_UNKNOWN_GRACE,
)

_LOGGER = logging.getLogger(__name__)

_UNKNOWN = {"unknown", "unavailable", "none", ""}


def contact_value(entity_id: str, state: Any, previous: bool | None = None) -> bool | None:
    """Read one explicit contact. Never infer motion from availability alone."""
    value = getattr(state, "state", None)
    if not entity_id.startswith("cover."):
        return {"on": True, "off": False}.get(value)
    if value not in ("open", "closed", "opening", "closing"):
        return None
    position = getattr(state, "attributes", {}).get("current_position")
    valid = type(position) in (float, int) and 0 <= position <= 100
    if value in ("opening", "closing"):
        return position > 0 if valid else previous
    opened = value == "open"
    if valid and opened != (position > 0):
        return None
    return opened


def tracker_signal(entry_id: str, subentry_id: str) -> str:
    return f"{DOMAIN}_{entry_id}_{subentry_id}_airing_update"


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt_util.parse_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.UTC)
    return parsed


class RoomAiringTracker:
    """Track real airing sessions while doing no idle minute polling."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry) -> None:
        self.hass = hass
        self.entry = entry
        self.subentry = subentry
        self._configured_windows = tuple(subentry.data.get(CONF_WINDOWS, []) or [])
        self.windows = self._configured_windows
        self._window_aliases: dict[str, str] = {}
        self._cover_states: dict[str, bool] = {}
        self._cover_gaps: dict[str, datetime] = {}
        self._unverified: set[str] = set()
        self._unobserved = timedelta(0)
        self._open_members: set[str] = set()
        # The state machine can already contain the *next* change when HA
        # delivers this event. Only advance one member of this snapshot per edge.
        self._contacts: dict[str, Any] = {}
        self._last_event_at: datetime | None = None
        self._window_identities: dict[str, tuple[Any, ...]] = {}
        self.open_since: datetime | None = None
        self.resumed_from: datetime | None = None
        self.minimum_reached_at: datetime | None = None
        # Fallback routine anchor for a session that was definitely long enough
        # but whose real closing time could not be observed (for example after
        # an extended unknown/unavailable contact outage).  This must never be
        # exposed as last_confirmed_airing because it is not a close timestamp.
        self.last_qualified_airing_seen_at: datetime | None = None
        self.last_confirmed_airing: datetime | None = None
        self.last_successful_airing: datetime | None = None
        self.session_successful = False
        self.last_session_duration_minutes: float | None = None
        self.last_session_was_aborted: bool | None = None
        self.last_session_closed_at: datetime | None = None
        self.tracking_started_at: datetime | None = None
        self._unsub_state = None
        self._unsub_registry = None
        self._unsub_tick = None
        self._unsub_fallback = None
        self._unsub_minimum = None
        self._unsub_unknown_grace = None
        self._unknown_since: datetime | None = None
        self._active = False
        self._store_readonly = False
        self._save_tasks: set[asyncio.Task[Any]] = set()
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.airing.{entry.entry_id}.{subentry.subentry_id}"
        )

    def _create_background_task(self, target, name: str):
        # Home Assistant 2026.6+ provides lifecycle-bound task creation on
        # ConfigEntry. The integration's declared minimum already guarantees
        # this API, so do not fall back to hass.async_create_task (which could
        # outlive entry unload).
        return self.entry.async_create_background_task(self.hass, target, name)

    def _queue_save(self) -> None:
        if getattr(self, "_store_readonly", False):
            return
        task = self._create_background_task(
            self._async_save(),
            f"Lüftungsassistent airing save {self.subentry.subentry_id}",
        )
        if isinstance(task, asyncio.Task):
            self._save_tasks.add(task)
            task.add_done_callback(self._save_tasks.discard)

    async def _drain_save_tasks(self) -> None:
        tasks = tuple(self._save_tasks)
        if not tasks:
            return
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._save_tasks.clear()

    def _subscribe_window_states(self) -> None:
        if self._unsub_state:
            self._unsub_state()
            self._unsub_state = None
        if self.windows:
            self._unsub_state = async_track_state_change_event(
                self.hass, self.windows, self._async_window_changed
            )

    @staticmethod
    def _registry_identity(entry: Any) -> tuple[Any, ...] | None:
        if entry is None:
            return None
        entity_id = getattr(entry, "entity_id", None)
        domain = getattr(entry, "domain", None)
        if domain is None and isinstance(entity_id, str) and "." in entity_id:
            domain = entity_id.split(".", 1)[0]
        return (
            domain,
            getattr(entry, "platform", None),
            getattr(entry, "unique_id", None),
            getattr(entry, "device_id", None),
            getattr(entry, "original_name", None),
            getattr(entry, "original_device_class", None),
        )

    @staticmethod
    def _identity_match_rank(previous: tuple[Any, ...], candidate: tuple[Any, ...]) -> int:
        """Return 2 for exact registry identity, 1 for a safe device fallback.

        Home Assistant identifies registry entities by entity domain + integration
        platform + unique_id.  The fallback is intentionally stricter than a
        name-only comparison and is only used when a recreated integration
        changed the unique_id while still pointing at the same device.
        """
        if len(previous) != 6 or len(candidate) != 6:
            return 0
        prev_domain, prev_platform, prev_unique, prev_device, prev_name, prev_class = previous
        new_domain, new_platform, new_unique, new_device, new_name, new_class = candidate
        if not prev_domain or prev_domain != new_domain:
            return 0
        if not prev_platform or prev_platform != new_platform:
            return 0
        if prev_unique is not None and prev_unique == new_unique:
            return 2
        if prev_domain == "cover":
            # Never adopt a similar shade based on its name or device.
            return 0
        if (
            prev_device is not None
            and prev_device == new_device
            and prev_name is not None
            and prev_name == new_name
            and prev_class == new_class
        ):
            return 1
        return 0

    def _restore_window_identities(self, stored: dict[str, Any]) -> None:
        raw_identities = stored.get("window_identities")
        if not isinstance(raw_identities, dict):
            return
        for configured in self._configured_windows:
            raw_identity = raw_identities.get(configured)
            if not isinstance(raw_identity, (list, tuple)) or len(raw_identity) != 6:
                continue
            if any(value is not None and not isinstance(value, str) for value in raw_identity):
                continue
            self._window_identities[configured] = tuple(raw_identity)

    def _refresh_window_identities(self) -> None:
        registry = er.async_get(self.hass)
        self._unverified = set()
        for configured, resolved in zip(self._configured_windows, self.windows, strict=False):
            identity = self._registry_identity(registry.async_get(resolved))
            previous = self._window_identities.get(configured)
            if previous and (not identity or not self._identity_match_rank(previous, identity)):
                # Entity IDs can be re-used. Keep looking for the selected
                # registry identity and never learn the replacement as ours.
                self._unverified.add(resolved)
                if resolved.startswith("cover."):
                    self._cover_states.pop(resolved, None)
            elif identity is not None:
                self._window_identities[configured] = identity

    def _repair_missing_windows_from_registry(self) -> None:
        """Resolve a recreated window entity that already exists at startup.

        Registry create events are not replayed after Home Assistant starts the
        integration.  Persisted identities therefore need one proactive lookup
        for configured/aliased entity IDs that disappeared while HA was down.
        Only one unambiguous best match is accepted.
        """
        registry = er.async_get(self.hass)
        entities = getattr(registry, "entities", None)
        values = getattr(entities, "values", None)
        if not callable(values):
            return

        self._refresh_window_identities()
        candidates = tuple(values())
        current = list(self.windows)
        occupied = set(current)
        changed = False

        for index, configured in enumerate(self._configured_windows):
            current_entity_id = current[index]
            if current_entity_id not in self._unverified and registry.async_get(current_entity_id) is not None:
                continue
            previous = self._window_identities.get(configured)
            if previous is None:
                continue

            ranked: dict[int, list[str]] = {2: [], 1: []}
            for entry in candidates:
                candidate_entity_id = getattr(entry, "entity_id", None)
                if not isinstance(candidate_entity_id, str):
                    continue
                if candidate_entity_id in occupied and candidate_entity_id != current_entity_id:
                    continue
                candidate_identity = self._registry_identity(entry)
                if candidate_identity is None:
                    continue
                rank = self._identity_match_rank(previous, candidate_identity)
                if rank:
                    ranked[rank].append(candidate_entity_id)

            matches = ranked[2] or ranked[1]
            if len(matches) != 1:
                continue
            replacement = matches[0]
            occupied.discard(current_entity_id)
            occupied.add(replacement)
            current[index] = replacement
            self._window_aliases[configured] = replacement
            changed = True

        if changed:
            self.windows = tuple(current)
            self._refresh_window_identities()

    def _restore_window_aliases(self, stored: dict[str, Any]) -> None:
        raw_aliases = stored.get("window_aliases")
        if not isinstance(raw_aliases, dict):
            raw_aliases = {}
        registry = er.async_get(self.hass)
        resolved: list[str] = []
        for configured in self._configured_windows:
            alias = raw_aliases.get(configured)
            if isinstance(alias, str) and alias and alias.partition(".")[0] == configured.partition(".")[0] and (
                self.hass.states.get(alias) is not None or registry.async_get(alias) is not None
            ):
                self._window_aliases[configured] = alias
                resolved.append(alias)
            else:
                resolved.append(configured)
        self.windows = tuple(resolved)
        self._refresh_window_identities()

    def _replace_window_entity(self, old_entity_id: str, new_entity_id: str) -> bool:
        if (old_entity_id == new_entity_id or old_entity_id not in self.windows
                or old_entity_id.partition(".")[0] != new_entity_id.partition(".")[0]):
            return False
        current = list(self.windows)
        changed = False
        for index, entity_id in enumerate(current):
            if entity_id != old_entity_id:
                continue
            current[index] = new_entity_id
            configured = self._configured_windows[index]
            self._window_aliases[configured] = new_entity_id
            changed = True
        if not changed:
            return False
        self.windows = tuple(current)
        if old_entity_id in self._cover_states:
            self._cover_states[new_entity_id] = self._cover_states.pop(old_entity_id)
        self._contacts.pop(old_entity_id, None)
        self._contacts[new_entity_id] = self.hass.states.get(new_entity_id)
        self._subscribe_window_states()
        self._refresh_window_identities()
        self._async_window_changed(None)
        return True

    @callback
    def _async_entity_registry_updated(self, event: Event) -> None:
        if not self._active:
            return
        data = event.data
        action = data.get("action")
        entity_id = data.get("entity_id")
        if not isinstance(entity_id, str):
            return

        if entity_id in self.windows and action in {"create", "remove", "update"}:
            was_unverified = entity_id in self._unverified
            self._refresh_window_identities()
            if was_unverified != (entity_id in self._unverified):
                self._contacts[entity_id] = self.hass.states.get(entity_id)
                self._async_window_changed(None)
            return
        if action == "update":
            old_entity_id = data.get("old_entity_id")
            if (isinstance(old_entity_id, str) and old_entity_id in self.windows
                    and old_entity_id not in self._unverified):
                self._replace_window_entity(old_entity_id, entity_id)
            return

        if action != "create" or entity_id in self.windows:
            return

        # A real re-created registry entity cannot be followed from its new
        # entity_id alone. Repair only when its stored registry identity is
        # unambiguous. Home Assistant's exact identity is
        # domain+platform+unique_id; a stricter device/name/class fallback is
        # used only when the integration itself changed the unique_id.
        registry = er.async_get(self.hass)
        new_entry = registry.async_get(entity_id)
        new_identity = self._registry_identity(new_entry)
        if new_identity is None:
            return
        exact_matches: list[str] = []
        fallback_matches: list[str] = []
        for index, configured in enumerate(self._configured_windows):
            current = self.windows[index]
            # If the original registry entity still exists, an unavailable state
            # is not enough evidence that it was recreated. Never jump away from
            # a still-registered contact merely because another similar entity
            # appeared.
            if current not in self._unverified and registry.async_get(current) is not None:
                continue
            current_state = self.hass.states.get(current)
            if current not in self._unverified and current_state is not None and current_state.state not in _UNKNOWN:
                continue
            previous = self._window_identities.get(configured)
            if previous is None:
                continue
            rank = self._identity_match_rank(previous, new_identity)
            if rank == 2:
                exact_matches.append(current)
            elif rank == 1:
                fallback_matches.append(current)

        matches = exact_matches or fallback_matches
        if len(matches) == 1:
            self._replace_window_entity(matches[0], entity_id)

    def contact(self, entity_id: str) -> bool | None:
        if entity_id in self._unverified:
            return None
        return contact_value(entity_id, self._contacts.get(entity_id),
                             self._cover_states.get(entity_id))

    def _remember_cover(self, key: str) -> bool:
        if key.startswith("cover."):
            when = self._last_event_at or dt_util.utcnow()
            if key in self._cover_gaps and when - self._cover_gaps[key] >= WINDOW_UNKNOWN_GRACE:
                self._cover_states.pop(key, None)
            opened = self.contact(key)
            if opened is None:
                self._cover_gaps.setdefault(key, when)
            else:
                self._cover_gaps.pop(key, None)
            if opened is not None and opened != self._cover_states.get(key):
                self._cover_states[key] = opened
                return True
        return False

    def _open_keys(self) -> set[str]:
        return {configured for configured, key in zip(self._configured_windows, self.windows, strict=True)
                if self.contact(key) is True}

    @property
    def partial_outage(self) -> bool:
        opened, known = self._contact_state()
        return opened and not known

    def _events_pending(self) -> bool:
        # Even a close followed by a reopen to the same value replaces the
        # State object. Never use the newer value to evaluate an earlier event.
        return any(self._contacts.get(key) is not self.hass.states.get(key)
                   for key in self.windows)

    def _contact_state(self) -> tuple[bool, bool]:
        """Return (any_open, all_contacts_known) at the last processed edge."""
        values = [self.contact(key) for key in self.windows]
        return any(values), None not in values

    def _event_time(self, event: Event, now: datetime) -> datetime | None:
        """Use HA event time or the update time (positions can change alone)."""
        state = event.data.get("new_state")
        stamp = getattr(event, "time_fired", None)
        if stamp is None:
            stamp = getattr(state, "last_updated", None)
        if stamp is None and not event.data["entity_id"].startswith("cover."):
            stamp = getattr(state, "last_changed", None)
        if (not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp > now
                or (self._last_event_at is not None and stamp < self._last_event_at)):
            return None
        return stamp

    @property
    def data_status(self) -> str:
        """Return current/grace/unavailable for the configured window contacts."""
        any_open, all_known = self._contact_state()
        if any_open or all_known:
            return "current"
        if (
            self.open_since is not None
            and self._unknown_since is not None
            and dt_util.utcnow() < self._unknown_since + WINDOW_UNKNOWN_GRACE
        ):
            return "grace"
        return "unavailable"

    @property
    def is_open(self) -> bool:
        """Return the effective open state including the short unknown grace.

        A contact that briefly becomes ``unknown``/``unavailable`` must not be
        interpreted as an immediate close by the CO2 state machines. The
        airing tracker already preserves ``open_since`` for WINDOW_UNKNOWN_GRACE;
        expose the same conservative state here so all consumers share one
        definition of "still open". Once the grace expires,
        _async_unknown_grace_expired() ends the session at the last definitely
        open instant.
        """
        any_open, all_known = self._contact_state()
        if any_open:
            return True
        if all_known or self.open_since is None or self._unknown_since is None:
            return False
        return dt_util.utcnow() < self._unknown_since + WINDOW_UNKNOWN_GRACE

    @property
    def current_open_minutes(self) -> float | None:
        if self.open_since is None or not self.is_open:
            return None
        # Downstream colour guards also read the elapsed minutes directly.
        # Neither the grace period nor a later callback may add open time.
        through = self._unknown_since
        if through is None and self._events_pending():
            through = self._last_event_at
        return max(0.0, ((through or dt_util.utcnow()) - self.open_since - self._unobserved).total_seconds() / 60.0)

    @property
    def current_airing_qualified(self) -> bool:
        """Whether the *current* open session has safely reached five minutes.

        This is intentionally separate from ``last_confirmed_airing``. The
        current session may already satisfy the routine while the historical
        "last airing" timestamp must still remain the time when that session is
        actually closed.
        """
        return (
            self.open_since is not None
            and self.minimum_reached_at is not None
            and self.is_open
        )

    @property
    def hours_since_last_airing(self) -> float | None:
        if self.last_confirmed_airing is None:
            return None
        return max(0.0, (dt_util.utcnow() - self.last_confirmed_airing).total_seconds() / 3600.0)

    def _routine_anchor(self) -> datetime | None:
        """Return the newest timestamp that safely satisfies the routine clock.

        ``last_confirmed_airing`` is the preferred historical anchor because an
        actual OFF transition was observed. ``last_qualified_airing_seen_at`` is
        deliberately weaker: it only says that a five-minute-qualified airing
        was still definitely in progress when tracking was lost.  It prevents an
        old 24-hour routine from immediately returning without inventing a close.
        """
        anchors = (
            self.last_confirmed_airing,
            self.last_qualified_airing_seen_at,
            self.tracking_started_at,
        )
        valid = [anchor for anchor in anchors if anchor is not None]
        return max(valid) if valid else None

    @property
    def hours_since_routine_anchor(self) -> float | None:
        """Hours since the newest safe routine anchor.

        The 24-hour fallback needs a time anchor even for a brand-new room that
        has never completed a confirmed airing.  A qualified session whose real
        close was lost may also satisfy the routine clock through the separate
        ``last_qualified_airing_seen_at`` fallback, while the public historical
        last-airing timestamp remains untouched.
        """
        anchor = self._routine_anchor()
        if anchor is None:
            return None
        return max(0.0, (dt_util.utcnow() - anchor).total_seconds() / 3600.0)

    async def async_initialize(self) -> None:
        try:
            loaded = await self._store.async_load()
            if loaded is not None and not isinstance(loaded, dict):
                raise ValueError("invalid airing context storage root")
            stored = loaded or {}
            # Invalid alias/identity layouts are not safe to reinterpret and overwrite.
            for field in ("window_identities", "window_aliases"):
                if field in stored and stored[field] is not None and not isinstance(stored[field], dict):
                    raise ValueError(f"invalid airing context field: {field}")
        except Exception:  # noqa: BLE001 - optional, potentially damaged Store
            _LOGGER.warning("Airing context cannot be restored; retaining its original Store read-only", exc_info=True)
            self._store_readonly = True
            stored = {}
        now = dt_util.utcnow()
        self.last_confirmed_airing = clamp_not_future(
            now, _parse_dt(stored.get("last_confirmed_airing"))
        )
        self.last_successful_airing = clamp_not_future(
            now, _parse_dt(stored.get("last_successful_airing"))
        )
        self.last_qualified_airing_seen_at = clamp_not_future(
            now, _parse_dt(stored.get("last_qualified_airing_seen_at"))
        )
        stored_tracking_started_at = clamp_not_future(
            now, _parse_dt(stored.get("tracking_started_at"))
        )
        if stored_tracking_started_at is not None:
            self.tracking_started_at = stored_tracking_started_at
        else:
            # Migration from stores created before tracking_started_at existed:
            # do not reset an already-established routine clock to "now". Reuse
            # the newest real historical airing evidence when available; only a
            # truly new room starts its 24-hour clock at first tracking.
            historical = [
                value
                for value in (
                    self.last_confirmed_airing,
                    self.last_qualified_airing_seen_at,
                )
                if value is not None
            ]
            self.tracking_started_at = max(historical) if historical else now
        self._restore_window_identities(stored)
        self._restore_window_aliases(stored)
        self._repair_missing_windows_from_registry()
        saved_covers = stored.get("cover_states")
        last_check = _parse_dt(stored.get("contacts_checked_at") or stored.get("open_observed_at"))
        if (isinstance(saved_covers, dict) and last_check is not None
                and timedelta(0) <= now - last_check < WINDOW_UNKNOWN_GRACE):
            self._cover_states = {key: saved_covers[key] for key in self.windows
                                  if key.startswith("cover.") and key not in self._unverified
                                  and type(saved_covers.get(key)) is bool}
        if self.windows:
            self._last_event_at = now
            for key in self.windows:
                self._contacts[key] = self.hass.states.get(key)
                self._remember_cover(key)
        self.last_session_closed_at = clamp_not_future(now, _parse_dt(stored.get("last_session_closed_at")))
        aborted = stored.get("last_session_was_aborted")
        self.last_session_was_aborted = aborted if type(aborted) is bool else None
        duration = stored.get("last_session_duration_minutes")
        if type(duration) in (int, float) and 0 <= duration < float("inf"):
            self.last_session_duration_minutes = duration
        stored_open_since = clamp_not_future(now, _parse_dt(stored.get("open_since")))
        self.session_successful = bool(stored.get("session_successful")) and stored_open_since is not None
        stored_unknown_since = clamp_not_future(
            now, _parse_dt(stored.get("unknown_since"))
        )
        stored_minimum_reached_at = clamp_not_future(
            now, _parse_dt(stored.get("minimum_reached_at"))
        )

        # Legacy stores have no observation timestamp. New stores preserve
        # known elapsed time but cannot earn a first milestone during downtime.
        previous_members = stored.get("open_members")
        self._open_members = self._open_keys() if self.windows else set()
        if (stored_open_since and not isinstance(previous_members, list)
                and ("tracking_started_at" in stored or "window_identities" in stored
                     or "open_observed_at" in stored or len(self.windows) != 1)):
            # Before open_members, even a complete saved list of configured
            # sensors did not identify which member was open. A single verified
            # registry identity (including a rename) can establish continuity.
            identities = stored.get("window_identities") or {}
            same = False
            if len(self.windows) == 1 and len(identities) == 1:
                identity = next(iter(identities.values()))
                current = self._registry_identity(er.async_get(self.hass).async_get(self.windows[0]))
                same = bool(current and isinstance(identity, (list, tuple))
                            and self._identity_match_rank(tuple(identity), current) == 2)
            elif len(self.windows) == 1 and not identities and self._open_members:
                # A live binary contact can span an integration reload even
                # without a registry ID. A new or restored State is not proof.
                key = self.windows[0]
                state = self._contacts[key]
                same = (not state.attributes.get("restored")
                        and state.last_changed <= stored_open_since
                        and not (stored.get("window_aliases") or {}).keys() - set(self._configured_windows))
                if key.startswith("cover."):
                    same = same or (isinstance(saved_covers, dict) and saved_covers == {key: True})
            previous_members = list(self._configured_windows) if same else []

        if stored_open_since and isinstance(previous_members, list):
            members = {item for item in previous_members if isinstance(item, str)}
            if not members.intersection(self._open_members or self._configured_windows):
                if (stored_minimum_reached_at is not None
                        and stored_minimum_reached_at >= stored_open_since + MIN_CONFIRMED_AIRING):
                    self._remember_qualified_airing_seen_at(stored_minimum_reached_at)
                stored_open_since = stored_minimum_reached_at = stored_unknown_since = None
                self.session_successful = False
            elif not self._open_members:
                self._open_members = members
        if stored_open_since:
            skipped = stored.get("unobserved_seconds", 0)
            elapsed = now - stored_open_since
            if type(skipped) in (float, int) and 0 <= skipped <= elapsed.total_seconds():
                self._unobserved = timedelta(seconds=skipped)
            if "open_observed_at" in stored:
                seen = _parse_dt(stored.get("open_observed_at"))
                if not seen or not stored_open_since <= seen <= now:
                    self._unobserved = elapsed
                elif not stored_unknown_since:
                    self._unobserved += now - seen
            elif "window_identities" in stored or "tracking_started_at" in stored:
                # The 0.12.2 store recorded the start, but no stop/last-seen
                # time. Preserve that start and any proven five-minute latch.
                proven = (stored_minimum_reached_at or stored_open_since) - stored_open_since
                self._unobserved = elapsed - max(timedelta(0), min(elapsed, proven))

        any_open, all_known = self._contact_state()
        if any_open:
            if stored_unknown_since and (not stored_minimum_reached_at
                    or now >= stored_unknown_since + WINDOW_UNKNOWN_GRACE):
                stored_open_since = None
                stored_minimum_reached_at = None
                self.session_successful = False
            if stored_open_since is None:
                self._unobserved = timedelta(0)
            elif stored_unknown_since:
                self._unobserved += now - stored_unknown_since
            self.open_since = stored_open_since or now
            self._unknown_since = None
            self.minimum_reached_at = self._valid_minimum_reached_at(
                stored_minimum_reached_at
            )
            self._remember_qualified_airing_seen_at(self.minimum_reached_at)
            self._mark_minimum_reached_if_due(now)
        elif not all_known:
            # Startup often exposes contacts as unknown for a moment. Preserve a
            # running session briefly, but never let an unknown state count as
            # confirmed airing without a time limit.
            self.open_since = stored_open_since
            self._unknown_since = (
                stored_unknown_since
                if stored_open_since is not None
                else None
            ) or (now if stored_open_since is not None else None)
            # Preserve an already-qualified session through a short unknown
            # startup phase, but never let unknown time newly satisfy the
            # five-minute minimum.
            self.minimum_reached_at = self._valid_minimum_reached_at(
                stored_minimum_reached_at
            )
            self._remember_qualified_airing_seen_at(self.minimum_reached_at)
        else:
            # If HA comes back with the contact already definitively closed, an
            # open session from before shutdown cannot receive a trustworthy OFF
            # timestamp.  Still preserve the weaker fact that it had already
            # reached the five-minute minimum, so an old 24-hour routine does not
            # immediately reappear.  The minimum timestamp is the latest point
            # we can prove from the stored session without inventing downtime.
            if stored_open_since is not None:
                self.open_since = stored_open_since
                qualified_at = self._valid_minimum_reached_at(
                    stored_minimum_reached_at
                )
                self._remember_qualified_airing_seen_at(qualified_at)
            self.open_since = None
            self._unknown_since = None
            self.minimum_reached_at = None
            self.session_successful = False

        self._active = True
        if self.windows:
            self._subscribe_window_states()
            self._unsub_registry = self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._async_entity_registry_updated
            )
        self._sync_timers()
        await self._async_save()

    async def async_stop(self) -> None:
        # If HA stops while a qualified contact is still definitely ON, remember
        # the latest point at which that successful airing was actually observed.
        # This is only a routine fallback anchor; it is never a fabricated close.
        # HA may have queued the last edge immediately before unload. Give
        # its already-scheduled callback one turn before removing the listener.
        if self._unsub_state and self._events_pending():
            await asyncio.sleep(0)
        if getattr(self, "open_since", None) is not None and not self._events_pending():
            self._mark_minimum_reached_if_due(dt_util.utcnow())
        if getattr(self, "minimum_reached_at", None) is not None and not self._events_pending():
            any_open, _all_known = self._contact_state()
            if any_open:
                seen_at = dt_util.utcnow()
                self._remember_qualified_airing_seen_at(seen_at)
        self._active = False
        if self._unsub_state:
            self._unsub_state()
            self._unsub_state = None
        if getattr(self, "_unsub_registry", None):
            self._unsub_registry()
            self._unsub_registry = None
        self._cancel_tick()
        self._cancel_fallback()
        self._cancel_minimum()
        self._cancel_unknown_grace()
        # Cancel any older fire-and-forget Store writes before the final save so
        # an earlier snapshot cannot finish after shutdown and overwrite it.
        await self._drain_save_tasks()
        await self._async_save()

    def _cancel_tick(self) -> None:
        if self._unsub_tick:
            self._unsub_tick()
            self._unsub_tick = None

    def _cancel_fallback(self) -> None:
        if self._unsub_fallback:
            self._unsub_fallback()
            self._unsub_fallback = None

    def _cancel_minimum(self) -> None:
        if self._unsub_minimum:
            self._unsub_minimum()
            self._unsub_minimum = None

    def _cancel_unknown_grace(self) -> None:
        if self._unsub_unknown_grace:
            self._unsub_unknown_grace()
            self._unsub_unknown_grace = None

    def _schedule_unknown_grace(self) -> None:
        self._cancel_unknown_grace()
        if self.open_since is None or self._unknown_since is None:
            return
        deadline = self._unknown_since + WINDOW_UNKNOWN_GRACE
        now = dt_util.utcnow()
        if deadline <= now:
            self._async_unknown_grace_expired(now)
            return
        self._unsub_unknown_grace = async_track_point_in_utc_time(
            self.hass, self._async_unknown_grace_expired, deadline
        )

    def _valid_minimum_reached_at(
        self, value: datetime | None
    ) -> datetime | None:
        if self.open_since is None or value is None:
            return None
        deadline = self.open_since + MIN_CONFIRMED_AIRING
        if value < deadline:
            return None
        return value

    def _remember_qualified_airing_seen_at(self, value: datetime | None) -> bool:
        """Remember safe routine evidence without pretending a close occurred."""
        if value is None:
            return False
        if (
            self.last_qualified_airing_seen_at is None
            or value > self.last_qualified_airing_seen_at
        ):
            self.last_qualified_airing_seen_at = value
            return True
        return False

    def _mark_minimum_reached_if_due(self, now: datetime, *, at_edge: bool = False) -> bool:
        """Only a timestamped edge may prove continuity ahead of queued events."""
        if (self.open_since is None or self.minimum_reached_at is not None
                or self._unknown_since is not None
                or (not at_edge and self._events_pending())):
            return False
        any_open, _all_known = self._contact_state()
        if not any_open:
            return False
        deadline = self.open_since + MIN_CONFIRMED_AIRING + self._unobserved
        if now < deadline:
            return False
        self.minimum_reached_at = deadline
        # The five-minute mark itself is already sufficient proof that the old
        # routine was fulfilled, even though the historical close comes later.
        self._remember_qualified_airing_seen_at(deadline)
        return True

    def _schedule_minimum(self) -> None:
        self._cancel_minimum()
        if self.open_since is None or self.minimum_reached_at is not None:
            return
        any_open, _all_known = self._contact_state()
        if not any_open:
            return
        deadline = self.open_since + MIN_CONFIRMED_AIRING + self._unobserved
        now = dt_util.utcnow()
        if deadline <= now:
            if self._mark_minimum_reached_if_due(now):
                self._queue_save()
            return
        self._unsub_minimum = async_track_point_in_utc_time(
            self.hass, self._async_minimum_reached, deadline
        )

    @callback
    def _async_minimum_reached(self, now: datetime) -> None:
        self._unsub_minimum = None
        if not self._active:
            return
        changed = self._mark_minimum_reached_if_due(min(now, dt_util.utcnow()))
        if changed:
            self._queue_save()
            async_dispatcher_send(
                self.hass,
                tracker_signal(self.entry.entry_id, self.subentry.subentry_id),
            )
        self._sync_timers()

    def _finish_open_session(self, end: datetime, *, observed_close: bool) -> None:
        """End the current session without inventing a close timestamp.

        ``last_confirmed_airing`` is historical data: it represents an airing
        whose *closing* was actually observed.  A contact that times out in
        ``unknown``/``unavailable`` only proves that tracking was lost, not that
        the physical window closed at the start of that outage.

        A real OFF transition may confirm the session when either the five-minute
        latch was already reached, or the contact stayed continuously known-open
        for at least five minutes until that OFF event.  Unknown time is never
        used to newly satisfy the minimum.
        """
        if self.open_since is None:
            self._unknown_since = None
            return

        through = min(self._unknown_since, end) if self._unknown_since else end
        duration = max(timedelta(0), through - self.open_since - self._unobserved)
        qualified = (
            self.minimum_reached_at is not None and self.minimum_reached_at <= through
        ) or (self._unknown_since is None and duration >= MIN_CONFIRMED_AIRING)
        self.last_session_duration_minutes = duration.total_seconds() / 60.0
        self.last_session_was_aborted = not qualified
        self.last_session_closed_at = end if observed_close else None
        if observed_close and qualified:
            self.last_confirmed_airing = end
            if self.session_successful:
                self.last_successful_airing = end
            # A real close is stronger and newer than the fallback evidence.
            self.last_qualified_airing_seen_at = None
        self.open_since = None
        self._unknown_since = None
        self.minimum_reached_at = None
        self.session_successful = False

    def update_success(self, success: bool) -> None:
        """Distinguish confirmed duration from independent measured success."""
        if not self.is_open:
            return
        value = bool(self.current_airing_qualified and success)
        if value != self.session_successful:
            self.session_successful = value
            self._queue_save()

    @callback
    def _async_unknown_grace_expired(self, now: datetime) -> None:
        self._unsub_unknown_grace = None
        if not self._active or self._events_pending():
            return
        any_open, all_known = self._contact_state()
        if (
            self.open_since is not None
            and not any_open
            and not all_known
            and self._unknown_since is not None
            and now >= self._unknown_since + WINDOW_UNKNOWN_GRACE
        ):
            # We only know that tracking was lost after a definitely-open
            # period.  Do not invent a physical close at ``_unknown_since`` and
            # do not advance historical last-airing data without a real OFF.
            self._finish_open_session(
                self._unknown_since, observed_close=False
            )
            self._queue_save()
        self._sync_timers()
        async_dispatcher_send(
            self.hass, tracker_signal(self.entry.entry_id, self.subentry.subentry_id)
        )

    def _sync_timers(self) -> None:
        """Run timers only for states that can still change the recommendation."""
        if self._events_pending():
            # The last queued callback will reconcile timers. Never let a
            # wall-clock deadline jump ahead of a still-undelivered transition.
            return
        any_open, all_known = self._contact_state()
        if any_open and self.open_since is not None:
            self._cancel_unknown_grace()
            self._unknown_since = None
            self._cancel_fallback()
            if self.minimum_reached_at is None:
                self._schedule_minimum()
            else:
                self._cancel_minimum()
            if self._unsub_tick is None:
                self._unsub_tick = async_track_time_interval(
                    self.hass, self._async_tick, timedelta(minutes=1)
                )
            return

        self._cancel_tick()
        if not all_known and self.open_since is not None:
            self._cancel_fallback()
            # Do not let unknown/unavailable time newly satisfy the minimum.
            # An already-qualified session remains qualified through the grace.
            self._cancel_minimum()
            if self._unknown_since is None:
                self._unknown_since = dt_util.utcnow()
            if self._unsub_unknown_grace is None:
                self._schedule_unknown_grace()
            return

        self._cancel_unknown_grace()
        self._cancel_minimum()
        self._cancel_fallback()
        anchor = self._routine_anchor()
        if anchor is None:
            return
        target = anchor + timedelta(hours=24)
        now = dt_util.utcnow()
        if target > now:
            self._unsub_fallback = async_track_point_in_utc_time(
                self.hass, self._async_fallback_due, target
            )

    @callback
    def _async_tick(self, _now: datetime) -> None:
        if not self._active:
            return
        async_dispatcher_send(
            self.hass, tracker_signal(self.entry.entry_id, self.subentry.subentry_id)
        )

    @callback
    def _async_fallback_due(self, _now: datetime) -> None:
        self._unsub_fallback = None
        if not self._active:
            return
        async_dispatcher_send(
            self.hass, tracker_signal(self.entry.entry_id, self.subentry.subentry_id)
        )

    @callback
    def _async_window_changed(self, event: Event | None) -> None:
        if not self._active:
            return
        now = dt_util.utcnow()
        changed = False
        stamp = None
        if event is not None:
            key = event.data.get("entity_id")
            if key not in self._contacts or "new_state" not in event.data:
                return
            stamp = self._event_time(event, now)
            self._last_event_at = stamp or now
            if stamp is not None:
                # The previous snapshot was valid right up to this edge.
                changed = self._mark_minimum_reached_if_due(stamp, at_edge=True)
            self._contacts[key] = event.data["new_state"]
            changed |= self._remember_cover(key)
        else:
            # Registry repair is an observation, never a physical close.
            changed = True
            for key in self.windows:
                changed |= self._remember_cover(key)

        when = stamp or now
        if self._unknown_since and when >= self._unknown_since + WINDOW_UNKNOWN_GRACE:
            self._finish_open_session(self._unknown_since, observed_close=False)
            changed = True

        any_open, all_known = self._contact_state()
        if any_open:
            members = self._open_keys()
            if self._unknown_since and self._open_members and not members.intersection(self._open_members):
                self._finish_open_session(self._unknown_since, observed_close=False)
            changed |= self._open_members != members
            self._open_members = members
            if self.open_since is None:
                self._unobserved = timedelta(0)
                self.open_since = when
                self.resumed_from = None
                self.minimum_reached_at = None
                self.session_successful = False
                changed = True
            if self._unknown_since is not None:
                # A short outage keeps the effective open state. It cannot
                # supply the missing seconds of an unqualified opening.
                if (self.minimum_reached_at is None and when > self._unknown_since
                        and self._unknown_since < self.open_since + MIN_CONFIRMED_AIRING + self._unobserved):
                    self.resumed_from = self.open_since
                    self.open_since = when
                    self._unobserved = timedelta(0)
                    self.session_successful = False
                elif self.minimum_reached_at is not None and when > self._unknown_since:
                    self._unobserved += when - self._unknown_since
                self._unknown_since = None
                changed = True
            if stamp is not None:
                changed |= self._mark_minimum_reached_if_due(stamp, at_edge=True)
        elif not all_known and self.open_since is not None:
            if self._unknown_since is None:
                if stamp is not None and self.minimum_reached_at is not None:
                    self._remember_qualified_airing_seen_at(stamp)
                self._unknown_since = when
                changed = True
        elif all_known and self.open_since is not None:
            if stamp is None:
                # No trusted OFF timestamp. Keep historical evidence intact.
                self.open_since = None
                self._unknown_since = None
                self.minimum_reached_at = None
                self.session_successful = False
            else:
                self._finish_open_session(stamp, observed_close=True)
            changed = True

        if changed:
            self._queue_save()
        self._sync_timers()
        async_dispatcher_send(
            self.hass, tracker_signal(self.entry.entry_id, self.subentry.subentry_id)
        )

    async def _async_save(self) -> None:
        if getattr(self, "_store_readonly", False):
            return
        try:
            await self._store.async_save(
                {
                "open_since": self.open_since.isoformat() if self.open_since else None,
                "open_members": sorted(self._open_members) if self.open_since else [],
                "unobserved_seconds": self._unobserved.total_seconds() if self.open_since else 0,
                "contacts_checked_at": dt_util.utcnow().isoformat(),
                "open_observed_at": (
                    (self._unknown_since or dt_util.utcnow()).isoformat()
                    if self.open_since and not self._events_pending() else None
                ),
                "unknown_since": self._unknown_since.isoformat() if self._unknown_since else None,
                "minimum_reached_at": (
                    self.minimum_reached_at.isoformat()
                    if self.minimum_reached_at
                    else None
                ),
                "last_qualified_airing_seen_at": (
                    self.last_qualified_airing_seen_at.isoformat()
                    if self.last_qualified_airing_seen_at
                    else None
                ),
                "last_confirmed_airing": self.last_confirmed_airing.isoformat() if self.last_confirmed_airing else None,
                "last_successful_airing": self.last_successful_airing.isoformat() if self.last_successful_airing else None,
                "session_successful": self.session_successful,
                "tracking_started_at": (
                    self.tracking_started_at.isoformat()
                    if self.tracking_started_at
                    else None
                ),
                "cover_states": {key: value for key, value in getattr(self, "_cover_states", {}).items()
                                 if key not in self._cover_gaps and key not in self._unverified},
                "last_session_closed_at": self.last_session_closed_at.isoformat() if getattr(self, "last_session_closed_at", None) else None,
                "last_session_was_aborted": getattr(self, "last_session_was_aborted", None),
                "last_session_duration_minutes": getattr(self, "last_session_duration_minutes", None),
                "window_aliases": dict(self._window_aliases),
                "window_identities": {
                    configured: list(identity)
                    for configured, identity in self._window_identities.items()
                },
                }
            )
        except Exception:  # noqa: BLE001 - optional context must not block unload
            _LOGGER.warning("Airing context save failed", exc_info=True)


def _tracker_bucket(hass: HomeAssistant, entry_id: str) -> dict[str, RoomAiringTracker]:
    domain_data = hass.data.setdefault(DOMAIN, {})
    entry_data = domain_data.setdefault(entry_id, {})
    return entry_data.setdefault(DATA_TRACKERS, {})


async def async_get_or_create_tracker(hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry) -> RoomAiringTracker | None:
    windows = subentry.data.get(CONF_WINDOWS, []) or []
    if not windows:
        return None
    bucket = _tracker_bucket(hass, entry.entry_id)
    tracker = bucket.get(subentry.subentry_id)
    if tracker is not None:
        return tracker
    tracker = RoomAiringTracker(hass, entry, subentry)
    try:
        await tracker.async_initialize()
    except Exception:
        # async_initialize may already have installed listeners/timers before a
        # late Store write fails. Tear those down before propagating setup
        # failure, and never expose this partial tracker through hass.data.
        try:
            await tracker.async_stop()
        except Exception:  # noqa: BLE001 - preserve the original setup error
            _LOGGER.debug("Unable to clean up failed airing tracker setup", exc_info=True)
        raise
    bucket[subentry.subentry_id] = tracker
    return tracker


def get_tracker(hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry) -> RoomAiringTracker | None:
    try:
        return hass.data[DOMAIN][entry.entry_id][DATA_TRACKERS].get(subentry.subentry_id)
    except KeyError:
        return None


async def async_stop_entry_trackers(hass: HomeAssistant, entry: ConfigEntry) -> None:
    try:
        bucket = hass.data[DOMAIN][entry.entry_id].get(DATA_TRACKERS, {})
    except KeyError:
        return
    for tracker in list(bucket.values()):
        await tracker.async_stop()
    bucket.clear()
