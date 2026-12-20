"""Prijzen uit een prijssensor halen en omrekenen naar inkoop- en terugleverprijs.

Ondersteunde vormen (attributen van de prijssensor):

* ``raw_today`` / ``raw_tomorrow``: lijst van ``{start, end, value}``
  (o.a. de Nord Pool custom integration en Energy Price Forecast EU).
* ``raw_forecast``: geschatte prijzen na de bekende day-ahead-prijzen, in
  hetzelfde formaat (Energy Price Forecast EU).
* ``prices_today`` / ``prices_tomorrow`` / ``prices``: lijst van
  ``{time, price}`` of ``{from, till, price}`` (o.a. ENTSO-e en
  Frank Energie).
* ``forecast`` / ``data``: lijst van dicts met een begintijd en een prijs.

Welke sleutel de begintijd en welke de prijs bevat, wordt herkend uit een vaste
lijst namen. Herkent de integratie niets, dan meldt de status dat de
prijssensor niet gelezen kan worden.

De HA-integratie Nord Pool (core) geeft geen prijslijst als attribuut. Die
wordt apart opgehaald via de actie ``nordpool.get_prices_for_date``
(zie ``runtime.py``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .planner import SLOT_MINUTES

# Volgorde telt: een latere lijst overschrijft een eerdere bij dezelfde
# begintijd. Geschatte prijzen (raw_forecast) staan daarom vooraan, zodat
# bekende prijzen altijd voorgaan.
LIST_ATTRIBUTES = (
    "raw_forecast",
    "raw_today",
    "raw_tomorrow",
    "prices_today",
    "prices_tomorrow",
    "prices",
    "forecast",
    "data",
)
START_KEYS = ("start", "time", "from", "datetime", "start_time", "starts_at", "date")
END_KEYS = ("end", "till", "to", "end_time", "ends_at")
VALUE_KEYS = ("value", "price", "total", "price_eur", "electricity_price")

UNIT_EUR_KWH = "eur_kwh"
UNIT_EUR_MWH = "eur_mwh"
UNIT_CT_KWH = "ct_kwh"

PRICE_TYPE_SPOT = "spot"  # kale beursprijs, excl. opslag, belasting en btw
PRICE_TYPE_ALL_IN = "all_in"  # inkoopprijs incl. opslag, belasting en btw


@dataclass(frozen=True)
class PricePoint:
    """Een prijs (in de eenheid van de bron) voor een tijdvak."""

    start: datetime
    end: datetime
    value: float


@dataclass(frozen=True)
class TariffSettings:
    """Hoe een bronprijs wordt omgezet in inkoop- en terugleverprijs (EUR/kWh)."""

    price_type: str = PRICE_TYPE_SPOT
    unit: str = UNIT_EUR_KWH
    supplier_markup: float = 0.0  # EUR/kWh excl. btw
    energy_tax: float = 0.0  # EUR/kWh excl. btw
    vat_pct: float = 21.0
    export_factor: float = 1.0  # deel van de kale prijs dat je terugkrijgt
    export_offset: float = 0.0  # EUR/kWh vaste vergoeding (+) of kosten (-)


def unit_from_uom(uom: str | None) -> str | None:
    """Herken de eenheid uit unit_of_measurement, of None."""
    if not uom:
        return None
    text = uom.lower().replace(" ", "").replace("€", "eur")
    if "mwh" in text:
        return UNIT_EUR_MWH
    if text.startswith(("ct", "cent", "c/")):
        return UNIT_CT_KWH
    if "kwh" in text:
        return UNIT_EUR_KWH
    return None


def to_eur_per_kwh(value: float, unit: str) -> float:
    """Zet een bronprijs om naar EUR/kWh."""
    if unit == UNIT_EUR_MWH:
        return value / 1000
    if unit == UNIT_CT_KWH:
        return value / 100
    return value


def buy_and_sell(value_eur_kwh: float, tariff: TariffSettings) -> tuple[float, float]:
    """Inkoop- en terugleverprijs (EUR/kWh) uit een bronprijs in EUR/kWh.

    Aanname terugleveren: je krijgt ``export_factor`` x de kale prijs plus
    ``export_offset``, zonder belasting en btw. Bij een all-in bronprijs wordt
    de kale prijs teruggerekend door btw, belasting en opslag eraf te halen.
    """
    vat = 1 + tariff.vat_pct / 100
    if tariff.price_type == PRICE_TYPE_ALL_IN:
        buy = value_eur_kwh
        spot = value_eur_kwh / vat - tariff.energy_tax - tariff.supplier_markup
    else:
        spot = value_eur_kwh
        buy = (spot + tariff.supplier_markup + tariff.energy_tax) * vat
    sell = spot * tariff.export_factor + tariff.export_offset
    return buy, sell


def _parse_time(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _first(item: Mapping[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in item and item[key] is not None:
            return item[key]
    return None


def points_from_list(items: Iterable[Any]) -> list[PricePoint]:
    """Zet een lijst prijs-dicts om naar PricePoints (zonder eenheidsomzetting)."""
    raw: list[tuple[datetime, datetime | None, float]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        start = _parse_time(_first(item, START_KEYS))
        value = _first(item, VALUE_KEYS)
        if start is None or value is None:
            continue
        if start.tzinfo is None:
            continue  # zonder tijdzone is een tijd niet eenduidig
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        end = _parse_time(_first(item, END_KEYS))
        raw.append((start, end, value))
    raw.sort(key=lambda r: r[0])
    points: list[PricePoint] = []
    for idx, (start, end, value) in enumerate(raw):
        if end is None:
            if idx + 1 < len(raw):
                end = raw[idx + 1][0]
                # Gat of te lange stap: neem aan dat het een uurprijs is.
                if end - start > timedelta(hours=1):
                    end = start + timedelta(hours=1)
            elif idx > 0:
                end = start + (start - raw[idx - 1][0])
            else:
                end = start + timedelta(hours=1)
        if end <= start:
            continue
        points.append(PricePoint(start, end, value))
    return points


def points_from_attributes(attributes: Mapping[str, Any]) -> list[PricePoint]:
    """Alle prijspunten die in de attributen van een prijssensor staan."""
    points: dict[datetime, PricePoint] = {}
    for name in LIST_ATTRIBUTES:
        value = attributes.get(name)
        if isinstance(value, list):
            for point in points_from_list(value):
                points[point.start] = point
    return [points[k] for k in sorted(points)]


def price_for_slot(points: list[PricePoint], slot_start: datetime) -> float | None:
    """Bronprijs die geldt aan het begin van een kwartier, of None."""
    for point in points:
        if point.start <= slot_start < point.end:
            return point.value
    return None


def slot_starts(points: list[PricePoint], now: datetime) -> list[datetime]:
    """Alle kwartierstarts vanaf het huidige kwartier waarvoor een prijs bekend is."""
    if not points:
        return []
    minute = now.minute - now.minute % SLOT_MINUTES
    current = now.replace(minute=minute, second=0, microsecond=0)
    last_end = max(p.end for p in points)
    out = []
    t = current
    while t < last_end:
        if price_for_slot(points, t) is None:
            break  # stop bij het eerste gat
        out.append(t)
        t += timedelta(minutes=SLOT_MINUTES)
    return out


def to_hourly(points: list[PricePoint]) -> list[PricePoint]:
    """Maak uurprijzen: per heel uur het tijdgewogen gemiddelde van de bronprijzen.

    Voor een contract met uurprijzen terwijl de bron per kwartier levert. Een uur
    dat niet helemaal door de bron wordt gedekt, valt weg (geen gok).
    """
    if not points:
        return []
    first = min(p.start for p in points).replace(minute=0, second=0, microsecond=0)
    last_end = max(p.end for p in points)
    out: list[PricePoint] = []
    hour = first
    while hour < last_end:
        end = hour + timedelta(hours=1)
        covered = 0.0
        total = 0.0
        for p in points:
            overlap = (min(p.end, end) - max(p.start, hour)).total_seconds()
            if overlap > 0:
                covered += overlap
                total += p.value * overlap
        if covered >= 3600 - 1:
            out.append(PricePoint(start=hour, end=end, value=total / covered))
        hour = end
    return out
