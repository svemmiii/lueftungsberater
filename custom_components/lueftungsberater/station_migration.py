"""Remove registry objects created by the station platforms through v0.11.7."""
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN

_SUFFIXES = {"sensor": {"co2", "temperature", "humidity", "rssi", "hops", "latency", "retries"},
             "binary_sensor": {"online"}}


def async_remove_legacy_stations(hass, entry) -> None:
    devices, entities = dr.async_get(hass), er.async_get(hass)
    stations = {s.subentry_id for s in entry.subentries.values() if s.subentry_type == "station"}
    active = set(entry.subentries) - stations
    # Reassign surviving entities before a device move can trigger HA registry cleanup.
    for row in tuple(er.async_entries_for_config_entry(entities, entry.entry_id)):
        prefix, _, suffix = row.unique_id.rpartition("_")
        if row.platform == DOMAIN and prefix in stations and suffix in _SUFFIXES.get(row.domain, ()):
            entities.async_remove(row.entity_id)
        elif row.config_subentry_id in stations:
            entities.async_update_entity(row.entity_id, config_subentry_id=None)
    for device in tuple(dr.async_entries_for_config_entry(devices, entry.entry_id)):
        identifiers = device.identifiers
        legacy = bool(identifiers) and all(
            domain == DOMAIN and (key.startswith("station:") or key == f"{entry.entry_id}:hardware_master")
            for domain, key in identifiers
        )
        subentry = getattr(device, "config_subentry_id", None)
        links = {subentry} if hasattr(device, "config_entry_id") else device.config_entries_subentries.get(entry.entry_id, set())
        if legacy and not links.intersection(active):
            owned = getattr(device, "config_entry_id", None)
            exclusive = owned == entry.entry_id if owned else device.config_entries == {entry.entry_id}
            rows = er.async_entries_for_device(entities, device.id, include_disabled_entities=True)
            for row in rows:
                prefix, _, suffix = row.unique_id.rpartition("_")
                if (row.platform == DOMAIN and row.config_entry_id == entry.entry_id
                        and prefix not in active and suffix in _SUFFIXES.get(row.domain, ())):
                    entities.async_remove(row.entity_id)
            children = (dr.async_entries_for_parent_device(devices, device.id)
                        if hasattr(dr, "async_entries_for_parent_device") else ())
            if exclusive and not children and not er.async_entries_for_device(entities, device.id, include_disabled_entities=True):
                devices.async_remove_device(device.id)
                continue
        # In newer HA, removal cascades to devices owned by the subentry.
        # Preserve any remaining device, including one reused by another platform.
        if links.intersection(stations):
            if hasattr(device, "config_entry_id"):
                devices.async_update_device(device.id, new_config_subentry_id=None)
            elif not (links - stations) and device.config_entries == {entry.entry_id}:
                devices.async_update_device(device.id, add_config_entry_id=entry.entry_id, add_config_subentry_id=None)
    for station_id in stations:
        hass.config_entries.async_remove_subentry(entry, station_id)
