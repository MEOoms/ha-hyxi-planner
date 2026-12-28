"""Kwartierplanner voor de thuisbatterij.

Puur Python, zonder Home Assistant-afhankelijkheden, zodat hij los te testen is.

Het plan wordt berekend met dynamisch programmeren over de laadtoestand (SOC)
van de batterij: voor elk kwartier en elke SOC-stap wordt de goedkoopste route
naar het einde van de horizon bepaald. Per kwartier mag de batterij laden of
ontladen binnen de vermogensgrenzen. De kosten per kwartier zijn:

    netafname x inkoopprijs - teruglevering x terugleverprijs + slijtage

Energie die aan het eind van de horizon nog in de batterij zit, krijgt een
restwaarde, anders zou de planner de batterij aan het eind altijd leegtrekken.

Tekenafspraken:
    battery_w > 0  : batterij laadt (vermogen aan de AC-kant)
    battery_w < 0  : batterij ontlaadt
    grid_w   > 0   : afname van het net
    grid_w   < 0   : teruglevering aan het net
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

SLOT_MINUTES = 15
SLOT_HOURS = SLOT_MINUTES / 60

# Actielabels die de uitvoerder begrijpt.
ACTION_CHARGE_GRID = "laden_uit_net"
ACTION_DISCHARGE_EXPORT = "ontladen_naar_net"
ACTION_SELF_USE = "eigen_verbruik"
ACTION_HOLD = "vasthouden"

# Onder dit vermogen (W) telt een batterij- of netstroom als "nul".
_NEAR_ZERO_W = 50.0

# Korting op de restwaarde van energie aan het eind van de horizon.
TERMINAL_DISCOUNT = 0.9
# Kleine tijdsvoorkeur per kwartier: bij gelijke kosten liever nu dan later
# (ongeveer 1 % per dag). Alleen voor de keuze, niet voor de getoonde kosten.
TIME_DISCOUNT = 0.9999


@dataclass(frozen=True)
class SlotInput:
    """Invoer voor een kwartier."""

    start: datetime
    buy: float  # EUR/kWh, wat afname kost
    sell: float  # EUR/kWh, wat teruglevering oplevert (mag negatief zijn)
    load_w: float  # verwacht huisverbruik
    pv_w: float  # verwachte zonneproductie
    # Mag de zon worden afgeknepen (SolarEdge-begrenzing ingesteld)?
    pv_curtailable: bool = False


@dataclass(frozen=True)
class BatteryParams:
    """Batterij- en netgrenzen voor de planner."""

    capacity_wh: float
    soc_min_pct: float
    soc_max_pct: float
    max_charge_w: float
    max_discharge_w: float
    charge_efficiency: float = 0.95
    discharge_efficiency: float = 0.95
    wear_cost_per_kwh: float = 0.0  # per kWh ontladen (batterijzijde)
    reserve_pct: float = 0.0  # nevendoel: backup-reserve
    allow_grid_charge: bool = True
    allow_export_discharge: bool = True
    max_import_w: float | None = None
    max_export_w: float | None = None
    soc_steps: int = 100


@dataclass(frozen=True)
class PlanStep:
    """Uitkomst van de planner voor een kwartier."""

    start: datetime
    action: str
    battery_w: float
    grid_w: float
    soc_start_pct: float
    soc_end_pct: float
    buy: float
    sell: float
    load_w: float
    pv_w: float
    cost: float
    pv_curtailed_w: float = 0.0  # gepland afgeknepen zonnevermogen


@dataclass
class Plan:
    """Een volledig plan over de horizon."""

    created: datetime
    steps: list[PlanStep] = field(default_factory=list)
    total_cost: float = 0.0
    baseline_cost: float = 0.0
    terminal_value_per_kwh: float = 0.0

    @property
    def savings(self) -> float:
        """Verwachte besparing ten opzichte van geen batterijsturing."""
        return self.baseline_cost - self.total_cost

    def step_at(self, moment: datetime) -> PlanStep | None:
        """Het kwartier waar `moment` in valt, of None."""
        for step in self.steps:
            if step.start <= moment < step.start + timedelta(minutes=SLOT_MINUTES):
                return step
        return None


def grid_cost(grid_w: float, buy: float, sell: float) -> float:
    """Kosten (EUR) van een netstroom gedurende een kwartier."""
    kwh = grid_w * SLOT_HOURS / 1000
    return kwh * buy if kwh >= 0 else kwh * sell


def pv_available(slot: SlotInput) -> float:
    """Zonnevermogen waar de planner mee rekent.

    Bij een negatieve inkoopprijs levert afname uit het net geld op. Kan de zon
    worden afgeknepen, dan gaat ze dan helemaal uit.
    """
    if slot.pv_curtailable and slot.buy < 0:
        return 0.0
    return slot.pv_w


def after_curtailment(slot: SlotInput, grid_w: float) -> tuple[float, float]:
    """(netvermogen, afgeknepen zon) na het afknijpen van de zon.

    Kost teruglevering geld en kan de zon worden afgeknepen, dan wordt het
    deel van de teruglevering dat van de zon komt niet opgewekt.
    """
    if slot.pv_curtailable and slot.sell < 0 and grid_w < 0:
        curtailed = min(-grid_w, pv_available(slot))
        return grid_w + curtailed, curtailed
    return grid_w, 0.0


def slot_cost(slot: SlotInput, grid_w: float) -> float:
    """Kosten (EUR) van een kwartier bij dit netvermogen, met afknijpen."""
    grid_after, _ = after_curtailment(slot, grid_w)
    return grid_cost(grid_after, slot.buy, slot.sell)


def baseline_cost(slots: list[SlotInput]) -> float:
    """Kosten als de batterij niets doet (afknijpen telt wel mee)."""
    return sum(slot_cost(s, s.load_w - pv_available(s)) for s in slots)


def default_terminal_value(slots: list[SlotInput], params: BatteryParams) -> float:
    """Restwaarde (EUR/kWh in de batterij) aan het eind van de horizon.

    Aanname: opgeslagen energie is later ongeveer de gemiddelde inkoopprijs
    van de horizon waard, na ontlaadverlies en slijtage, met 10 % korting
    omdat de toekomst onzeker is. Zo gebruikt de planner energie liever nu
    dan dat hij haar zonder reden bewaart. Nooit negatief.
    """
    if not slots:
        return 0.0
    mean_buy = sum(s.buy for s in slots) / len(slots)
    value = (
        mean_buy * params.discharge_efficiency * TERMINAL_DISCOUNT
        - params.wear_cost_per_kwh
    )
    return max(value, 0.0)


def classify(battery_w: float, grid_w: float, load_w: float, pv_w: float) -> str:
    """Zet een gepland batterij- en netvermogen om in een actie."""
    if battery_w > _NEAR_ZERO_W and grid_w > _NEAR_ZERO_W:
        return ACTION_CHARGE_GRID
    if battery_w < -_NEAR_ZERO_W and grid_w < -_NEAR_ZERO_W:
        return ACTION_DISCHARGE_EXPORT
    if abs(battery_w) <= _NEAR_ZERO_W:
        # De batterij doet niets. Is er ook niets om op te vangen of te
        # leveren, dan is dat gewoon eigen verbruik op nul.
        if abs(load_w - pv_w) <= _NEAR_ZERO_W:
            return ACTION_SELF_USE
        return ACTION_HOLD
    return ACTION_SELF_USE


def make_plan(
    slots: list[SlotInput],
    params: BatteryParams,
    soc_now_pct: float,
    created: datetime,
    terminal_value_per_kwh: float | None = None,
    power_step_w: float = 250.0,
) -> Plan:
    """Bereken het goedkoopste plan voor `slots`, vanaf `soc_now_pct`.

    De waardefunctie wordt op een raster van SOC-punten bewaard en daartussen
    lineair geinterpoleerd. Zo kan de batterij ook kleine vermogens volgen
    (bijvoorbeeld 300 W nachtverbruik) zonder een heel fijn raster.
    """
    plan = Plan(created=created)
    if not slots or params.capacity_wh <= 0:
        return plan

    n = max(int(params.soc_steps), 10)
    cap = params.capacity_wh
    step_wh = cap / n

    e_now = min(max(soc_now_pct, 0.0), 100.0) / 100 * cap
    floor_e = max(params.soc_min_pct, params.reserve_pct) / 100 * cap
    ceil_e = max(params.soc_max_pct / 100 * cap, floor_e)
    lo_e = min(e_now, floor_e)
    hi_e = max(e_now, ceil_e)

    if terminal_value_per_kwh is None:
        terminal_value_per_kwh = default_terminal_value(slots, params)
    plan.terminal_value_per_kwh = terminal_value_per_kwh

    grid_points = [k * step_wh for k in range(n + 1)]
    horizon = len(slots)

    # values[t][k]: minimale kosten vanaf kwartier t bij energie grid_points[k].
    values: list[list[float]] = [[0.0] * (n + 1) for _ in range(horizon + 1)]
    weight_end = TIME_DISCOUNT**horizon
    values[horizon] = [
        -(e / 1000) * terminal_value_per_kwh * weight_end for e in grid_points
    ]

    def interp(vals: list[float], e: float) -> float:
        pos = e / step_wh
        k = int(pos)
        if k >= n:
            return vals[n]
        if k < 0:
            return vals[0]
        frac = pos - k
        return vals[k] * (1 - frac) + vals[k + 1] * frac

    power_levels = _power_levels(params, power_step_w)

    def best_action(t: int, e: float) -> tuple[float, float, float]:
        """(kosten incl. toekomst, batterijvermogen, nieuwe energie)."""
        slot = slots[t]
        net_w = slot.load_w - pv_available(slot)
        candidates = set(power_levels)
        candidates.add(0.0)
        candidates.add(-net_w)  # precies eigen verbruik volgen
        best = (math.inf, 0.0, e)
        vals_next = values[t + 1]
        for p in candidates:
            p, e_next = _clip_power(p, e, lo_e, hi_e, floor_e, ceil_e, params)
            grid_w = net_w + p
            if not _grid_allowed(p, grid_w, net_w, params):
                continue
            cost = slot_cost(slot, grid_w)
            if e_next < e:
                cost += (e - e_next) / 1000 * params.wear_cost_per_kwh
            total = cost * TIME_DISCOUNT**t + interp(vals_next, e_next)
            if total < best[0] - 1e-9 or (
                abs(total - best[0]) <= 1e-9 and abs(p) < abs(best[1])
            ):
                best = (total, p, e_next)
        return best

    for t in range(horizon - 1, -1, -1):
        row = values[t]
        for k, e in enumerate(grid_points):
            if e < lo_e - 1e-6 or e > hi_e + 1e-6:
                # Buiten het bereik dat het plan kan bereiken: alleen nodig
                # als steunpunt voor de interpolatie.
                e = min(max(e, lo_e), hi_e)
            row[k] = best_action(t, e)[0]

    e = e_now
    total_cost = 0.0
    for t, slot in enumerate(slots):
        _total, p, e_next = best_action(t, e)
        pv_avail = pv_available(slot)
        net_w = slot.load_w - pv_avail
        grid_w, cut_export = after_curtailment(slot, net_w + p)
        curtailed = (slot.pv_w - pv_avail) + cut_export
        pv_w = slot.pv_w - curtailed
        cost = grid_cost(grid_w, slot.buy, slot.sell)
        if e_next < e:
            cost += (e - e_next) / 1000 * params.wear_cost_per_kwh
        total_cost += cost
        plan.steps.append(
            PlanStep(
                start=slot.start,
                action=classify(p, grid_w, slot.load_w, pv_w),
                battery_w=round(p, 1),
                grid_w=round(grid_w, 1),
                soc_start_pct=round(e / cap * 100, 2),
                soc_end_pct=round(e_next / cap * 100, 2),
                buy=slot.buy,
                sell=slot.sell,
                load_w=slot.load_w,
                pv_w=round(pv_w, 1),
                cost=round(cost, 5),
                pv_curtailed_w=round(curtailed, 1),
            )
        )
        e = e_next

    plan.total_cost = round(total_cost, 4)
    plan.baseline_cost = round(baseline_cost(slots), 4)
    return plan


def _power_levels(params: BatteryParams, step_w: float) -> list[float]:
    """Vaste vermogensstappen tussen max ontladen en max laden."""
    step_w = max(step_w, 50.0)
    levels = [params.max_charge_w, -params.max_discharge_w]
    p = step_w
    while p < params.max_charge_w:
        levels.append(p)
        p += step_w
    p = step_w
    while p < params.max_discharge_w:
        levels.append(-p)
        p += step_w
    return levels


def _clip_power(
    p: float,
    e: float,
    lo_e: float,
    hi_e: float,
    floor_e: float,
    ceil_e: float,
    params: BatteryParams,
) -> tuple[float, float]:
    """Beperk vermogen p zodat de batterij binnen haar grenzen blijft.

    Geeft (vermogen, energie na het kwartier).
    """
    p = min(max(p, -params.max_discharge_w), params.max_charge_w)
    if p > 0:
        top = max(ceil_e, e) if e <= ceil_e else e  # boven plafond: niet verder
        e_next = min(e + p * SLOT_HOURS * params.charge_efficiency, top, hi_e)
        e_next = max(e_next, e)
        p = (e_next - e) / params.charge_efficiency / SLOT_HOURS
    elif p < 0:
        bottom = min(floor_e, e) if e >= floor_e else e  # onder vloer: niet verder
        e_next = max(e + p * SLOT_HOURS / params.discharge_efficiency, bottom, lo_e)
        e_next = min(e_next, e)
        p = (e_next - e) * params.discharge_efficiency / SLOT_HOURS
    else:
        e_next = e
    return p, e_next


def _grid_allowed(
    bat_w: float, grid_w: float, net_w: float, params: BatteryParams
) -> bool:
    """Of een combinatie van batterij- en netvermogen is toegestaan."""
    if not params.allow_grid_charge and bat_w > 0:
        # Alleen laden met zonne-overschot.
        if bat_w > max(-net_w, 0.0) + _NEAR_ZERO_W:
            return False
    if not params.allow_export_discharge and bat_w < 0:
        # Alleen ontladen voor eigen verbruik.
        if -bat_w > max(net_w, 0.0) + _NEAR_ZERO_W:
            return False
    if params.max_import_w is not None and grid_w > params.max_import_w:
        # Een overschrijding die er zonder batterij ook al is, mag de
        # batterij niet groter maken, maar wel kleiner.
        if grid_w > max(net_w, params.max_import_w):
            return False
    if params.max_export_w is not None and -grid_w > params.max_export_w:
        if -grid_w > max(-net_w, params.max_export_w):
            return False
    return True


def _local_hhmm(moment: datetime) -> str:
    return moment.astimezone().strftime("%d-%m %H:%M") if moment.tzinfo else (
        moment.strftime("%d-%m %H:%M")
    )


def explain_grid_charge(
    slots: list[SlotInput],
    params: BatteryParams,
    soc_now_pct: float,
    plan: Plan,
    created: datetime,
    fmt=_local_hhmm,
) -> dict | None:
    """Leg uit waarom het plan uit het net laadt.

    Rekent hetzelfde plan nog eens door zonder laden uit het net en zet de
    twee naast elkaar. Geeft None als het plan niet uit het net laadt.
    """
    charge_steps = [s for s in plan.steps if s.action == ACTION_CHARGE_GRID]
    if not charge_steps:
        return None
    without = make_plan(
        slots,
        replace(params, allow_grid_charge=False),
        soc_now_pct,
        created,
        terminal_value_per_kwh=plan.terminal_value_per_kwh,
    )
    cap_kwh = params.capacity_wh / 1000

    # Aaneengesloten laadblokken.
    blocks: list[dict] = []
    prev_end = None
    for s in charge_steps:
        kwh = min(s.battery_w, s.grid_w) * SLOT_HOURS / 1000
        if blocks and prev_end == s.start:
            b = blocks[-1]
            b["_cost"] += kwh * s.buy
            b["kwh"] += kwh
            b["_end"] = s.start + timedelta(minutes=SLOT_MINUTES)
            b["soc_na"] = round(s.soc_end_pct)
        else:
            blocks.append(
                {
                    "_start": s.start,
                    "_end": s.start + timedelta(minutes=SLOT_MINUTES),
                    "kwh": kwh,
                    "_cost": kwh * s.buy,
                    "soc_voor": round(s.soc_start_pct),
                    "soc_na": round(s.soc_end_pct),
                }
            )
        prev_end = s.start + timedelta(minutes=SLOT_MINUTES)
    laadblokken = [
        {
            "van": fmt(b["_start"]),
            "tot": fmt(b["_end"]),
            "kwh": round(b["kwh"], 2),
            "gem_inkoopprijs": round(b["_cost"] / b["kwh"], 4) if b["kwh"] else None,
            "soc_van_tot": f"{b['soc_voor']} -> {b['soc_na']} %",
        }
        for b in blocks
    ]
    grid_kwh = sum(b["kwh"] for b in blocks)

    def summary(p: Plan) -> dict:
        export_batt = 0.0
        export_batt_eur = 0.0
        pv_export = 0.0
        for s in p.steps:
            if s.action == ACTION_DISCHARGE_EXPORT:
                kwh = min(-s.battery_w, -s.grid_w) * SLOT_HOURS / 1000
                export_batt += kwh
                export_batt_eur += kwh * s.sell
            elif s.grid_w < 0 and s.pv_w > 0:
                pv_export += min(-s.grid_w, s.pv_w) * SLOT_HOURS / 1000
        end_soc = p.steps[-1].soc_end_pct if p.steps else soc_now_pct
        return {
            "kosten": round(p.total_cost, 2),
            "soc_einde_plan": round(end_soc),
            "restlading_kwh": round(end_soc / 100 * cap_kwh, 1),
            "ontladen_naar_net_kwh": round(export_batt, 1),
            "ontladen_naar_net_gem_prijs": (
                round(export_batt_eur / export_batt, 4) if export_batt else None
            ),
            "zon_teruggeleverd_kwh": round(pv_export, 1),
        }

    met = summary(plan)
    zonder = summary(without)
    tv = plan.terminal_value_per_kwh
    in_horizon = without.total_cost - plan.total_cost
    rest_kwh = (met["soc_einde_plan"] - zonder["soc_einde_plan"]) / 100 * cap_kwh
    rest_eur = rest_kwh * tv
    return {
        "bepaald_om": fmt(created),
        "soc_bij_start": round(soc_now_pct),
        "netladen_kwh": round(grid_kwh, 2),
        "laadblokken": laadblokken,
        "zon_verwacht_kwh": round(sum(s.pv_w for s in slots) * SLOT_HOURS / 1000, 1),
        "verbruik_verwacht_kwh": round(
            sum(s.load_w for s in slots) * SLOT_HOURS / 1000, 1
        ),
        "plan_einde": fmt(slots[-1].start + timedelta(minutes=SLOT_MINUTES)),
        "met_netladen": met,
        "zonder_netladen": zonder,
        "voordeel_binnen_plan_eur": round(in_horizon, 2),
        "restwaarde_per_kwh": round(tv, 4),
        "extra_restlading_kwh": round(rest_kwh, 1),
        "voordeel_restwaarde_eur": round(rest_eur, 2),
        "voordeel_totaal_eur": round(in_horizon + rest_eur, 2),
    }
