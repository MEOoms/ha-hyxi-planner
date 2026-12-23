"""Constanten voor HYXI Energieplanner."""

from __future__ import annotations

DOMAIN = "hyxi_planner"
HYXI_DOMAIN = "hyxi_cloud"

# ── Doelen ────────────────────────────────────────────────────────────────
CONF_GOAL = "goal"
GOAL_COST = "cost"
GOAL_SELF_CONSUMPTION = "self_consumption"
CONF_RESERVE_PCT = "reserve_pct"

# ── Batterij (HYXI) ───────────────────────────────────────────────────────
CONF_HYXI_DEVICE = "hyxi_device"
CONF_SOC_SENSOR = "soc_sensor"
CONF_CAPACITY_WH = "capacity_wh"
CONF_MAX_CHARGE_W = "max_charge_w"
CONF_MAX_DISCHARGE_W = "max_discharge_w"
CONF_SOC_MIN = "soc_min"
CONF_SOC_MAX = "soc_max"

# ── Sensoren ──────────────────────────────────────────────────────────────
CONF_GRID_POWER = "grid_power"
CONF_LOAD_POWER = "load_power"
CONF_PV_FORECAST_ENTRIES = "pv_forecast_entries"
CONF_BATTERY_POWER = "battery_power"
CONF_BATTERY_SIGN = "battery_power_sign"
SIGN_DISCHARGE_POSITIVE = "discharge_positive"
SIGN_CHARGE_POSITIVE = "charge_positive"

# ── Zonnepanelen afknijpen (optioneel) ────────────────────────────────────
CONF_PV_LIMIT_ENTITY = "pv_limit_entity"
CONF_PV_POWER = "pv_power"
CONF_PV_MAX_W = "pv_max_w"

# ── Prijzen ───────────────────────────────────────────────────────────────
CONF_PRICE_SENSOR = "price_sensor"
CONF_EXPORT_PRICE_SENSOR = "export_price_sensor"
# Optioneel: sensor met (voorspelde) kale marktprijzen om ontbrekende afnameprijzen aan te vullen.
CONF_FORECAST_PRICE_SENSOR = "forecast_price_sensor"
CONF_PRICE_UNIT = "price_unit"
CONF_MARKUP = "supplier_markup"
CONF_ENERGY_TAX = "energy_tax"
CONF_VAT = "vat_pct"
CONF_EXPORT_MARKUP = "export_markup"
CONF_EXPORT_ENERGY_TAX = "export_energy_tax"
CONF_EXPORT_VAT = "export_vat_pct"
# Vervallen sinds 0.5.0 (alleen nog voor het omzetten van oude instellingen).
CONF_EXPORT_FACTOR = "export_factor"
CONF_EXPORT_OFFSET = "export_offset"
PRICE_UNIT_AUTO = "auto"
CONF_PRICE_PERIOD = "price_period"
PRICE_PERIOD_QUARTER = "quarter"
PRICE_PERIOD_HOUR = "hour"

# ── Geavanceerd ───────────────────────────────────────────────────────────
CONF_CHARGE_EFF = "charge_efficiency_pct"
CONF_DISCHARGE_EFF = "discharge_efficiency_pct"
CONF_WEAR_COST = "wear_cost"
CONF_HORIZON_H = "horizon_hours"
CONF_LOAD_WEEKS = "load_history_weeks"
CONF_FALLBACK_LOAD_W = "fallback_load_w"
CONF_MIN_LOAD_W = "min_load_w"
CONF_MAX_IMPORT_W = "max_import_w"
CONF_ALLOW_EXPORT_DISCHARGE = "allow_export_discharge"
CONF_SELF_USE_MODE = "self_use_mode"
SELF_USE_NATIVE = "native"
SELF_USE_P1 = "p1"
CONF_INVERT_GRID = "invert_grid"
CONF_TICK_S = "tick_seconds"
CONF_MODE_COOLDOWN_S = "mode_cooldown_seconds"
CONF_POWER_THRESHOLD_W = "power_threshold_w"
CONF_DEADBAND_W = "deadband_w"

DEFAULTS: dict[str, object] = {
    CONF_GOAL: GOAL_COST,
    CONF_RESERVE_PCT: 0,
    CONF_CAPACITY_WH: 20000,
    CONF_MAX_CHARGE_W: 5000,
    CONF_MAX_DISCHARGE_W: 5000,
    CONF_SOC_MIN: 10,
    CONF_SOC_MAX: 100,
    CONF_PV_MAX_W: 10000,
    CONF_BATTERY_SIGN: SIGN_DISCHARGE_POSITIVE,
    CONF_PRICE_UNIT: PRICE_UNIT_AUTO,
    CONF_PRICE_PERIOD: PRICE_PERIOD_QUARTER,
    CONF_MARKUP: 0.0,
    CONF_ENERGY_TAX: 0.0,
    CONF_VAT: 0.0,
    CONF_EXPORT_MARKUP: 0.0,
    CONF_EXPORT_ENERGY_TAX: 0.0,
    CONF_EXPORT_VAT: 0.0,
    CONF_CHARGE_EFF: 95,
    CONF_DISCHARGE_EFF: 95,
    CONF_WEAR_COST: 0.03,
    CONF_HORIZON_H: 48,
    CONF_LOAD_WEEKS: 4,
    CONF_FALLBACK_LOAD_W: 400,
    CONF_MIN_LOAD_W: 300,
    CONF_MAX_IMPORT_W: 0,
    CONF_ALLOW_EXPORT_DISCHARGE: True,
    CONF_SELF_USE_MODE: SELF_USE_NATIVE,
    CONF_INVERT_GRID: False,
    CONF_TICK_S: 15,
    CONF_MODE_COOLDOWN_S: 60,
    CONF_POWER_THRESHOLD_W: 100,
    CONF_DEADBAND_W: 100,
}

# Planner draait elk kwartier opnieuw, en direct bij nieuwe prijzen.
REPLAN_MINUTES = 15
# Data ouder dan dit: terug naar veilig eigen verbruik.
STALE_AFTER_S = 300

# Status van de uitvoerder.
STATUS_OFF = "uit"
STATUS_DRY_RUN = "testmodus"
STATUS_ACTIVE = "actief"
STATUS_NO_PLAN = "geen_plan"
STATUS_STALE = "data_verouderd"
STATUS_CONFLICT = "hyxi_energy_manager_actief"
STATUS_ERROR = "fout"
STATUSES = [
    STATUS_OFF,
    STATUS_DRY_RUN,
    STATUS_ACTIVE,
    STATUS_NO_PLAN,
    STATUS_STALE,
    STATUS_CONFLICT,
    STATUS_ERROR,
]

# Commando's naar hyxi_cloud.set_battery_mode.
MODE_IDLE = "idle"
MODE_CHARGE = "charge"
MODE_DISCHARGE = "discharge"
MODE_SELF_CONSUME = "self_consume"

# Zonnebegrenzer: niet vaker schrijven dan dit, en alleen bij een merkbare stap.
PV_WRITE_MIN_INTERVAL_S = 30
PV_WRITE_MIN_STEP_PCT = 3.0

SIGNAL_UPDATE = f"{DOMAIN}_update_{{}}"
