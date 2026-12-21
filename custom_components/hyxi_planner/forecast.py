"""Prognoses voor zonneproductie en huisverbruik, en hulp bij het voorinvullen
van sensoren uit het Energy-dashboard."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .planner import SLOT_MINUTES

_LOGGER = logging.getLogger(__name__)


# ── Zonneprognose ─────────────────────────────────────────────────────────


async def async_get_pv_periods(
    hass: HomeAssistant, config_entry_ids: list[str]
) -> list[tuple[datetime, datetime, float]]:
    """Prognoseperiodes (start, eind, gemiddeld vermogen W), opgeteld over alle
    gekozen prognose-integraties.

    Gebruikt dezelfde bron als het Energy-dashboard: het `energy`-platform van
    Forecast.Solar, Solcast en andere prognose-integraties. Aanname: elke
    tijdsleutel in ``wh_hours`` is het begin van een periode die loopt tot de
    volgende sleutel (hoogstens een uur).
    """
    if not config_entry_ids:
        return []
    from homeassistant.components.energy.websocket_api import (  # noqa: PLC0415
        async_get_energy_platforms,
    )

    platforms = await async_get_energy_platforms(hass)
    periods: list[tuple[datetime, datetime, float]] = []
    for entry_id in config_entry_ids:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain not in platforms:
            _LOGGER.debug("Geen zonneprognose-platform voor %s", entry_id)
            continue
        try:
            forecast = await platforms[entry.domain](hass, entry_id)
        except Exception:  # pylint: disable=broad-exception-caught
            _LOGGER.warning("Zonneprognose van %s kon niet gelezen worden", entry.title)
            continue
        if not forecast:
            continue
        periods.extend(_periods_from_wh_hours(forecast.get("wh_hours") or {}))
    return periods


def _periods_from_wh_hours(
    wh_hours: dict[str, float],
) -> list[tuple[datetime, datetime, float]]:
    stamps: list[tuple[datetime, float]] = []
    for key, wh in wh_hours.items():
        moment = dt_util.parse_datetime(key)
        if moment is None:
            continue
        try:
            stamps.append((moment, float(wh)))
        except (TypeError, ValueError):
            continue
    stamps.sort(key=lambda s: s[0])
    out = []
    for idx, (start, wh) in enumerate(stamps):
        end = start + timedelta(hours=1)
        if idx + 1 < len(stamps):
            end = min(end, stamps[idx + 1][0])
        hours = (end - start).total_seconds() / 3600
        if hours <= 0:
            continue
        out.append((start, end, wh / hours))
    return out


def pv_for_slot(
    periods: list[tuple[datetime, datetime, float]], slot_start: datetime
) -> float:
    """Verwacht zonnevermogen (W) in een kwartier: gemiddelde over de periodes
    die het kwartier overlappen, gewogen naar overlap."""
    slot_end = slot_start + timedelta(minutes=SLOT_MINUTES)
    total = 0.0
    for start, end, watts in periods:
        overlap = (min(end, slot_end) - max(start, slot_start)).total_seconds()
        if overlap > 0:
            total += watts * overlap / (SLOT_MINUTES * 60)
    return total


# ── Verbruiksprognose ─────────────────────────────────────────────────────


class LoadProfile:
    """Gemiddeld huisverbruik per weekdag en uur, uit de recorder-statistieken."""

    def __init__(self, fallback_w: float, min_w: float = 0.0) -> None:
        self.fallback_w = fallback_w
        self.min_w = max(min_w, 0.0)
        self.by_weekday_hour: dict[tuple[int, int], float] = {}
        self.by_hour: dict[int, float] = {}
        self.overall: float | None = None
        self.samples = 0

    def build(self, rows: list[tuple[datetime, float]]) -> None:
        """Vul het profiel uit (uurstart, gemiddeld vermogen W)."""
        wh: dict[tuple[int, int], list[float]] = defaultdict(list)
        h: dict[int, list[float]] = defaultdict(list)
        all_values: list[float] = []
        for start, mean in rows:
            local = dt_util.as_local(start)
            wh[(local.weekday(), local.hour)].append(mean)
            h[local.hour].append(mean)
            all_values.append(mean)
        self.by_weekday_hour = {k: sum(v) / len(v) for k, v in wh.items()}
        self.by_hour = {k: sum(v) / len(v) for k, v in h.items()}
        self.overall = sum(all_values) / len(all_values) if all_values else None
        self.samples = len(all_values)

    def load_for(self, moment: datetime) -> float:
        """Verwacht verbruik (W) op een moment."""
        local = dt_util.as_local(moment)
        value = self.by_weekday_hour.get((local.weekday(), local.hour))
        if value is None:
            value = self.by_hour.get(local.hour)
        if value is None:
            value = self.overall
        if value is None:
            value = self.fallback_w
        return max(value, self.min_w)


async def async_build_load_profile(
    hass: HomeAssistant,
    entity_id: str,
    weeks: int,
    fallback_w: float,
    min_w: float = 0.0,
) -> LoadProfile:
    """Bouw een verbruiksprofiel uit de uurgemiddelden van de laatste weken.

    De sensor moet statistieken hebben (state_class measurement).
    """
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415
    from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
        statistics_during_period,
    )

    profile = LoadProfile(fallback_w, min_w)
    end = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(weeks=max(weeks, 1))
    try:
        stats = await get_instance(hass).async_add_executor_job(
            statistics_during_period,
            hass,
            start,
            end,
            {entity_id},
            "hour",
            {"power": "W"},
            {"mean"},
        )
    except Exception:  # pylint: disable=broad-exception-caught
        _LOGGER.warning("Verbruiksgeschiedenis van %s niet leesbaar", entity_id)
        return profile
    rows: list[tuple[datetime, float]] = []
    for row in stats.get(entity_id, []):
        mean = row.get("mean")
        start_ts = row.get("start")
        if mean is None or start_ts is None:
            continue
        rows.append((dt_util.utc_from_timestamp(float(start_ts)), float(mean)))
    profile.build(rows)
    return profile


# ── Voorinvullen uit het Energy-dashboard ─────────────────────────────────


async def async_energy_suggestions(hass: HomeAssistant) -> dict[str, Any]:
    """Sensoren uit de instellingen van het Energy-dashboard, voor zover bekend.

    Geeft een dict met (optioneel) ``grid_power``, ``pv_forecast_entries``,
    ``pv_power``, ``battery_soc``, ``price_sensor`` en ``export_price_sensor``.
    Alles is een suggestie: de gebruiker kan het in de wizard aanpassen.
    """
    out: dict[str, Any] = {"pv_forecast_entries": [], "pv_power": []}
    try:
        from homeassistant.components.energy.data import (  # noqa: PLC0415
            async_get_manager,
        )

        manager = await async_get_manager(hass)
        prefs = manager.data or {}
    except Exception:  # pylint: disable=broad-exception-caught
        return out
    for source in prefs.get("energy_sources", []):
        kind = source.get("type")
        if kind == "grid":
            _suggest_prices(source, out)
            rate = source.get("stat_rate")
            if not rate:
                for power in source.get("power") or []:  # oud formaat
                    rate = power.get("stat_rate")
                    if rate:
                        break
            if rate and rate.startswith("sensor.") and "grid_power" not in out:
                out["grid_power"] = rate
        elif kind == "solar":
            out["pv_forecast_entries"].extend(
                source.get("config_entry_solar_forecast") or []
            )
            rate = source.get("stat_rate")
            if rate and rate.startswith("sensor."):
                out["pv_power"].append(rate)
        elif kind == "battery":
            soc = source.get("stat_soc")
            if soc and soc.startswith("sensor.") and "battery_soc" not in out:
                out["battery_soc"] = soc
    return out


def _suggest_prices(source: dict[str, Any], out: dict[str, Any]) -> None:
    """Prijssensoren van een netbron: het nieuwe en het oude formaat.

    Nieuw: ``entity_energy_price`` en ``entity_energy_price_export`` op de bron.
    Oud: ``flow_from[].entity_energy_price`` en ``flow_to[].entity_energy_price``.
    De eerste sensor die gevonden wordt, telt.
    """

    def _take(key: str, entity: Any) -> None:
        if isinstance(entity, str) and entity.startswith("sensor.") and key not in out:
            out[key] = entity

    _take("price_sensor", source.get("entity_energy_price"))
    _take("export_price_sensor", source.get("entity_energy_price_export"))
    for flow in source.get("flow_from") or []:
        _take("price_sensor", flow.get("entity_energy_price"))
    for flow in source.get("flow_to") or []:
        _take("export_price_sensor", flow.get("entity_energy_price"))
