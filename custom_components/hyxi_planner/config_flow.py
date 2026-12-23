"""Setup-wizard en instellingen voor HYXI Energieplanner.

Alle instellingen staan in de options van de config entry, zodat elke stap uit
de wizard later via Instellingen > Apparaten en diensten > Configureren aan te
passen is. De geavanceerde instellingen staan alleen in dat menu.
"""

from __future__ import annotations

from typing import Any

try:
    import probatio as vol
except ImportError:  # Home Assistant voor de overstap naar probatio
    import voluptuous as vol  # type: ignore[no-redef]
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from .const import (
    CONF_ALLOW_EXPORT_DISCHARGE,
    CONF_CAPACITY_WH,
    CONF_CHARGE_EFF,
    CONF_DEADBAND_W,
    CONF_DISCHARGE_EFF,
    CONF_ENERGY_TAX,
    CONF_EXPORT_ENERGY_TAX,
    CONF_EXPORT_MARKUP,
    CONF_EXPORT_PRICE_SENSOR,
    CONF_FORECAST_PRICE_SENSOR,
    CONF_EXPORT_VAT,
    CONF_FALLBACK_LOAD_W,
    CONF_MIN_LOAD_W,
    CONF_GOAL,
    CONF_GRID_POWER,
    CONF_HORIZON_H,
    CONF_HYXI_DEVICE,
    CONF_INVERT_GRID,
    CONF_LOAD_POWER,
    CONF_LOAD_WEEKS,
    CONF_MARKUP,
    CONF_MAX_CHARGE_W,
    CONF_MAX_DISCHARGE_W,
    CONF_MAX_IMPORT_W,
    CONF_MODE_COOLDOWN_S,
    CONF_POWER_THRESHOLD_W,
    CONF_PRICE_PERIOD,
    CONF_PRICE_SENSOR,
    PRICE_PERIOD_HOUR,
    PRICE_PERIOD_QUARTER,
    CONF_PRICE_UNIT,
    CONF_PV_FORECAST_ENTRIES,
    CONF_PV_LIMIT_ENTITY,
    CONF_PV_MAX_W,
    CONF_BATTERY_POWER,
    CONF_BATTERY_SIGN,
    SIGN_CHARGE_POSITIVE,
    SIGN_DISCHARGE_POSITIVE,
    CONF_PV_POWER,
    CONF_RESERVE_PCT,
    CONF_SELF_USE_MODE,
    CONF_SOC_MAX,
    CONF_SOC_MIN,
    CONF_SOC_SENSOR,
    CONF_TICK_S,
    CONF_VAT,
    CONF_WEAR_COST,
    DEFAULTS,
    DOMAIN,
    GOAL_COST,
    GOAL_SELF_CONSUMPTION,
    HYXI_DOMAIN,
    PRICE_UNIT_AUTO,
    SELF_USE_NATIVE,
    SELF_USE_P1,
)
from .forecast import async_energy_suggestions
from .prices import (
    UNIT_CT_KWH,
    UNIT_EUR_KWH,
    UNIT_EUR_MWH,
)

# Velden die leeg mogen blijven; leeg = de sleutel verwijderen.
_OPTIONAL_ENTITY_KEYS = (
    CONF_LOAD_POWER,
    CONF_PV_FORECAST_ENTRIES,
    CONF_EXPORT_PRICE_SENSOR,
    CONF_FORECAST_PRICE_SENSOR,
    CONF_PV_LIMIT_ENTITY,
    CONF_PV_POWER,
    CONF_BATTERY_POWER,
)

# Getallen die leeg mogen blijven; leeg = terug naar de standaardwaarde (0).
_OPTIONAL_NUMBER_KEYS = (
    CONF_MARKUP,
    CONF_ENERGY_TAX,
    CONF_VAT,
    CONF_EXPORT_MARKUP,
    CONF_EXPORT_ENERGY_TAX,
    CONF_EXPORT_VAT,
)


def _num(
    minimum: float, maximum: float, step: float | str, unit: str | None = None
) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=selector.NumberSelectorMode.BOX
    )
    if unit is not None:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


def _select(options: list[str], key: str, multiple: bool = False) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options,
            translation_key=key,
            multiple=multiple,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def goal_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_GOAL): _select([GOAL_COST, GOAL_SELF_CONSUMPTION], CONF_GOAL),
            vol.Required(CONF_RESERVE_PCT): _num(0, 100, 1, "%"),
        }
    )


