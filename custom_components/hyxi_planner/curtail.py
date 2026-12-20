"""Zonnebegrenzer: de PV-omvormer afknijpen bij negatieve prijzen.

Dit werkt als prijsbewaker, los van het plan: het kijkt naar de prijs van
dit kwartier en naar de netmeter. Zo werkt het ook als de zon- of
verbruiksvoorspelling niet klopt.

- Negatieve inkoopprijs: zon helemaal uit, want stroom uit het net levert
  dan geld op.
- Negatieve terugleverprijs: zon zo ver terug dat er niets wordt
  teruggeleverd (met een klein beetje afname als marge). De batterij laadt
  eerst wat ze kan; alleen wat daarna nog over is, wordt afgeknepen.
- Anders: geen begrenzing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Bij negatieve terugleverprijs mikken op een klein beetje afname i.p.v. teruglevering.
PV_TARGET_IMPORT_W = 100
PV_GAIN = 0.8


@dataclass(frozen=True)
class PvDecision:
    """Gewenste begrenzing van de PV-omvormer."""

    limit_w: float  # gewenst maximum in W; max_w = geen begrenzing
    limiting: bool
    reason: str


def decide_pv_limit(
    buy: float | None,
    sell: float | None,
    max_w: float,
    grid_w: float | None,
    pv_w: float | None,
    last_limit_w: float | None,
) -> PvDecision:
    """Bepaal de begrenzing voor dit moment.

    grid_w: netafname in W (+ afname, - teruglevering), gemiddeld.
    pv_w: huidige productie van de PV-omvormer, als die sensor er is.
    last_limit_w: de begrenzing die nu is ingesteld, als die bekend is.
    """
    if buy is None or sell is None:
        return PvDecision(max_w, False, "Geen prijs voor dit kwartier: geen begrenzing")
    if buy < 0:
        return PvDecision(
            0.0, True, "Negatieve inkoopprijs: zon uit, afname uit het net levert op"
        )
    if sell >= 0:
        return PvDecision(max_w, False, "Terugleverprijs niet negatief: geen begrenzing")

    if grid_w is None:
        keep = max_w if last_limit_w is None else last_limit_w
        return PvDecision(
            keep, keep < max_w, "Negatieve terugleverprijs, maar de netmeter geeft geen waarde"
        )
    if pv_w is not None:
        base = pv_w
    elif last_limit_w is not None:
        base = last_limit_w
    else:
        base = max_w
    target = base + PV_GAIN * (grid_w - PV_TARGET_IMPORT_W)
    target = min(max(target, 0.0), max_w)
    return PvDecision(
        target, target < max_w, "Negatieve terugleverprijs: teruglevering voorkomen"
    )


def _scale(unit: str | None, max_w: float) -> float:
    """Watt per eenheid van de begrenzings-entiteit."""
    unit_l = (unit or "%").strip().lower()
    if unit_l == "w":
        return 1.0
    if unit_l == "kw":
        return 1000.0
    return max_w / 100 if max_w > 0 else 1.0  # procent van het maximum


def to_entity_value(
    limit_w: float,
    max_w: float,
    unit: str | None,
    ent_min: float | None,
    ent_max: float | None,
    step: float | None,
) -> float:
    """Zet watt om naar de eenheid van de begrenzings-entiteit.

    '%' (of geen eenheid) = procent van het maximum, 'W' of 'kW' = vermogen.
    Bij begrenzen wordt naar beneden afgerond, zodat afronden nooit
    teruglevering geeft.
    """
    value = min(limit_w, max_w) / _scale(unit, max_w)
    if step and step > 0:
        value = math.floor(value / step + 1e-9) * step
    if ent_min is not None:
        value = max(value, ent_min)
    if ent_max is not None:
        value = min(value, ent_max)
    return round(value, 6)
