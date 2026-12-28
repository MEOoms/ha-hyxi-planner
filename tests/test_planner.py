"""Tests voor de planner (zonder Home Assistant)."""

from __future__ import annotations

import pytest

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

# Laad planner.py los, zodat deze tests geen Home Assistant nodig hebben.
_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "hyxi_planner"
    / "planner.py"
)
_spec = importlib.util.spec_from_file_location("hp_planner", _PATH)
planner = importlib.util.module_from_spec(_spec)
sys.modules["hp_planner"] = planner
_spec.loader.exec_module(planner)

_sspec = importlib.util.spec_from_file_location("hp_savings", _PATH.with_name("savings.py"))
_savings = importlib.util.module_from_spec(_sspec)
sys.modules["hp_savings"] = _savings
_sspec.loader.exec_module(_savings)

_cspec = importlib.util.spec_from_file_location("hp_curtail", _PATH.with_name("curtail.py"))
_curtail = importlib.util.module_from_spec(_cspec)
sys.modules["hp_curtail"] = _curtail
_cspec.loader.exec_module(_curtail)

T0 = datetime(2027, 1, 15, 0, 0, tzinfo=UTC)


def slots(buys, load=500.0, pv=0.0, sell=None):
    out = []
    for k, buy in enumerate(buys):
        out.append(
            planner.SlotInput(
                start=T0 + timedelta(minutes=15 * k),
                buy=buy,
                sell=buy - 0.15 if sell is None else sell,
                load_w=load if not callable(load) else load(k),
                pv_w=pv if not callable(pv) else pv(k),
            )
        )
    return out


PARAMS = planner.BatteryParams(
    capacity_wh=20000,
    soc_min_pct=10,
    soc_max_pct=100,
    max_charge_w=5000,
    max_discharge_w=5000,
    charge_efficiency=0.95,
    discharge_efficiency=0.95,
    wear_cost_per_kwh=0.02,
)


def test_flat_prices_no_grid_charging():
    """Bij vlakke prijzen loont laden uit het net niet."""
    plan = planner.make_plan(slots([0.30] * 16), PARAMS, 50, T0)
    assert all(s.action != planner.ACTION_CHARGE_GRID for s in plan.steps)
    assert plan.total_cost <= plan.baseline_cost + 1e-9


def test_cheap_then_expensive_charges_first():
    """Goedkoop kwartier gevolgd door dure uren: eerst laden, later ontladen."""
    buys = [0.05] * 8 + [0.45] * 16
    plan = planner.make_plan(slots(buys), PARAMS, 20, T0)
    assert any(s.action == planner.ACTION_CHARGE_GRID for s in plan.steps[:8])
    assert all(s.action != planner.ACTION_CHARGE_GRID for s in plan.steps[8:])
    assert plan.steps[8].soc_start_pct > 20
    assert plan.savings > 0


def test_never_below_floor():
    params = planner.BatteryParams(**{**PARAMS.__dict__, "reserve_pct": 40})
    plan = planner.make_plan(slots([0.40] * 32, load=3000), params, 60, T0)
    assert min(s.soc_end_pct for s in plan.steps) >= 40 - 1e-9


def test_below_floor_does_not_discharge_further():
    plan = planner.make_plan(slots([0.40] * 8, load=1000), PARAMS, 5, T0)
    assert all(s.battery_w >= 0 for s in plan.steps)


def test_power_limits_respected():
    buys = [0.01] * 4 + [0.60] * 4
    plan = planner.make_plan(slots(buys), PARAMS, 10, T0)
    for s in plan.steps:
        assert s.battery_w <= PARAMS.max_charge_w + 1e-6
        assert -s.battery_w <= PARAMS.max_discharge_w + 1e-6


def test_solar_surplus_stored_when_sell_is_low():
    """Zonne-overschot met lage terugleverprijs: opslaan, niet terugleveren."""
    plan = planner.make_plan(
        slots([0.30] * 8 + [0.32] * 8, load=300, pv=lambda k: 3000 if k < 8 else 0, sell=0.0),
        PARAMS,
        30,
        T0,
    )
    first = plan.steps[0]
    assert first.battery_w > 2000
    assert first.action == planner.ACTION_SELF_USE


def test_negative_price_charges_from_grid():
    buys = [-0.10] * 4 + [0.30] * 12
    plan = planner.make_plan(slots(buys, sell=-0.20), PARAMS, 50, T0)
    assert plan.steps[0].action == planner.ACTION_CHARGE_GRID


