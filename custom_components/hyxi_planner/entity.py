"""Gemeenschappelijke basis voor de entiteiten."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.button import ButtonEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .ids import entity_id_for
from .runtime import PlannerRuntime

# Platform per basisklasse, voor de vaste entity-id.
_PLATFORMS = (
    (BinarySensorEntity, "binary_sensor"),
    (SensorEntity, "sensor"),
    (SwitchEntity, "switch"),
    (ButtonEntity, "button"),
)


def _platform_of(entity: Entity) -> str | None:
    for cls, platform in _PLATFORMS:
        if isinstance(entity, cls):
            return platform
    return None


class PlannerEntity(Entity):
    """Een entiteit op het apparaat HYXI Energieplanner."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, runtime: PlannerRuntime, key: str) -> None:
        self.runtime = runtime
        self._attr_translation_key = key
        self._attr_unique_id = f"{runtime.entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, runtime.entry.entry_id)},
            name="HYXI Energieplanner",
            manufacturer="HYXI Energieplanner",
            entry_type=DeviceEntryType.SERVICE,
        )
        platform = _platform_of(self)
        fixed = entity_id_for(platform, key) if platform else None
        if fixed:
            self.entity_id = fixed

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self.runtime.signal, self._update)
        )

    @callback
    def _update(self) -> None:
        self.async_write_ha_state()
