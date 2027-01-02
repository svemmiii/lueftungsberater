"""Lüftungsassistent integration."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import LOVELACE_DATA, MODE_STORAGE
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.collection import ItemNotFound
from homeassistant.helpers.start import async_at_started

from .language_packs import async_prepare_language
from .airing import async_get_or_create_tracker, async_stop_entry_trackers
from .auto_providers import clear_auto_provider_cache
from .air_quality import async_get_or_create_air_quality_tracker, async_stop_air_quality_tracker
from .areas import async_sync_room_device_areas
from .api import (
    async_clear_remote_access,
    async_register_api,
)
from .co2 import async_get_or_create_co2_tracker, async_stop_entry_co2_trackers
from .compat import pin_subentry_capabilities
from .mold import async_get_or_create_mold_tracker, async_stop_entry_mold_trackers
from .history import async_cleanup_legacy_room_history
from . import history_bindings
from .history_usage import async_interrupt_history, finish_history_transfer, watch_history
from .recorder_maintenance import (
    async_purge_recorder_history,
    async_refresh_recorder_entity_index,
    async_register_recorder_retention,
    async_remove_recorder_entity_index,
    recorder_maintenance_lock,
)
from .notifications import clear_assistant_notification_state
from .outside import async_get_or_create_outside_coordinator, async_stop_outside_coordinator
from .storage_cleanup import async_cleanup_orphaned_room_stores, async_remove_entry_stores
from .safety_state import async_remove_persistent_safety_state
from .coordinator import (
    async_get_or_create_room_coordinator,
    async_stop_entry_coordinators,
)
from .const import (
    CONF_ENTRY_KIND,
    CONF_REMOTE_HOST,
    CONF_WEATHER,
    CONF_WEATHER_SOURCE_MODE,
    WEATHER_SOURCE_AUTO,
    WEATHER_SOURCE_MANUAL,
    CONF_WARNING_SOURCE,
    CONF_WARNING_SOURCE_MODE,
    WARNING_SOURCE_NONE,
    WARNING_SOURCE_AUTO,
    WARNING_SOURCE_AUTO_PLUS_MANUAL,
    CONF_NIGHT_START_HOUR,
    CONF_NIGHT_START_TIME,
    CONF_NIGHT_END_TIME,
    CONF_REMOTE_CLIENT_ID,
    CONF_REMOTE_ROOM_SHARE,
    CONF_NOTIFY_TRIGGERS,
    CONF_ROOM_NOTIFY_TRIGGERS,
    DEFAULT_NIGHT_START_HOUR,
    DEFAULT_NIGHT_END_TIME,
    DOMAIN,
    ENTRY_KIND_LOCAL,
    ENTRY_KIND_REMOTE,
    NOTIFY_TRIGGER_AIRING_RECOMMENDED,
    NOTIFY_TRIGGER_AIRING_FINISHED,
    LEGACY_NOTIFY_KEYS,
    INTEGRATION_VERSION,
    PLATFORMS,
    SUBENTRY_TYPE_ROOM,
    entry_kind,
)
from .remote import (
    async_get_or_create_remote_coordinator,
    async_stop_remote_coordinator,
)
from .remote_devices import async_clear_remote_device_sync_cache, async_sync_remote_room_devices
from .providers import async_clear_nina_details_cache

_LOGGER = logging.getLogger(__name__)

FRONTEND_URL = "/lueftungsberater/frontend"
FRONTEND_FILE = "lueftungsberater-card.js"
FRONTEND_VERSION = INTEGRATION_VERSION
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def _async_register_frontend(hass: HomeAssistant) -> None:
    """Serve and automatically register the dashboard cards."""
    frontend_dir = Path(__file__).parent / "frontend"

    domain_data = hass.data.setdefault(DOMAIN, {})
    if not domain_data.get("frontend_static_path_registered"):
        try:
            await hass.http.async_register_static_paths(
                [StaticPathConfig(FRONTEND_URL, str(frontend_dir), False)]
            )
        except RuntimeError:
            # Do not hide unexpected HTTP registration failures. Multiple config
            # entries/reloads are handled by our own domain flag, so a remaining
            # RuntimeError is diagnostic information worth surfacing. The core
            # integration can still load; only the custom card path may be broken.
            _LOGGER.exception(
                "Unable to register Lüftungsassistent frontend path %s",
                FRONTEND_URL,
            )
            return
        domain_data["frontend_static_path_registered"] = True

    lovelace = hass.data.get(LOVELACE_DATA)
    if lovelace is None:
        _LOGGER.warning("Lovelace is unavailable; card resource was not registered")
        return

    if lovelace.resource_mode != MODE_STORAGE:
        _LOGGER.warning(
            "Lovelace resources are not in storage mode. Register %s/%s manually.",
            FRONTEND_URL,
            FRONTEND_FILE,
        )
        return

    resources = lovelace.resources
    await resources.async_get_info()

    base_url = f"{FRONTEND_URL}/{FRONTEND_FILE}"
    wanted_url = f"{base_url}?v={FRONTEND_VERSION}"

    existing = None
    for resource in resources.async_items():
        resource_url = str(resource.get("url", ""))
        if resource_url.split("?", 1)[0] == base_url:
            existing = resource
            break

    if existing is None:
        await resources.async_create_item({"res_type": "module", "url": wanted_url})
        _LOGGER.info("Registered Lüftungsassistent dashboard cards")
        return

    if existing.get("url") != wanted_url or existing.get("type") != "module":
        await resources.async_update_item(
            existing["id"],
            {"res_type": "module", "url": wanted_url},
        )
        _LOGGER.info(
            "Updated Lüftungsassistent dashboard cards to frontend %s",
            FRONTEND_VERSION,
        )


async def _async_remove_frontend_resource_if_unused(hass: HomeAssistant) -> None:
    """Remove the auto-created Lovelace resource after the last entry is gone."""
    if hass.config_entries.async_entries(DOMAIN):
        return

    lovelace = hass.data.get(LOVELACE_DATA)
    if lovelace is None or lovelace.resource_mode != MODE_STORAGE:
        return

    resources = lovelace.resources
    await resources.async_get_info()
    base_url = f"{FRONTEND_URL}/{FRONTEND_FILE}"
    for resource in list(resources.async_items()):
        resource_url = str(resource.get("url", ""))
        if resource_url.split("?", 1)[0] != base_url:
            continue
        try:
            await resources.async_delete_item(resource["id"])
        except (KeyError, ValueError, ItemNotFound):
            _LOGGER.warning(
                "Unable to remove Lüftungsassistent Lovelace resource %s",
                resource,
                exc_info=True,
            )
        else:
            _LOGGER.info("Removed Lüftungsassistent dashboard card resource")
        break


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate Lüftungsassistent config entries without guessing replacements."""
    updates: dict[str, object] = {}

    if entry.version == 1 and entry.minor_version < 2:
        # v0.6.12 briefly assigned random local unique IDs. A ConfigEntry unique
        # ID must be stable and identify a real device/service, so remove only
        # that known temporary format. The normal entry_id remains untouched.
        if (
            entry_kind(entry) == ENTRY_KIND_LOCAL
            and isinstance(entry.unique_id, str)
            and entry.unique_id.startswith("local:")
        ):
            updates["unique_id"] = None

    if entry.version == 1 and entry.minor_version < 3:
        # v0.6.20 uses Home Assistant's notify entity action exclusively. Old
        # Companion-App-specific service/vibration options are removed rather
        # than guessed into a new target. A configured notify_target survives.
        cleaned_data = dict(entry.data)
        for key in LEGACY_NOTIFY_KEYS:
            cleaned_data.pop(key, None)
        if cleaned_data != dict(entry.data):
            updates["data"] = cleaned_data
        updates["minor_version"] = 3

    if entry.version == 1 and entry.minor_version < 4:
        # v0.6.23 changes which config-entry kinds support room subentries.
        # Persist the kind for older Tailscale entries which predate the marker
        # so Home Assistant can always expose them as read-only afterwards.
        cleaned_data = dict(updates.get("data", entry.data))
        if cleaned_data.get(CONF_REMOTE_HOST) and not cleaned_data.get(CONF_ENTRY_KIND):
            cleaned_data[CONF_ENTRY_KIND] = ENTRY_KIND_REMOTE
            updates["data"] = cleaned_data
        updates["minor_version"] = 4

    if entry.version == 1 and entry.minor_version < 5:
        # v0.6.24 uses a real time selector for the per-room night hint. Keep
        # existing hour choices without changing behaviour.
        for subentry in entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_TYPE_ROOM:
                continue
            data = dict(subentry.data)
            if CONF_NIGHT_START_TIME not in data:
                try:
                    hour = int(data.get(CONF_NIGHT_START_HOUR, DEFAULT_NIGHT_START_HOUR))
                except (TypeError, ValueError):
                    hour = DEFAULT_NIGHT_START_HOUR
                data[CONF_NIGHT_START_TIME] = f"{max(0, min(23, hour)):02d}:00"
                data.pop(CONF_NIGHT_START_HOUR, None)
                hass.config_entries.async_update_subentry(entry, subentry, data=data)
        updates["minor_version"] = 5


    if entry.version == 1 and entry.minor_version < 6:
        # v0.7.0 adds a configurable end time for night advice and explicit
        # per-room remote sharing. Existing rooms stay shared so active remote
        # setups do not silently lose access; newly created rooms default off.
        for subentry in entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_TYPE_ROOM:
                continue
            data = dict(subentry.data)
            changed = False
            if CONF_NIGHT_END_TIME not in data:
                data[CONF_NIGHT_END_TIME] = DEFAULT_NIGHT_END_TIME
                changed = True
            if CONF_REMOTE_ROOM_SHARE not in data:
                data[CONF_REMOTE_ROOM_SHARE] = True
                changed = True
            if changed:
                hass.config_entries.async_update_subentry(entry, subentry, data=data)
        cleaned_data = dict(updates.get("data", entry.data))
        if entry_kind(entry) == ENTRY_KIND_REMOTE or cleaned_data.get(CONF_REMOTE_HOST):
            cleaned_data[CONF_ENTRY_KIND] = ENTRY_KIND_REMOTE
            cleaned_data.setdefault(CONF_REMOTE_CLIENT_ID, entry.entry_id)
            updates["data"] = cleaned_data
        updates["minor_version"] = 6

    if entry.version == 1 and entry.minor_version < 7:
        # v0.7.1 republishes per-entry subentry capabilities after pinning them.
        # This makes Home Assistant's parent picker immediately see remote peers
        # as read-only instead of retaining a stale cached room capability.
        updates["minor_version"] = 7

    if entry.version == 1 and entry.minor_version < 8:
        # v0.7.2 separates assistant-wide warnings from opt-in room ventilation
        # notifications. Do not silently enable room messages for every room.
        cleaned_data = dict(updates.get("data", entry.data))
        configured = cleaned_data.get(CONF_NOTIFY_TRIGGERS)
        if isinstance(configured, str):
            configured = [configured]
        if isinstance(configured, (list, tuple, set)):
            cleaned_data[CONF_NOTIFY_TRIGGERS] = [
                item
                for item in configured
                if item not in {
                    NOTIFY_TRIGGER_AIRING_RECOMMENDED,
                    NOTIFY_TRIGGER_AIRING_FINISHED,
                }
            ]
            updates["data"] = cleaned_data
        for subentry in entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_TYPE_ROOM:
                continue
            data = dict(subentry.data)
            if CONF_ROOM_NOTIFY_TRIGGERS not in data:
                data[CONF_ROOM_NOTIFY_TRIGGERS] = []
                hass.config_entries.async_update_subentry(entry, subentry, data=data)
        updates["minor_version"] = 8


    if entry.version == 1 and entry.minor_version < 9:
        # Older room subentries used the editable room title as unique_id. Home
        # Assistant requires unique IDs to be stable and not user-changeable.
        # Room entities already use the generated subentry_id, so clear the
        # obsolete name-based subentry unique IDs without changing any entity
        # identity or stored room data.
        for subentry in entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_TYPE_ROOM:
                continue
            if subentry.unique_id is not None:
                hass.config_entries.async_update_subentry(
                    entry, subentry, unique_id=None
                )
        updates["minor_version"] = 9

    if entry.version == 1 and entry.minor_version < 14:
        # Keep existing weather choices and supplement configured warnings on migration.
        cleaned_data = dict(updates.get("data", entry.data))
        if entry_kind(entry) == ENTRY_KIND_LOCAL:
            if CONF_WEATHER_SOURCE_MODE not in cleaned_data:
                cleaned_data[CONF_WEATHER_SOURCE_MODE] = (
                    WEATHER_SOURCE_MANUAL
                    if str(cleaned_data.get(CONF_WEATHER) or "").strip()
                    else WEATHER_SOURCE_AUTO
                )
            if CONF_WARNING_SOURCE_MODE not in cleaned_data:
                warning_source = str(cleaned_data.get(CONF_WARNING_SOURCE) or "").strip()
                cleaned_data[CONF_WARNING_SOURCE_MODE] = (
                    WARNING_SOURCE_AUTO_PLUS_MANUAL
                    if warning_source and warning_source != WARNING_SOURCE_NONE
                    else WARNING_SOURCE_AUTO
                )
            updates["data"] = cleaned_data
        updates["minor_version"] = 14

    if entry.version == 1 and entry.minor_version < 15:
        # Align the stored schema version without rewriting normal room data.
        updates["minor_version"] = 15

    if entry.version == 1 and entry.minor_version < 16:
        if entry_kind(entry) == ENTRY_KIND_LOCAL:
            from .station_migration import async_remove_legacy_stations
            try:
                async_remove_legacy_stations(hass, entry)
            except Exception:
                _LOGGER.exception("Station migration failed for entry %s", entry.entry_id)
                return False
        updates["minor_version"] = 16

    # Pin before async_update_entry: the update event serializes the ConfigEntry
    # for the frontend, so its supported_subentry_types must already be correct.
    pin_subentry_capabilities(entry)
    if updates:
        hass.config_entries.async_update_entry(entry, **updates)
    return True


