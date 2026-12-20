"""Knop: direct opnieuw plannen."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PlannerConfigEntry
from .entity import PlannerEntity
from .runtime import PlannerRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PlannerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        [ReplanButton(entry.runtime_data), ResetSavingsButton(entry.runtime_data)]
    )


class ReplanButton(PlannerEntity, ButtonEntity):
    """Maak nu een nieuw plan (normaal gebeurt dat elk kwartier)."""

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "replan")

    async def async_press(self) -> None:
        await self.runtime.async_replan()


class ResetSavingsButton(PlannerEntity, ButtonEntity):
    """Zet de totale besparing op 0 en begin vanaf vandaag opnieuw te tellen."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "reset_savings")

    async def async_press(self) -> None:
        await self.runtime.async_reset_savings()
