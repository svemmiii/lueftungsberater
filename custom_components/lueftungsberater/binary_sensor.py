"""Binary sensor platform for Lüftungsassistent."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.const import MATCH_ALL
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CONF_ENTRY_KIND,
    ENTRY_KIND_REMOTE,
    CONF_NINA_STATUS,
    CONF_WEATHER,
    CONF_WEATHER_DANGER,
    SUBENTRY_TYPE_ROOM,
)
from .coordinator import async_get_or_create_room_coordinator, get_room_coordinator
from .entity import LueftungsberaterRoomEntity
from .localization import reason_text
from .runtime import warning_source_configured


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register local recommendations and preserve existing danger entities."""
    if entry.data.get(CONF_ENTRY_KIND) == ENTRY_KIND_REMOTE:
        return
    has_warning_source = (
        warning_source_configured(entry)
        or bool(entry.data.get(CONF_WEATHER))
        or bool(entry.data.get(CONF_WEATHER_DANGER))
        or bool(entry.data.get(CONF_NINA_STATUS))
    )
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_TYPE_ROOM:
            continue
        # Local setup creates every evaluator before forwarding the platforms.
        # The optional sensor never starts an evaluation on its own.
        coordinator = get_room_coordinator(hass, entry, subentry)
        entities = []
        if has_warning_source:
            coordinator = await async_get_or_create_room_coordinator(hass, entry, subentry)
            entities.append(RoomDangerBinarySensor(entry, subentry, coordinator))
        if coordinator is None:
            continue
        entities.append(RoomRecommendationBinarySensor(entry, subentry, coordinator))
        async_add_entities(
            entities,
            config_subentry_id=subentry.subentry_id,
        )


class RoomDangerBinarySensor(LueftungsberaterRoomEntity, BinarySensorEntity):
    """Critical ventilation danger for one room."""

    _attr_entity_registry_visible_default = False

    _unrecorded_attributes = frozenset({MATCH_ALL})

    _attr_device_class = BinarySensorDeviceClass.SAFETY
    _attr_translation_key = "critical_danger"

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_critical_danger"

    @property
    def is_on(self):
        result = self.snapshot.result if self.snapshot else None
        return result is not None and result.safety_lock

    @property
    def extra_state_attributes(self):
        result = self.snapshot.result if self.snapshot else None
        if not result:
            return {}
        return {
            "reason": reason_text(
                result.reason_key,
                result.reason_args,
                self.hass.config.language,
                str(self.hass.config.units.temperature_unit),
            ),
            "reason_key": result.reason_key,
            "original_warning_text": result.original_reason,
        }


def recommendation_state(result, *, reliable=True) -> bool | None:
    """Map the final room action, independently of the card perspective."""
    if result is None:
        return None
    if result.safety_lock:
        return False
    if not reliable:
        return None
    color = result.room_status_color
    action = result.room_recommendation_key
    if color not in {"green", "yellow", "orange", "red"}:
        return None
    if action in {"room_good", "room_watch", "optional", "wait", "keep_closed",
                  "caution_keep_closed", "close_now", "better_close", "can_close"}:
        return False
    if action in {"open_now", "keep_open", "room_need", "room_urgent",
                  "room_keep_brief", "short_observation"} and color != "green":
        return True
    return None


class RoomRecommendationBinarySensor(LueftungsberaterRoomEntity, BinarySensorEntity):
    """Read-only recommendation. Never restore an old opening instruction."""

    _attr_entity_registry_enabled_default = True
    _attr_translation_key = "ventilation_recommended"
    _attr_icon = "mdi:window-open-variant"
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, entry, subentry, coordinator):
        super().__init__(entry, subentry, coordinator)
        self._attr_unique_id = f"{subentry.subentry_id}_ventilation_recommended"
        self._published = None

    @property
    def is_on(self) -> bool | None:
        return recommendation_state(
            self.snapshot.result if self.snapshot else None,
            reliable=self.coordinator.last_update_success,
        )

    @property
    def available(self) -> bool:
        return self.is_on is not None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self._published = self.is_on

    @callback
    def _handle_coordinator_update(self) -> None:
        value = self.is_on
        if value is not self._published:
            self._published = value
            self.async_write_ha_state()