def test_no_grid_charge_when_not_allowed():
    params = planner.BatteryParams(**{**PARAMS.__dict__, "allow_grid_charge": False})
    buys = [0.05] * 8 + [0.45] * 16
    plan = planner.make_plan(slots(buys), params, 20, T0)
    assert all(s.action != planner.ACTION_CHARGE_GRID for s in plan.steps)


def test_no_export_discharge_when_not_allowed():
    params = planner.BatteryParams(
        **{**PARAMS.__dict__, "allow_export_discharge": False}
    )
    buys = [0.30] * 4 + [0.90] * 4
    plan = planner.make_plan(slots(buys, sell=0.85), params, 90, T0)
    assert all(s.action != planner.ACTION_DISCHARGE_EXPORT for s in plan.steps)
    for s in plan.steps:
        assert s.grid_w >= -60


def test_max_import_respected():
    params = planner.BatteryParams(**{**PARAMS.__dict__, "max_import_w": 3000})
    buys = [0.01] * 8 + [0.60] * 8
    plan = planner.make_plan(slots(buys, load=500), params, 10, T0)
    assert max(s.grid_w for s in plan.steps) <= 3000 + 1e-6


def test_soc_chain_is_consistent():
    buys = [0.10, 0.50, 0.05, 0.60] * 6
    plan = planner.make_plan(slots(buys), PARAMS, 50, T0)
    for a, b in zip(plan.steps, plan.steps[1:]):
        assert a.soc_end_pct == b.soc_start_pct


def test_step_at():
    plan = planner.make_plan(slots([0.3] * 4), PARAMS, 50, T0)
    assert plan.step_at(T0 + timedelta(minutes=20)).start == T0 + timedelta(minutes=15)
    assert plan.step_at(T0 + timedelta(hours=2)) is None


