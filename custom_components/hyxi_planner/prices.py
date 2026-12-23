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
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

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
FORECAST_ATTRIBUTES = frozenset({"raw_forecast"})
START_KEYS = ("start", "time", "from", "datetime", "start_time", "starts_at", "date")
END_KEYS = ("end", "till", "to", "end_time", "ends_at")
VALUE_KEYS = ("value", "price", "total", "price_eur", "electricity_price")

UNIT_EUR_KWH = "eur_kwh"
UNIT_EUR_MWH = "eur_mwh"
UNIT_CT_KWH = "ct_kwh"


@dataclass(frozen=True)
class PricePoint:
    """Een prijs (in de eenheid van de bron) voor een tijdvak."""

    start: datetime
    end: datetime
    value: float
    # True voor een voorspelde (geschatte) prijs, False voor een bekende.
    estimated: bool = False


@dataclass(frozen=True)
class PriceCosts:
    """Wat er bij een bronprijs komt om tot de echte prijs per kWh te komen.

    Prijs = (bronprijs + opslag + energiebelasting) x (1 + btw/100). Alles op
    0 laten als de sensor al de echte prijs geeft (bijvoorbeeld all-in).
    """

    markup: float = 0.0  # EUR/kWh excl. btw; negatief mag (kosten bij teruglevering)
    energy_tax: float = 0.0  # EUR/kWh excl. btw
    vat_pct: float = 0.0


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


def apply_costs(value_eur_kwh: float, costs: PriceCosts) -> float:
    """Echte prijs (EUR/kWh) uit een bronprijs in EUR/kWh."""
    return (value_eur_kwh + costs.markup + costs.energy_tax) * (1 + costs.vat_pct / 100)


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
    """Alle prijspunten die in de attributen van een prijssensor staan.

    Punten uit ``raw_forecast`` zijn voorspeld (``estimated``).
    """
    points: dict[datetime, PricePoint] = {}
    for name in LIST_ATTRIBUTES:
        value = attributes.get(name)
        if isinstance(value, list):
            for point in points_from_list(value):
                if name in FORECAST_ATTRIBUTES:
                    point = replace(point, estimated=True)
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
        estimated = False
        for p in points:
            overlap = (min(p.end, end) - max(p.start, hour)).total_seconds()
            if overlap > 0:
                covered += overlap
                total += p.value * overlap
                estimated = estimated or p.estimated
        if covered >= 3600 - 1:
            out.append(
                PricePoint(start=hour, end=end, value=total / covered, estimated=estimated)
            )
        hour = end
    return out


def point_for_slot(points: list[PricePoint], slot_start: datetime) -> PricePoint | None:
    """Het prijspunt dat geldt aan het begin van een kwartier, of None."""
    for point in points:
        if point.start <= slot_start < point.end:
            return point
    return None


# ── Prijsvoorspelling: kale marktprijs omrekenen naar de afnameprijs ─────────

# Minimaal aantal kwartieren met beide prijzen bekend om een omrekening af te leiden.
MIN_FIT_PAIRS = 8
# Grootste toegestane afwijking (EUR/kWh) van een bekend paar tot de omrekening.
MAX_FIT_RESIDUAL_EUR = 0.005


@dataclass(frozen=True)
class Conversion:
    """afnameprijs = factor × marktprijs + toeslag (beide in de eenheid van hun bron)."""

    factor: float
    offset: float
    max_residual: float  # in de eenheid van de afnamesensor
    pairs: int
    day: str  # lokale datum van de gebruikte paren

    def apply(self, value: float) -> float:
        return self.factor * value + self.offset


def derive_conversion(
    import_known: list[PricePoint],
    market_known: list[PricePoint],
    import_unit: str,
) -> tuple[Conversion | None, str]:
    """Leid de omrekening af uit kwartieren waarin beide prijzen bekend zijn.

    Alleen de meest recente lokale dag met paren telt, zodat een tariefwijziging
    (bijv. energiebelasting per 1 januari) niet met oude uren wordt gemengd.
    Geeft (None, reden) als het niet betrouwbaar kan.
    """
    pairs: dict[datetime, tuple[float, float]] = {}
    for point in market_known:
        t = point.start
        while t < point.end:
            own = point_for_slot(import_known, t)
            if own is not None:
                pairs[t] = (point.value, own.value)
            t += timedelta(minutes=SLOT_MINUTES)
    if not pairs:
        return None, "geen kwartieren waarin beide prijzen bekend zijn"
    last_day = max(dt_util.as_local(t).date() for t in pairs)
    chosen = [v for t, v in pairs.items() if dt_util.as_local(t).date() == last_day]
    if len(chosen) < MIN_FIT_PAIRS:
        return None, f"te weinig kwartieren met beide prijzen bekend ({len(chosen)})"
    n = len(chosen)
    mean_x = sum(x for x, _ in chosen) / n
    mean_y = sum(y for _, y in chosen) / n
    sxx = sum((x - mean_x) ** 2 for x, _ in chosen)
    if sxx <= 0:
        return None, "de marktprijs varieert niet, de omrekening is niet te bepalen"
    factor = sum((x - mean_x) * (y - mean_y) for x, y in chosen) / sxx
    offset = mean_y - factor * mean_x
    if factor <= 0:
        return None, "de afnameprijs stijgt niet mee met de marktprijs"
    max_res = max(abs(y - (factor * x + offset)) for x, y in chosen)
    conv = Conversion(factor, offset, max_res, n, last_day.isoformat())
    if to_eur_per_kwh(max_res, import_unit) > MAX_FIT_RESIDUAL_EUR:
        return None, (
            "de afnameprijs volgt de marktprijs niet precies genoeg "
            f"(grootste afwijking {to_eur_per_kwh(max_res, import_unit) * 100:.2f} ct/kWh)"
        )
    return conv, ""


def fill_with_forecast(
    import_points: list[PricePoint],
    market_points: list[PricePoint],
    conv: Conversion,
    start: datetime,
    end: datetime,
) -> list[PricePoint]:
    """Vul kwartieren zonder afnameprijs tussen start en end aan met de omgerekende
    marktprijs (gemarkeerd als voorspeld). Bekende prijzen blijven ongemoeid."""
    out = list(import_points)
    t = start
    step = timedelta(minutes=SLOT_MINUTES)
    while t < end:
        if point_for_slot(import_points, t) is None:
            market = point_for_slot(market_points, t)
            if market is not None:
                out.append(PricePoint(t, t + step, conv.apply(market.value), estimated=True))
        t += step
    return sorted(out, key=lambda p: p.start)
