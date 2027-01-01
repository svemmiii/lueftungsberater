"""Keep assignment times separate from measurements and Recorder history."""

from __future__ import annotations

import logging

from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED, ConfigEntryChange
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_track_entity_registry_updated_event,
    async_track_state_change_event,
    async_track_state_report_event,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SUBENTRY_TYPE_ROOM
from .history_support import outdoor_assignments

_LOGGER = logging.getLogger(__name__)

_INDOOR = {
    "co2_in": "co2_entity",
    "temp_in": "indoor_temperature",
    "humidity_in": "indoor_humidity",
    "surface_temp": "surface_temperature",
    "target_temp": "climate_entity",
    "hcho_in": "indoor_formaldehyde",
    **{f"{name}_in": f"indoor_{name}" for name in ("pm25", "pm10", "voc", "no2")},
}


def indoor_assignments(data):
    return {key: data.get(option) for key, option in _INDOOR.items()}


def _identity(registry, source):
    item = registry.async_get(source) if hasattr(registry, "async_get") else None
    uid = getattr(item, "id", None)
    return uid if isinstance(uid, str) else None


def _valid_binding(row):
    if not isinstance(row, dict) or not isinstance(row.get("source"), str):
        return False
    if row.get("id") is not None and not isinstance(row["id"], str):
        return False
    since = row.get("since")
    initial = row.get("initial")
    if since is None:
        return initial is None
    return (
        type(since) is int
        and since > 0
        and (initial is None or (type(initial) is int and 0 < initial < since))
    )


