"""Tests met een echte Home Assistant-testinstantie."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hyxi_planner.const import DOMAIN

PRICE = "sensor.prijs"
SOC = "sensor.hyxi_soc"
GRID = "sensor.p1_vermogen"


def _price_attrs(now):
    start = now.replace(minute=0, second=0, microsecond=0)
    raw = []
    for h in range(24):
        value = 0.05 if h < 3 else 0.40
        raw.append(
            {
                "start": (start + timedelta(hours=h)).isoformat(),
                "end": (start + timedelta(hours=h + 1)).isoformat(),
                "value": value,
            }
        )
    return {"raw_today": raw, "unit_of_measurement": "EUR/kWh"}


@pytest.fixture
async def hyxi(hass: HomeAssistant):
    """Een nep-HYXI: config entry, apparaat en set_battery_mode-actie."""
    entry = MockConfigEntry(domain="hyxi_cloud", title="HYXI Modbus")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("hyxi_cloud", "SN1")}, name="HYXI"
    )
    calls: list[ServiceCall] = []

    async def _handler(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("hyxi_cloud", "set_battery_mode", _handler)
    hass.states.async_set(SOC, "30", {"unit_of_measurement": "%", "device_class": "battery"})
    hass.states.async_set(GRID, "500", {"unit_of_measurement": "W", "device_class": "power"})
    hass.states.async_set(PRICE, "0.05", _price_attrs(dt_util.utcnow()))
    return device, calls


async def _run_wizard(hass, device_id, solar=None):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"goal": "cost", "reserve_pct": 20}
    )
    assert result["step_id"] == "battery"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "hyxi_device": device_id,
            "soc_sensor": SOC,
            "capacity_wh": 20000,
            "max_charge_w": 5000,
            "max_discharge_w": 5000,
            "soc_min": 10,
            "soc_max": 100,
        },
    )
    assert result["step_id"] == "sensors"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"grid_power": GRID}
    )
    assert result["step_id"] == "solar"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], solar or {"pv_max_w": 10000}
    )
    assert result["step_id"] == "prices"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            # All-in sensor: afname zonder opslag; teruglevering = zelfde
            # sensor min 0,10 terugleverkosten.
            "price_sensor": PRICE,
            "price_unit": "auto",
            "export_markup": -0.10,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return result["result"]


async def test_wizard_requires_hyxi(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "hyxi_missing"


async def test_wizard_and_plan(hass: HomeAssistant, hyxi) -> None:
    device, calls = hyxi
    entry = await _run_wizard(hass, device.id)
    assert entry.options["price_sensor"] == PRICE
    assert entry.options["reserve_pct"] == 20
    await hass.async_block_till_done()

    runtime = entry.runtime_data
    assert runtime.plan is not None and runtime.plan.steps, runtime.plan_error
    # Goedkope eerste uren: laden uit het net.
    assert runtime.plan.steps[0].action == "laden_uit_net"

    # Standaard: planner uit, testmodus aan.
    assert hass.states.get("switch.hyxi_energieplanner_planner_actief").state == "off"
    assert hass.states.get("switch.hyxi_energieplanner_testmodus").state == "on"

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.hyxi_energieplanner_planner_actief"},
        blocking=True,
    )
    assert hass.states.get("sensor.hyxi_energieplanner_status").state == "testmodus"
    assert calls == []  # testmodus stuurt niets
    assert hass.states.get("sensor.hyxi_energieplanner_huidige_actie").state.startswith("charge")

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.hyxi_energieplanner_testmodus"},
        blocking=True,
    )
    assert calls, "verwacht een commando zodra de testmodus uit staat"
    assert calls[-1].data["mode"] == "charge"
    assert calls[-1].data["power"] > 0
    assert hass.states.get("sensor.hyxi_energieplanner_status").state == "actief"

    # Zelfde kwartier, zelfde commando: niet opnieuw sturen.
    count = len(calls)
    await runtime.async_tick()
    assert len(calls) == count

    # Uitzetten geeft de batterij terug aan de omvormer.
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.hyxi_energieplanner_planner_actief"},
        blocking=True,
    )
    assert calls[-1].data["mode"] == "self_consume"


async def test_stale_soc_falls_back(hass: HomeAssistant, hyxi) -> None:
    device, calls = hyxi
    entry = await _run_wizard(hass, device.id)
    runtime = entry.runtime_data
    runtime.enabled = True
    runtime.dry_run = False
    hass.states.async_set(SOC, "unavailable")
    await runtime.async_tick()
    assert runtime.status == "data_verouderd"
    assert calls[-1].data["mode"] == "self_consume"


async def test_conflict_with_hyxi_energy_manager(hass: HomeAssistant, hyxi) -> None:
    from homeassistant.exceptions import ServiceValidationError

    device, _calls = hyxi

    async def _refuse(call: ServiceCall) -> None:
        raise ServiceValidationError("The Energy Manager is managing SN1. Turn it off")

    entry = await _run_wizard(hass, device.id)
    hass.services.async_register("hyxi_cloud", "set_battery_mode", _refuse)
    runtime = entry.runtime_data
    runtime.enabled = True
    runtime.dry_run = False
    await runtime.async_tick()
    assert runtime.status == "hyxi_energy_manager_actief"


async def test_options_change_sensors(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    hass.states.async_set("sensor.ander_net", "0", {"unit_of_measurement": "kW", "device_class": "power"})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "sensors"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"grid_power": "sensor.ander_net"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["grid_power"] == "sensor.ander_net"
    assert entry.options["price_sensor"] == PRICE  # rest blijft staan

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced"}
    )
    assert result["step_id"] == "advanced"


async def test_p1_regulation(hass: HomeAssistant, hyxi) -> None:
    device, calls = hyxi
    entry = await _run_wizard(hass, device.id)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "self_use_mode": "p1", "goal": "self_consumption"}
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    runtime.enabled = True
    runtime.dry_run = False
    hass.states.async_set(SOC, "60", {"unit_of_measurement": "%"})
    hass.states.async_set(GRID, "1000", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    await runtime.async_tick()
    assert calls[-1].data["mode"] == "discharge"
    assert calls[-1].data["power"] == 800



async def test_load_history_query_runs(hass: HomeAssistant, hyxi, caplog) -> None:
    """De recorder-query voor de verbruiksgeschiedenis werkt (ook zonder data)."""
    device, _calls = hyxi
    hass.states.async_set(
        "sensor.huis", "650",
        {"unit_of_measurement": "W", "device_class": "power", "state_class": "measurement"},
    )
    entry = await _run_wizard(hass, device.id)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "load_power": "sensor.huis"}
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    assert "niet leesbaar" not in caplog.text
    assert runtime.plan.steps
    assert runtime.plan.steps[0].load_w == 400  # nog geen geschiedenis: vast verbruik


async def test_dashboard_entities_exist(hass: HomeAssistant, hyxi) -> None:
    """Alle entiteiten uit het voorbeelddashboard bestaan."""
    import re
    from pathlib import Path

    device, _calls = hyxi
    await _run_wizard(hass, device.id)
    text = (Path(__file__).parents[1] / "dashboard" / "hyxi_planner_dashboard.yaml").read_text()
    ids = set(re.findall(r"\b(?:sensor|switch|binary_sensor|button)\.hyxi_energieplanner_\w+", text))
    missing = [i for i in ids if hass.states.get(i) is None]
    assert not missing, missing


async def test_export_price_sensor_frank_format(hass: HomeAssistant, hyxi) -> None:
    """Aparte terugleversensor in het Frank Energie-formaat (from/till/price)."""
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    hass.states.async_set(
        "sensor.teruglevering", "0.01",
        {
            "unit_of_measurement": "€/kWh",
            "prices": [
                {"from": start + timedelta(hours=h), "till": start + timedelta(hours=h + 1), "price": 0.01 * h}
                for h in range(12)
            ],
        },
    )
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "export_price_sensor": "sensor.teruglevering", "export_markup": -0.02}
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    plan = runtime.plan
    assert plan.steps, runtime.plan_error
    assert len(plan.steps) <= 12 * 4  # niet verder dan de terugleverprijzen
    step = plan.step_at(start + timedelta(hours=5, minutes=5))
    assert step.sell == pytest.approx(0.05 - 0.02)


async def test_export_sensor_settable_in_options(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    hass.states.async_set("sensor.teruglevering", "0.01", {"unit_of_measurement": "€/kWh"})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "prices"})
    data = {k: entry.options[k] for k in ("price_sensor", "price_unit", "supplier_markup", "energy_tax", "vat_pct", "export_markup")}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**data, "export_price_sensor": "sensor.teruglevering"}
    )
    await hass.async_block_till_done()
    assert entry.options["export_price_sensor"] == "sensor.teruglevering"
    # Weer leeg laten haalt hem weg.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "prices"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    assert "export_price_sensor" not in entry.options


async def test_card_is_served(hass: HomeAssistant, hyxi, hass_client) -> None:
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL

    device, _calls = hyxi
    await _run_wizard(hass, device.id)
    urls = [u for u in hass.data[DATA_EXTRA_MODULE_URL].urls if "hyxi-planner-card" in u]
    assert urls
    client = await hass_client()
    resp = await client.get(urls[0])
    assert resp.status == 200
    assert "customElements.define" in await resp.text()


async def test_plan_attribute_has_card_fields(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    await _run_wizard(hass, device.id)
    rows = hass.states.get("sensor.hyxi_energieplanner_plan").attributes["kwartieren"]
    assert rows
    assert set(rows[0]) >= {"start", "actie", "batterij_w", "net_w", "soc_start", "soc", "inkoop", "teruglevering", "verbruik_w", "zon_w"}


async def test_grid_charge_reason_sensor(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    await _run_wizard(hass, device.id)
    state = hass.states.get("sensor.hyxi_energieplanner_waarom_laden_uit_net")
    assert state is not None
    assert state.state not in ("unknown", "unavailable")
    assert "uitleg" in state.attributes
    plan = hass.states.get("sensor.hyxi_energieplanner_plan")
    assert "netladen_uitleg" in plan.attributes
    if float(state.state) > 0:
        assert plan.attributes["netladen_uitleg"]["netladen_kwh"] == float(state.state)


PV_LIMIT = "number.solaredge_active_power_limit"
PV_POWER = "sensor.solaredge_ac_power"


@pytest.fixture
def pv_limit(hass: HomeAssistant):
    """Een nep-SolarEdge-begrenzing in procent; number.set_value werkt de status bij."""
    writes: list[float] = []

    def _set(value: float) -> None:
        hass.states.async_set(
            PV_LIMIT, str(value), {"unit_of_measurement": "%", "min": 0, "max": 100, "step": 1}
        )

    async def _handler(call: ServiceCall) -> None:
        writes.append(call.data["value"])
        _set(call.data["value"])

    hass.services.async_register("number", "set_value", _handler)
    _set(100)
    hass.states.async_set(PV_POWER, "6000", {"unit_of_measurement": "W", "device_class": "power"})
    return writes


async def test_pv_curtailment_negative_export_price(hass: HomeAssistant, hyxi, pv_limit) -> None:
    """Negatieve terugleverprijs: zon zo ver terug dat er niets wordt teruggeleverd."""
    device, _calls = hyxi
    entry = await _run_wizard(
        hass, device.id, {"pv_limit_entity": PV_LIMIT, "pv_power": PV_POWER, "pv_max_w": 10000}
    )
    runtime = entry.runtime_data
    step = runtime.current_step()
    assert step is not None and step.sell < 0 <= step.buy
    assert runtime.plan.steps[0].pv_curtailed_w >= 0

    runtime.enabled = True
    runtime.dry_run = True
    hass.states.async_set(GRID, "-2000", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    runtime._p1.clear()
    await runtime.async_tick()
    # Testmodus: wel berekenen, niets schrijven.
    assert pv_limit == []
    state = hass.states.get("sensor.hyxi_energieplanner_begrenzing_zonnepanelen")
    assert state is not None
    # 6000 W productie, 2000 W teruglevering: 6000 + 0,8 x (-2000 - 100) = 4320 W = 43,2 %
    assert float(state.state) == pytest.approx(43.2)

    runtime.dry_run = False
    await runtime.async_tick()
    assert pv_limit == [43]  # naar beneden afgerond op de stap van 1 %

    # Planner uit: begrenzing terug naar 100 %.
    runtime.enabled = False
    await runtime.async_tick()
    assert pv_limit[-1] == 100


async def test_pv_no_curtailment_when_price_positive(hass: HomeAssistant, hyxi, pv_limit) -> None:
    device, _calls = hyxi
    hass.states.async_set(PRICE, "0.40", {"raw_today": [
        {"start": (dt_util.utcnow() - timedelta(hours=1)).isoformat(),
         "end": (dt_util.utcnow() + timedelta(hours=23)).isoformat(), "value": 0.40}],
        "unit_of_measurement": "EUR/kWh"})
    entry = await _run_wizard(
        hass, device.id, {"pv_limit_entity": PV_LIMIT, "pv_max_w": 10000}
    )
    runtime = entry.runtime_data
    runtime.enabled = True
    runtime.dry_run = False
    hass.states.async_set(GRID, "-3000", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    await runtime.async_tick()
    assert pv_limit == []  # staat al op 100 %, niets te schrijven
    assert runtime.pv_decision is not None and not runtime.pv_decision.limiting


async def test_solar_step_in_options(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    assert "pv_limit_entity" not in entry.options
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "solar"}
    )
    assert result["step_id"] == "solar"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"pv_limit_entity": PV_LIMIT, "pv_max_w": 10000}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["pv_limit_entity"] == PV_LIMIT


async def test_real_savings_sensors(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    assert hass.states.get("sensor.hyxi_energieplanner_bespaard_vandaag").state == "unavailable"
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "battery_power": "sensor.bat", "battery_power_sign": "discharge_positive"}
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    hass.states.async_set("sensor.bat", "2000", {"unit_of_measurement": "W"})
    step = runtime.current_step()
    runtime._count_savings(0.0, 0.0)
    runtime._count_savings(60.0, 0.0)
    expected = 2.0 * 60 / 3600 * step.buy
    assert runtime.savings.state.today_eur == pytest.approx(expected)
    runtime.notify()
    await hass.async_block_till_done()
    state = hass.states.get("sensor.hyxi_energieplanner_bespaard_totaal")
    assert float(state.state) == pytest.approx(round(expected, 4))
    assert state.attributes["sinds_tekst"]
    await hass.services.async_call(
        "button", "press",
        {"entity_id": "button.hyxi_energieplanner_totale_besparing_opnieuw_beginnen"}, blocking=True,
    )
    assert runtime.savings.state.total_eur == 0
    assert runtime.savings.state.today_eur == pytest.approx(expected)


async def test_hourly_price_option(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    raw = []
    for k in range(16):
        raw.append({
            "start": (start + timedelta(minutes=15 * k)).isoformat(),
            "end": (start + timedelta(minutes=15 * (k + 1))).isoformat(),
            "value": 0.10 + 0.10 * (k % 4),
        })
    hass.states.async_set(PRICE, "0.1", {"raw_today": raw, "unit_of_measurement": "EUR/kWh"})
    entry = await _run_wizard(hass, device.id)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "price_period": "hour"})
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    buys = [s.buy for s in runtime.plan.steps if s.start >= start]
    assert buys and all(b == pytest.approx(0.25) for b in buys)


async def test_old_price_options_are_migrated(hass: HomeAssistant, hyxi) -> None:
    """Een entry van voor 0.5.0 wordt omgezet; bij twijfel komt er een melding."""
    device, _calls = hyxi
    new_entry = await _run_wizard(hass, device.id)
    options = {
        k: v for k, v in new_entry.options.items()
        if k not in ("export_markup", "export_energy_tax", "export_vat_pct")
    }
    options.update({
        "price_type": "all_in", "supplier_markup": 0.02, "energy_tax": 0.1, "vat_pct": 21,
        "export_factor": 1.0, "export_offset": 0.0,
    })
    await hass.config_entries.async_remove(new_entry.entry_id)
    old = MockConfigEntry(domain=DOMAIN, version=1, minor_version=1, data={}, options=options)
    old.add_to_hass(hass)
    assert await hass.config_entries.async_setup(old.entry_id)
    await hass.async_block_till_done()
    assert old.minor_version == 2
    assert "price_type" not in old.options
    assert (old.options["supplier_markup"], old.options["vat_pct"]) == (0.0, 0.0)
    from homeassistant.components import persistent_notification

    ids = set(persistent_notification._async_get_or_create_notifications(hass))
    assert f"{DOMAIN}_prijzen_omgezet" in ids


def _flat_prices(value, hours=24, step_min=60):
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    n = hours * 60 // step_min
    return {
        "raw_today": [
            {
                "start": (start + timedelta(minutes=step_min * k)).isoformat(),
                "end": (start + timedelta(minutes=step_min * (k + 1))).isoformat(),
                "value": value(k) if callable(value) else value,
            }
            for k in range(n)
        ],
        "unit_of_measurement": "EUR/kWh",
    }


async def test_price_formula_both_directions(hass: HomeAssistant, hyxi) -> None:
    """Afname en teruglevering elk: (sensor + opslag + belasting) x (1 + btw)."""
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    hass.states.async_set(PRICE, "0.10", _flat_prices(0.10))
    hass.states.async_set("sensor.spot_terug", "0.08", _flat_prices(0.08))
    hass.config_entries.async_update_entry(entry, options={
        **entry.options,
        "supplier_markup": 0.02, "energy_tax": 0.10, "vat_pct": 21,
        "export_price_sensor": "sensor.spot_terug",
        "export_markup": -0.02, "export_energy_tax": 0.0, "export_vat_pct": 10,
    })
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    step = runtime.current_step()
    assert step is not None, runtime.plan_error
    assert step.buy == pytest.approx((0.10 + 0.02 + 0.10) * 1.21)
    assert step.sell == pytest.approx((0.08 - 0.02) * 1.10)
    assert runtime.price_warning is None
    state = hass.states.get("sensor.hyxi_energieplanner_inkoopprijs_nu")
    assert float(state.state) == pytest.approx(round((0.22) * 1.21, 5))


async def test_export_without_sensor_uses_import_source(hass: HomeAssistant, hyxi) -> None:
    """Geen terugleversensor: dezelfde bronprijs, met de terugleverinstellingen."""
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    hass.states.async_set(PRICE, "0.10", _flat_prices(0.10))
    hass.config_entries.async_update_entry(entry, options={
        **entry.options,
        "supplier_markup": 0.02, "energy_tax": 0.10, "vat_pct": 21,
        "export_markup": 0.01, "export_energy_tax": 0.0, "export_vat_pct": 0,
    })
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    step = runtime.current_step()
    assert step.buy == pytest.approx(0.22 * 1.21)
    assert step.sell == pytest.approx(0.11)


async def test_export_sensor_without_prices_gives_no_plan(hass: HomeAssistant, hyxi) -> None:
    """Gekozen terugleversensor zonder prijslijst: geen plan, niet de afnameprijs."""
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    hass.states.async_set("sensor.leeg", "0.05", {"unit_of_measurement": "EUR/kWh"})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "export_price_sensor": "sensor.leeg"}
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    assert not runtime.plan.steps
    assert "terugleverprijssensor" in runtime.plan_error


async def test_equal_prices_give_warning(hass: HomeAssistant, hyxi) -> None:
    """All-in afname zonder terugleversensor en zonder kosten: waarschuwing."""
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    options = {**entry.options}
    options.pop("export_markup", None)
    hass.config_entries.async_update_entry(entry, options=options)
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    assert runtime.plan.steps
    assert runtime.price_warning is not None
    status = hass.states.get("sensor.hyxi_energieplanner_status")
    assert status.attributes["prijs_waarschuwing"] == runtime.price_warning


async def test_hourly_applies_to_export_sensor(hass: HomeAssistant, hyxi) -> None:
    """Uurprijs: ook de terugleversensor wordt per uur gemiddeld."""
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    hass.states.async_set(PRICE, "0.30", _flat_prices(0.30, step_min=15))
    hass.states.async_set(
        "sensor.spot_terug", "0.0",
        _flat_prices(lambda k: [0.0, 0.04, 0.08, 0.12][k % 4], step_min=15),
    )
    hass.config_entries.async_update_entry(entry, options={
        **entry.options, "price_period": "hour",
        "export_price_sensor": "sensor.spot_terug", "export_markup": 0.0,
    })
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    assert runtime.plan.steps, runtime.plan_error
    for step in runtime.plan.steps:
        assert step.sell == pytest.approx(0.06)


async def test_unknown_forecast_from_dashboard_is_not_suggested(hass: HomeAssistant, hyxi) -> None:
    """Het Energie-dashboard noemt een prognose die niet als keuze bestaat:
    die mag niet worden voorgesteld, anders blokkeert het formulier."""
    device, _calls = hyxi
    options = [{"value": "SOLCAST_NU", "label": "Solcast Solar"}]
    suggest = {"pv_forecast_entries": ["OUD_WEG", "SOLCAST_NU"], "pv_power": []}
    with patch(
        "custom_components.hyxi_planner.config_flow._forecast_options", return_value=options
    ), patch(
        "custom_components.hyxi_planner.config_flow.async_energy_suggestions",
        return_value=suggest,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"goal": "cost", "reserve_pct": 20}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"hyxi_device": device.id, "soc_sensor": SOC, "capacity_wh": 20000,
             "max_charge_w": 5000, "max_discharge_w": 5000, "soc_min": 10, "soc_max": 100},
        )
        assert result["step_id"] == "sensors"
        suggested = {
            str(k): (k.description or {}).get("suggested_value")
            for k in result["data_schema"].schema
        }
        assert suggested["pv_forecast_entries"] == ["SOLCAST_NU"]
        # Het voorstel indienen zoals de browser dat doet, werkt.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"grid_power": GRID, "pv_forecast_entries": suggested["pv_forecast_entries"]},
        )
        assert result["step_id"] == "solar"


async def test_prefixed_entity_ids_are_fixed(hass: HomeAssistant, hyxi) -> None:
    """Een id met een ruimtenaam ervoor wordt bij het starten teruggezet;
    een zelf gekozen id blijft staan."""
    from homeassistant.helpers import entity_registry as er

    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    registry = er.async_get(hass)
    registry.async_update_entity(
        "sensor.hyxi_energieplanner_plan", new_entity_id="sensor.huis_ooms_hyxi_energieplanner_plan"
    )
    registry.async_update_entity(
        "sensor.hyxi_energieplanner_status", new_entity_id="sensor.mijn_status"
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get("sensor.hyxi_energieplanner_plan") is not None
    assert registry.async_get("sensor.huis_ooms_hyxi_energieplanner_plan") is None
    assert registry.async_get("sensor.mijn_status") is not None
    assert hass.states.get("sensor.hyxi_energieplanner_plan") is not None


async def test_card_gets_prices_beyond_horizon(hass: HomeAssistant, hyxi) -> None:
    """De kaart krijgt alle bekende prijzen (ook voorbij de horizon) en het horizon-einde."""
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "horizon_hours": 4, "supplier_markup": 0.1}
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    runtime.notify()
    await hass.async_block_till_done()
    attrs = hass.states.get("sensor.hyxi_energieplanner_plan").attributes
    rows = attrs["kwartieren"]
    timeline = attrs["tijdlijn"]
    assert len(rows) == 16  # 4 uur
    # Tijdlijn begint om 00:00 vandaag en loopt door tot het einde van de prijzen.
    assert dt_util.parse_datetime(timeline[0]["start"]) == dt_util.start_of_local_day()
    assert set(timeline[0]) == {"start", "inkoop", "voorspeld", "zon_w", "verbruik_w"}
    offset = next(i for i, p in enumerate(timeline) if p["start"] == rows[0]["start"])
    for r, p in zip(rows, timeline[offset:]):
        assert p["start"] == r["start"]
        assert p["inkoop"] == r["inkoop"]
        assert p["zon_w"] == r["zon_w"]
        assert p["verbruik_w"] == r["verbruik_w"]
    beyond = timeline[offset + len(rows):]
    assert beyond and all(p["verbruik_w"] > 0 for p in beyond)
    # Het fixture heeft 24 uur aan prijzen vanaf het hele uur; opslag zit erin.
    assert beyond[-1]["inkoop"] == pytest.approx(0.50)
    horizon_end = dt_util.parse_datetime(attrs["horizon_einde"])
    first = dt_util.parse_datetime(rows[0]["start"])
    assert horizon_end - first == timedelta(hours=4)


FORECAST = "sensor.prijsreeks"


def _series(start, hours, fn):
    return [
        {
            "start": (start + timedelta(minutes=15 * k)).isoformat(),
            "end": (start + timedelta(minutes=15 * (k + 1))).isoformat(),
            "value": fn(k),
        }
        for k in range(hours * 4)
    ]


async def test_forecast_sensor_fills_missing_import_prices(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    market = lambda k: 0.05 + 0.01 * (k % 9)
    # Afname (all-in) maar 4 uur bekend; marktprijs 4 uur bekend + 6 uur voorspeld.
    hass.states.async_set(
        PRICE, "0.2",
        {"raw_today": _series(start, 4, lambda k: 1.21 * market(k) + 0.169), "unit_of_measurement": "EUR/kWh"},
    )
    known = _series(start, 4, market)
    fc = _series(start, 10, market)[16:]
    hass.states.async_set(FORECAST, "0.1", {"raw_today": known, "raw_forecast": fc, "unit_of_measurement": "EUR/kWh"})
    entry = await _run_wizard(hass, device.id)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "forecast_price_sensor": FORECAST, "horizon_hours": 8}
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    steps = runtime.plan.steps
    assert len(steps) == 32  # 8 uur: horizon, dankzij de voorspelling
    est = [s for s in steps if s.start in runtime.estimated_slots]
    assert est and min(s.start for s in est) == start + timedelta(hours=4)
    k = 20  # kwartier 20 = voorspeld
    s20 = next(s for s in steps if s.start == start + timedelta(minutes=15 * k))
    assert s20.buy == pytest.approx(1.21 * market(k) + 0.169)
    runtime.notify()
    await hass.async_block_till_done()
    status = hass.states.get("sensor.hyxi_energieplanner_status").attributes
    assert "1.2100" in status["prijsvoorspelling"]
    rows = hass.states.get("sensor.hyxi_energieplanner_plan").attributes["kwartieren"]
    assert any(r["voorspeld"] for r in rows) and not rows[0]["voorspeld"]


async def test_forecast_not_used_when_conversion_does_not_fit(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    market = lambda k: 0.05 + 0.01 * (k % 9)
    hass.states.async_set(
        PRICE, "0.2",
        {"raw_today": _series(start, 4, lambda k: 0.30 if k % 2 else 0.20), "unit_of_measurement": "EUR/kWh"},
    )
    hass.states.async_set(FORECAST, "0.1", {"raw_today": _series(start, 10, market), "unit_of_measurement": "EUR/kWh"})
    entry = await _run_wizard(hass, device.id)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "forecast_price_sensor": FORECAST, "horizon_hours": 8}
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    assert len(runtime.plan.steps) <= 16
    assert runtime.forecast_info.startswith("Afnameprijs: niet aangevuld")
    assert not runtime.estimated_slots


async def test_year_change_reminder(hass: HomeAssistant, hyxi, freezer) -> None:
    from homeassistant.components import persistent_notification as pn
    freezer.move_to("2026-12-31T10:00:00+01:00")
    device, _calls = hyxi
    entry = await _run_wizard(hass, device.id)
    notes = pn._async_get_or_create_notifications(hass)
    ours = [n for k, n in notes.items() if k.startswith("hyxi_planner_jaarwissel_")]
    assert len(ours) == 1
    assert "1 januari 2027" in ours[0]["message"]
    # Zelfde dag nog eens: geen tweede melding.
    entry.runtime_data._check_year_reminder()
    assert len([k for k in notes if k.startswith("hyxi_planner_jaarwissel_")]) == 1


async def test_no_reminder_on_normal_day(hass: HomeAssistant, hyxi, freezer) -> None:
    from homeassistant.components import persistent_notification as pn
    freezer.move_to("2026-12-23T10:00:00+01:00")
    device, _calls = hyxi
    await _run_wizard(hass, device.id)
    notes = pn._async_get_or_create_notifications(hass)
    assert not [k for k in notes if k.startswith("hyxi_planner_jaarwissel_")]


async def test_forecast_also_fills_export_prices(hass: HomeAssistant, hyxi) -> None:
    """Terugleversensor met alleen bekende prijzen: de voorspelling vult hem aan,
    zodat het plan niet stopt bij de laatste bekende terugleverprijs."""
    device, _calls = hyxi
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    market = lambda k: 0.05 + 0.01 * (k % 9)
    export = "sensor.marktprijs_frank"
    # Afname: Prijsreeks-achtig met voorspelling; teruglevering: alleen 4 uur bekend.
    hass.states.async_set(
        PRICE, "0.1",
        {"raw_today": _series(start, 4, market), "raw_forecast": _series(start, 10, market)[16:], "unit_of_measurement": "EUR/kWh"},
    )
    hass.states.async_set(export, "0.1", {"raw_today": _series(start, 4, market), "unit_of_measurement": "EUR/kWh"})
    hass.states.async_set(
        FORECAST, "0.1",
        {"raw_today": _series(start, 4, market), "raw_forecast": _series(start, 10, market)[16:], "unit_of_measurement": "EUR/kWh"},
    )
    entry = await _run_wizard(hass, device.id)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "export_price_sensor": export, "forecast_price_sensor": FORECAST,
                 "export_markup": 0.01815, "horizon_hours": 8},
    )
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    steps = runtime.plan.steps
    assert len(steps) == 32
    s20 = next(s for s in steps if s.start == start + timedelta(minutes=15 * 20))
    assert s20.sell == pytest.approx(market(20) + 0.01815)
    assert "Terugleverprijs = 1.0000" in runtime.forecast_info


async def test_plan_stop_by_export_is_reported(hass: HomeAssistant, hyxi) -> None:
    device, _calls = hyxi
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    export = "sensor.terug_kort"
    hass.states.async_set(export, "0.1", {"raw_today": _series(start, 2, lambda k: 0.1), "unit_of_measurement": "EUR/kWh"})
    entry = await _run_wizard(hass, device.id)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "export_price_sensor": export})
    await hass.async_block_till_done()
    runtime = entry.runtime_data
    await runtime.async_replan()
    assert "daarna geen terugleverprijs" in runtime.forecast_info
