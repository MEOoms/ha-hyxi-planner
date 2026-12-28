"""Runtime: maakt het plan en voert het uit via hyxi_cloud.set_battery_mode."""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfPower
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import PowerConverter

from . import curtail, forecast, prices, savings
from .const import (
    CONF_ALLOW_EXPORT_DISCHARGE,
    CONF_BATTERY_POWER,
    CONF_BATTERY_SIGN,
    SIGN_CHARGE_POSITIVE,
    DOMAIN,
    CONF_CAPACITY_WH,
    CONF_CHARGE_EFF,
    CONF_DEADBAND_W,
    CONF_DISCHARGE_EFF,
    CONF_ENERGY_TAX,
    CONF_EXPORT_ENERGY_TAX,
    CONF_EXPORT_MARKUP,
    CONF_EXPORT_VAT,
    CONF_EXPORT_PRICE_SENSOR,
    CONF_FORECAST_PRICE_SENSOR,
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
    CONF_PRICE_UNIT,
    CONF_PV_FORECAST_ENTRIES,
    CONF_PV_LIMIT_ENTITY,
    CONF_PV_MAX_W,
    CONF_PV_POWER,
    PV_WRITE_MIN_INTERVAL_S,
    PV_WRITE_MIN_STEP_PCT,
    CONF_RESERVE_PCT,
    CONF_SELF_USE_MODE,
    CONF_SOC_MAX,
    CONF_SOC_MIN,
    CONF_SOC_SENSOR,
    CONF_TICK_S,
    CONF_VAT,
    CONF_WEAR_COST,
    DEFAULTS,
    GOAL_SELF_CONSUMPTION,
    HYXI_DOMAIN,
    MODE_CHARGE,
    MODE_DISCHARGE,
    MODE_IDLE,
    MODE_SELF_CONSUME,
    PRICE_UNIT_AUTO,
    SELF_USE_P1,
    SIGNAL_UPDATE,
    STALE_AFTER_S,
    STATUS_ACTIVE,
    STATUS_CONFLICT,
    STATUS_DRY_RUN,
    STATUS_ERROR,
    STATUS_NO_PLAN,
    STATUS_OFF,
    STATUS_STALE,
)
from .planner import (
    ACTION_CHARGE_GRID,
    ACTION_DISCHARGE_EXPORT,
    ACTION_HOLD,
    SLOT_MINUTES,
    BatteryParams,
    Plan,
    PlanStep,
    SlotInput,
    explain_grid_charge,
    make_plan,
)

_LOGGER = logging.getLogger(__name__)

# Tijdlijnkaart: hoogstens 7 dagen aan bekende prijzen doorgeven.
MAX_CURVE_SLOTS = 7 * 24 * 60 // SLOT_MINUTES

# Vermogensregeling op P1: welk deel van de afwijking per stap wordt bijgestuurd.
_P1_GAIN = 0.8
# Venster voor het gemiddelde van de netmeter (s).
_P1_WINDOW_S = 30
# Verbruiksprofiel opnieuw opbouwen na zoveel tijd.
_PROFILE_MAX_AGE = timedelta(hours=6)


@dataclass
class Command:
    """Een commando voor de batterij."""

    mode: str
    power: int | None = None
    reason: str = ""

    def label(self) -> str:
        if self.power:
            return f"{self.mode} @ {self.power} W"
        return self.mode


def _state_float(state: State | None) -> float | None:
    if state is None or state.state in ("unknown", "unavailable", ""):
        return None
    try:
        return float(state.state)
    except ValueError:
        return None


def _attr_float(state: State, key: str) -> float | None:
    try:
        return float(state.attributes[key])
    except (KeyError, TypeError, ValueError):
        return None


def _power_w(state: State | None) -> float | None:
    """Vermogen in W, ongeacht de eenheid van de sensor."""
    value = _state_float(state)
    if value is None or state is None:
        return None
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if unit in PowerConverter.VALID_UNITS and unit != UnitOfPower.WATT:
        value = PowerConverter.convert(value, unit, UnitOfPower.WATT)
    return value


def price_sanity_warning(pairs: list[tuple[float, float]]) -> str | None:
    """Waarschuwing als de terugleverprijs gelijk aan of hoger dan de inkoopprijs is.

    Zonder salderen komt dat in Nederland bij een goed ingestelde planner
    vrijwel niet voor (inkoop draagt energiebelasting). Het wijst meestal op
    een instelfout, bijvoorbeeld een lege terugleversensor bij een all-in
    afnamesensor. Alleen een waarschuwing: met salderen kan het kloppen.
    """
    above = sum(1 for buy, sell in pairs if sell >= buy - 1e-6)
    if not above:
        return None
    return (
        f"Terugleverprijs gelijk aan of hoger dan inkoopprijs in {above} van de "
        f"{len(pairs)} kwartieren. Klopt dat niet met je contract, controleer dan "
        "Configureren > Stroomprijzen (bijvoorbeeld een lege terugleversensor "
        "bij een all-in afnamesensor)."
    )


