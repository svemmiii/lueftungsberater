"""Track actual Lovelace configuration, never frontend presence or last use."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
import math
import re
from pathlib import Path

from homeassistant.components.lovelace.const import EVENT_LOVELACE_UPDATED, LOVELACE_DATA, ConfigNotFound
from homeassistant.components.lovelace.dashboard import LovelaceStorage, LovelaceYAML
from homeassistant.config import async_hass_config_yaml
from homeassistant.const import EVENT_SERVICE_REGISTERED, EVENT_SERVICE_REMOVED
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers import entity_platform, entity_registry as er, event as ha_event
from homeassistant.helpers.template import Template
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import Secrets, load_yaml_dict

from .const import DOMAIN
from .history_support import (
    HISTORY_METRICS, allowed_metric, async_enable_history, async_save_history_confirmed,
    history_data, history_sensor_unique_id,
)
from .recorder_maintenance import _async_purge_ids, _verified_history

_RELOAD_EVENTS = ("automation_reloaded", "event_template_reloaded")
_SCRIPT_EVENTS = (EVENT_SERVICE_REGISTERED, EVENT_SERVICE_REMOVED)
_DELAY = 24 * 3600
_DASHBOARD_RETRY = 5
_MAX_DASHBOARD_RETRY = 600
_CARD = "custom:lueftungsberater-history-card"
_LOGGER = logging.getLogger(__name__)


class Inventory(dict):
    """Record definite selections independently of uncertain dashboard content."""

    def __init__(self):
        super().__init__()
        self.implicit = set()
        self.hours = {}
        self.periods = {}
        self.uncertain = False
        self.failures = {}


def _inspect(configs, partial=False):
    """Union all cards, even in disabled views, retaining default families."""
    cards = Inventory()
    references = set()
    todo = list(configs)
    visited = set()
    while todo:
        node = todo.pop()
        if isinstance(node, str):
            if "sensor." in node:
                references.add(node)
            if any(marker in node for marker in ("[[[", "{{", "{%", "[[entity", "${")):
                if partial:
                    cards.uncertain = True
                    continue
                raise ValueError("dynamic dashboard")
        elif isinstance(node, (Mapping, list, tuple)):
            if id(node) in visited:
                continue
            visited.add(id(node))
            if not isinstance(node, Mapping):
                todo.extend(node)
                continue
            if node.get("type") == _CARD:
                entity = node.get("entity")
                metrics = node.get("metrics")
                if not isinstance(entity, str) or not entity.startswith("sensor."):
                    if partial:
                        cards.uncertain = True
                        continue
                    raise ValueError("unresolved room")
                if metrics is not None and (
                    not isinstance(metrics, list) or not all(isinstance(m, str) and m in HISTORY_METRICS for m in metrics)
                ):
                    if partial:
                        cards.uncertain = True
                        continue
                    raise ValueError("unknown metrics")
                cards.setdefault(entity, set()).update(metrics or ())
                if metrics is None:
                    cards.implicit.add(entity)
                hours = node.get("hours", 24)
                if type(hours) not in (int, float) or not 0 < hours <= 720:
                    hours = 24
                    cards.uncertain = True
                cards.hours[entity] = max(cards.hours.get(entity, 0), hours)
                periods = cards.periods.setdefault(entity, {})
                for key in (metrics if metrics is not None else (None,)):
                    periods[key] = max(periods.get(key, 0), hours)
            todo.extend(node.values())
    return cards, references


async def _read_dashboard(hass, board):
    if isinstance(board, LovelaceYAML):
        # Read nested includes without firing another Lovelace event.
        def read_yaml():
            return load_yaml_dict(board.path, Secrets(Path(hass.config.config_dir)))

        config = await hass.async_add_executor_job(read_yaml)
    else:
        try:
            config = await board.async_load(False)
        except ConfigNotFound:
            if isinstance(board, LovelaceStorage) and (await board.async_get_info()).get("mode") == "auto-gen":
                return None
            raise
    if not isinstance(config, Mapping) or ("views" in config and not isinstance(config["views"], list)):
        raise ValueError("unreadable dashboard")
    return config


async def _dashboards(hass):
    """Keep positive evidence even when another dashboard is unreadable."""
    if hass.config.recovery_mode or hass.is_stopping:
        raise RuntimeError("configuration unavailable")
    data = hass.data[LOVELACE_DATA]
    inventory = dict(data.dashboards)
    expected = set(data.yaml_dashboards)
    if not inventory and not expected:
        raise ValueError("incomplete dashboard inventory")
    failures = dict.fromkeys(expected - inventory.keys(), "not loaded")
    configs = []
    for path, board in inventory.items():
        try:
            config = await _read_dashboard(hass, board)
        except Exception as exc:
            failures[path] = type(exc).__name__
            continue
        if config is not None:
            configs.append(config)
    cards, references = await hass.async_add_executor_job(_inspect, configs, True)
    changed = (expected ^ set(data.yaml_dashboards)) | (inventory.keys() ^ data.dashboards.keys())
    changed.update(path for path in inventory.keys() & data.dashboards.keys()
                   if inventory[path] is not data.dashboards[path])
    if changed:
        # A dashboard can be registered while a YAML file is being read.
        failures.update(dict.fromkeys(changed, "inventory changed"))
        cards, references = Inventory(), set()
    if failures:
        cards.failures = failures
        cards.uncertain = True
    return cards, references


def _extend_plan(previous, partial):
    """A missing dashboard may select other metrics in the same room."""
    updated = previous.copy()
    for sid, (keys, hours) in partial.items():
        old, periods = previous.get(sid, (set(), {}))
        combined = old | keys
        updated[sid] = (combined, {
            key: max(periods.get(key, 0), hours.get(key, 0)) for key in combined
        })
    return updated


def _transition(previous, current, now):
    """Require a positive sighting before any deadline can be established."""
    state = {uid: None for uid in current}
    due = []
    for uid, since in previous.items():
        if uid in current:
            continue
        if since is None or since > now:
            state[uid] = now
        else:
            state[uid] = since
            if now - since >= _DELAY:
                due.append(uid)
    return state, due


_NUMBER = r"[-+]?\d+(?:\.\d+)?"
_NUMERIC_TEMPLATE = re.compile(
    r"\{\{\s*" + _NUMBER + r"(?:\s*[-+*/%]\s*" + _NUMBER + r")*\s*\}\}"
)
_SIMPLE_STATE = re.compile(
    r"""\{\{\s*states\(\s*['"]([a-z0-9_]+\.[a-z0-9_]+)['"]\s*\)"""
    r"(?:\s*\|\s*(?:int|float)\(\s*" + _NUMBER + r"\s*\))?\s*\}\}"
)
_SIMPLE_SENSOR = re.compile(
    r"""\{\{\s*states(?:\.sensor\[['"]([a-z0-9_]+)['"]\]\.state"""
    r"""|\(\s*['"]sensor['"]\s*~\s*['"]\.([a-z0-9_]+)['"]\s*\))\s*\}\}"""
)


def _references(data, entity_id):
    if isinstance(data, Template):
        data = data.template
    if isinstance(data, str):
        if entity_id in data:
            return True
        if not any(marker in data for marker in ("{{", "{%", "[[[")):
            return False
        # A render only observes the current branch. Never execute arbitrary
        # templates for cleanup or infer absence from an inactive branch.
        if match := _SIMPLE_STATE.fullmatch(data.strip()):
            return match[1] == entity_id
        if match := _SIMPLE_SENSOR.fullmatch(data.strip()):
            return entity_id == "sensor." + (match[1] or match[2])
        return not _NUMERIC_TEMPLATE.fullmatch(data.strip())
    if isinstance(data, Mapping):
        return any(_references(key, entity_id) or _references(value, entity_id) for key, value in data.items())
    if isinstance(data, (tuple, set, list)):
        return any(_references(v, entity_id) for v in data)
    return False


def _yaml_users(config, candidates):
    return {uid for uid, entity in candidates.items() if entity and _references(config, entity)}


def _owned(hass, entry, room, metric, uid):
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, uid)
    row = registry.async_get(entity_id) if entity_id else None
    if (row is None or row.platform != DOMAIN or row.config_entry_id != entry.entry_id
            or row.config_subentry_id != room or row.unique_id != history_sensor_unique_id(room, metric)
            or row.disabled_by is not None or row.hidden_by != er.RegistryEntryHider.INTEGRATION
            or row.name or row.area_id or row.labels or any(isinstance(a, str) for a in row.aliases)):
        return None
    live = hass.states.get(entity_id)
    if live is None or live.attributes.get("history_metric") != metric or live.attributes.get("history_room") != room:
        return None
    return entity_id


def _loaded_templates(hass):
    """Use loaded definitions, including inactive branches and trigger templates."""
    configs = []
    for domain, attribute in (("automation", "action_script"), ("script", "script")):
        component = hass.data.get(domain)
        if component is None:
            if domain in hass.config.components:
                return None
            continue
        entities = getattr(component, "entities", None)
        if entities is None:
            return None
        for entity in entities:
            sequence = getattr(getattr(entity, attribute, None), "sequence", None)
            if not isinstance(sequence, (list, tuple)):
                return None
            config = getattr(entity, "raw_config", None)
            if not isinstance(config, Mapping):
                return None
            configs.extend((config, sequence))
    for platform in entity_platform.async_get_platforms(hass, "template"):
        for entity in platform.entities.values():
            # The validated YAML survives file edits until HA swaps the entities.
            config = getattr(entity, "_config", None)
            if not isinstance(config, Mapping):
                return None
            configs.append(config)
            coordinator = getattr(entity, "coordinator", None)
            if coordinator is not None:
                config = getattr(coordinator, "config", None)
                if not isinstance(config, Mapping):
                    return None
                configs.append(config)
    return tuple(configs)


def _templates_unchanged(hass, previous):
    current = _loaded_templates(hass)
    return (current is not None and len(previous) == len(current)
            and all(a is b for a, b in zip(previous, current)))


def _live_use(hass, entity_id):
    """A running template can still subscribe to a previous YAML configuration."""
    # HA has no public per-entity listener query. Fail closed on layout changes.
    key = getattr(ha_event, "_TRACK_STATE_CHANGE_DATA", None)
    if key is None:
        return True
    tracker = hass.data.get(key)
    if tracker is None:
        return False
    listeners = getattr(tracker, "callbacks", None)
    return not isinstance(listeners, Mapping) or bool(listeners.get(entity_id))


def _known_use(hass, entity_id, references):
    from homeassistant.components.automation import automations_with_entity
    from homeassistant.components.homeassistant.scene import scenes_with_entity
    from homeassistant.components.script import scripts_with_entity

    if _live_use(hass, entity_id) or any(entity_id in ref for ref in references):
        return True
    if any(check(hass, entity_id) for check in (automations_with_entity, scripts_with_entity, scenes_with_entity)):
        return True
    for other in hass.config_entries.async_entries():
        if _references((other.data, other.options), entity_id):
            return True
        if any(_references(sub.data, entity_id) for sub in other.subentries.values()):
            return True
    return any(entity_id in s.attributes["entity_id"] for s in hass.states.async_all()
               if isinstance(s.attributes.get("entity_id"), (list, tuple, str)))


@callback
def _script_service(data):
    return data.get("domain") == "script"


def _watch_definitions(hass, listener):
    # HA replaces each changed script service, including on blueprint reloads.
    stops = [hass.bus.async_listen(event, listener) for event in _RELOAD_EVENTS]
    stops.extend(hass.bus.async_listen(event, listener, event_filter=_script_service)
                 for event in _SCRIPT_EVENTS)

    @callback
    def remove():
        for stop in stops:
            stop()

    return remove


class _DashboardUpdates:
    def __init__(self, hass):
        self.hass = hass
        self._captures = []
        self._loaded_captures = []
        self._capture_lost = False

    @callback
    def record(self, event):
        if getattr(event, "event_type", None) in (*_RELOAD_EVENTS, *_SCRIPT_EVENTS):
            # Consecutive reloads can replace a dependency before the next scan.
            loaded = _loaded_templates(self.hass)
            if loaded is None or len(self._loaded_captures) >= 128:
                self._capture_lost = True
            else:
                self._loaded_captures.append(loaded)
            return
        event_data = getattr(event, "data", {})
        if "url_path" in event_data:
            data = self.hass.data.get(LOVELACE_DATA)
            board = data.dashboards.get(event_data["url_path"]) if data else None
            if len(self._captures) < 128:
                self._captures.append(self.hass.async_create_task(
                    self._capture(board), eager_start=True
                ))
            else:
                self._capture_lost = True

    async def _capture(self, board):
        """Keep the saved configuration before the next save replaces it."""
        try:
            if isinstance(board, LovelaceStorage):
                config = await board.async_load(False)
                if isinstance(config, Mapping):
                    return config
        except Exception:
            pass
        return None


class HistoryUsage(_DashboardUpdates):
    """Observe saved dashboard configurations, retrying failed reads only."""

    def __init__(self, hass, entry):
        self.entry = entry
        self.store = Store(hass, 1, f"{DOMAIN}.history_usage.{entry.entry_id}")
        self.cancel = None
        self.generation = 0
        self._cleanup_pending = True
        self._queued = False
        super().__init__(hass)
        self._verification = None
        domain = hass.data.setdefault(DOMAIN, {})
        locks = domain.setdefault("history_usage_locks", {})
        self.lock = locks.setdefault(entry.entry_id, asyncio.Lock())
        self._unverified = domain.setdefault("history_unverified", set())
        self.stopped = False
        self._waiting = {}
        self._unwatch = None
        self._failures = {}
        self._retry_delay = _DASHBOARD_RETRY

    @callback
    def _values_changed(self, event):
        if self.stopped or event.data.get("new_state") is None:
            return
        self._check_availability(event.data["entity_id"])

    def _check_availability(self, advisor):
        from .api import _history_room_attributes
        waiting = self._waiting.get(advisor)
        if not waiting:
            return
        room, missing, direct = waiting
        attrs = _history_room_attributes(self.hass, self.entry, room, advisor)
        if (any(allowed_metric(attrs, key) for key in missing)
                or any(attrs.get(key) != source for key, source in direct.items())):
            self._waiting.pop(advisor, None)
            self.changed()

    def _watch_missing(self, waiting):
        from homeassistant.helpers.event import async_track_state_change_event
        if self._unwatch:
            self._unwatch()
            self._unwatch = None
        self._waiting = waiting
        if waiting and not self.stopped:
            self._unwatch = async_track_state_change_event(
                self.hass, list(waiting), self._values_changed
            )
            # A first sample can arrive while a different helper is being added.
            for advisor in tuple(waiting):
                self._check_availability(advisor)

    async def _recent_use(self, saved):
        captures, self._captures = self._captures, []
        uncertain, self._capture_lost = self._capture_lost, False
        snapshots, self._loaded_captures = self._loaded_captures, []
        configs = await asyncio.gather(*captures)
        if uncertain or any(item is None for item in configs):
            return dict.fromkeys(saved)
        cards, refs = await self.hass.async_add_executor_job(_inspect, configs, True)
        if cards.uncertain:
            return dict.fromkeys(saved)
        active = await self.active(cards)
        if self.uncertain:
            return dict.fromkeys(saved)
        registry = er.async_get(self.hass)
        result = saved.copy()
        if snapshots:
            pending = {uid: registry.async_get_entity_id("sensor", DOMAIN, uid)
                       for uid, since in saved.items() if since is not None}
            for uid in await self.hass.async_add_executor_job(_yaml_users, snapshots, pending):
                result[uid] = None
        for uid, since in saved.items():
            if since is None:
                continue
            entity = registry.async_get_entity_id("sensor", DOMAIN, uid)
            if uid in active or (entity and any(entity in ref for ref in refs)):
                result[uid] = None
        return result

    @callback
    def changed(self, _event=None):
        self.generation += 1
        if self._cleanup_pending and _event is not None and not self.stopped:
            self.record(_event)
            if self.cancel:
                self.cancel()
                self.cancel = None
            if not self._queued:
                self._queued = True
                self.hass.async_create_task(self.run(queued=True))
        else:
            self.schedule(1)

    @callback
    def schedule(self, seconds):
        if self.stopped:
            return
        if self.cancel:
            self.cancel()
        self.cancel = async_call_later(self.hass, seconds, self.run)

    @callback
    def close(self):
        if self.stopped:
            return
        self.stopped = True
        if self._captures or self._loaded_captures or self._capture_lost:
            self._unverified.add(self.entry.entry_id)
            self.hass.async_create_task(self._flush(), eager_start=True)
        self._watch_missing({})
        self.generation += 1
        if self.cancel:
            self.cancel()
            self.cancel = None

    async def _flush(self):
        """Serialise the final usage evidence with the next observer."""
        async with self.lock:
            try:
                saved = await self.store.async_load()
                if saved:
                    recent = await self._recent_use(saved)
                    if recent != saved:
                        await async_save_history_confirmed(self.hass, self.store, recent)
                self._unverified.discard(self.entry.entry_id)
            except Exception:
                _LOGGER.warning("Unable to verify pending dashboard changes")

    async def run(self, _now=None, *, queued=False):
        async with self.lock:
            if queued:
                self._queued = False
            if self.stopped:
                return
            revision = self.generation
            try:
                await self.reconcile(revision)
            except Exception:
                # A partially loaded dashboard, registry or store must never
                # trigger an inferred removal or impair ordinary room advice.
                _LOGGER.debug("History cleanup suspended because usage could not be verified")

    async def _inventory(self, revision):
        cards, references = await _dashboards(self.hass)
        failures = getattr(cards, "failures", {})
        if revision == self.generation and not self.stopped and not self.hass.is_stopping:
            for path, reason in failures.items():
                if self._failures.get(path) != reason:
                    _LOGGER.warning(
                        "Could not read dashboard %r (%s). History cleanup suspended until retry",
                        path or "default", reason,
                    )
            self._failures = failures
            if failures:
                self.schedule(self._retry_delay)
                self._retry_delay = min(self._retry_delay * 2, _MAX_DASHBOARD_RETRY)
            else:
                self._retry_delay = _DASHBOARD_RETRY
        return cards, references

    async def active(self, cards, create=False):
        from .api import _external_history, _history_room_attributes, _resolve_history_room

        hass, entry = self.hass, self.entry
        registry = er.async_get(hass)
        active = set()
        plan = {}
        waiting = {}
        self.uncertain = getattr(cards, "uncertain", False)
        for advisor, selection in cards.items():
            resolved = _resolve_history_room(hass, advisor)
            if resolved is None:
                self.uncertain = True
                continue
            owner, room = resolved
            if owner.entry_id != entry.entry_id:
                continue
            sid = room.subentry_id
            existing = history_data(hass, entry.entry_id).get(sid, [])
            wanted = set(selection or ()) | {"decision"}
            fallback = getattr(cards, "hours", {}).get(advisor, 24)
            periods = getattr(cards, "periods", {}).get(advisor, {})
            hours = {key: periods.get(key, fallback) for key in wanted}
            implicit_missing = set()
            if selection is None or advisor in getattr(cards, "implicit", set()):
                from .history_support import configured_metrics
                attrs = _history_room_attributes(hass, entry, room, advisor)
                metrics = configured_metrics(attrs, hass.states)
                first = next((m for m in metrics if m["key"] == "co2_in"), metrics[0] if metrics else None)
                if first:
                    family = first["key"].split("_")[0]
                    for m in metrics:
                        key = m["key"]
                        if key.split("_")[0] == family:
                            wanted.add(key)
                            hours[key] = max(hours.get(key, 0), periods.get(None, fallback))
                # A default family can grow after the first provider response.
                # Explicitly empty lists never enter this branch.
                implicit_missing = {
                    key for key in HISTORY_METRICS
                    if (not first or key == "co2_in" or key.split("_")[0] == family)
                    and not allowed_metric(attrs, key)
                }
            # A deselection pauses the mirror, but data remains while *any*
            # saved history card for this room survives on any dashboard.
            active.update(history_sensor_unique_id(sid, metric) for metric in wanted.union(existing))
            plan[sid] = (wanted, hours)
            if create and (wanted.difference(existing) or implicit_missing):
                attrs = _history_room_attributes(hass, entry, room, advisor)
                unavailable = {key for key in wanted.difference(existing)
                               if key != "decision" and not allowed_metric(attrs, key)}
                # A direct HA source can fail over to a model which needs
                # a mirror. Inspect the active route on room events only.
                direct = {}
                for key in wanted.difference(existing, unavailable):
                    if not key.endswith("_out"):
                        continue
                    source_key = HISTORY_METRICS[key][3]
                    source = attrs.get(source_key)
                    if source and _external_history(hass, registry, source, hours[key]):
                        direct[source_key] = source
                if unavailable or implicit_missing or direct:
                    waiting[advisor] = (room, unavailable | implicit_missing, direct)
                missing = [
                    key for key in wanted.difference(existing) if key == "decision"
                    or (allowed_metric(attrs, key)
                        and not _external_history(hass, registry, attrs.get(HISTORY_METRICS[key][3]), hours[key]))
                ]
                if missing:
                    await async_enable_history(hass, entry, sid, missing)
        if create:
            self.plan = plan
            if self._failures:
                for advisor, (room, missing, direct) in self._waiting.items():
                    _, current, sources = waiting.get(advisor, (room, set(), {}))
                    waiting[advisor] = (room, missing | current, {**direct, **sources})
            self._watch_missing(waiting)
        return active

    async def reconcile(self, revision):
        hass, entry = self.hass, self.entry
        if entry.entry_id in hass.data[DOMAIN].get("history_load_errors", {}):
            return
        saved = await self.store.async_load()
        if saved is None:
            saved = {}
        if not isinstance(saved, dict) or not all(
            isinstance(k, str) and (v is None or (type(v) in (float, int) and math.isfinite(v) and v > 0))
            for k, v in saved.items()
        ):
            raise ValueError("invalid timestamps")
        if entry.entry_id in self._unverified:
            saved = dict.fromkeys(saved)
            await async_save_history_confirmed(hass, self.store, saved)
            self._unverified.discard(entry.entry_id)
        try:
            if self._captures or self._loaded_captures or self._capture_lost:
                recent = await self._recent_use(saved)
                if recent != saved:
                    await async_save_history_confirmed(hass, self.store, recent)
                    saved = recent
            cards, references = await self._inventory(revision)
            active = await self.active(cards, create=revision == self.generation)
            if revision != self.generation:
                # A superseded snapshot can prove use, never continuous absence.
                if self.uncertain:
                    raise ValueError("incomplete dashboard evidence")
                registry = er.async_get(hass)
                restored = saved.copy()
                for uid, since in saved.items():
                    if since is None:
                        continue
                    entity = registry.async_get_entity_id("sensor", DOMAIN, uid)
                    if uid in active or (entity and any(entity in ref for ref in references)):
                        restored[uid] = None
                if restored != saved:
                    await async_save_history_confirmed(hass, self.store, restored)
                return
            plans = hass.data[DOMAIN].setdefault("history_plan", {})
            previous = plans.get(entry.entry_id, {})
            updated = self.plan
            if self._failures:
                updated = _extend_plan(previous, self.plan)
            elif self.uncertain:
                updated = {**previous, **self.plan}
            plans[entry.entry_id] = updated
            if previous != updated:
                async_dispatcher_send(hass, f"{DOMAIN}_history_plan_{entry.entry_id}", previous, updated)
            if self.uncertain:
                raise ValueError("incomplete dashboard evidence")
        except Exception:
            # An unverifiable interval is not evidence that a card stayed
            # absent. Restart the full grace period once evidence is restored.
            if any(value is not None for value in saved.values()):
                await async_save_history_confirmed(hass, self.store, dict.fromkeys(saved))
            raise
        now = dt_util.utcnow().timestamp()
        settings = history_data(hass, entry.entry_id)
        owned = {history_sensor_unique_id(sid, m): (sid, m) for sid, keys in settings.items() for m in keys}
        # Legacy preview-created settings can predate the usage index. Give
        # them the full grace period from this first verified absence.
        # A normal entity card also counts as dashboard use. Its removal
        # starts the entire 24-hour grace period, even after a history card.
        registry = er.async_get(hass)
        for uid in owned.keys() - active:
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, uid)
            if entity_id and any(entity_id in ref for ref in references):
                active.add(uid)
        candidates = {
            uid: registry.async_get_entity_id("sensor", DOMAIN, uid)
            for uid in owned.keys() - active
        }
        if candidates:
            try:
                config = await async_hass_config_yaml(hass)
                loaded = _loaded_templates(hass)
                if loaded is None:
                    active.update(candidates)
                else:
                    active.update(await hass.async_add_executor_job(
                        _yaml_users, (config, loaded), candidates
                    ))
                    if not _templates_unchanged(hass, loaded):
                        active.update(candidates)
                from homeassistant.helpers.importlib import async_import_module

                for platform in ("automation", "homeassistant.scene", "script"):
                    await async_import_module(hass, f"homeassistant.components.{platform}")
                active.update(uid for uid, entity in candidates.items()
                              if entity and uid not in active and _known_use(hass, entity, references))
            except Exception:
                await async_save_history_confirmed(hass, self.store, dict.fromkeys(owned))
                raise
        state, due = _transition({k: saved.get(k) for k in owned}, active & owned.keys(), now)
        if revision != self.generation:
            return
        self._verification = {}
        try:
            for uid in due:
                if revision != self.generation or self.stopped:
                    return
                sid, metric = owned[uid]
                if await self.retire(sid, metric, uid, revision):
                    state.pop(uid)
                elif self.uncertain:
                    # The final read failed after the initial inventory was complete.
                    await async_save_history_confirmed(hass, self.store, dict.fromkeys(state))
                    return
                else:
                    state[uid] = now
        finally:
            self._verification = None
        if state != saved and revision == self.generation:
            await async_save_history_confirmed(hass, self.store, state)
        deadlines = [since + _DELAY for since in state.values() if since is not None]
        if revision == self.generation:
            self._cleanup_pending = bool(deadlines)
        if deadlines and revision == self.generation:
            self.schedule(max(1, min(deadlines) - now))

    async def retire(self, sid, metric, uid, revision):
        """Check usage again at commit time, never purge an original source."""
        from homeassistant.components.recorder import get_instance
        from homeassistant.helpers.importlib import async_import_module

        hass, entry = self.hass, self.entry
        for platform in ("automation", "homeassistant.scene", "script"):
            await async_import_module(hass, f"homeassistant.components.{platform}")
        domain = hass.data[DOMAIN]
        lock = domain.setdefault("history_enable_locks", {}).setdefault(entry.entry_id, asyncio.Lock())
        async with lock:
            entity_id = _owned(hass, entry, sid, metric, uid)
            if entity_id is None or not hass.services.has_service("recorder", "purge_entities"):
                return False
            recorder = get_instance(hass)
            if not callable(getattr(recorder, "async_clear_statistics", None)):
                return False
            batch = self._verification if self._verification is not None else {}
            if not batch:
                cards, references = await self._inventory(revision)
                active = await self.active(cards)
                if self.uncertain:
                    return False
                batch.update(references=references, active=active)
            references = batch["references"]
            config = await async_hass_config_yaml(hass)
            loaded = _loaded_templates(hass)
            if loaded is None or await hass.async_add_executor_job(_references, (config, loaded), entity_id):
                return False
            if (not _templates_unchanged(hass, loaded) or uid in batch["active"]
                    or _known_use(hass, entity_id, references)):
                return False
            settings = history_data(hass, entry.entry_id)
            before = list(settings.get(sid, ()))
            if metric not in before or revision != self.generation or hass.is_stopping:
                return False
            store = domain["history_stores"][entry.entry_id]
            remaining = [key for key in before if key != metric]
            await async_save_history_confirmed(hass, store, {**settings, sid: remaining})
            try:
                def still_unused():
                    return (
                        not self.stopped and not hass.is_stopping
                        and revision == self.generation
                        and _owned(hass, entry, sid, metric, uid) == entity_id
                        and _templates_unchanged(hass, loaded)
                        and not _known_use(hass, entity_id, references)
                    )

                if not still_unused():
                    return False
                valid, protected = await _verified_history(hass, [entity_id])
                if not still_unused():
                    return False
                if entity_id in valid:
                    # Make the final check visible to every purge path for
                    # this entity, including concurrent routine maintenance.
                    guards = domain.setdefault("history_retirements", {})
                    if entity_id in guards:
                        return False
                    guards[entity_id] = still_unused
                    try:
                        if not await _async_purge_ids(hass, [entity_id], keep_days=0):
                            return False
                    finally:
                        guards.pop(entity_id, None)
                    if not still_unused():
                        return False
                # Retire an unused helper even when the timeline is mixed.
                # Historical statistics without ownership proof remain with HA.
                if entity_id in valid and entity_id not in protected:
                    recorder.async_clear_statistics([entity_id])
                er.async_get(hass).async_remove(entity_id)
                settings[sid] = remaining
                domain.get("history_added", {}).get(entry.entry_id, {}).get(sid, set()).discard(metric)
                domain.get("history_pending", {}).get(entry.entry_id, {}).get(sid, {}).pop(metric, None)
                return True
            finally:
                if settings.get(sid) != remaining:
                    await async_save_history_confirmed(hass, store, settings)


async def async_interrupt_history(hass, entry):
    """A failed setup leaves no observer to prove continuous absence."""
    domain = hass.data.setdefault(DOMAIN, {})
    unverified = domain.setdefault("history_unverified", set())
    unverified.add(entry.entry_id)
    lock = domain.setdefault("history_usage_locks", {}).setdefault(entry.entry_id, asyncio.Lock())
    async with lock:
        try:
            store = Store(hass, 1, f"{DOMAIN}.history_usage.{entry.entry_id}")
            saved = await store.async_load()
            if isinstance(saved, dict) and any(value is not None for value in saved.values()):
                await async_save_history_confirmed(hass, store, dict.fromkeys(saved))
        except Exception:
            _LOGGER.warning("Unable to persist interrupted dashboard observation")
            return
        unverified.discard(entry.entry_id)


def finish_history_transfer(hass, entry, watcher=None):
    domain = getattr(hass, "data", {}).get(DOMAIN, {})
    if finish := domain.get("history_transfers", {}).pop(entry.entry_id, None):
        finish(watcher)


def _begin_transfer(hass, entry):
    """Cover both saves and device replacements while HA reloads an entry."""
    finish_history_transfer(hass, entry)
    domain = hass.data[DOMAIN]
    updates = _DashboardUpdates(hass)
    remove = hass.bus.async_listen(EVENT_LOVELACE_UPDATED, updates.record)
    remove_reload = _watch_definitions(hass, updates.record)
    tracker = domain.get("history_bindings", {}).get(entry.entry_id)
    unregister = tracker.watch_transfer() if tracker else None
    task = asyncio.current_task()
    transfers = domain.setdefault("history_transfers", {})

    def expire(_):
        if transfers.get(entry.entry_id) is finish:
            finish_history_transfer(hass, entry)

    def finish(watcher):
        if task:
            task.remove_done_callback(expire)
        remove()
        remove_reload()
        if unregister:
            unregister()
        if watcher:
            watcher._captures.extend(updates._captures)
            watcher._loaded_captures.extend(updates._loaded_captures)
            watcher._capture_lost |= updates._capture_lost
        elif updates._captures or updates._loaded_captures or updates._capture_lost:
            domain.setdefault("history_unverified", set()).add(entry.entry_id)

    transfers[entry.entry_id] = finish
    if task:
        task.add_done_callback(expire)


def watch_history(hass, entry):
    watcher = HistoryUsage(hass, entry)

    @callback
    def stop():
        if entry.disabled_by:
            # Flush an unknown interval before the next cleanup, even across a restart.
            watcher._capture_lost = True
        elif not hass.is_stopping:
            _begin_transfer(hass, entry)
        watcher.close()

    entry.async_on_unload(hass.bus.async_listen(EVENT_LOVELACE_UPDATED, watcher.changed))
    entry.async_on_unload(_watch_definitions(hass, watcher.changed))

    finish_history_transfer(hass, entry, watcher)
    entry.async_on_unload(async_at_started(hass, watcher.changed))
    entry.async_on_unload(stop)