class HistoryBindings:
    """One current binding per room and metric, without a series of old values."""

    def __init__(self, hass, entry):
        self.hass = hass
        self.entry_id = entry.entry_id
        self.store = None
        self.rows = {}
        self._config_listener = None
        self._registry_listener = None
        self._pending = {}
        self.start(entry)

    def start(self, entry):
        if self._config_listener is None:
            self._config_listener = async_dispatcher_connect(
                self.hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._changed
            )
            if hasattr(entry, "async_on_unload"):
                entry.async_on_unload(self.unsubscribe)

    @callback
    def unsubscribe(self):
        if self._config_listener:
            self._config_listener()
            self._config_listener = None
        self._stop_watching()

    def _stop_watching(self):
        if self._registry_listener:
            self._registry_listener()
            self._registry_listener = None
        for source in tuple(self._pending):
            self._finish(source)

    def _finish(self, source):
        for remove in self._pending.pop(source, ()):
            remove()

    def watch_replacements(self):
        sources = {row["source"] for row in self.rows.values()}
        if not sources:
            return None

        @callback
        def changed(event):
            self._registry_changed(event)

        return async_track_entity_registry_updated_event(self.hass, list(sources), changed)

    def watch_transfer(self):
        """Keep first reports until the successor can subscribe."""
        registry = er.async_get(self.hass)
        stop_registry = self.watch_replacements()
        pending = {
            row["source"] for row in self.rows.values()
            if self._needs_confirmation(row, self.hass.states.get(row["source"]))
        }
        stops = [stop_registry] if stop_registry else []

        @callback
        def reported(event):
            source = event.data["entity_id"]
            if source not in pending:
                return
            pending.discard(source)
            identity = _identity(registry, source)
            for row in self.rows.values():
                if row["source"] == source and row.get("id") == identity:
                    self._needs_confirmation(row, event.data.get("new_state"))

        if pending:
            stops.append(async_track_state_report_event(self.hass, list(pending), reported))
            stops.append(async_track_state_change_event(self.hass, list(pending), reported))

        @callback
        def stop():
            for remove in stops:
                remove()

        return stop

    def _needs_confirmation(self, row, live):
        """Keep a repeated pre-assignment value only for the same device."""
        cutoff = row.get("since")
        if (not cutoff or "initial" in row or row.get("replaced") or not live
                or live.state in ("unknown", "unavailable")):
            return False
        updated = live.last_updated.timestamp() * 1000
        if updated >= cutoff:
            return False
        if live.last_reported.timestamp() * 1000 < cutoff:
            return True
        row["initial"] = int(updated)
        self.save()
        return False

    def _watch(self):
        self._stop_watching()
        self._registry_listener = self.watch_replacements()
        for row in self.rows.values():
            source = row["source"]
            if not self._needs_confirmation(row, self.hass.states.get(source)) or source in self._pending:
                continue
            self._pending[source] = (
                async_track_state_report_event(self.hass, source, self._sample),
                async_track_state_change_event(self.hass, source, self._sample),
            )

    @callback
    def _registry_changed(self, event):
        source = event.data["entity_id"]
        uid = _identity(er.async_get(self.hass), source)
        if not uid:
            return
        for row in self.rows.values():
            if row["source"] != source or row.get("id") == uid:
                continue
            if row.get("id"):
                self._finish(source)
                row.pop("initial", None)
                row["replaced"] = True
                row["since"] = int(event.time_fired.timestamp() * 1000)
            row["id"] = uid
            self.save()

    @callback
    def _sample(self, event):
        source = event.data["entity_id"]
        live = event.data.get("new_state")
        self._finish(source)
        for row in self.rows.values():
            if row["source"] == source:
                self._needs_confirmation(row, live)

    @callback
    def _changed(self, change, entry):
        if entry.entry_id == self.entry_id and change is ConfigEntryChange.UPDATED:
            self.refresh(entry, initial=False, changed_at=dt_util.utcnow())

    def save(self):
        if self.store:
            self.store.async_delay_save(lambda: self.rows, 2)

    def refresh(self, entry, *, initial, changed_at=None):
        registry = er.async_get(self.hass)
        stamp = int((changed_at or entry.modified_at).timestamp() * 1000)
        rows = {}
        groups = [("", entry.data, outdoor_assignments(entry.data))]
        groups.extend(
            (room.subentry_id, room.data, indoor_assignments(room.data))
            for room in entry.subentries.values()
            if room.subentry_type == SUBENTRY_TYPE_ROOM
        )
        for scope, data, assignments in groups:
            for key, source in assignments.items():
                if not isinstance(source, str) or not source:
                    continue
                slot = f"{scope}/{key}"
                old = self.rows.get(slot, {})
                uid = _identity(registry, source)
                same = (
                    uid == old["id"]
                    if uid and old.get("id")
                    else old.get("source") == source
                )
                if same:
                    row = {**old, "source": source, "id": uid or old.get("id")}
                else:
                    start = stamp
                    if initial and not old:
                        saved = data.get("history_sources", {}).get(key)
                        if not saved or saved == source:
                            start = data.get("history_from", {}).get(key)
                    if old and source == old.get("source"):
                        start = int(dt_util.utcnow().timestamp() * 1000)
                    row = {"source": source, "id": uid, "since": start}
                    if old and source == old.get("source"):
                        row["replaced"] = True
                rows[slot] = row
        if rows != self.rows:
            self.rows = rows
            self.save()
        self._watch()

    def apply(self, metric, room_id, source, live, registry):
        key = metric["key"]
        slot = f"{room_id if key in _INDOOR else ''}/{key}"
        row = self.rows.get(slot)
        if not row or row.get("source") != source:
            return
        uid = _identity(registry, source)
        if uid and uid != row.get("id"):
            if row.get("id"):
                row.pop("initial", None)
                row["replaced"] = True
                row["since"] = int(dt_util.utcnow().timestamp() * 1000)
            row["id"] = uid
            self.save()
        if not (cutoff := row.get("since")):
            return
        metric["history_from"] = cutoff
        self._needs_confirmation(row, live)
        if "initial" in row:
            metric["history_initial"] = row["initial"]


def bindings(hass, entry):
    active = hass.data.setdefault(DOMAIN, {}).setdefault("history_bindings", {})
    if entry.entry_id not in active:
        tracker = active[entry.entry_id] = HistoryBindings(hass, entry)
        tracker.refresh(entry, initial=True)
    return active[entry.entry_id]


async def async_load_bindings(hass, entry):
    tracker = bindings(hass, entry)
    tracker.start(entry)
    if tracker.store is not None:
        tracker.refresh(entry, initial=False)
        return
    store = Store(hass, 1, f"{DOMAIN}.history_bindings.{entry.entry_id}")
    try:
        stored = await store.async_load()
        if stored is not None and (
            not isinstance(stored, dict)
            or not all(_valid_binding(row) for row in stored.values())
        ):
            raise ValueError("Invalid history bindings")
    except Exception:
        _LOGGER.exception("Cannot load history bindings for %s", entry.entry_id)
        return
    tracker.store = store
    tracker.rows = stored or {}
    tracker.refresh(entry, initial=stored is None)


async def async_remove_bindings(hass, entry):
    tracker = (
        hass.data.get(DOMAIN, {}).get("history_bindings", {}).pop(entry.entry_id, None)
    )
    if tracker:
        tracker.unsubscribe()
    store = (
        tracker.store
        if tracker and tracker.store
        else Store(hass, 1, f"{DOMAIN}.history_bindings.{entry.entry_id}")
    )
    await store.async_remove()