def battery_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HYXI_DEVICE): selector.DeviceSelector(
                selector.DeviceSelectorConfig(integration=HYXI_DOMAIN)
            ),
            vol.Required(CONF_SOC_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="battery")
            ),
            vol.Required(CONF_CAPACITY_WH): _num(1000, 100000, 100, "Wh"),
            vol.Required(CONF_MAX_CHARGE_W): _num(100, 30000, 50, "W"),
            vol.Required(CONF_MAX_DISCHARGE_W): _num(100, 30000, 50, "W"),
            vol.Required(CONF_SOC_MIN): _num(0, 100, 1, "%"),
            vol.Required(CONF_SOC_MAX): _num(0, 100, 1, "%"),
        }
    )


def sensors_schema(forecast_options: list[selector.SelectOptionDict]) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Required(CONF_GRID_POWER): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor", device_class="power")
        ),
        vol.Optional(CONF_LOAD_POWER): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor", device_class="power")
        ),
    }
    fields[vol.Optional(CONF_BATTERY_POWER)] = selector.EntitySelector(
        selector.EntitySelectorConfig(domain="sensor", device_class="power")
    )
    fields[vol.Optional(CONF_BATTERY_SIGN)] = _select(
        [SIGN_DISCHARGE_POSITIVE, SIGN_CHARGE_POSITIVE], CONF_BATTERY_SIGN
    )
    if forecast_options:
        fields[vol.Optional(CONF_PV_FORECAST_ENTRIES)] = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=forecast_options,
                multiple=True,
                mode=selector.SelectSelectorMode.LIST,
            )
        )
    return vol.Schema(fields)


def solar_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(CONF_PV_LIMIT_ENTITY): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=["number", "input_number"])
            ),
            vol.Optional(CONF_PV_POWER): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor", device_class="power")
            ),
            vol.Required(CONF_PV_MAX_W): _num(100, 100000, 100, "W"),
        }
    )


def prices_schema() -> vol.Schema:
    return vol.Schema(
        {
            # Afname
            vol.Required(CONF_PRICE_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
            vol.Optional(CONF_MARKUP): _num(-1, 1, "any", "€/kWh"),
            vol.Optional(CONF_ENERGY_TAX): _num(-1, 1, "any", "€/kWh"),
            vol.Optional(CONF_VAT): _num(0, 50, 0.1, "%"),
            # Teruglevering
            vol.Optional(CONF_EXPORT_PRICE_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
            vol.Optional(CONF_EXPORT_MARKUP): _num(-1, 1, "any", "€/kWh"),
            vol.Optional(CONF_EXPORT_ENERGY_TAX): _num(-1, 1, "any", "€/kWh"),
            vol.Optional(CONF_EXPORT_VAT): _num(0, 50, 0.1, "%"),
            # Voorspelling (kale marktprijs) om ontbrekende afnameprijzen aan te vullen
            vol.Optional(CONF_FORECAST_PRICE_SENSOR): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="sensor")
            ),
            # Voor beide
            vol.Required(CONF_PRICE_UNIT): _select(
                [PRICE_UNIT_AUTO, UNIT_EUR_KWH, UNIT_EUR_MWH, UNIT_CT_KWH], CONF_PRICE_UNIT
            ),
            vol.Optional(CONF_PRICE_PERIOD): _select(
                [PRICE_PERIOD_QUARTER, PRICE_PERIOD_HOUR], CONF_PRICE_PERIOD
            ),
        }
    )


def advanced_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HORIZON_H): _num(4, 48, 1, "h"),
            vol.Required(CONF_CHARGE_EFF): _num(50, 100, 1, "%"),
            vol.Required(CONF_DISCHARGE_EFF): _num(50, 100, 1, "%"),
            vol.Required(CONF_WEAR_COST): _num(0, 1, 0.001, "€/kWh"),
            vol.Required(CONF_ALLOW_EXPORT_DISCHARGE): selector.BooleanSelector(),
            vol.Required(CONF_MAX_IMPORT_W): _num(0, 100000, 100, "W"),
            vol.Required(CONF_LOAD_WEEKS): _num(1, 12, 1),
            vol.Required(CONF_FALLBACK_LOAD_W): _num(0, 10000, 50, "W"),
            vol.Required(CONF_MIN_LOAD_W): _num(0, 10000, 50, "W"),
            vol.Required(CONF_SELF_USE_MODE): _select(
                [SELF_USE_NATIVE, SELF_USE_P1], CONF_SELF_USE_MODE
            ),
            vol.Required(CONF_INVERT_GRID): selector.BooleanSelector(),
            vol.Required(CONF_DEADBAND_W): _num(0, 1000, 10, "W"),
            vol.Required(CONF_TICK_S): _num(5, 120, 1, "s"),
            vol.Required(CONF_MODE_COOLDOWN_S): _num(0, 600, 5, "s"),
            vol.Required(CONF_POWER_THRESHOLD_W): _num(10, 2000, 10, "W"),
        }
    )