class PlannerRuntime:
    """Alles wat de integratie tijdens het draaien doet."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.plan: Plan | None = None
        self.plan_error: str | None = None
        self.price_warning: str | None = None
        # Uitleg over de prijsvoorspelling (omrekening of waarom niet gebruikt).
        self.forecast_info: str | None = None
        # Waarom het plan uit het net laadt (None = laadt niet uit het net).
        self.grid_charge_reason: dict | None = None
        # Kwartieren waarvan de afnameprijs voorspeld is.
        self.estimated_slots: set[datetime] = set()
        # Alle bekende inkoopprijzen vanaf nu (ook voorbij de planhorizon) en het
        # einde van de planhorizon, voor de tijdlijnkaart.
        self.price_curve: list[tuple[datetime, float]] = []
        self.horizon_end: datetime | None = None
        # Tijdlijn voor de kaart: (start, inkoop of None, zon W, verbruik W) per
        # kwartier van 00:00 vandaag tot het einde van horizon of prijzen.
        self.timeline: list[tuple[datetime, float | None, float, float]] = []
        self.status: str = STATUS_OFF
        self.status_detail: str = ""
        self.enabled: bool = False
        self.dry_run: bool = True
        self.desired: Command | None = None
        self.last_sent: Command | None = None
        self.last_sent_at: datetime | None = None
        self.last_error: str | None = None
        self.price_now: tuple[float, float] | None = None
        self._last_mode_change = -1e9
        self._last_power_change = -1e9
        self._p1: deque[tuple[float, float]] = deque()
        self._setpoint_w = 0.0  # P1-regeling: + ontladen, - laden
        self._profile: forecast.LoadProfile | None = None
        self._reminders_shown: set[str] = set()
        self._profile_built: datetime | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._planning = False
        self._conflict_logged = False
        # Zonnebegrenzer
        self.pv_decision: curtail.PvDecision | None = None
        self.pv_written: float | None = None  # laatst geschreven waarde (eenheid entiteit)
        self.pv_written_at: datetime | None = None
        self.pv_error: str | None = None
        self._pv_last_write = -1e9
        self._pv_touched = False  # wij hebben de begrenzing veranderd
        # Werkelijke besparing
        self.savings = savings.SavingsTracker(
            savings.SavingsState(day=dt_util.now().date())
        )
        self._savings_store: Store = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.besparing"
        )

    # ── Instellingen ──────────────────────────────────────────────────────

    def opt(self, key: str) -> Any:
        """Een instelling, of de standaardwaarde."""
        value = self.entry.options.get(key)
        return DEFAULTS.get(key) if value is None else value

    @property
    def signal(self) -> str:
        return SIGNAL_UPDATE.format(self.entry.entry_id)

    @callback
    def notify(self) -> None:
        async_dispatcher_send(self.hass, self.signal)

    # ── Levenscyclus ──────────────────────────────────────────────────────

    async def async_start(self) -> None:
        hass = self.hass
        stored = await self._savings_store.async_load()
        if stored:
            self.savings.state = savings.SavingsState.from_dict(
                stored, dt_util.now().date()
            )
        self._unsubs.append(
            async_track_time_change(
                hass, self._on_midnight, hour=0, minute=0, second=0
            )
        )
        # Jaarwisseling: herinnering om belasting en btw na te kijken.
        self._unsubs.append(
            async_track_time_change(
                hass, self._on_year_reminder, hour=9, minute=0, second=0
            )
        )
        self._check_year_reminder()
        self._unsubs.append(
            async_track_time_change(
                hass, self._on_replan_time, minute=[0, 15, 30, 45], second=5
            )
        )
        self._unsubs.append(
            async_track_time_interval(
                hass, self._on_tick, timedelta(seconds=int(self.opt(CONF_TICK_S)))
            )
        )
        price_entities = [
            e
            for e in (
                self.opt(CONF_PRICE_SENSOR),
                self.opt(CONF_EXPORT_PRICE_SENSOR),
                self.opt(CONF_FORECAST_PRICE_SENSOR),
            )
            if e
        ]
        if price_entities:
            self._unsubs.append(
                async_track_state_change_event(
                    hass, price_entities, self._on_price_change
                )
            )
        grid_entity = self.opt(CONF_GRID_POWER)
        if grid_entity:
            self._unsubs.append(
                async_track_state_change_event(hass, [grid_entity], self._on_grid)
            )
        hass.async_create_task(self.async_replan())
        # Bij het opstarten van HA zijn niet alle sensoren direct beschikbaar.
        self._unsubs.append(async_at_started(hass, self._on_started))

    async def _on_started(self, _hass: HomeAssistant) -> None:
        await self.async_replan()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._savings_store.async_save(self.savings.state.as_dict())
        await self.async_release()

    async def async_release(self) -> None:
        """Geef de batterij terug aan de omvormer (eigen verbruik)."""
        if self.last_sent is not None and not self.dry_run:
            await self._send(Command(MODE_SELF_CONSUME, reason="planner gestopt"))
        self.last_sent = None
        await self.async_pv_restore()

    # ── Plannen ───────────────────────────────────────────────────────────

    @callback
    def _on_replan_time(self, _now: datetime) -> None:
        self.hass.async_create_task(self.async_replan())

    @callback
    def _on_year_reminder(self, _now) -> None:
        self._check_year_reminder()

    @callback
    def _check_year_reminder(self) -> None:
        """Op 31 december en 1 januari: melding om energiebelasting en btw na te
        kijken (die veranderen meestal per 1 januari). Hoogstens één melding per
        dag zolang Home Assistant draait; na een herstart op zo'n dag kan hij
        nog een keer verschijnen."""
        today = dt_util.now().date()
        if (today.month, today.day) not in ((12, 31), (1, 1)):
            return
        key = f"{self.entry.entry_id}_{today.isoformat()}"
        if key in self._reminders_shown:
            return
        self._reminders_shown.add(key)
        year = today.year + 1 if today.month == 12 else today.year
        imp, exp = self._price_costs()

        def fmt(c) -> str:
            return (
                f"opslag € {c.markup:.5f}, energiebelasting € {c.energy_tax:.5f}, "
                f"btw {c.vat_pct:g} %"
            )

        persistent_notification.async_create(
            self.hass,
            (
                f"Per 1 januari {year} veranderen meestal de energiebelasting en "
                "soms de btw of de tarieven van je leverancier. Kijk ze na onder "
                "Instellingen → Apparaten en diensten → HYXI Energieplanner → "
                "Configureren → Stroomprijzen.\n\n"
                f"Nu ingesteld:\n- Afname: {fmt(imp)}\n- Teruglevering: {fmt(exp)}\n\n"
                "Gebruik je een all-in prijssensor (velden leeg), dan hoeft er "
                "meestal niets te veranderen."
            ),
            title="HYXI Energieplanner: belasting en btw nakijken",
            notification_id=f"hyxi_planner_jaarwissel_{key}",
        )

    @callback
    def _on_price_change(self, event) -> None:
        old = event.data.get("old_state")
        new = event.data.get("new_state")
        if old is None or new is None or old.attributes != new.attributes:
            self.hass.async_create_task(self.async_replan())

    async def async_replan(self) -> None:
        """Maak een nieuw plan."""
        if self._planning:
            return
        self._planning = True
        self.plan_error = None
        self.price_warning = None
        self.price_curve = []
        self.horizon_end = None
        self.timeline = []
        self.forecast_info = None
        self.grid_charge_reason = None
        self.estimated_slots = set()
        try:
            plan = await self._async_build_plan()
            self.plan = plan
        except Exception as err:  # pylint: disable=broad-exception-caught
            _LOGGER.exception("Plannen mislukt")
            self.plan_error = str(err)
        finally:
            self._planning = False
        self.notify()

    async def _async_build_plan(self) -> Plan:
        now = dt_util.utcnow()
        soc = _state_float(self.hass.states.get(self.opt(CONF_SOC_SENSOR)))
        if soc is None:
            self.plan_error = "SOC-sensor heeft geen waarde"
            return Plan(created=now)

        goal = self.opt(CONF_GOAL)
        max_slots = int(float(self.opt(CONF_HORIZON_H)) * 60 / SLOT_MINUTES)
        self.horizon_end = now.replace(
            minute=now.minute - now.minute % SLOT_MINUTES, second=0, microsecond=0
        ) + timedelta(minutes=SLOT_MINUTES * max_slots)

        if goal == GOAL_SELF_CONSUMPTION:
            first = now.replace(
                minute=now.minute - now.minute % SLOT_MINUTES, second=0, microsecond=0
            )
            starts = [first + timedelta(minutes=SLOT_MINUTES * k) for k in range(max_slots)]
            price_of = {s: (1.0, 0.0) for s in starts}
        else:
            points, unit = await self._async_price_points()
            points = await self._async_fill_with_forecast(points, unit, now)
            hourly = self.opt(CONF_PRICE_PERIOD) == PRICE_PERIOD_HOUR
            if hourly:
                points = prices.to_hourly(points)
            if not points:
                self.plan_error = "Geen prijzen gevonden in de prijssensor"
                return Plan(created=now)
            buy_costs, sell_costs = self._price_costs()
            all_starts = prices.slot_starts(points, now)
            # Voor de kaart: ook de bekende prijzen van vandaag vóór nu (vanaf 00:00).
            past = []
            t = dt_util.start_of_local_day(dt_util.as_local(now))
            first_slot = all_starts[0] if all_starts else now
            while t < first_slot:
                if prices.price_for_slot(points, t) is not None:
                    past.append(t)
                t += timedelta(minutes=SLOT_MINUTES)
            self.price_curve = [
                (
                    start,
                    prices.apply_costs(
                        prices.to_eur_per_kwh(prices.price_for_slot(points, start), unit),
                        buy_costs,
                    ),
                )
                for start in past + all_starts[:MAX_CURVE_SLOTS]
            ]
            self.estimated_slots = {
                start
                for start in past + all_starts[:MAX_CURVE_SLOTS]
                if prices.point_for_slot(points, start).estimated
            }
            starts = all_starts[:max_slots]
            export_points: list[prices.PricePoint] = []
            export_unit = prices.UNIT_EUR_KWH
            export_entity = self.opt(CONF_EXPORT_PRICE_SENSOR)
            if export_entity:
                # Een gekozen terugleversensor zonder prijzen: niet stilletjes
                # met de afnameprijs rekenen, maar geen plan (= eigen verbruik).
                export_points, export_unit = await self._async_sensor_points(
                    export_entity, PRICE_UNIT_AUTO
                )
                export_points = await self._async_fill_with_forecast(
                    export_points, export_unit, now, "Terugleverprijs"
                )
                if hourly:
                    export_points = prices.to_hourly(export_points)
                if not export_points:
                    self.plan_error = "Geen prijzen gevonden in de terugleverprijssensor"
                    return Plan(created=now)
            price_of = {}
            for start in starts:
                raw = prices.price_for_slot(points, start)
                eur = prices.to_eur_per_kwh(raw, unit)
                buy = prices.apply_costs(eur, buy_costs)
                # Zonder aparte terugleversensor: dezelfde bronprijs als afname.
                eur_export = eur
                if export_points:
                    raw_export = prices.price_for_slot(export_points, start)
                    if raw_export is None:
                        # Planner rekent niet verder dan de terugleverprijzen.
                        self._add_forecast_info(
                            "Plan stopt om "
                            f"{dt_util.as_local(start).strftime('%d-%m %H:%M')}: "
                            "daarna geen terugleverprijs"
                        )
                        starts = starts[: starts.index(start)]
                        break
                    eur_export = prices.to_eur_per_kwh(raw_export, export_unit)
                sell = prices.apply_costs(eur_export, sell_costs)
                price_of[start] = (buy, sell)
        if not starts:
            self.plan_error = "Geen kwartieren met een bekende prijs"
            return Plan(created=now)
        if goal != GOAL_SELF_CONSUMPTION:
            self.price_warning = price_sanity_warning(
                [price_of[s] for s in starts]
            )

        profile = await self._async_profile()
        periods = await forecast.async_get_pv_periods(
            self.hass, list(self.opt(CONF_PV_FORECAST_ENTRIES) or [])
        )
        self.timeline = self._build_timeline(now, profile, periods)
        slots = [
            SlotInput(
                start=start,
                buy=price_of[start][0],
                sell=price_of[start][1],
                load_w=profile.load_for(start + timedelta(minutes=SLOT_MINUTES / 2)),
                pv_w=forecast.pv_for_slot(periods, start),
                pv_curtailable=self.pv_control_configured,
            )
            for start in starts
        ]
        params = self._battery_params()
        plan = await self.hass.async_add_executor_job(
            make_plan, slots, params, soc, now
        )
        try:
            self.grid_charge_reason = await self.hass.async_add_executor_job(
                explain_grid_charge,
                slots,
                params,
                soc,
                plan,
                now,
                lambda m: dt_util.as_local(m).strftime("%d-%m %H:%M"),
            )
        except Exception:  # pylint: disable=broad-exception-caught
            # Uitleg is bijzaak: het plan zelf blijft geldig.
            _LOGGER.exception("Uitleg netladen berekenen mislukt")
            self.grid_charge_reason = None
        return plan

    def _build_timeline(
        self, now: datetime, profile, periods
    ) -> list[tuple[datetime, float | None, float, float]]:
        """Alle bekende gegevens voor de kaart, ook buiten het plan: van 00:00
        vandaag tot het einde van de horizon of, als dat later is, van de prijzen."""
        step = timedelta(minutes=SLOT_MINUTES)
        buy_at = dict(self.price_curve)
        end = self.horizon_end or now
        if self.price_curve:
            end = max(end, self.price_curve[-1][0] + step)
        t = dt_util.as_utc(dt_util.start_of_local_day(dt_util.as_local(now)))
        out = []
        while t < end:
            out.append(
                (
                    t,
                    buy_at.get(t),
                    forecast.pv_for_slot(periods, t),
                    profile.load_for(t + step / 2),
                )
            )
            t += step
        return out

    def _battery_params(self) -> BatteryParams:
        goal = self.opt(CONF_GOAL)
        max_import = float(self.opt(CONF_MAX_IMPORT_W) or 0)
        return BatteryParams(
            capacity_wh=float(self.opt(CONF_CAPACITY_WH)),
            soc_min_pct=float(self.opt(CONF_SOC_MIN)),
            soc_max_pct=float(self.opt(CONF_SOC_MAX)),
            max_charge_w=float(self.opt(CONF_MAX_CHARGE_W)),
            max_discharge_w=float(self.opt(CONF_MAX_DISCHARGE_W)),
            charge_efficiency=float(self.opt(CONF_CHARGE_EFF)) / 100,
            discharge_efficiency=float(self.opt(CONF_DISCHARGE_EFF)) / 100,
            wear_cost_per_kwh=0.0
            if goal == GOAL_SELF_CONSUMPTION
            else float(self.opt(CONF_WEAR_COST)),
            reserve_pct=float(self.opt(CONF_RESERVE_PCT)),
            allow_grid_charge=goal != GOAL_SELF_CONSUMPTION,
            allow_export_discharge=goal != GOAL_SELF_CONSUMPTION
            and bool(self.opt(CONF_ALLOW_EXPORT_DISCHARGE)),
            max_import_w=max_import if max_import > 0 else None,
        )

    def _price_costs(self) -> tuple[prices.PriceCosts, prices.PriceCosts]:
        """Opslag, belasting en btw voor afname en voor teruglevering."""
        return (
            prices.PriceCosts(
                markup=float(self.opt(CONF_MARKUP)),
                energy_tax=float(self.opt(CONF_ENERGY_TAX)),
                vat_pct=float(self.opt(CONF_VAT)),
            ),
            prices.PriceCosts(
                markup=float(self.opt(CONF_EXPORT_MARKUP)),
                energy_tax=float(self.opt(CONF_EXPORT_ENERGY_TAX)),
                vat_pct=float(self.opt(CONF_EXPORT_VAT)),
            ),
        )

    def _add_forecast_info(self, text: str) -> None:
        self.forecast_info = f"{self.forecast_info}. {text}" if self.forecast_info else text

    async def _async_fill_with_forecast(
        self,
        points: list[prices.PricePoint],
        unit: str,
        now: datetime,
        label: str = "Afnameprijs",
    ) -> list[prices.PricePoint]:
        """Vul kwartieren zonder prijs aan met de omgerekende marktprijs van de
        voorspellingssensor (als die is gekozen). Voor afname en teruglevering."""
        entity = self.opt(CONF_FORECAST_PRICE_SENSOR)
        if not entity or not points:
            return points
        market, _unit = await self._async_sensor_points(entity, PRICE_UNIT_AUTO)
        if not market:
            self._add_forecast_info(
                f"{label}: niet aangevuld, geen prijzen in de voorspellingssensor"
            )
            return points
        conv, reason = prices.derive_conversion(
            [p for p in points if not p.estimated],
            [p for p in market if not p.estimated],
            unit,
        )
        if conv is None:
            self._add_forecast_info(f"{label}: niet aangevuld, {reason}")
            return points
        start = now.replace(
            minute=now.minute - now.minute % SLOT_MINUTES, second=0, microsecond=0
        )
        # Ook voorbij de horizon (voor de kaart); de planner kijkt niet verder dan de horizon.
        end = min(
            max(p.end for p in market),
            start + timedelta(minutes=SLOT_MINUTES * MAX_CURVE_SLOTS),
        )
        filled = prices.fill_with_forecast(points, market, conv, start, end)
        added = len(filled) - len(points)
        self._add_forecast_info(
            f"{label} = {conv.factor:.4f} × marktprijs + {conv.offset:.4f} "
            f"(afgeleid uit {conv.pairs} kwartieren van {conv.day}, grootste afwijking "
            f"{prices.to_eur_per_kwh(conv.max_residual, unit) * 100:.3f} ct/kWh); "
            f"{added} kwartieren aangevuld"
        )
        return filled

    async def _async_price_points(self) -> tuple[list[prices.PricePoint], str]:
        """Prijspunten van de afnamesensor en hun eenheid."""
        return await self._async_sensor_points(
            self.opt(CONF_PRICE_SENSOR), self.opt(CONF_PRICE_UNIT)
        )

    async def _async_sensor_points(
        self, entity_id: str | None, unit_opt: str
    ) -> tuple[list[prices.PricePoint], str]:
        """Prijspunten van een prijssensor (afname of teruglevering) en hun eenheid.

        Voor beide richtingen hetzelfde: de prijslijst uit de attributen, of via
        de Nord Pool-integratie van HA zelf. Opslag, belasting en btw komen er
        later bij (zie ``_price_costs``).
        """
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return [], prices.UNIT_EUR_KWH
        reg = er.async_get(self.hass).async_get(entity_id)
        if reg is not None and reg.platform == "nordpool" and reg.config_entry_id:
            points = await self._async_nordpool_points(reg.config_entry_id)
            if points:
                unit = unit_opt if unit_opt != PRICE_UNIT_AUTO else prices.UNIT_EUR_MWH
                return points, unit
        points = prices.points_from_attributes(state.attributes)
        unit = unit_opt
        if unit == PRICE_UNIT_AUTO:
            unit = (
                prices.unit_from_uom(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
                or prices.UNIT_EUR_KWH
            )
        return points, unit

    async def _async_nordpool_points(self, entry_id: str) -> list[prices.PricePoint]:
        """Prijzen van vandaag en morgen via nordpool.get_prices_for_date (EUR/MWh)."""
        points: list[prices.PricePoint] = []
        today = dt_util.now().date()
        for day in (today, today + timedelta(days=1)):
            try:
                response = await self.hass.services.async_call(
                    "nordpool",
                    "get_prices_for_date",
                    {"config_entry": entry_id, "date": day.isoformat()},
                    blocking=True,
                    return_response=True,
                )
            except HomeAssistantError as err:
                _LOGGER.debug("Nord Pool-prijzen voor %s niet beschikbaar: %s", day, err)
                continue
            if not isinstance(response, dict) or not response:
                continue
            area_prices = next(iter(response.values()))
            if isinstance(area_prices, list):
                points.extend(prices.points_from_list(area_prices))
        return sorted(points, key=lambda p: p.start)

    async def _async_profile(self) -> forecast.LoadProfile:
        now = dt_util.utcnow()
        if (
            self._profile is None
            or self._profile_built is None
            or now - self._profile_built > _PROFILE_MAX_AGE
        ):
            load_entity = self.opt(CONF_LOAD_POWER)
            fallback = float(self.opt(CONF_FALLBACK_LOAD_W))
            min_load = float(self.opt(CONF_MIN_LOAD_W))
            if load_entity:
                self._profile = await forecast.async_build_load_profile(
                    self.hass,
                    load_entity,
                    int(self.opt(CONF_LOAD_WEEKS)),
                    fallback,
                    min_load,
                )
            else:
                self._profile = forecast.LoadProfile(fallback, min_load)
            self._profile_built = now
        return self._profile

    @property
    def profile_samples(self) -> int:
        return self._profile.samples if self._profile else 0

    # ── Uitvoeren ─────────────────────────────────────────────────────────

    @callback
    def _on_grid(self, event) -> None:
        value = _power_w(event.data.get("new_state"))
        if value is None:
            return
        if self.opt(CONF_INVERT_GRID):
            value = -value
        now = time.monotonic()
        self._p1.append((now, value))
        while self._p1 and self._p1[0][0] < now - _P1_WINDOW_S:
            self._p1.popleft()
        self._count_savings(now, value)

    # ── Werkelijke besparing ──────────────────────────────────────────────

    @property
    def savings_available(self) -> bool:
        return bool(self.opt(CONF_BATTERY_POWER)) and self.opt(CONF_GOAL) != GOAL_SELF_CONSUMPTION

    def battery_w(self) -> float | None:
        """Batterijvermogen in W, + is ontladen."""
        entity = self.opt(CONF_BATTERY_POWER)
        if not entity:
            return None
        value = _power_w(self.hass.states.get(entity))
        if value is None:
            return None
        return -value if self.opt(CONF_BATTERY_SIGN) == SIGN_CHARGE_POSITIVE else value

    def _count_savings(self, t_s: float, grid_w: float | None) -> None:
        if not self.savings_available:
            return
        now = dt_util.now()
        self.savings.roll_day(now.date())
        step = self.current_step()
        self.savings.add_sample(
            t_s,
            grid_w,
            self.battery_w(),
            step.buy if step else None,
            step.sell if step else None,
            now,
        )
        self._savings_store.async_delay_save(self.savings.state.as_dict, 60)

    @callback
    def _on_midnight(self, now: datetime) -> None:
        self.savings.roll_day(dt_util.as_local(now).date())
        self._savings_store.async_delay_save(self.savings.state.as_dict, 1)
        self.notify()

    async def async_reset_savings(self) -> None:
        """Totale besparing op 0, startdatum vandaag."""
        self.savings.reset_total(dt_util.now())
        await self._savings_store.async_save(self.savings.state.as_dict())
        self.notify()

    def grid_avg_w(self) -> float | None:
        """Gemiddelde netafname (W) over het laatste halve minuut, + is afname."""
        now = time.monotonic()
        recent = [v for t, v in self._p1 if t >= now - _P1_WINDOW_S]
        if recent:
            return sum(recent) / len(recent)
        value = _power_w(self.hass.states.get(self.opt(CONF_GRID_POWER)))
        if value is None:
            return None
        return -value if self.opt(CONF_INVERT_GRID) else value

    def soc(self) -> float | None:
        state = self.hass.states.get(self.opt(CONF_SOC_SENSOR))
        value = _state_float(state)
        if value is None or state is None:
            return None
        age = (dt_util.utcnow() - state.last_reported).total_seconds()
        return None if age > STALE_AFTER_S else value

    def current_step(self) -> PlanStep | None:
        return self.plan.step_at(dt_util.utcnow()) if self.plan else None

    def planned_soc_now(self) -> float | None:
        """Geplande SOC op dit moment, lineair binnen het kwartier."""
        step = self.current_step()
        if step is None:
            return None
        frac = (dt_util.utcnow() - step.start).total_seconds() / (SLOT_MINUTES * 60)
        frac = min(max(frac, 0.0), 1.0)
        return step.soc_start_pct + (step.soc_end_pct - step.soc_start_pct) * frac

    @callback
    def _on_tick(self, _now: datetime) -> None:
        self.hass.async_create_task(self.async_tick())

    async def async_tick(self) -> None:
        """Bepaal wat de batterij nu moet doen en stuur het (eens per tick)."""
        # Ook zonder nieuwe P1-meting doortellen (de meter meldt alleen wijzigingen).
        grid_now = _power_w(self.hass.states.get(self.opt(CONF_GRID_POWER)))
        if grid_now is not None and self.opt(CONF_INVERT_GRID):
            grid_now = -grid_now
        self._count_savings(time.monotonic(), grid_now)
        if not self.enabled:
            self.status = STATUS_OFF
            self.desired = None
            self.pv_decision = None
            await self.async_pv_restore()
            self.notify()
            return

        command, status, detail = self._decide()
        if not command.reason.startswith("eigen verbruik (P1"):
            # De P1-regeling begint opnieuw zodra iets anders stuurt.
            self._setpoint_w = 0.0
        self.desired = command
        self.status = STATUS_DRY_RUN if self.dry_run and status == STATUS_ACTIVE else status
        self.status_detail = detail
        step = self.current_step()
        self.price_now = (step.buy, step.sell) if step else None

        if not self.dry_run and self._should_send(command):
            await self._send(command)
        await self._async_pv_tick(step)
        self.notify()

    # ── Zonnebegrenzer ────────────────────────────────────────────────────

    @property
    def pv_control_configured(self) -> bool:
        return bool(self.opt(CONF_PV_LIMIT_ENTITY))

    def _pv_entity(self) -> State | None:
        entity_id = self.opt(CONF_PV_LIMIT_ENTITY)
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in ("unknown", "unavailable"):
            return None
        return state

    def _pv_value(self, limit_w: float, state: State) -> float:
        return curtail.to_entity_value(
            limit_w,
            float(self.opt(CONF_PV_MAX_W)),
            state.attributes.get(ATTR_UNIT_OF_MEASUREMENT),
            _attr_float(state, "min"),
            _attr_float(state, "max"),
            _attr_float(state, "step"),
        )

    def _pv_limit_now_w(self, state: State) -> float | None:
        """De begrenzing die nu op de omvormer staat, in W."""
        value = _state_float(state)
        if value is None:
            return None
        unit = (state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) or "%").strip().lower()
        if unit == "w":
            return value
        if unit == "kw":
            return value * 1000
        return value / 100 * float(self.opt(CONF_PV_MAX_W))

    async def _async_pv_tick(self, step: PlanStep | None) -> None:
        if not self.pv_control_configured:
            self.pv_decision = None
            return
        state = self._pv_entity()
        if state is None:
            self.pv_decision = None
            self.pv_error = "Begrenzing van de PV-omvormer is niet beschikbaar"
            return
        pv_entity = self.opt(CONF_PV_POWER)
        pv_now = _power_w(self.hass.states.get(pv_entity)) if pv_entity else None
        decision = curtail.decide_pv_limit(
            step.buy if step else None,
            step.sell if step else None,
            float(self.opt(CONF_PV_MAX_W)),
            self.grid_avg_w(),
            pv_now,
            self._pv_limit_now_w(state),
        )
        self.pv_decision = decision
        if self.dry_run:
            # In testmodus niets begrenzen; wel terugzetten wat wij eerder zetten.
            await self.async_pv_restore()
            return
        await self._async_pv_write(decision.limit_w, state)

    async def _async_pv_write(
        self, limit_w: float, state: State, force: bool = False
    ) -> None:
        value = self._pv_value(limit_w, state)
        full = self._pv_value(float(self.opt(CONF_PV_MAX_W)), state)
        current = _state_float(state)
        if current is not None and abs(value - current) < 1e-6:
            self._pv_touched = value < full
            return
        if not force and current is not None:
            span = full if full > 0 else 100.0
            lowest = _attr_float(state, "min") or 0.0
            to_edge = abs(value - full) < 1e-6 or abs(value - lowest) < 1e-6
            if not to_edge and abs(value - current) / span * 100 < PV_WRITE_MIN_STEP_PCT:
                return
            if time.monotonic() - self._pv_last_write < PV_WRITE_MIN_INTERVAL_S:
                return
        try:
            await self.hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": state.entity_id, "value": value},
                blocking=True,
            )
        except (HomeAssistantError, ValueError) as err:
            self.pv_error = str(err)
            _LOGGER.warning("PV-begrenzing %s schrijven mislukt: %s", value, err)
            return
        self.pv_error = None
        self.pv_written = value
        self.pv_written_at = dt_util.utcnow()
        self._pv_last_write = time.monotonic()
        self._pv_touched = value < full
        _LOGGER.info("PV-omvormer begrenzing -> %s", value)

    async def async_pv_restore(self) -> None:
        """Zet de PV-omvormer terug op vol vermogen als wij hem begrensden."""
        if not self._pv_touched:
            return
        state = self._pv_entity()
        if state is None:
            return
        await self._async_pv_write(float(self.opt(CONF_PV_MAX_W)), state, force=True)

    def _decide(self) -> tuple[Command, str, str]:
        """(commando, status, uitleg). Valt altijd terug op eigen verbruik."""
        soc = self.soc()
        if soc is None:
            return (
                Command(MODE_SELF_CONSUME, reason="geen SOC"),
                STATUS_STALE,
                "SOC-sensor geeft geen (recente) waarde",
            )
        step = self.current_step()
        if step is None:
            return (
                Command(MODE_SELF_CONSUME, reason="geen plan"),
                STATUS_NO_PLAN,
                self.plan_error or "Geen plan voor dit kwartier",
            )

        floor = max(float(self.opt(CONF_SOC_MIN)), float(self.opt(CONF_RESERVE_PCT)))
        ceil = float(self.opt(CONF_SOC_MAX))
        grid = self.grid_avg_w()
        deadband = float(self.opt(CONF_DEADBAND_W))

        if step.action == ACTION_CHARGE_GRID:
            if soc >= ceil:
                return Command(MODE_IDLE, reason="vol"), STATUS_ACTIVE, "Batterij vol"
            return (
                Command(MODE_CHARGE, int(round(step.battery_w)), "plan: laden uit net"),
                STATUS_ACTIVE,
                "Laden uit het net (goedkoop kwartier)",
            )
        if step.action == ACTION_DISCHARGE_EXPORT:
            if soc <= floor:
                return Command(MODE_IDLE, reason="vloer"), STATUS_ACTIVE, "Reserve bereikt"
            return (
                Command(
                    MODE_DISCHARGE, int(round(-step.battery_w)), "plan: ontladen naar net"
                ),
                STATUS_ACTIVE,
                "Ontladen naar het net (duur kwartier)",
            )
        if step.action == ACTION_HOLD:
            intentional_export = step.grid_w < -deadband
            if (
                not intentional_export
                and grid is not None
                and grid < -deadband
                and soc < ceil
            ):
                return (
                    self._self_use(soc, floor, ceil, grid, deadband),
                    STATUS_ACTIVE,
                    "Onverwacht zonne-overschot: opslaan",
                )
            return (
                Command(MODE_IDLE, reason="plan: vasthouden"),
                STATUS_ACTIVE,
                "Energie vasthouden voor een duurder moment",
            )
        return (
            self._self_use(soc, floor, ceil, grid, deadband),
            STATUS_ACTIVE,
            "Eigen verbruik",
        )

    def _self_use(
        self, soc: float, floor: float, ceil: float, grid: float | None, deadband: float
    ) -> Command:
        """Eigen verbruik: via de omvormer zelf, of door zelf op P1 te regelen."""
        if soc <= floor and (grid is None or grid > deadband):
            # De omvormer zou onder de reserve ontladen.
            self._setpoint_w = 0.0
            return Command(MODE_IDLE, reason="reserve")
        if self.opt(CONF_SELF_USE_MODE) != SELF_USE_P1:
            return Command(MODE_SELF_CONSUME, reason="eigen verbruik (omvormer)")
        if grid is None:
            return Command(MODE_IDLE, reason="netmeter geeft geen waarde")
        # Netafname > 0: meer ontladen. Teruglevering: meer laden.
        setpoint = self._setpoint_w + _P1_GAIN * grid
        setpoint = min(setpoint, float(self.opt(CONF_MAX_DISCHARGE_W)))
        setpoint = max(setpoint, -float(self.opt(CONF_MAX_CHARGE_W)))
        if soc <= floor:
            setpoint = min(setpoint, 0.0)
        if soc >= ceil:
            setpoint = max(setpoint, 0.0)
        self._setpoint_w = setpoint
        if setpoint > deadband:
            return Command(MODE_DISCHARGE, int(round(setpoint)), "eigen verbruik (P1)")
        if setpoint < -deadband:
            return Command(MODE_CHARGE, int(round(-setpoint)), "eigen verbruik (P1)")
        return Command(MODE_IDLE, reason="eigen verbruik (P1, in balans)")

    def _should_send(self, command: Command) -> bool:
        now = time.monotonic()
        last = self.last_sent
        if last is None:
            return True
        if command.mode != last.mode:
            return now - self._last_mode_change >= float(self.opt(CONF_MODE_COOLDOWN_S))
        if command.mode in (MODE_CHARGE, MODE_DISCHARGE):
            threshold = float(self.opt(CONF_POWER_THRESHOLD_W))
            return abs((command.power or 0) - (last.power or 0)) >= threshold
        return False

    async def _send(self, command: Command) -> None:
        data: dict[str, Any] = {"mode": command.mode}
        if command.power is not None and command.mode in (MODE_CHARGE, MODE_DISCHARGE):
            data["power"] = max(int(command.power), 0)
        device_id = self.opt(CONF_HYXI_DEVICE)
        try:
            await self.hass.services.async_call(
                HYXI_DOMAIN,
                "set_battery_mode",
                data,
                target={"device_id": device_id},
                blocking=True,
            )
        except HomeAssistantError as err:
            message = str(err)
            if "Energy Manager" in message:
                self.status = STATUS_CONFLICT
                self.status_detail = (
                    "De Energy Manager van de HYXI-integratie staat aan. Zet die uit."
                )
                if not self._conflict_logged:
                    _LOGGER.warning("HYXI Energy Manager is actief; commando niet verstuurd")
                    self._conflict_logged = True
            else:
                self.status = STATUS_ERROR
                self.status_detail = message
                _LOGGER.warning("Commando %s mislukt: %s", command.label(), message)
            self.last_error = message
            return
        now = time.monotonic()
        if self.last_sent is None or self.last_sent.mode != command.mode:
            self._last_mode_change = now
        self._last_power_change = now
        self.last_sent = command
        self.last_sent_at = dt_util.utcnow()
        self.last_error = None
        self._conflict_logged = False
        _LOGGER.info("Batterij -> %s (%s)", command.label(), command.reason)
