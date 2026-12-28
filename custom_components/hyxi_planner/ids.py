"""Vaste entity-ids, los van ruimte- of apparaatnamen in Home Assistant.

Home Assistant zet in nieuwere versies soms de naam van een ruimte of huis voor
een entity-id (bijvoorbeeld ``sensor.huis_ooms_hyxi_energieplanner_plan``).
Dan werken de meegeleverde kaart en het dashboard niet. Daarom legt de
integratie de ids zelf vast, net als de HYXI-integratie dat doet.
"""

from __future__ import annotations

PREFIX = "hyxi_energieplanner"

# (platform, sleutel) -> deel na het voorvoegsel. Gelijk aan de Nederlandse namen.
OBJECT_IDS: dict[tuple[str, str], str] = {
    ("sensor", "status"): "status",
    ("sensor", "action"): "huidige_actie",
    ("sensor", "plan"): "plan",
    ("sensor", "buy_price_now"): "inkoopprijs_nu",
    ("sensor", "sell_price_now"): "terugleverprijs_nu",
    ("sensor", "plan_cost"): "verwachte_kosten_plan",
    ("sensor", "baseline_cost"): "kosten_zonder_batterij",
    ("sensor", "expected_savings"): "verwachte_besparing",
    ("sensor", "planned_soc"): "geplande_laadtoestand",
    ("sensor", "next_grid_charge"): "volgende_keer_laden_uit_net",
    ("sensor", "grid_charge_reason"): "waarom_laden_uit_net",
    ("sensor", "load_history_hours"): "uren_verbruiksgeschiedenis",
    ("sensor", "pv_limit"): "begrenzing_zonnepanelen",
    ("sensor", "savings_today"): "bespaard_vandaag",
    ("sensor", "savings_total"): "bespaard_totaal",
    ("switch", "enabled"): "planner_actief",
    ("switch", "dry_run"): "testmodus",
    ("binary_sensor", "plan_deviation"): "wijkt_af_van_plan",
    ("button", "replan"): "nu_opnieuw_plannen",
    ("button", "reset_savings"): "totale_besparing_opnieuw_beginnen",
}


def entity_id_for(platform: str, key: str) -> str | None:
    """De vaste entity-id voor een entiteit, of None als die niet bekend is."""
    object_id = OBJECT_IDS.get((platform, key))
    return f"{platform}.{PREFIX}_{object_id}" if object_id else None
