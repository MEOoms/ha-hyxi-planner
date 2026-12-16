"""Binaire sensor: wijkt de batterij af van het plan?"""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PlannerConfigEntry
from .entity import PlannerEntity
from .runtime import PlannerRuntime

# Afwijking tussen echte en geplande SOC waarboven het plan "niet gevolgd" is.
DEVIATION_PCT = 10.0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PlannerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([PlanDeviationSensor(entry.runtime_data)])


class PlanDeviationSensor(PlannerEntity, BinarySensorEntity):
    """Aan (probleem) als de echte SOC meer dan 10 procentpunt van het plan afwijkt."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "plan_deviation")

    @property
    def is_on(self) -> bool | None:
        planned = self.runtime.planned_soc_now()
        actual = self.runtime.soc()
        if planned is None or actual is None:
            return None
        return abs(actual - planned) > DEVIATION_PCT

    @property
    def extra_state_attributes(self) -> dict[str, float | None]:
        planned = self.runtime.planned_soc_now()
        actual = self.runtime.soc()
        return {
            "geplande_soc": None if planned is None else round(planned, 1),
            "echte_soc": actual,
        }
