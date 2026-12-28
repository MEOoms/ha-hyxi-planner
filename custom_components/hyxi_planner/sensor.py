"""Sensoren van HYXI Energieplanner."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import PlannerConfigEntry
from .const import CONF_SOC_SENSOR, STATUSES
from .entity import PlannerEntity
from .planner import ACTION_CHARGE_GRID
from .runtime import PlannerRuntime

EUR_KWH = "€/kWh"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PlannerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    async_add_entities(
        [
            StatusSensor(runtime),
            ActionSensor(runtime),
            PlanSensor(runtime),
            PriceSensor(runtime, "buy_price_now", 0),
            PriceSensor(runtime, "sell_price_now", 1),
            CostSensor(runtime, "plan_cost", lambda p: p.total_cost),
            CostSensor(runtime, "baseline_cost", lambda p: p.baseline_cost),
            CostSensor(runtime, "expected_savings", lambda p: p.savings),
            PlannedSocSensor(runtime),
            NextChargeSensor(runtime),
            GridChargeReasonSensor(runtime),
            ProfileSamplesSensor(runtime),
            SavingsTodaySensor(runtime),
            SavingsTotalSensor(runtime),
        ]
    )
    if runtime.pv_control_configured:
        async_add_entities([PvLimitSensor(runtime)])


class StatusSensor(PlannerEntity, SensorEntity):
    """Wat de planner nu doet, of waarom niet."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUSES

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "status")

    @property
    def native_value(self) -> str:
        return self.runtime.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rt = self.runtime
        return {
            "uitleg": rt.status_detail,
            "plan_fout": rt.plan_error,
            "prijs_waarschuwing": rt.price_warning,
            "prijsvoorspelling": rt.forecast_info,
            "laatste_fout": rt.last_error,
            "plan_gemaakt": rt.plan.created.isoformat() if rt.plan else None,
        }


class ActionSensor(PlannerEntity, SensorEntity):
    """Het commando dat de planner nu wil (en in testmodus alleen toont)."""

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "action")

    @property
    def native_value(self) -> str | None:
        cmd = self.runtime.desired
        return cmd.label() if cmd else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rt = self.runtime
        step = rt.current_step()
        return {
            "modus": rt.desired.mode if rt.desired else None,
            "vermogen_w": rt.desired.power if rt.desired else None,
            "reden": rt.desired.reason if rt.desired else None,
            "plan_actie": step.action if step else None,
            "laatst_verstuurd": rt.last_sent.label() if rt.last_sent else None,
            "laatst_verstuurd_om": rt.last_sent_at.isoformat() if rt.last_sent_at else None,
        }


class PlanSensor(PlannerEntity, SensorEntity):
    """Het hele plan, per kwartier, als attribuut (voor het dashboard)."""

    _unrecorded_attributes = frozenset({"kwartieren", "tijdlijn", "netladen_uitleg"})

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "plan")

    @property
    def native_value(self) -> int:
        return len(self.runtime.plan.steps) if self.runtime.plan else 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        runtime = self.runtime
        extra: dict[str, Any] = {
            # Alle bekende gegevens per kwartier vanaf 00:00 vandaag, ook buiten het plan.
            "tijdlijn": [
                {
                    "start": dt_util.as_local(start).isoformat(timespec="minutes"),
                    "inkoop": None if buy is None else round(buy, 4),
                    "voorspeld": start in runtime.estimated_slots,
                    "zon_w": round(pv),
                    "verbruik_w": round(load),
                }
                for start, buy, pv, load in runtime.timeline
            ],
            # Voor de kaart: gemeten laadtoestand van vandaag uit de geschiedenis.
            "soc_sensor": runtime.opt(CONF_SOC_SENSOR),
            "horizon_einde": (
                dt_util.as_local(runtime.horizon_end).isoformat(timespec="minutes")
                if runtime.horizon_end
                else None
            ),
        }
        plan = runtime.plan
        if plan is None:
            return {"kwartieren": [], **extra}
        return {
            **extra,
            "kwartieren": [
                {
                    "start": dt_util.as_local(s.start).isoformat(timespec="minutes"),
                    "actie": s.action,
                    "batterij_w": round(s.battery_w),
                    "net_w": round(s.grid_w),
                    "soc_start": round(s.soc_start_pct, 1),
                    "soc": round(s.soc_end_pct, 1),
                    "inkoop": round(s.buy, 4),
                    "voorspeld": s.start in self.runtime.estimated_slots,
                    "teruglevering": round(s.sell, 4),
                    "verbruik_w": round(s.load_w),
                    "zon_w": round(s.pv_w),
                    "zon_afgeknepen_w": round(s.pv_curtailed_w),
                }
                for s in plan.steps
            ],
            "restwaarde_per_kwh": round(plan.terminal_value_per_kwh, 4),
            # Voor de pop-up van de kaart: waarom het plan uit het net laadt.
            "netladen_uitleg": runtime.grid_charge_reason,
        }


class PriceSensor(PlannerEntity, SensorEntity):
    """Inkoop- of terugleverprijs in het huidige kwartier."""

    _attr_native_unit_of_measurement = EUR_KWH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 3

    def __init__(self, runtime: PlannerRuntime, key: str, index: int) -> None:
        super().__init__(runtime, key)
        self._index = index

    @property
    def native_value(self) -> float | None:
        step = self.runtime.current_step()
        if step is None:
            return None
        return round((step.buy, step.sell)[self._index], 5)