def _with_values(schema: vol.Schema, values: dict[str, Any]) -> vol.Schema:
    """Vul een schema voor met de huidige waarden of de standaardwaarden."""
    suggested = {}
    for key in schema.schema:
        name = str(key)
        if values.get(name) is not None:
            suggested[name] = values[name]
        elif DEFAULTS.get(name) is not None:
            suggested[name] = DEFAULTS[name]
    return _add_suggested(schema, suggested)


def _add_suggested(schema: vol.Schema, suggested: dict[str, Any]) -> vol.Schema:
    fields = {}
    for key, val in schema.schema.items():
        name = str(key)
        new_key = key
        if name in suggested:
            new_key = copy_key(key)
            new_key.description = {"suggested_value": suggested[name]}
        fields[new_key] = val
    return vol.Schema(fields)


def copy_key(key: vol.Marker) -> vol.Marker:
    """Kopie van een schema-sleutel (Required of Optional)."""
    if isinstance(key, vol.Required):
        return vol.Required(key.schema)
    return vol.Optional(key.schema)


async def _forecast_options(hass: HomeAssistant) -> list[selector.SelectOptionDict]:
    """Config entries die een zonneprognose voor het Energy-dashboard leveren."""
    try:
        from homeassistant.components.energy.websocket_api import (  # noqa: PLC0415
            async_get_energy_platforms,
        )

        platforms = await async_get_energy_platforms(hass)
    except Exception:  # pylint: disable=broad-exception-caught
        return []
    return [
        selector.SelectOptionDict(value=entry.entry_id, label=entry.title)
        for entry in hass.config_entries.async_entries()
        if entry.domain in platforms
    ]


def _only_known_forecasts(
    values: dict[str, Any], options: list[selector.SelectOptionDict]
) -> dict[str, Any]:
    """Laat alleen prognoses staan die nog als keuze bestaan.

    Het Energie-dashboard kan nog een prognose noemen die niet (meer) bestaat,
    bijvoorbeeld na het opnieuw installeren van Solcast. Zo'n onbekende keuze
    zou het formulier blokkeren ("value must be one of ...").
    """
    known = {opt["value"] for opt in options}
    chosen = [e for e in (values.get(CONF_PV_FORECAST_ENTRIES) or []) if e in known]
    return {**values, CONF_PV_FORECAST_ENTRIES: chosen or None}


def _hyxi_soc_entity(hass: HomeAssistant) -> str | None:
    """De SOC-sensor van de HYXI-integratie, als er precies een is."""
    found = [
        ent.entity_id
        for ent in er.async_get(hass).entities.values()
        if ent.platform == HYXI_DOMAIN and str(ent.unique_id).endswith("_batSoc")
    ]
    return found[0] if len(found) == 1 else None


def _hyxi_device(hass: HomeAssistant) -> str | None:
    """Het HYXI-apparaat met batterijsturing, als er precies een is."""
    found = []
    reg = dr.async_get(hass)
    for ent in er.async_get(hass).entities.values():
        if ent.platform == HYXI_DOMAIN and str(ent.unique_id).endswith("_batSoc"):
            device = reg.async_get(ent.device_id) if ent.device_id else None
            # De batterij kan een eigen apparaat zijn onder de omvormer.
            if device is not None and device.via_device_id:
                found.append(device.via_device_id)
            elif device is not None:
                found.append(device.id)
    found = list(dict.fromkeys(found))
    return found[0] if len(found) == 1 else None


def _clean(values: dict[str, Any], user_input: dict[str, Any], schema: vol.Schema) -> dict[str, Any]:
    """Neem de invoer over; optionele velden die leeg zijn gelaten vervallen."""
    out = dict(values)
    for key in schema.schema:
        name = str(key)
        if name in user_input and user_input[name] not in (None, "", []):
            out[name] = user_input[name]
        elif name in _OPTIONAL_ENTITY_KEYS or name in _OPTIONAL_NUMBER_KEYS:
            out.pop(name, None)
    return out


def _validate_battery(user_input: dict[str, Any]) -> dict[str, str]:
    errors = {}
    if float(user_input[CONF_SOC_MIN]) >= float(user_input[CONF_SOC_MAX]):
        errors[CONF_SOC_MIN] = "soc_range"
    return errors


class HyxiPlannerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Setup-wizard: doel, batterij, sensoren, prijzen."""

    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        self._values: dict[str, Any] = {}
        self._suggest: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HyxiPlannerOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if not self.hass.config_entries.async_entries(HYXI_DOMAIN):
            return self.async_abort(reason="hyxi_missing")
        if user_input is not None:
            self._values = _clean(self._values, user_input, goal_schema())
            return await self.async_step_battery()
        if not self._suggest:
            self._suggest = await async_energy_suggestions(self.hass)
        return self.async_show_form(
            step_id="user", data_schema=_with_values(goal_schema(), self._values)
        )

    async def async_step_battery(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_battery(user_input)
            if not errors:
                self._values = _clean(self._values, user_input, battery_schema())
                return await self.async_step_sensors()
        values = {
            CONF_HYXI_DEVICE: _hyxi_device(self.hass),
            CONF_SOC_SENSOR: _hyxi_soc_entity(self.hass) or self._suggest.get("battery_soc"),
            **self._values,
        }
        return self.async_show_form(
            step_id="battery",
            data_schema=_with_values(battery_schema(), values),
            errors=errors,
        )

    async def async_step_sensors(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = await _forecast_options(self.hass)
        schema = sensors_schema(options)
        if user_input is not None:
            self._values = _clean(self._values, user_input, schema)
            if self._values.get(CONF_GOAL) == GOAL_SELF_CONSUMPTION:
                return self._create()
            return await self.async_step_solar()
        values = {
            CONF_GRID_POWER: self._suggest.get("grid_power"),
            CONF_PV_FORECAST_ENTRIES: self._suggest.get("pv_forecast_entries") or None,
            **self._values,
        }
        values = _only_known_forecasts(values, options)
        return self.async_show_form(step_id="sensors", data_schema=_with_values(schema, values))

    async def async_step_solar(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._values = _clean(self._values, user_input, solar_schema())
            return await self.async_step_prices()
        return self.async_show_form(
            step_id="solar", data_schema=_with_values(solar_schema(), self._values)
        )

    async def async_step_prices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._values = _clean(self._values, user_input, prices_schema())
            return self._create()
        values = {
            CONF_PRICE_SENSOR: self._suggest.get("price_sensor"),
            CONF_EXPORT_PRICE_SENSOR: self._suggest.get("export_price_sensor"),
            **self._values,
        }
        return self.async_show_form(
            step_id="prices", data_schema=_with_values(prices_schema(), values)
        )

    def _create(self) -> ConfigFlowResult:
        options = {**{k: v for k, v in DEFAULTS.items()}, **self._values}
        return self.async_create_entry(title="HYXI Energieplanner", data={}, options=options)


class HyxiPlannerOptionsFlow(OptionsFlow):
    """Alles uit de wizard opnieuw instellen, plus de geavanceerde instellingen."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=["goal", "battery", "sensors", "solar", "prices", "advanced"],
        )

    @property
    def _current(self) -> dict[str, Any]:
        return dict(self.config_entry.options)

    def _save(self, user_input: dict[str, Any], schema: vol.Schema) -> ConfigFlowResult:
        return self.async_create_entry(data=_clean(self._current, user_input, schema))

    async def async_step_goal(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(user_input, goal_schema())
        return self.async_show_form(
            step_id="goal", data_schema=_with_values(goal_schema(), self._current)
        )

    async def async_step_battery(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_battery(user_input)
            if not errors:
                return self._save(user_input, battery_schema())
        return self.async_show_form(
            step_id="battery",
            data_schema=_with_values(battery_schema(), self._current),
            errors=errors,
        )

    async def async_step_sensors(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = await _forecast_options(self.hass)
        schema = sensors_schema(options)
        if user_input is not None:
            return self._save(user_input, schema)
        values = _only_known_forecasts(self._current, options)
        return self.async_show_form(
            step_id="sensors", data_schema=_with_values(schema, values)
        )

    async def async_step_solar(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(user_input, solar_schema())
        return self.async_show_form(
            step_id="solar", data_schema=_with_values(solar_schema(), self._current)
        )

    async def async_step_prices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(user_input, prices_schema())
        suggest = await async_energy_suggestions(self.hass)
        values = {
            CONF_PRICE_SENSOR: suggest.get("price_sensor"),
            CONF_EXPORT_PRICE_SENSOR: suggest.get("export_price_sensor"),
            **{k: v for k, v in self._current.items() if v is not None},
        }
        return self.async_show_form(
            step_id="prices", data_schema=_with_values(prices_schema(), values)
        )

    async def async_step_advanced(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(user_input, advanced_schema())
        return self.async_show_form(
            step_id="advanced", data_schema=_with_values(advanced_schema(), self._current)
        )
