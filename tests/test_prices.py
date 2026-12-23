"""Tests voor het lezen en omrekenen van prijzen en de zonneprognose."""

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util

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


def test_apply_costs_spot():
    costs = prices.PriceCosts(markup=0.02, energy_tax=0.10, vat_pct=21)
    assert prices.apply_costs(0.10, costs) == pytest.approx((0.10 + 0.02 + 0.10) * 1.21)


def test_apply_costs_all_in_and_export_costs():
    # All-in sensor: alles op 0 laten = de sensorprijs zelf.
    assert prices.apply_costs(0.25, prices.PriceCosts()) == pytest.approx(0.25)
    # Teruglevering: kale prijs min terugleverkosten, geen btw.
    assert prices.apply_costs(0.08, prices.PriceCosts(markup=-0.02)) == pytest.approx(0.06)


def test_migrate_old_price_options():
    from custom_components.hyxi_planner import migrate_price_options

    # All-in met aparte terugleversensor: precies om te zetten.
    new, exact = migrate_price_options({
        "price_type": "all_in", "supplier_markup": 0.02, "energy_tax": 0.1, "vat_pct": 21,
        "export_price_sensor": "sensor.terug", "export_factor": 1.0, "export_offset": -0.01,
    })
    assert exact
    assert (new["supplier_markup"], new["energy_tax"], new["vat_pct"]) == (0.0, 0.0, 0.0)
    assert new["export_markup"] == -0.01
    assert "price_type" not in new and "export_offset" not in new
    # Kale prijs, factor 1: ook precies.
    new, exact = migrate_price_options({
        "price_type": "spot", "supplier_markup": 0.02, "energy_tax": 0.1, "vat_pct": 21,
        "export_factor": 1.0, "export_offset": 0.01,
    })
    assert exact and new["vat_pct"] == 21 and new["export_markup"] == 0.01
    # All-in zonder terugleversensor: niet precies, gebruiker moet kijken.
    _new, exact = migrate_price_options({"price_type": "all_in", "export_factor": 1.0})
    assert not exact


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


def test_price_sensors_from_energy_dashboard():
    out: dict = {}
    forecast._suggest_prices(
        {"type": "grid", "entity_energy_price": "sensor.inkoop",
         "entity_energy_price_export": "sensor.terug"}, out)
    assert out == {"price_sensor": "sensor.inkoop", "export_price_sensor": "sensor.terug"}
    out = {}
    forecast._suggest_prices(
        {"type": "grid",
         "flow_from": [{"entity_energy_price": None}, {"entity_energy_price": "sensor.oud_in"}],
         "flow_to": [{"entity_energy_price": "sensor.oud_uit"}]}, out)
    assert out == {"price_sensor": "sensor.oud_in", "export_price_sensor": "sensor.oud_uit"}


def test_price_sanity_warning():
    from custom_components.hyxi_planner.runtime import price_sanity_warning

    assert price_sanity_warning([(0.30, 0.08), (0.25, 0.05)]) is None
    warning = price_sanity_warning([(0.30, 0.30), (0.25, 0.05), (0.20, 0.21)])
    assert warning is not None and "2 van de 3" in warning


def _q(start, values, estimated=False):
    from custom_components.hyxi_planner.prices import PricePoint
    return [
        PricePoint(start + timedelta(minutes=15 * i), start + timedelta(minutes=15 * (i + 1)), v, estimated)
        for i, v in enumerate(values)
    ]


def test_derive_conversion_and_fill():
    from custom_components.hyxi_planner import prices as P
    start = dt_util.start_of_local_day() + timedelta(hours=1)
    market = [0.05 + 0.01 * (i % 7) for i in range(16)]
    retail = [1.21 * m + 0.169 for m in market]
    conv, reason = P.derive_conversion(_q(start, retail), _q(start, market), P.UNIT_EUR_KWH)
    assert conv is not None, reason
    assert conv.factor == pytest.approx(1.21)
    assert conv.offset == pytest.approx(0.169)
    # Markt loopt 8 kwartieren verder dan de afnameprijs: die worden aangevuld.
    market_long = _q(start, market + [0.10] * 8)
    filled = P.fill_with_forecast(_q(start, retail), market_long, conv, start, start + timedelta(hours=6))
    assert len(filled) == 24
    assert all(not p.estimated for p in filled[:16])
    assert all(p.estimated for p in filled[16:])
    assert filled[-1].value == pytest.approx(1.21 * 0.10 + 0.169)


def test_derive_conversion_refuses_poor_fit():
    from custom_components.hyxi_planner import prices as P
    start = dt_util.start_of_local_day() + timedelta(hours=1)
    market = [0.05 + 0.01 * (i % 7) for i in range(16)]
    retail = [1.21 * m + 0.169 + (0.02 if i == 3 else 0) for i, m in enumerate(market)]
    conv, reason = P.derive_conversion(_q(start, retail), _q(start, market), P.UNIT_EUR_KWH)
    assert conv is None and "afwijking" in reason


def test_derive_conversion_uses_latest_day_only():
    from custom_components.hyxi_planner import prices as P
    day1 = dt_util.start_of_local_day() + timedelta(hours=1)
    day2 = day1 + timedelta(days=1)
    market = [0.05 + 0.01 * (i % 7) for i in range(16)]
    old = [1.21 * m + 0.10 for m in market]  # oude energiebelasting
    new = [1.21 * m + 0.169 for m in market]
    conv, _ = P.derive_conversion(
        _q(day1, old) + _q(day2, new), _q(day1, market) + _q(day2, market), P.UNIT_EUR_KWH
    )
    assert conv is not None and conv.offset == pytest.approx(0.169)


def test_raw_forecast_points_are_estimated():
    from custom_components.hyxi_planner import prices as P
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    item = lambda h, v: {"start": (start + timedelta(hours=h)).isoformat(), "end": (start + timedelta(hours=h + 1)).isoformat(), "value": v}
    pts = P.points_from_attributes({"raw_today": [item(0, 0.1)], "raw_forecast": [item(1, 0.2)]})
    assert [p.estimated for p in pts] == [False, True]