class CostSensor(PlannerEntity, SensorEntity):
    """Kosten of besparing over de planhorizon (EUR)."""

    _attr_native_unit_of_measurement = "EUR"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2

    def __init__(self, runtime: PlannerRuntime, key: str, value_fn) -> None:
        super().__init__(runtime, key)
        self._value_fn = value_fn

    @property
    def native_value(self) -> float | None:
        plan = self.runtime.plan
        if plan is None or not plan.steps:
            return None
        return round(self._value_fn(plan), 2)


class PlannedSocSensor(PlannerEntity, SensorEntity):
    """De SOC die het plan nu verwacht; vergelijk met de echte SOC."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "planned_soc")

    @property
    def native_value(self) -> float | None:
        value = self.runtime.planned_soc_now()
        return None if value is None else round(value, 1)


class NextChargeSensor(PlannerEntity, SensorEntity):
    """Het eerstvolgende kwartier waarin uit het net wordt geladen."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "next_grid_charge")

    @property
    def native_value(self) -> datetime | None:
        plan = self.runtime.plan
        if plan is None:
            return None
        now = dt_util.utcnow()
        for step in plan.steps:
            if step.action == ACTION_CHARGE_GRID and step.start >= now.replace(
                minute=now.minute - now.minute % 15, second=0, microsecond=0
            ):
                return step.start
        return None


class GridChargeReasonSensor(PlannerEntity, SensorEntity):
    """Hoeveel kWh het plan uit het net wil laden, en waarom (attributen).

    De attributen komen in de geschiedenis, zodat je achteraf kunt zien wat
    de planner op elk moment dacht.
    """

    _attr_native_unit_of_measurement = "kWh"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "grid_charge_reason")

    @property
    def native_value(self) -> float | None:
        if self.runtime.plan is None:
            return None
        reason = self.runtime.grid_charge_reason
        return reason["netladen_kwh"] if reason else 0.0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        reason = self.runtime.grid_charge_reason
        if not reason:
            return {"uitleg": "Het plan laadt niet uit het net"}
        return {"uitleg": reason_text(reason), **reason}


def _nl(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def reason_text(r: dict[str, Any]) -> str:
    """Korte uitleg in gewone taal."""
    met, zonder = r["met_netladen"], r["zonder_netladen"]
    parts = [
        f"Laadt {_nl(r['netladen_kwh'])} kWh uit het net.",
        f"Voordeel binnen het plan € {_nl(r['voordeel_binnen_plan_eur'], 2)},",
        f"restwaarde € {_nl(r['voordeel_restwaarde_eur'], 2)}"
        f" ({_nl(r['extra_restlading_kwh'])} kWh meer over aan het eind,"
        f" à € {_nl(r['restwaarde_per_kwh'], 3)}).",
    ]
    if met["ontladen_naar_net_kwh"] > zonder["ontladen_naar_net_kwh"]:
        parts.append(
            f"Levert {_nl(met['ontladen_naar_net_kwh'])} kWh uit de batterij terug"
            f" (zonder netladen {_nl(zonder['ontladen_naar_net_kwh'])})."
        )
    if met["zon_teruggeleverd_kwh"] > zonder["zon_teruggeleverd_kwh"]:
        parts.append(
            f"Daardoor gaat {_nl(met['zon_teruggeleverd_kwh'])} kWh zon het net op"
            f" (zonder netladen {_nl(zonder['zon_teruggeleverd_kwh'])})."
        )
    return " ".join(parts)


class ProfileSamplesSensor(PlannerEntity, SensorEntity):
    """Aantal uren verbruiksgeschiedenis in de verbruiksprognose."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "load_history_hours")

    @property
    def native_value(self) -> int:
        return self.runtime.profile_samples


class PvLimitSensor(PlannerEntity, SensorEntity):
    """Gewenste begrenzing van de PV-omvormer, in procent van het maximum."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "pv_limit")

    @property
    def native_value(self) -> float | None:
        decision = self.runtime.pv_decision
        max_w = float(self.runtime.opt("pv_max_w"))
        if decision is None or max_w <= 0:
            return None
        return round(decision.limit_w / max_w * 100, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rt = self.runtime
        decision = rt.pv_decision
        return {
            "begrenzen": decision.limiting if decision else None,
            "begrenzing_w": round(decision.limit_w) if decision else None,
            "uitleg": decision.reason if decision else rt.pv_error,
            "laatst_geschreven": rt.pv_written,
            "geschreven_om": rt.pv_written_at.isoformat() if rt.pv_written_at else None,
            "fout": rt.pv_error,
        }


class _SavingsSensor(PlannerEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = "EUR"
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    @property
    def available(self) -> bool:
        return self.runtime.savings_available


class SavingsTodaySensor(_SavingsSensor):
    """Werkelijk bespaard door de batterij vandaag; om middernacht terug naar 0."""

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "savings_today")

    @property
    def native_value(self) -> float:
        return round(self.runtime.savings.state.today_eur, 4)

    @property
    def last_reset(self) -> datetime:
        return dt_util.start_of_local_day()


class SavingsTotalSensor(_SavingsSensor):
    """Werkelijk bespaard door de batterij sinds de startdatum."""

    def __init__(self, runtime: PlannerRuntime) -> None:
        super().__init__(runtime, "savings_total")

    @property
    def native_value(self) -> float:
        return round(self.runtime.savings.state.total_eur, 4)

    @property
    def last_reset(self) -> datetime | None:
        return self.runtime.savings.state.since

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        since = self.runtime.savings.state.since
        local = dt_util.as_local(since) if since else None
        return {
            "sinds": local.isoformat() if local else None,
            "sinds_tekst": local.strftime("%d-%m-%Y") if local else None,
        }
