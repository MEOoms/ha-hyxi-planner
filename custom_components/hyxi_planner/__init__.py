"""HYXI Energieplanner: plant de thuisbatterij op stroomprijs, zon en verbruik."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import async_get_integration

from homeassistant.components import persistent_notification

from .ids import entity_id_for

from .const import (
    CONF_ENERGY_TAX,
    CONF_EXPORT_ENERGY_TAX,
    CONF_EXPORT_FACTOR,
    CONF_EXPORT_MARKUP,
    CONF_EXPORT_OFFSET,
    CONF_EXPORT_PRICE_SENSOR,
    CONF_EXPORT_VAT,
    CONF_MARKUP,
    CONF_VAT,
    DOMAIN,
)
from .runtime import PlannerRuntime

_LOGGER = logging.getLogger(__name__)

CARD_URL = "/hyxi_planner/hyxi-planner-card.js"

PLATFORMS = [Platform.SENSOR, Platform.SWITCH, Platform.BINARY_SENSOR, Platform.BUTTON]

type PlannerConfigEntry = ConfigEntry[PlannerRuntime]


async def async_setup_entry(hass: HomeAssistant, entry: PlannerConfigEntry) -> bool:
    """Start de planner."""
    await _async_register_card(hass)
    _fix_entity_ids(hass, entry)
    runtime = PlannerRuntime(hass, entry)
    entry.runtime_data = runtime
    # Eerst de entiteiten: de schakelaars zetten bij het herstellen van hun
    # toestand of de planner actief is en of de testmodus aan staat.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await runtime.async_start()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


def _fix_entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Zet bestaande entity-ids op de vaste namen (zonder ruimte- of huisnaam).

    Alleen ids die Home Assistant zelf heeft gemaakt met iets ervoor, zoals
    ``sensor.huis_ooms_hyxi_energieplanner_plan``. Een id die je zelf anders
    hebt genoemd, blijft staan. En alleen als de vaste naam nog vrij is.
    """
    registry = er.async_get(hass)
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        key = reg.unique_id.removeprefix(f"{entry.entry_id}_")
        wanted = entity_id_for(reg.domain, key)
        if not wanted or reg.entity_id == wanted:
            continue
        if not reg.entity_id.endswith("_" + wanted.split(".", 1)[1]):
            continue  # zelf gekozen naam: niet aankomen
        if registry.async_get(wanted) is not None:
            _LOGGER.warning("Kan %s niet hernoemen naar %s: bestaat al", reg.entity_id, wanted)
            continue
        _LOGGER.info("Entity-id %s wordt %s", reg.entity_id, wanted)
        registry.async_update_entity(reg.entity_id, new_entity_id=wanted)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Zet oude instellingen om naar de huidige vorm."""
    if entry.version > 1:
        return False
    if entry.version == 1 and entry.minor_version < 2:
        options, exact = migrate_price_options(dict(entry.options))
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
        if not exact:
            persistent_notification.async_create(
                hass,
                "De stap Stroomprijzen is vernieuwd: afname en teruglevering hebben nu "
                "elk een sensor met opslag, energiebelasting en btw. Je oude "
                "terugleverinstelling kon niet precies worden overgenomen. Controleer "
                "**HYXI Energieplanner → Configureren → Stroomprijzen**, deel "
                "Teruglevering.",
                title="HYXI Energieplanner: controleer de terugleverprijs",
                notification_id=f"{DOMAIN}_prijzen_omgezet",
            )
        _LOGGER.info("Prijsinstellingen omgezet naar versie 1.2 (exact: %s)", exact)
    return True


def migrate_price_options(options: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Oude prijsinstellingen (soort prijs, factor, vaste vergoeding) omzetten.

    Oud: inkoop = sensor (all-in) of (sensor + opslag + belasting) x btw;
    teruglevering = factor x kale prijs + vaste vergoeding, of de
    terugleversensor + vaste vergoeding.
    Nieuw: per richting (sensor + opslag + belasting) x (1 + btw).
    Geeft de nieuwe opties en of de omzetting precies hetzelfde rekent.
    """
    price_type = options.pop("price_type", "spot")
    factor = float(options.pop(CONF_EXPORT_FACTOR, 1.0))
    offset = float(options.pop(CONF_EXPORT_OFFSET, 0.0))
    options.setdefault(CONF_VAT, 21.0)  # oude standaardwaarde
    has_export_sensor = bool(options.get(CONF_EXPORT_PRICE_SENSOR))
    if price_type == "all_in":
        options[CONF_MARKUP] = 0.0
        options[CONF_ENERGY_TAX] = 0.0
        options[CONF_VAT] = 0.0
        exact = has_export_sensor
    else:
        exact = has_export_sensor or factor == 1.0
    options[CONF_EXPORT_MARKUP] = offset
    options[CONF_EXPORT_ENERGY_TAX] = 0.0
    options[CONF_EXPORT_VAT] = 0.0
    return options, exact


async def async_unload_entry(hass: HomeAssistant, entry: PlannerConfigEntry) -> bool:
    """Stop de planner en geef de batterij terug aan de omvormer."""
    await entry.runtime_data.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: PlannerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_register_card(hass: HomeAssistant) -> None:
    """Lever de tijdlijnkaart mee, zodat er geen losse kaart geinstalleerd hoeft."""
    if hass.data.get(f"{DOMAIN}_card"):
        return
    hass.data[f"{DOMAIN}_card"] = True
    path = Path(__file__).parent / "www" / "hyxi-planner-card.js"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(path), cache_headers=False)]
    )
    integration = await async_get_integration(hass, DOMAIN)
    add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")
