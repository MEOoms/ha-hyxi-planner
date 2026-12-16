"""Tests voor het lezen en omrekenen van prijzen en de zonneprognose."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hyxi_planner import forecast, prices

T0 = datetime(2027, 1, 15, 0, 0, tzinfo=UTC)


def test_nordpool_custom_format():
    attrs = {
        "raw_today": [
            {"start": T0 + timedelta(hours=h), "end": T0 + timedelta(hours=h + 1), "value": h / 100}
            for h in range(24)
        ]
    }
    points = prices.points_from_attributes(attrs)
    assert len(points) == 24
    assert prices.price_for_slot(points, T0 + timedelta(hours=5, minutes=45)) == 0.05


def test_entsoe_format_without_end_and_quarters():
    attrs = {
        "prices_today": [
            {"time": (T0 + timedelta(minutes=15 * k)).isoformat(), "price": k}
            for k in range(8)
        ]
    }
    points = prices.points_from_attributes(attrs)
    assert points[1].end - points[1].start == timedelta(minutes=15)
    starts = prices.slot_starts(points, T0 + timedelta(minutes=20))
    assert starts[0] == T0 + timedelta(minutes=15)
    assert len(starts) == 7


def test_frank_format():
    attrs = {"prices": [{"from": "2027-01-15T00:00:00Z", "till": "2027-01-15T01:00:00Z", "price": 0.3}]}
    points = prices.points_from_attributes(attrs)
    assert points[0].value == 0.3


def test_naive_times_are_skipped():
    attrs = {"prices": [{"from": "2027-01-15T00:00:00", "price": 0.3}]}
    assert prices.points_from_attributes(attrs) == []


@pytest.mark.parametrize(
    ("uom", "unit"),
    [("EUR/kWh", prices.UNIT_EUR_KWH), ("€/MWh", prices.UNIT_EUR_MWH), ("ct/kWh", prices.UNIT_CT_KWH), (None, None)],
)
def test_unit_detection(uom, unit):
    assert prices.unit_from_uom(uom) == unit


def test_buy_and_sell_spot():
    tariff = prices.TariffSettings(
        price_type=prices.PRICE_TYPE_SPOT, supplier_markup=0.02, energy_tax=0.10, vat_pct=21,
        export_factor=1.0, export_offset=-0.01,
    )
    buy, sell = prices.buy_and_sell(0.10, tariff)
    assert buy == pytest.approx((0.10 + 0.02 + 0.10) * 1.21)
    assert sell == pytest.approx(0.09)


def test_buy_and_sell_all_in_roundtrip():
    tariff = prices.TariffSettings(
        price_type=prices.PRICE_TYPE_ALL_IN, supplier_markup=0.02, energy_tax=0.10, vat_pct=21,
    )
    buy, sell = prices.buy_and_sell((0.10 + 0.02 + 0.10) * 1.21, tariff)
    assert sell == pytest.approx(0.10)


def test_pv_periods_and_slots():
    wh = {
        (T0 + timedelta(hours=10)).isoformat(): 1000,
        (T0 + timedelta(hours=11)).isoformat(): 2000,
    }
    periods = forecast._periods_from_wh_hours(wh)
    assert periods[0][2] == pytest.approx(1000)
    assert forecast.pv_for_slot(periods, T0 + timedelta(hours=10, minutes=30)) == pytest.approx(1000)
    assert forecast.pv_for_slot(periods, T0 + timedelta(hours=9)) == 0
