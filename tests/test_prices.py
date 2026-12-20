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


def test_energy_price_forecast_eu_format():
    """raw_today/raw_tomorrow plus raw_forecast; bekende prijs gaat voor schatting."""
    def entries(first, count, value):
        return [
            {
                "start": (T0 + timedelta(minutes=15 * (first + k))).isoformat().replace("+00:00", "Z"),
                "end": (T0 + timedelta(minutes=15 * (first + k + 1))).isoformat().replace("+00:00", "Z"),
                "value": value,
            }
            for k in range(count)
        ]

    attrs = {
        "raw_today": entries(0, 96, 0.20),
        "raw_tomorrow": entries(96, 96, 0.25),
        # Overlapt bewust een kwartier met morgen: bekende prijs moet winnen.
        "raw_forecast": entries(191, 97, 0.30),
        "unit_of_measurement": "EUR/kWh",
    }
    points = prices.points_from_attributes(attrs)
    assert len(points) == 96 * 3
    assert prices.price_for_slot(points, T0 + timedelta(minutes=15 * 191)) == 0.25
    assert prices.price_for_slot(points, T0 + timedelta(minutes=15 * 250)) == 0.30
    starts = prices.slot_starts(points, T0)
    assert len(starts) == 96 * 3


def test_to_hourly_averages_quarters_and_drops_partial_hours() -> None:
    from datetime import UTC, datetime, timedelta
    t0 = datetime(2027, 1, 15, 10, 0, tzinfo=UTC)
    q = timedelta(minutes=15)
    vals = [0.10, 0.20, 0.30, 0.40, 0.50, 0.50]  # 1 heel uur + half uur
    pts = [prices.PricePoint(start=t0 + q * k, end=t0 + q * (k + 1), value=v) for k, v in enumerate(vals)]
    hourly = prices.to_hourly(pts)
    assert len(hourly) == 1
    assert hourly[0].start == t0 and hourly[0].value == pytest.approx(0.25)
    # Uurprijzen blijven hetzelfde.
    h = [prices.PricePoint(start=t0, end=t0 + timedelta(hours=1), value=0.3)]
    assert prices.to_hourly(h)[0].value == pytest.approx(0.3)


def test_load_profile_minimum():
    profile = forecast.LoadProfile(fallback_w=400, min_w=300)
    profile.build([(T0, 150.0), (T0 + timedelta(hours=1), 650.0)])
    assert profile.load_for(T0) == 300  # 150 W wordt opgehoogd tot de ondergrens
    assert profile.load_for(T0 + timedelta(hours=1)) == 650
    assert forecast.LoadProfile(fallback_w=400).load_for(T0) == 400