async def _async_cleanup_runtime_after_failed_setup(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Discard runtime objects created by a setup attempt that did not finish."""
    if entry_kind(entry) == ENTRY_KIND_REMOTE:
        await async_stop_remote_coordinator(hass, entry)
        async_clear_remote_device_sync_cache(hass, entry)
        async_clear_remote_access(hass, entry.entry_id)
        async_clear_nina_details_cache(hass, entry)
        clear_auto_provider_cache(hass, entry)
        return

    # Each stop helper pops before/while shutting down, so this rollback is safe
    # even when only some factories completed. It is intentionally separate from
    # async_unload_entry: Home Assistant does not call the integration's normal
    # unload hook when setup itself raises.
    await async_stop_entry_coordinators(hass, entry)

    await async_stop_outside_coordinator(hass, entry)

    await async_stop_air_quality_tracker(hass, entry)
    await async_stop_entry_trackers(hass, entry)
    await async_stop_entry_co2_trackers(hass, entry)
    await async_stop_entry_mold_trackers(hass, entry)
    async_clear_remote_access(hass, entry.entry_id)
    async_clear_nina_details_cache(hass, entry)
    clear_auto_provider_cache(hass, entry)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one local or Tailscale-remote Lüftungsassistent entry."""
    loaded = False
    try:
        loaded = await _async_setup_entry(hass, entry)
        return loaded
    finally:
        finish_history_transfer(hass, entry)
        if not loaded and entry_kind(entry) == ENTRY_KIND_LOCAL and hasattr(hass, "data"):
            await async_interrupt_history(hass, entry)


async def _async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    # Keep Home Assistant's per-entry subentry capability cache in sync with
    # our local-vs-remote model. Remote/Tailscale peers are read-only.
    pin_subentry_capabilities(entry)

    await async_prepare_language(hass, hass.config.language)
    await _async_register_frontend(hass)
    async_register_api(hass)

    kind = entry_kind(entry)
    if kind == ENTRY_KIND_REMOTE:
        try:
            coordinator = await async_get_or_create_remote_coordinator(hass, entry)
            # Receiving Home Assistants deliberately keep remote measurements
            # transient: no mirrored entities, recorder rows or histories are
            # created. Only lightweight room cards are mirrored into the device
            # registry so the remote connection remains visible without the old
            # duplicate Remote-HA -> Lüftungsassistent hierarchy.
            async_sync_remote_room_devices(hass, entry, coordinator.data)

            # A coordinator without entities needs a listener both to keep polling
            # active and to keep the lightweight room topology in sync. Remote
            # reauth/reconfigure reloads are owned by the config flow itself; do
            # not add an update listener here or HA 2026.6+ can double-reload.
            entry.async_on_unload(
                coordinator.async_add_listener(
                    lambda: async_sync_remote_room_devices(
                        hass, entry, coordinator.data
                    )
                )
            )
            return True
        except (Exception, asyncio.CancelledError):
            await _async_cleanup_runtime_after_failed_setup(hass, entry)
            raise

    platform_setup_attempted = False
    try:
        from .history_support import async_load_history
        await async_load_history(hass, entry)
        await async_cleanup_legacy_room_history(hass)
        # A removed room no longer has runtime objects on reload; clean its compact
        # per-room stores before creating the remaining trackers.
        try:
            await async_cleanup_orphaned_room_stores(hass, entry)
        except Exception:  # noqa: BLE001 - best-effort storage housekeeping
            _LOGGER.warning("Optional room storage cleanup failed for %s", entry.entry_id, exc_info=True)

        await async_get_or_create_air_quality_tracker(hass, entry)
        await async_get_or_create_outside_coordinator(hass, entry)
        room_coordinators = []
        for subentry in entry.subentries.values():
            if subentry.subentry_type == SUBENTRY_TYPE_ROOM:
                await async_get_or_create_tracker(hass, entry, subentry)
                await async_get_or_create_co2_tracker(hass, entry, subentry)
                await async_get_or_create_mold_tracker(hass, entry, subentry)
                room_coordinators.append(
                    await async_get_or_create_room_coordinator(hass, entry, subentry)
                )

        # Assistant-wide safety notifications inspect every configured room. Release
        # them only after all coordinators have completed their first refresh so an
        # as-yet-unstarted room can never be interpreted as a closed room.
        for coordinator in room_coordinators:
            coordinator.enable_notifications()

        # Mark the attempt before awaiting: Home Assistant may have forwarded a
        # subset of platforms before a later platform raises. Roll those partial
        # forwards back as well, instead of only cleaning up after a completely
        # successful async_forward_entry_setups() call.
        platform_setup_attempted = True
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        # Room devices exist after platform setup. Apply only area choices explicitly
        # managed by v0.9.4; legacy rooms without an area key are left untouched.
        async_sync_room_device_areas(hass, entry)
        watch_history(hass, entry)
        entry.async_on_unload(entry.add_update_listener(_async_reload))
        _schedule_recorder_maintenance(hass, entry)
        return True
    except (Exception, asyncio.CancelledError):
        if platform_setup_attempted:
            try:
                await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
            except Exception:  # noqa: BLE001 - preserve the original setup failure
                _LOGGER.debug(
                    "Unable to unload platforms after failed Lüftungsassistent setup",
                    exc_info=True,
                )
        await _async_cleanup_runtime_after_failed_setup(hass, entry)
        raise


async def _async_initial_recorder_maintenance(hass: HomeAssistant, entry: ConfigEntry) -> None:
    try:
        async with recorder_maintenance_lock(hass):
            await async_refresh_recorder_entity_index(hass, entry)
            await async_purge_recorder_history(hass, {entry.entry_id})
    except Exception:
        _LOGGER.warning("Optional Recorder maintenance failed for %s", entry.entry_id, exc_info=True)


@callback
def _schedule_recorder_maintenance(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Recorder cannot drain its queue until Home Assistant has started."""
    @callback
    def start(_hass: HomeAssistant) -> None:
        try:
            entry.async_on_unload(async_register_recorder_retention(hass, entry))
        except Exception:
            _LOGGER.warning("Unable to schedule daily Recorder maintenance for %s", entry.entry_id, exc_info=True)
        entry.async_create_background_task(
            hass, _async_initial_recorder_maintenance(hass, entry),
            f"Lüftungsassistent initial Recorder maintenance {entry.entry_id}", eager_start=False,
        )

    entry.async_on_unload(async_at_started(hass, start))


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload integration after config/subentry changes."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload local platforms/trackers or a remote coordinator."""
    if entry_kind(entry) == ENTRY_KIND_REMOTE:
        await async_stop_remote_coordinator(hass, entry)
        async_clear_remote_device_sync_cache(hass, entry)
        async_clear_remote_access(hass, entry.entry_id)
        async_clear_nina_details_cache(hass, entry)
        clear_auto_provider_cache(hass, entry)
        return True

    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await async_stop_entry_coordinators(hass, entry)

        await async_stop_outside_coordinator(hass, entry)

        await async_stop_air_quality_tracker(hass, entry)
        await async_stop_entry_trackers(hass, entry)
        await async_stop_entry_co2_trackers(hass, entry)
        await async_stop_entry_mold_trackers(hass, entry)
        async_clear_remote_access(hass, entry.entry_id)
        async_clear_nina_details_cache(hass, entry)
        clear_auto_provider_cache(hass, entry)
    return unloaded

async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove persistent data owned by an uninstalled config entry."""
    finish_history_transfer(hass, entry)
    if lock := hass.data.get(DOMAIN, {}).get("history_usage_locks", {}).get(entry.entry_id):
        # Wait for the retiring observer's last save before removing its store.
        async with lock:
            pass
    # Normal config-entry reloads intentionally retain the in-memory assistant
    # warning fingerprint to avoid duplicate pushes. Permanent removal is the
    # point where that transient state must be discarded.
    clear_assistant_notification_state(hass, entry.entry_id)
    async_clear_remote_access(hass, entry.entry_id)

    await async_remove_persistent_safety_state(hass, entry.entry_id)
    if entry_kind(entry) == ENTRY_KIND_REMOTE:
        async_clear_remote_device_sync_cache(hass, entry)
        async_clear_nina_details_cache(hass, entry)
        clear_auto_provider_cache(hass, entry)
        await _async_remove_frontend_resource_if_unused(hass)
        return

    # The config entry has already been removed from Home Assistant here. The
    # recorder index therefore supplies former entity IDs which the registry can
    # no longer enumerate. Purge those first, then remove every compact Store.
    await async_remove_recorder_entity_index(hass, entry.entry_id)
    for key in ("history_enabled", "history_stores", "history_added", "history_pending",
                "history_plan", "history_enable_locks", "history_retry_adders", "history_adders",
                "history_load_errors", "history_usage_locks"):
        hass.data.get(DOMAIN, {}).get(key, {}).pop(entry.entry_id, None)
    hass.data.get(DOMAIN, {}).get("history_unverified", set()).discard(entry.entry_id)
    await history_bindings.async_remove_bindings(hass, entry)
    await async_remove_entry_stores(hass, entry.entry_id)
    async_clear_nina_details_cache(hass, entry)
    clear_auto_provider_cache(hass, entry)
    await _async_remove_frontend_resource_if_unused(hass)
