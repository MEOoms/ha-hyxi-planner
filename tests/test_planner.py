"""Tests voor de planner (zonder Home Assistant)."""

from __future__ import annotations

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
