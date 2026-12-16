"""Schakelaars: planner aan/uit en testmodus."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import PlannerConfigEntry
from .entity import PlannerEntity
from .runtime import PlannerRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PlannerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    async_add_entities([EnabledSwitch(runtime), DryRunSwitch(runtime)])


class EnabledSwitch(PlannerEntity, SwitchEntity, RestoreEntity):
    """Hoofdschakelaar. Standaard uit."""

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "enabled")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self.runtime.enabled = last is not None and last.state == "on"

    @property
    def is_on(self) -> bool:
        return self.runtime.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.runtime.enabled = True
        await self.runtime.async_tick()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.runtime.enabled = False
        await self.runtime.async_release()
        await self.runtime.async_tick()


class DryRunSwitch(PlannerEntity, SwitchEntity, RestoreEntity):
    """Testmodus: alleen tonen wat de planner zou doen. Standaard aan."""

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "dry_run")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self.runtime.dry_run = last is None or last.state != "off"

    @property
    def is_on(self) -> bool:
        return self.runtime.dry_run

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.runtime.async_release()
        self.runtime.dry_run = True
        await self.runtime.async_tick()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.runtime.dry_run = False
        self.runtime.last_sent = None  # direct het actuele commando sturen
        await self.runtime.async_tick()