def test_performance_48h():
    import time

    buys = [0.2 + 0.2 * ((k // 8) % 2) for k in range(192)]
    start = time.monotonic()
    planner.make_plan(slots(buys), PARAMS, 50, T0)
    assert time.monotonic() - start < 20



def test_curtailment_negative_sell_price_costs_nothing() -> None:
    """Met afknijpen kost zon die niet kwijt kan bij negatieve terugleverprijs niets."""
    BatteryParams, SlotInput, make_plan = planner.BatteryParams, planner.SlotInput, planner.make_plan
    from datetime import datetime, timezone
    start = datetime(2027, 5, 1, 12, tzinfo=timezone.utc)
    params = BatteryParams(capacity_wh=20000, soc_min_pct=10, soc_max_pct=100,
                           max_charge_w=5000, max_discharge_w=5000)
    def slots(curtail):
        return [SlotInput(start=start, buy=0.10, sell=-0.05, load_w=500, pv_w=9000,
                          pv_curtailable=curtail)]
    full = make_plan(slots(False), params, 100.0, start)  # batterij vol
    cut = make_plan(slots(True), params, 100.0, start)
    assert full.steps[0].cost > 0
    assert cut.steps[0].cost == 0
    assert cut.steps[0].pv_curtailed_w == pytest.approx(8500)
    assert cut.steps[0].grid_w == 0


def test_curtailment_negative_buy_price_switches_solar_off() -> None:
    BatteryParams, SlotInput, make_plan = planner.BatteryParams, planner.SlotInput, planner.make_plan
    from datetime import datetime, timezone
    start = datetime(2027, 5, 1, 12, tzinfo=timezone.utc)
    params = BatteryParams(capacity_wh=20000, soc_min_pct=10, soc_max_pct=100,
                           max_charge_w=5000, max_discharge_w=5000)
    slot = SlotInput(start=start, buy=-0.02, sell=-0.10, load_w=500, pv_w=4000,
                     pv_curtailable=True)
    plan = make_plan([slot], params, 100.0, start)
    step = plan.steps[0]
    assert step.pv_w == 0 and step.pv_curtailed_w == pytest.approx(4000)
    assert step.grid_w == pytest.approx(500)
    assert step.cost < 0  # afname levert op


def test_decide_pv_limit_rules() -> None:
    decide_pv_limit, to_entity_value = _curtail.decide_pv_limit, _curtail.to_entity_value
    assert decide_pv_limit(None, None, 10000, -500, 3000, 10000).limit_w == 10000
    assert decide_pv_limit(-0.01, -0.1, 10000, -500, 3000, 10000).limit_w == 0
    d = decide_pv_limit(0.20, 0.05, 10000, -3000, 6000, 10000)
    assert d.limit_w == 10000 and not d.limiting
    # Geen productiesensor: verder vanaf de huidige begrenzing.
    d = decide_pv_limit(0.10, -0.02, 10000, -1000, None, 5000)
    assert d.limit_w == pytest.approx(5000 + 0.8 * (-1100))
    # Import: begrenzing gaat weer omhoog, nooit boven het maximum.
    d = decide_pv_limit(0.10, -0.02, 10000, 3000, 9000, 9000)
    assert d.limit_w == 10000
    assert to_entity_value(4320, 10000, "%", 0, 100, 1) == 43
    assert to_entity_value(4320, 10000, "W", 0, 10000, 10) == 4320
    assert to_entity_value(10000, 10000, "%", 0, 100, 1) == 100


def test_savings_tracker_counts_discharge_and_charge() -> None:
    from datetime import date, datetime, timezone
    SavingsState, SavingsTracker = _savings.SavingsState, _savings.SavingsTracker
    now = datetime(2027, 1, 5, 18, tzinfo=timezone.utc)
    tr = SavingsTracker(SavingsState(day=date(2027, 1, 5)))
    # Avond: batterij levert 2 kW, net 0. Zonder batterij 2 kW afname a 0,40.
    tr.add_sample(0, 0, 2000, 0.40, 0.10, now)
    gained = tr.add_sample(60, 0, 2000, 0.40, 0.10, now)
    assert gained == pytest.approx(2 * 60 / 3600 * 0.40)
    # Nacht: 1 uur laden met 3 kW a 0,10 kost 0,30.
    tr.add_sample(7200, 3000, -3000, 0.10, 0.0, now)  # gat > 120 s: telt niet
    tr.add_sample(7260, 3000, -3000, 0.10, 0.0, now)
    assert tr.state.total_eur == pytest.approx(2 * 60 / 3600 * 0.40 - 3 * 60 / 3600 * 0.10)
    assert tr.state.since == now
    # Ontbrekende waarde: volgend stukje telt niet.
    tr.add_sample(7320, None, -3000, 0.10, 0.0, now)
    assert tr.add_sample(7380, 3000, -3000, 0.10, 0.0, now) == 0.0


def test_savings_day_roll_and_restore() -> None:
    from datetime import date, datetime, timezone
    SavingsState, SavingsTracker = _savings.SavingsState, _savings.SavingsTracker
    st = SavingsState(day=date(2027, 1, 5), today_eur=1.2, total_eur=5.0,
                      since=datetime(2027, 1, 1, tzinfo=timezone.utc))
    tr = SavingsTracker(st)
    tr.roll_day(date(2027, 1, 6))
    assert tr.state.today_eur == 0 and tr.state.total_eur == 5.0
    back = SavingsState.from_dict(st.as_dict(), date(2027, 1, 6))
    assert back.total_eur == 5.0 and back.since == st.since and back.today_eur == 0
    back = SavingsState.from_dict({**st.as_dict(), "day": "2027-01-06", "today_eur": 0.5}, date(2027, 1, 6))
    assert back.today_eur == 0.5
    tr.reset_total(datetime(2027, 1, 6, tzinfo=timezone.utc))
    assert tr.state.total_eur == 0 and tr.state.since.day == 6


def test_explain_grid_charge_none_without_grid_charging():
    s = slots([0.30] * 16)
    plan = planner.make_plan(s, PARAMS, 50, T0)
    assert planner.explain_grid_charge(s, PARAMS, 50, plan, T0) is None


def test_explain_grid_charge_compares_with_and_without():
    """Uitleg zet het plan naast hetzelfde plan zonder laden uit het net."""
    s = slots([0.05] * 8 + [0.45] * 16)
    plan = planner.make_plan(s, PARAMS, 20, T0)
    r = planner.explain_grid_charge(s, PARAMS, 20, plan, T0)
    assert r is not None
    assert r["netladen_kwh"] > 0
    assert r["laadblokken"] and r["laadblokken"][0]["gem_inkoopprijs"] == pytest.approx(0.05)
    assert r["met_netladen"]["kosten"] < r["zonder_netladen"]["kosten"]
    assert r["voordeel_totaal_eur"] > 0
    assert r["zon_verwacht_kwh"] == 0
    # Het eerste laadblok begint bij de start en sluit aaneen.
    assert r["laadblokken"][0]["van"] == T0.astimezone().strftime("%d-%m %H:%M")
