"""
EMS simulator scenario library.
================================

Each scenario is a dict:

    {
      "name":  "unique_id",
      "desc":  "what this checks",
      "config": { ...EMSConfig kwargs... },   # all the knobs
      "state":  { ...EMSState kwargs... },     # prices, PV, consumption, SOC, time
      "expect": fn(result, scenario) -> (ok: bool, message: str)   # optional
    }

`result` is the flat dict produced by ems_simulator.run_one():
    charge_slots, sell_slots, charge_prices, sell_prices, planned_kwh,
    reserve_pct, overnight_need_kwh, projected_low_pct, status, reason, engine.

Add your own scenarios freely — this is the place to encode "what the EMS
SHOULD do" for every corner case and every customer situation.

Helpers below build common price/PV/consumption shapes so scenarios stay short.
"""

# ── shape helpers ────────────────────────────────────────────────────────────

def flat(value, n=24):
    return [float(value)] * n


def cheap_night_expensive_day(n=24):
    """Low overnight prices, high midday/evening (typical dynamic tariff)."""
    out = []
    for h in range(n):
        if 0 <= h < 6:
            out.append(0.05)
        elif 6 <= h < 17:
            out.append(0.15)
        else:
            out.append(0.30)        # expensive evening peak
    return out


def cheap_day_expensive_evening(n=24):
    out = []
    for h in range(n):
        if 9 <= h <= 15:
            out.append(0.08)        # cheap midday (solar glut)
        elif 17 <= h <= 22:
            out.append(0.40)        # peak evening
        else:
            out.append(0.18)
    return out


def inverse_solar_prices(low=0.03, mid=0.16, peak=0.38, sunrise=6, sunset=20, n=24):
    """Realistic 'duck curve' dynamic tariff, inversely correlated with solar.

    Real day-ahead prices are NOT flat tiers — they vary smoothly hour to hour
    and track the inverse of the solar curve: a deep MIDDAY TROUGH when PV
    floods the grid (price near `low`, sometimes negative), a MORNING SHOULDER
    as demand wakes before the sun, a high EVENING PEAK (`peak`) when the sun
    sets but demand stays high, and a gentle OVERNIGHT decline toward a
    small-hours minimum.  Use this (instead of the 2-3 level step functions)
    when a scenario should exercise fine-grained slot-by-slot price ranking.

    Pair with `pv_bell(...)` over the same sunrise/sunset for a coherent
    "cheap when sunny, expensive when not" day.
    """
    import math
    peak_hour = (sunrise + sunset) / 2.0
    spread = (sunset - sunrise) / 2.0
    out = []
    for h in range(n):
        solar = (max(0.0, math.cos((h - peak_hour) / spread * math.pi / 2) ** 2)
                 if sunrise <= h <= sunset else 0.0)
        eve = math.exp(-((h - 19.0) ** 2) / (2 * 1.8 ** 2))      # evening peak
        morn = math.exp(-((h - 7.5) ** 2) / (2 * 1.1 ** 2))      # morning shoulder
        night = math.exp(-((h - 3.0) ** 2) / (2 * 2.5 ** 2))     # small-hours dip
        p = (mid
             - (mid - low) * solar          # solar glut pulls price down
             + (peak - mid) * eve           # evening peak up
             + (peak - mid) * 0.45 * morn   # morning shoulder up (smaller)
             - (mid - low) * 0.35 * night)  # overnight decline
        out.append(round(max(0.0, p), 3))
    return out


def pv_bell(total_kwh, sunrise=7, sunset=19):
    """Bell-curve hourly PV summing to total_kwh."""
    import math
    peak = (sunrise + sunset) / 2.0
    spread = (sunset - sunrise) / 2.0
    raw = {h: max(0.0, math.cos((h - peak) / spread * math.pi / 2) ** 2)
           for h in range(sunrise, sunset + 1)}
    tot = sum(raw.values()) or 1.0
    return {h: round(v / tot * total_kwh, 3) for h, v in raw.items()}


def daytime_ev_profile(base=1.0, ev_kw=6.0, ev_start=9, ev_end=17):
    """Hourly consumption: low base load + heavy EV charging during the day.
    Mimics the 2-EV customer (high daily average, LOW night consumption)."""
    return {h: (base + ev_kw if ev_start <= h <= ev_end else base) for h in range(24)}


def morning_evening_peak_profile(total=12.0):
    """Classic household: low overnight, morning peak (7-9), evening peak (17-22)."""
    weights = {}
    for h in range(24):
        if 7 <= h <= 9:
            weights[h] = 2.5
        elif 17 <= h <= 22:
            weights[h] = 3.0
        elif 0 <= h <= 5:
            weights[h] = 0.4   # low overnight
        else:
            weights[h] = 1.0
    tot = sum(weights.values())
    return {h: round(total * w / tot, 3) for h, w in weights.items()}


def low_night_daytime_profile(total=38.5, night_w=0.85, day_w=2.1):
    """Low overnight, steady daytime load (heat pump / home-office household).

    Matches the customer card that reported ~38.5 kWh/d with only ~9.4 kWh of
    it overnight — the shape that makes the profile-aware overnight reserve
    (and the top-off horizon balance) meaningfully different from a flat average.
    """
    weights = {h: (night_w if (h >= 21 or h < 7) else day_w) for h in range(24)}
    tot = sum(weights.values())
    return {h: round(total * w / tot, 3) for h, w in weights.items()}


def heavy_flat_profile(total=40.0):
    """Heavy but roughly flat load (e.g. always-on industrial / heat pump)."""
    return {h: round(total / 24.0, 3) for h in range(24)}


def _ems_module():
    """The real ems module, whether or not the simulator already loaded it.

    ems_simulator registers it in sys.modules as "ems" before importing this
    file, but loading it here too keeps scenarios.py importable on its own.
    """
    import sys
    if "ems" in sys.modules:
        return sys.modules["ems"]
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "custom_components", "ha_felicity", "ems.py")
    spec = importlib.util.spec_from_file_location("ems", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ems"] = mod
    spec.loader.exec_module(mod)
    return mod


def ev_charger(kw=3.7, amps=16, phases=1, volts=230, name="EV charger"):
    """A controllable EV charger for the flexible-load overlay.

    `current_entity` is what makes it an EV charger (ems.is_ev_charger is
    bool(current_entity)); the amp steps only add variable-current control.
    """
    return _ems_module().FlexibleLoadConfig(
        enabled=True, name=name, switch_entity=f"switch.{name.lower().replace(' ', '_')}",
        rated_power_kw=kw, priority=3,
        current_entity=f"number.{name.lower().replace(' ', '_')}_current",
        current_steps=[6, 10, 13, amps], phases=phases, voltage=volts,
        default_current=amps,
    )


#: Day-ahead curve traced off the customer card that prompted
#: `self_suff_ev_sunny_reserve_met`: a deep solar-glut trough around 13:00 and a
#: steep evening ramp to 0.46.  Slot 16 is 0.295 — the slot the card was sitting
#: in when the charger was found running.
def card_duck_curve():
    return [0.26, 0.25, 0.24, 0.23, 0.24, 0.26, 0.29, 0.30,
            0.27, 0.22, 0.17, 0.12, 0.08, 0.06, 0.09, 0.16,
            0.295, 0.37, 0.43, 0.46, 0.42, 0.36, 0.31, 0.27]


def _uncovered_kwh(result, scenario):
    """kWh of a flexible load's draw that the sun does NOT cover, in its own slots.

    ems.py decides a slot has "PV surplus" with `pv_hour > consumption_est/24`.
    That asks only whether the forecast hour beats the HOUSEHOLD FLAT AVERAGE —
    never whether it beats the load about to be switched on, and it ignores the
    hourly consumption profile even when one is supplied.  This function is what
    that gap costs, in kWh, and it is what the scenario prints on every run.
    """
    loads = scenario["config"].get("flexible_loads") or []
    st, cfg = scenario["state"], scenario["config"]
    pv = st.get("pv_hourly_kwh") or {}
    if not pv and (st.get("pv_forecast_today") or 0) > 0:
        # Daily total only: the curve the EMS synthesizes (real sun window).
        sun = (st.get("sunrise_hour"), st.get("sunset_hour"))
        ems_mod = _ems_module()
        pv = (ems_mod._synthesize_pv_hourly(st["pv_forecast_today"], *sun)
              if None not in sun else ems_mod._synthesize_pv_hourly(st["pv_forecast_today"]))
    profile = st.get("consumption_hourly_kwh") or {}
    flat = (cfg.get("consumption_est_kwh") or 0.0) / 24.0
    total = 0.0
    for idx, slots in (result.get("load_slots") or {}).items():
        if idx >= len(loads):
            continue
        load = loads[idx]
        amps = (result.get("load_currents") or {}).get(idx, {})
        for slot in slots:
            kw = (load.power_at_current(amps[slot]) if slot in amps
                  else (load.running_power_kw or 0.0))
            surplus = max(0.0, pv.get(slot, 0.0) - profile.get(slot, flat))
            total += max(0.0, kw - surplus)
    return total


def _issue218_profile():
    """60 kWh battery home of issue #218: ~29.5 kWh/day, evening-heavy."""
    return {h: (0.7 if h < 6 else 1.0 if h < 16 else 2.2 if h < 22 else 1.0) for h in range(24)}


#: October in the Netherlands: sunrise ~08:06, sunset ~18:45.
_OCT_SUN = dict(sunrise_hour=8.1, sunset_hour=18.75)

#: Prices of a typical October day of #218: cheap night, midday dip, 17-20 h peak.
_OCT_PRICES = [0.22, 0.21, 0.20, 0.19, 0.19, 0.21, 0.25, 0.30, 0.29, 0.25, 0.22, 0.20,
               0.19, 0.20, 0.22, 0.26, 0.31, 0.36, 0.38, 0.34, 0.29, 0.26, 0.24, 0.23]


def _ev_solar_only_in_fitting_slots(r, s, sun=None):
    """The charger's SOLAR slots must lie in the sun and be covered by it.

    Slots the battery is grid-charging in are excluded: there the grid feeds
    both, at the cheapest price of the day, which is the point of following it.
    """
    charging = set(r.get("charge_slots") or [])
    slots = sorted(sl for sl in (r.get("load_slots") or {}).get(0, {}) if sl not in charging)
    solar_only = {**r, "load_slots": {0: {sl: True for sl in slots}}}
    uncovered = _uncovered_kwh(solar_only, s)
    lo, hi = sun if sun else (0, 24)
    in_sun = all(lo <= sl < hi for sl in slots)
    return (
        bool(slots) and in_sun and uncovered < 0.6,
        (f"EV in {slots} at {(r.get('load_currents') or {}).get(0, {})} A - "
         f"{uncovered:.1f} kWh of its draw NOT covered by sun"),
    )


# ── scenarios ────────────────────────────────────────────────────────────────

# The customer card of Oct 2026, read off the chart (hourly): a night at
# ~0.30, a midday dip, the 17-20 h peak and a 0.33-0.36 late evening.
# Tomorrow follows the same shape with a shallower midday dip.
_DULL_TOMORROW_TODAY = [0.31, 0.30, 0.30, 0.30, 0.30, 0.31, 0.33, 0.37, 0.36, 0.30, 0.25, 0.15,
                        0.05, 0.10, 0.272, 0.29, 0.31, 0.40, 0.45, 0.42, 0.38, 0.359, 0.34, 0.33]
_DULL_TOMORROW_TOMORROW = [0.31, 0.30, 0.30, 0.30, 0.30, 0.31, 0.33, 0.37, 0.36, 0.31, 0.29, 0.27,
                           0.26, 0.27, 0.28, 0.30, 0.32, 0.40, 0.45, 0.42, 0.38, 0.36, 0.34, 0.33]


SCENARIOS = [

    {
        "name": "save_money_cheap_night",
        "desc": "from_grid/cost, low SOC: should charge the CHEAPEST (night) slots only.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=10.0, reserve_target_pct=50),
        "state": dict(battery_soc_pct=25.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=2, current_minute=0),
        "expect": lambda r, s: (
            all(p <= 0.16 for p in r["charge_prices"]) if r["charge_prices"] else True,
            f"charges only cheap slots (prices={r['charge_prices']})",
        ),
    },

    {
        "name": "self_suff_daytime_ev",
        "desc": "CUSTOMER CASE: 2-EV daytime load (72 kWh/d avg, low night), 80% SOC at 22:30. "
                "Profile-aware reserve should mean NO expensive evening charging.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=48.0, battery_discharge_min_pct=10,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=72.0),
        "state": dict(battery_soc_pct=80.0,
                      slot_prices_today=[0.05]*12 + [0.12]*5 + [0.19]*7,
                      pv_hourly_kwh=pv_bell(43.2),
                      pv_hourly_kwh_tomorrow=pv_bell(55.0),
                      consumption_hourly_kwh=daytime_ev_profile(),
                      pv_actual_today_kwh=43.2, pv_forecast_today=47.4,
                      pv_forecast_remaining=0.0, pv_forecast_tomorrow=55.0,
                      current_hour=22, current_minute=30),
        "expect": lambda r, s: (
            len(r["charge_slots"]) == 0,
            f"no evening charging at 80% SOC (got {len(r['charge_slots'])} slots: {r['charge_prices']})",
        ),
    },

    {
        "name": "self_suff_flat_low_soc",
        "desc": "from_grid/self_consumption, flat consumption, 30% SOC midday: must charge to reserve.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=12.0),
        "state": dict(battery_soc_pct=30.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh=pv_bell(5.0), pv_actual_today_kwh=2.0,
                      pv_forecast_today=5.0, pv_forecast_remaining=3.0,
                      current_hour=11, current_minute=0),
        # Must charge to cover the deficit — but NEVER at the 0.30 evening peak
        # just to hit a high self_consumption reserve (both engines: cost-first).
        "expect": lambda r, s: (
            len(r["charge_slots"]) > 0 and (max(r["charge_prices"]) <= 0.15 + 1e-6),
            (f"charges cheap to cover deficit, no evening peak "
            f"(slots={len(r['charge_slots'])}, prices={r['charge_prices']})"),
        ),
    },

    {
        "name": "trader_arbitrage",
        "desc": "both/cost, big spread (cheap midday 0.08 -> peak 0.40): buy cheap AND sell peak.",
        "config": dict(grid_mode="both", optimization_priority="cost",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=15.0,
                       consumption_est_kwh=8.0),
        "state": dict(battery_soc_pct=40.0, slot_prices_today=cheap_day_expensive_evening(),
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=8, current_minute=0),
        "expect": lambda r, s: (
            (not r["sell_prices"]) or min(r["sell_prices"]) > max(r["charge_prices"] or [0]),
            f"sells (prices {r['sell_prices']}) above buys (prices {r['charge_prices']})",
        ),
    },

    {
        "name": "to_grid_sell_surplus",
        "desc": "to_grid, high SOC, big PV: sell the surplus above reserve at the most expensive slots.",
        "config": dict(grid_mode="to_grid", optimization_priority="cost",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=15.0,
                       consumption_est_kwh=8.0),
        "state": dict(battery_soc_pct=90.0, slot_prices_today=cheap_day_expensive_evening(),
                      pv_hourly_kwh=pv_bell(20.0), pv_actual_today_kwh=2.0,
                      pv_forecast_today=20.0, pv_forecast_remaining=18.0,
                      current_hour=8, current_minute=0),
        # Never charges from grid, AND sells into the EVENING PEAK (0.40) — not
        # a cheap early slot to clear room for PV (both engines: dearest-first).
        "expect": lambda r, s: (
            len(r["charge_slots"]) == 0
            and bool(r["sell_prices"]) and min(r["sell_prices"]) >= 0.30,
            (f"no grid charge; sells the peak (charge={len(r['charge_slots'])}, "
            f"sell_prices={r['sell_prices']})"),
        ),
    },

    {
        "name": "negative_prices_charge_to_full",
        "desc": "from_grid + charge_to_full_on_negative_price: must grab every negative-price slot.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=15.0,
                       consumption_est_kwh=10.0,
                       charge_to_full_on_negative_price=True),
        "state": dict(battery_soc_pct=40.0,
                      slot_prices_today=[0.10]*10 + [-0.05]*4 + [0.10]*10,
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=9, current_minute=0),
        # BOTH engines now honour charge_to_full_on_negative_price explicitly:
        # every p<0 slot is forced to charge (the user opted in for the revenue,
        # accepting possible PV curtailment).  MILP forces them in the extraction
        # (the LP alone stops at SOC-max and would take fewer).
        "expect": lambda r, s: (
            all(i in r["charge_slots"] for i in (10, 11, 12, 13)),
            f"negative-price charging ({r['engine']}): got {r['charge_slots']}",
        ),
    },

    {
        "name": "low_soc_urgent_recovery",
        "desc": "from_grid, SOC BELOW discharge_min at 18:00, the 0.30 evening ahead.  No "
                "forced charge (maintainer, 31 Oct 2026; on 22 Oct urgent recovery bought the "
                "0.453 evening peak and flipped charge/idle at the floor for hours): the "
                "inverter runs the house on the grid at its floor, and the gap is bought back "
                "in the cheapest slots.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=10.0),
        "state": dict(battery_soc_pct=12.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=18, current_minute=0),
        "expect": lambda r, s: (
            r["charge_slots"] == [],
            f"no forced charge at the 0.30 evening (got {r['charge_slots']})",
        ),
    },

    {
        "name": "tomorrow_pv_daily_only",
        "desc": "Forecast gives DAILY totals only (no hourly): MILP must still 'see' tomorrow's sun "
                "(synthesized) and not plan tomorrow with zero PV.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=48.0, battery_discharge_min_pct=10,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=72.0),
        "state": dict(battery_soc_pct=80.0,
                      slot_prices_today=[0.20]*22 + [0.30, 0.35],
                      slot_prices_tomorrow=[0.10]*24,
                      pv_hourly_kwh={},                 # no hourly today
                      pv_hourly_kwh_tomorrow=None,      # no hourly tomorrow
                      consumption_hourly_kwh=daytime_ev_profile(),
                      pv_actual_today_kwh=20.0, pv_forecast_today=50.0,
                      pv_forecast_remaining=10.0, pv_forecast_tomorrow=55.0,
                      current_hour=21, current_minute=0),
        "expect": lambda r, s: (
            True,  # informational: inspect the chart — SOC should RISE midday tomorrow, not flatline
            f"tomorrow charge/plan informational (planned={r['planned_kwh']}kWh)",
        ),
    },

    {
        "name": "trader_tomorrow_pv_daily_only",
        "desc": "CUSTOMER CASE: Trader (both), evening, tomorrow forecast is DAILY-only (no hourly) "
                "with a big 42.9 kWh sun coming.  MILP must SEE that sun (synthesized) and not "
                "over-buy the whole next day to fill a battery the solar will fill for free.",
        "config": dict(grid_mode="both", optimization_priority="cost",
                       battery_capacity_kwh=67.0, battery_discharge_min_pct=10,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=17.5, inverter_max_power_kw=25.0,
                       consumption_est_kwh=25.0),
        "state": dict(battery_soc_pct=89.0,
                      slot_prices_today=[0.30]*16 + [0.62]*8,        # expensive evening today
                      slot_prices_tomorrow=[0.15]*6+[0.10]*4+[0.06]*6+[0.28]*8,
                      pv_hourly_kwh={},                              # today done (evening)
                      pv_hourly_kwh_tomorrow=None,                   # DAILY-only tomorrow
                      pv_actual_today_kwh=17.3, pv_forecast_today=17.3,
                      pv_forecast_remaining=0.0, pv_forecast_tomorrow=42.9,
                      current_hour=20, current_minute=0),
        # With tomorrow's 42.9 kWh sun synthesized, MILP must NOT buy the whole
        # next day (that was the bug: 18-21 buy slots ignoring the forecast).
        "expect": lambda r, s: (
            len([i for i in r.get("tomorrow_charge_slots", []) ]) < 12
            if "tomorrow_charge_slots" in r else True,
            (f"tomorrow buying bounded by the solar forecast "
            f"(tomorrow_charge={len(r.get('tomorrow_charge_slots', []))})"),
        ),
    },

    {
        "name": "longevity_cycle_cost",
        "desc": "both/longevity: 0.05 €/kWh wear floor should suppress marginal trades.",
        "config": dict(grid_mode="both", optimization_priority="longevity",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=15.0,
                       consumption_est_kwh=8.0),
        "state": dict(battery_soc_pct=60.0,
                      slot_prices_today=[0.10]*12 + [0.18]*12,  # small spread
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=6, current_minute=0),
        "expect": lambda r, s: (
            True,
            f"longevity: {len(r['sell_slots'])} sells on a small spread (expect few/none)",
        ),
    },

    # ── Consumption variants ────────────────────────────────────────────────
    {
        "name": "cons_low_flat",
        "desc": "from_grid, LOW flat consumption (4 kWh/d): small overnight need → little charging.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=4.0),
        "state": dict(battery_soc_pct=60.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh=pv_bell(8.0), pv_actual_today_kwh=4.0,
                      pv_forecast_today=8.0, pv_forecast_remaining=4.0,
                      current_hour=11, current_minute=0),
        "expect": lambda r, s: (
            (r["overnight_need_kwh"] or 0) < 5.0,
            f"low consumption → small overnight need ({r['overnight_need_kwh']}kWh)",
        ),
    },

    {
        "name": "cons_heavy_flat",
        "desc": "from_grid, HEAVY flat consumption (40 kWh/d): large overnight need → more charging.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=15.0,
                       consumption_est_kwh=40.0),
        "state": dict(battery_soc_pct=40.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh=pv_bell(6.0),
                      consumption_hourly_kwh=heavy_flat_profile(40.0),
                      pv_actual_today_kwh=3.0, pv_forecast_today=6.0,
                      pv_forecast_remaining=3.0, current_hour=2, current_minute=0),
        "expect": lambda r, s: (
            len(r["charge_slots"]) > 0,
            (f"heavy consumption → charges ({len(r['charge_slots'])} slots, "
            f"overnight_need={r['overnight_need_kwh']}kWh)"),
        ),
    },

    {
        "name": "cons_morning_evening_peak",
        "desc": "from_grid, classic household profile (low night, morning + evening peaks). "
                "Evening peak drain should be anticipated by the profile-aware trajectory.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=12.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=6.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=12.0),
        "state": dict(battery_soc_pct=60.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh=pv_bell(10.0),
                      consumption_hourly_kwh=morning_evening_peak_profile(12.0),
                      pv_actual_today_kwh=5.0, pv_forecast_today=10.0,
                      pv_forecast_remaining=5.0, current_hour=14, current_minute=0),
        "expect": lambda r, s: (
            True,
            (f"informational: evening peak — projected_low={r['projected_low_pct']}%, "
            f"overnight_need={r['overnight_need_kwh']}kWh"),
        ),
    },

    # ── PV variants ─────────────────────────────────────────────────────────
    {
        "name": "pv_sunny_fills_battery_no_grid",
        "desc": "from_grid, morning, big PV remaining: solar will fill the battery → "
                "no grid charging needed (solar protection).",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=8.0),
        "state": dict(battery_soc_pct=55.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh=pv_bell(30.0),           # big sunny day
                      pv_actual_today_kwh=2.0, pv_forecast_today=30.0,
                      pv_forecast_remaining=28.0, current_hour=8, current_minute=0),
        "expect": lambda r, s: (
            len(r["charge_slots"]) == 0,
            (f"solar fills battery → no grid charge (got {len(r['charge_slots'])}; "
            f"projected_low={r['projected_low_pct']}%)"),
        ),
    },

    {
        "name": "pv_cloudy_low_confidence_charges_more",
        "desc": "Forecast said sunny but ACTUAL is low → PV confidence drops → must grid-charge "
                "more than the sunny case to stay safe.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=12.0),
        "state": dict(battery_soc_pct=35.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh=pv_bell(30.0),           # forecast: sunny
                      pv_actual_today_kwh=0.5,               # actual: barely producing
                      pv_forecast_today=30.0, pv_forecast_remaining=20.0,
                      current_hour=12, current_minute=0),
        "expect": lambda r, s: (
            len(r["charge_slots"]) > 0,
            f"low PV confidence → charges to cover deficit (got {len(r['charge_slots'])})",
        ),
    },

    {
        "name": "pv_daily_total_only_today",
        "single_day": True,  # explicitly tests the pre-tomorrow (today-only) path
        "desc": "Forecast gives only a DAILY total today (no hourly) → algorithm must SYNTHESIZE "
                "the hourly curve so the SOC accounts for solar (chart shows a yellow hump).",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=8.0),
        "state": dict(battery_soc_pct=50.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh={},                      # NO hourly breakdown
                      pv_actual_today_kwh=1.0, pv_forecast_today=25.0,
                      pv_forecast_remaining=22.0, current_hour=8, current_minute=0),
        "expect": lambda r, s: (
            (r["projected_low_pct"] or 0) >= 40.0,
            (f"synthesized PV keeps SOC up (projected_low={r['projected_low_pct']}%, "
            f"expected >=40 since 25 kWh PV on a 10 kWh battery)"),
        ),
    },

    {
        "name": "pv_no_sun_winter_relies_on_grid",
        "desc": "Zero PV (winter), low SOC: must charge from the cheapest grid slots.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=12.0),
        "state": dict(battery_soc_pct=30.0, slot_prices_today=cheap_night_expensive_day(),
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=3, current_minute=0),
        "expect": lambda r, s: (
            len(r["charge_slots"]) > 0 and all(p <= 0.16 for p in r["charge_prices"]),
            f"no PV → charges cheap grid slots (got {r['charge_prices']})",
        ),
    },

    {
        "name": "pv_surplus_sold_to_grid",
        "desc": "to_grid, big PV fills the battery past reserve → sell the solar surplus at peak.",
        "config": dict(grid_mode="to_grid", optimization_priority="cost",
                       battery_capacity_kwh=15.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=12.0,
                       consumption_est_kwh=6.0),
        "state": dict(battery_soc_pct=70.0, slot_prices_today=cheap_day_expensive_evening(),
                      pv_hourly_kwh=pv_bell(30.0), pv_actual_today_kwh=1.0,
                      pv_forecast_today=30.0, pv_forecast_remaining=28.0,
                      current_hour=7, current_minute=0),
        "expect": lambda r, s: (
            len(r["sell_slots"]) > 0 and all(p >= 0.30 for p in r["sell_prices"]),
            f"sells solar surplus at peak prices (got {r['sell_prices']})",
        ),
    },

    {
        "name": "manual_from_grid_no_charge_above_threshold",
        "desc": "CUSTOMER CASE: price_mode=manual, from_grid. Must charge ONLY below the "
                "threshold — never a buy slot above it (the reported regression). "
                "Shown from start-of-day so the full SOC arc is visible (charge the "
                "cheap morning, ride midday PV, NO charge into the evening peak).",
        "config": dict(grid_mode="from_grid", price_mode="manual",
                       price_threshold_level=5, optimization_priority="self_consumption",
                       battery_capacity_kwh=48.0, battery_discharge_min_pct=10,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=72.0),
        "state": dict(battery_soc_pct=35.0,
                      slot_prices_today=[0.06]*8 + [0.20]*8 + [0.45]*8,  # cheap/mid/peak
                      pv_hourly_kwh=pv_bell(44.0),
                      consumption_hourly_kwh=daytime_ev_profile(),
                      pv_actual_today_kwh=0.0, pv_forecast_today=44.0,
                      pv_forecast_remaining=44.0, current_hour=0, current_minute=0),
        "expect": lambda r, s: (
            all(p < (r["threshold"] or 0) for p in r["charge_prices"]),
            (f"all charge slots below threshold {round(r['threshold'],3) if r['threshold'] else None} "
            f"(charge prices={r['charge_prices']})"),
        ),
    },

    {
        "name": "manual_both_sell_above_charge_below",
        "desc": "price_mode=manual, both: charge below threshold, sell above — and the two never overlap.",
        "config": dict(grid_mode="both", price_mode="manual",
                       price_threshold_level=5, optimization_priority="cost",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=15.0,
                       consumption_est_kwh=8.0),
        "state": dict(battery_soc_pct=60.0,
                      slot_prices_today=[0.05]*8 + [0.20]*8 + [0.40]*8,
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=0, current_minute=0),
        "expect": lambda r, s: (
            (all(p < r["threshold"] for p in r["charge_prices"])
             and all(p > r["threshold"] for p in r["sell_prices"])
             and not (set(r["charge_slots"]) & set(r["sell_slots"]))),
            f"charge<thr {r['charge_prices']}, sell>thr {r['sell_prices']}, no overlap",
        ),
    },

    {
        "name": "arbitrage_delta_gate",
        "desc": "both + arbitrage_price_delta=0.20: must NOT sell when spread < 0.20.",
        "config": dict(grid_mode="both", optimization_priority="cost",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=15.0,
                       consumption_est_kwh=8.0, arbitrage_price_delta=0.20),
        "state": dict(battery_soc_pct=60.0,
                      slot_prices_today=[0.10]*12 + [0.18]*12,  # spread 0.08 < 0.20
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=6, current_minute=0),
        "expect": lambda r, s: (
            len(r["sell_slots"]) == 0,
            f"no sells when spread (0.08) < delta (0.20) — got {len(r['sell_slots'])}",
        ),
    },

    {
        "name": "duck_curve_save_money",
        "desc": "from_grid/cost on a REALISTIC duck-curve tariff (smooth, inverse-solar): "
                "must charge in the cheap midday solar trough / small hours, never the peaks.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=15.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=12.0, reserve_target_pct=60),
        "state": dict(battery_soc_pct=30.0,
                      slot_prices_today=inverse_solar_prices(),
                      pv_hourly_kwh=pv_bell(8.0, sunrise=6, sunset=20),
                      pv_actual_today_kwh=0.0, pv_forecast_today=8.0,
                      pv_forecast_remaining=8.0,
                      current_hour=0, current_minute=0),
        "expect": lambda r, s: (
            (max(r["charge_prices"]) <= 0.20) if r["charge_prices"] else True,
            (f"charges only the cheaper half of the duck curve "
            f"(max charge price={max(r['charge_prices']) if r['charge_prices'] else None})"),
        ),
    },

    {
        "name": "duck_curve_sell_evening_peak",
        "desc": "to_grid/cost on a REALISTIC duck-curve tariff, full battery midday: "
                "must sell into the EVENING PEAK (highest part of the curve), not a mid slot.",
        "config": dict(grid_mode="to_grid", optimization_priority="cost",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=10.0, inverter_max_power_kw=15.0,
                       consumption_est_kwh=6.0),
        "state": dict(battery_soc_pct=95.0,
                      slot_prices_today=inverse_solar_prices(),
                      pv_hourly_kwh=pv_bell(6.0, sunrise=6, sunset=20),
                      pv_actual_today_kwh=3.0, pv_forecast_today=6.0,
                      pv_forecast_remaining=3.0,
                      current_hour=12, current_minute=0),
        "expect": lambda r, s: (
            (min(r["sell_prices"]) >= 0.30) if r["sell_prices"] else False,
            f"sells into the evening peak (sell prices={r['sell_prices']})",
        ),
    },

    {
        "name": "self_suff_big_pv_tomorrow_no_topoff",
        "desc": "CUSTOMER CASE (Sept 2026): 77 kWh battery at 78% SOC, 11:00, dull day "
                "(9.4 kWh PV) but 47 kWh of sun forecast for TOMORROW, and today's "
                "cheapest remaining slot is still 0.30/kWh.  Deficit is 0 — the "
                "battery plus tomorrow's sun already cover everything we will use. "
                "Topping off to 100% here buys ~18 kWh of expensive grid that the "
                "sun is about to deliver free, so it must NOT charge.",
        "single_day": True,      # 11:00 — tomorrow's PRICES aren't published yet
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=76.8, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=38.5),
        "state": dict(battery_soc_pct=78.0,
                      slot_prices_today=inverse_solar_prices(
                          low=0.30, mid=0.40, peak=0.65, sunrise=6, sunset=20),
                      pv_hourly_kwh=pv_bell(9.4, sunrise=7, sunset=19),
                      consumption_hourly_kwh=low_night_daytime_profile(38.5),
                      pv_actual_today_kwh=0.3, pv_forecast_today=9.4,
                      pv_forecast_remaining=6.8, pv_forecast_tomorrow=47.0,
                      current_hour=11, current_minute=0),
        "expect": lambda r, s: (
            len(r["charge_slots"]) == 0,
            (f"no expensive top-off when 47 kWh of sun is forecast for tomorrow "
            f"(got {len(r['charge_slots'])} slots: {r['charge_prices']})"),
        ),
    },

    {
        "name": "ivgm_eight_1phase_save_money",
        "desc": "IVGM-8K (1-phase hybrid, 8 kW, 2 MPPT, ONE battery): small LV pack on a "
                "duck-curve tariff.  The EMS is model-independent — this pins that an 8 kW "
                "inverter with a 10 kWh battery still charges only the cheap midday trough "
                "and never the evening peak.  Power is capped at the inverter's 8 kW, which "
                "is the IVGM's rating (INVERTER_MAX_POWER_KW).",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=8.0,
                       consumption_est_kwh=14.0),
        "state": dict(battery_soc_pct=35.0,
                      slot_prices_today=inverse_solar_prices(),
                      pv_hourly_kwh=pv_bell(12.0, sunrise=7, sunset=19),
                      consumption_hourly_kwh=morning_evening_peak_profile(14.0),
                      pv_actual_today_kwh=0.0, pv_forecast_today=12.0,
                      pv_forecast_remaining=12.0,
                      current_hour=0, current_minute=0),
        "expect": lambda r, s: (
            (max(r["charge_prices"]) <= 0.20) if r["charge_prices"] else True,
            (f"8 kW / 1 battery: charges only the cheap half of the duck curve "
             f"(max charge price={max(r['charge_prices']) if r['charge_prices'] else None})"),
        ),
    },

    {
        "name": "ivgm_twenty_3phase_two_batteries",
        "desc": "IVGM-20K (3-phase, 20 kW, 4 MPPT, TWO batteries): the larger family member. "
                "Bigger pack + bigger inverter must NOT mean more slots — the power-aware "
                "selector should cover the deficit from FEWER, cheaper slots because each "
                "slot delivers more energy.  Pins that scaling the hardware doesn't scale "
                "the grid spend.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=40.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=15.0, inverter_max_power_kw=20.0,
                       consumption_est_kwh=40.0),
        "state": dict(battery_soc_pct=30.0,
                      slot_prices_today=inverse_solar_prices(),
                      pv_hourly_kwh=pv_bell(30.0, sunrise=6, sunset=20),
                      consumption_hourly_kwh=heavy_flat_profile(40.0),
                      pv_actual_today_kwh=0.0, pv_forecast_today=30.0,
                      pv_forecast_remaining=30.0,
                      current_hour=0, current_minute=0),
        "expect": lambda r, s: (
            (max(r["charge_prices"]) <= 0.20) if r["charge_prices"] else True,
            (f"20 kW / 2 batteries: still only cheap slots "
             f"(slots={len(r['charge_slots'])}, "
             f"max={max(r['charge_prices']) if r['charge_prices'] else None})"),
        ),
    },

    {
        "name": "ivgm_eight_sell_unproven_stays_from_grid",
        "desc": "IVGM SAFETY PIN: selling is UNPROVEN on this family — the IVGM protocol "
                "does not define econ_rule_N_sell_enable, and those addresses are grid "
                "under-frequency protection parameters there (docs/IVGM_SUPPORT_GAPS.md #2). "
                "Until that is resolved the recommended configuration is from_grid only. "
                "This scenario documents that a from_grid IVGM NEVER schedules a discharge, "
                "even with a fat evening peak that would tempt a trader.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=8.0,
                       consumption_est_kwh=12.0),
        "state": dict(battery_soc_pct=95.0,      # full battery + high peak = maximum temptation
                      slot_prices_today=inverse_solar_prices(low=0.05, mid=0.20, peak=0.70),
                      pv_hourly_kwh=pv_bell(15.0, sunrise=7, sunset=19),
                      pv_actual_today_kwh=1.0, pv_forecast_today=15.0,
                      pv_forecast_remaining=14.0,
                      current_hour=8, current_minute=0),
        "expect": lambda r, s: (
            len(r["sell_slots"]) == 0,
            (f"from_grid IVGM never sells — selling is unproven on this family "
             f"(got {len(r['sell_slots'])} sell slots)"),
        ),
    },

    {
        "name": "self_suff_dark_tomorrow_still_tops_off",
        "desc": "MIRROR of self_suff_big_pv_tomorrow_no_topoff — identical inputs except "
                "tomorrow is DARK (4 kWh).  Now there IS a shortfall coming, so the "
                "self-consumption top-off must still buy the cheap end of the curve. "
                "Pins that the horizon cap suppresses only pointless buying, and "
                "hasn't simply disabled the top-off.\n"
                "        Greedy-only assertion: the top-off is a greedy construct.  At 11:00 "
                "tomorrow's PRICES aren't published yet, so the MILP's horizon is today "
                "alone and its terminal reward is capped at the reserve — with SOC above "
                "reserve it has nothing to optimise for and correctly buys nothing.  Both "
                "engines are still required not to touch the expensive slots.",
        "single_day": True,
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=76.8, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=38.5),
        "state": dict(battery_soc_pct=78.0,
                      slot_prices_today=inverse_solar_prices(
                          low=0.30, mid=0.40, peak=0.65, sunrise=6, sunset=20),
                      pv_hourly_kwh=pv_bell(9.4, sunrise=7, sunset=19),
                      consumption_hourly_kwh=low_night_daytime_profile(38.5),
                      pv_actual_today_kwh=0.3, pv_forecast_today=9.4,
                      pv_forecast_remaining=6.8, pv_forecast_tomorrow=4.0,
                      current_hour=11, current_minute=0),
        "expect": lambda r, s: (
            (max(r["charge_prices"]) <= 0.34 + 1e-6) if r["charge_prices"]
            else r["engine"] != "greedy",
            (f"tops off from the cheap end when tomorrow is dark "
            f"(engine={r['engine']}, slots={len(r['charge_slots'])}, "
            f"prices={r['charge_prices']})"),
        ),
    },

    {
        "name": "self_suff_dull_tomorrow_battery_covers_it",
        "desc": "CUSTOMER CASE (Oct 2026): 76 kWh pack at 79% at 14:00, 11.6 kWh of sun "
                "left today and only 12 kWh tomorrow.  The card read 'Charging 20 slots "
                "(up to 0.359) to cover 0.0 kWh deficit' plus 28 slots tomorrow.  Two "
                "faults: tomorrow's need used the flat daily average AND counted "
                "tomorrow evening twice (18.7 kWh where the balance says ~0), and the "
                "plan ran at the 1 kW current-protection throttle, so it needed 8x the "
                "slots.  Midnight ~80% minus ~31 kWh of use plus 12 kWh of sun still "
                "leaves more than the next night needs - nothing should be bought.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=75.9, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=38.5),
        "state": dict(battery_soc_pct=79.0,
                      slot_prices_today=list(_DULL_TOMORROW_TODAY),
                      slot_prices_tomorrow=list(_DULL_TOMORROW_TOMORROW),
                      pv_hourly_kwh=pv_bell(30.1, sunrise=8, sunset=19),
                      consumption_hourly_kwh=low_night_daytime_profile(30.8),
                      pv_actual_today_kwh=14.1, pv_forecast_today=30.1,
                      pv_forecast_remaining=11.6, pv_forecast_tomorrow=12.1,
                      current_hour=14, current_minute=5),
        "expect": lambda r, s: (
            not r["charge_slots"] and not r["tomorrow_charge_slots"],
            (f"buys nothing: the battery plus tomorrow's sun cover the next night "
             f"(today={r['charge_slots']}, tomorrow={r['tomorrow_charge_slots']})"),
        ),
    },

    {
        "name": "self_suff_dull_tomorrow_low_battery_buys_cheap",
        "desc": "MIRROR of self_suff_dull_tomorrow_battery_covers_it at 30% SOC: now the "
                "battery cannot carry tomorrow, so it must still buy - from the cheap "
                "end (today's afternoon dip, tomorrow's midday), never the 0.33+ "
                "evening or the 0.30 night.  Pins that fixing the overstated need has "
                "not switched the two-day buying off.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=75.9, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=38.5),
        "state": dict(battery_soc_pct=30.0,
                      slot_prices_today=list(_DULL_TOMORROW_TODAY),
                      slot_prices_tomorrow=list(_DULL_TOMORROW_TOMORROW),
                      pv_hourly_kwh=pv_bell(30.1, sunrise=8, sunset=19),
                      consumption_hourly_kwh=low_night_daytime_profile(30.8),
                      pv_actual_today_kwh=14.1, pv_forecast_today=30.1,
                      pv_forecast_remaining=11.6, pv_forecast_tomorrow=12.1,
                      current_hour=14, current_minute=5),
        "expect": lambda r, s: (
            bool(r["charge_slots"] or r["tomorrow_charge_slots"])
            and all(p <= 0.31 + 1e-9 for p in r["charge_prices"])
            and all(s["state"]["slot_prices_tomorrow"][i] <= 0.28 + 1e-9
                    for i in r["tomorrow_charge_slots"]),
            (f"buys only the cheap end (today={r['charge_prices']}, "
             f"tomorrow slots={r['tomorrow_charge_slots']})"),
        ),
    },

    {
        "name": "self_suff_ev_sunny_reserve_met",
        "desc": "CUSTOMER CASE: sunny day, 72 kWh pack at 83%, reserve MET so the battery "
                "buys nothing - yet the 3.7 kW EV charger is switched on at 16:00 on the "
                "evening ramp (0.295/kWh). Watch the cyan strip and the dashed '+ flex "
                "load' line: it sits far above the yellow PV fill, so the 'solar charging' "
                "is mostly grid import at the second-dearest price of the day.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=72.2, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=38.5,
                       flexible_loads=[ev_charger(kw=3.7, amps=16)],
                       ev_charge_strategy="smart"),
        "state": dict(battery_soc_pct=83.0,
                      slot_prices_today=card_duck_curve(),
                      pv_hourly_kwh=pv_bell(25.0),
                      consumption_hourly_kwh=low_night_daytime_profile(38.5),
                      pv_actual_today_kwh=18.9, pv_forecast_today=25.0,
                      pv_forecast_remaining=4.3, pv_forecast_tomorrow=14.9,
                      current_hour=16, current_minute=0),
        # The BATTERY half is correct and must stay correct: at 83% with the
        # reserve met there is nothing worth buying, and every remaining slot is
        # dearer than the trough that has already passed.  Asserting THAT (rather
        # than the load behaviour) keeps this scenario honest - it must never go
        # green BECAUSE the flex-load overlay is wrong, which is the trap
        # test_ivgm_power_registers_are_internally_consistent fell into.
        # The message prints how much of the charger's draw the sun does not
        # cover, so every run reports the number while the build stays green.
        "expect": lambda r, s: (
            len(r["charge_slots"]) == 0 and _uncovered_kwh(r, s) < 0.5,
            "battery correctly buys nothing (reserve met); EV charger scheduled at "
            f"{sorted(r['load_slots'].get(0, {})) or 'no slots'}"
            + (f" - {_uncovered_kwh(r, s):.1f} kWh of its draw NOT covered by sun"
               if r["load_slots"] else ""),
        ),
    },

    {
        "name": "ev_issue218_october_sun_hourly",
        "desc": "ISSUE #218: October self-sufficiency, 60 kWh at 70% at 07:00, 8 kW, "
                "16 A one-phase charger with steps 6/10/13/16, an evening-heavy house "
                "and an hourly forecast of 16 kWh between 08:06 and 18:45.  The old "
                "overlay switched the EV on from 07-08 h to 18-19 h at 16 A against the "
                "flat average (35% of its energy from the battery).  It must now run "
                "only where the sun covers it, at the step that fits.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=60.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=29.5,
                       flexible_loads=[ev_charger(kw=3.7, amps=16)],
                       ev_charge_strategy="smart"),
        "state": dict(battery_soc_pct=70.0, slot_prices_today=_OCT_PRICES,
                      pv_hourly_kwh=pv_bell(16.0, sunrise=8, sunset=18),
                      consumption_hourly_kwh=_issue218_profile(),
                      pv_actual_today_kwh=0.0, pv_forecast_today=16.0,
                      pv_forecast_remaining=16.0, pv_forecast_tomorrow=12.0,
                      current_hour=7, current_minute=0, **_OCT_SUN),
        "expect": lambda r, s: _ev_solar_only_in_fitting_slots(r, s, (8, 19)),
    },

    {
        "name": "ev_issue218_october_sun_synthetic",
        "desc": "ISSUE #218 with the forecast entity giving only a DAILY total (as "
                "Open-Meteo did before wh_period was parsed): the synthetic curve must "
                "follow the real sunrise/sunset, so no solar EV slot before 08:00 or "
                "after 18:45, and none the sun does not cover.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=60.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=29.5,
                       flexible_loads=[ev_charger(kw=3.7, amps=16)],
                       ev_charge_strategy="solar_only"),
        "state": dict(battery_soc_pct=70.0, slot_prices_today=_OCT_PRICES,
                      pv_hourly_kwh={}, consumption_hourly_kwh=_issue218_profile(),
                      pv_actual_today_kwh=0.0, pv_forecast_today=20.0,
                      pv_forecast_remaining=20.0, pv_forecast_tomorrow=12.0,
                      current_hour=7, current_minute=0, **_OCT_SUN),
        "expect": lambda r, s: _ev_solar_only_in_fitting_slots(r, s, (8, 19)),
    },

    {
        "name": "ev_issue218_dark_day_follows_battery",
        "desc": "MIRROR: a dark October day at 30% - the battery buys in the cheap night, "
                "and the smart EV follows it into those slots (grid feeds both, at the "
                "cheapest prices) while no 'solar' slot is invented for 2 kWh of sun.",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=60.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=29.5,
                       flexible_loads=[ev_charger(kw=3.7, amps=16)],
                       ev_charge_strategy="smart"),
        "state": dict(battery_soc_pct=30.0, slot_prices_today=_OCT_PRICES,
                      pv_hourly_kwh=pv_bell(2.0, sunrise=8, sunset=18),
                      consumption_hourly_kwh=_issue218_profile(),
                      pv_actual_today_kwh=0.0, pv_forecast_today=2.0,
                      pv_forecast_remaining=2.0, pv_forecast_tomorrow=3.0,
                      current_hour=0, current_minute=0, **_OCT_SUN),
        "expect": lambda r, s: (
            bool(r["charge_slots"])
            and set((r.get("load_slots") or {}).get(0, {})) <= set(r["charge_slots"]),
            (f"battery charges {r['charge_slots']}; EV in "
             f"{sorted((r.get('load_slots') or {}).get(0, {}))} (must be a subset)"),
        ),
    },

    {
        "name": "self_suff_81pct_night_tomorrow_cheaper",
        "desc": "CUSTOMER CARD (19 Oct 2026, 21:45): 74 kWh at 81 %, Self-Sufficiency, "
                "8 kW, tonight 0.33-0.36, tomorrow cheaper at midday and 24.5 kWh of sun. "
                "The card showed 7 slots bought tonight at up to 0.358 and 36 tomorrow, and "
                "the SOC line diving at 04:00 (that was a polluted consumption profile - "
                "Known Issue 8l).  On the real profile: nothing tonight; tomorrow at most "
                "an hour at the cheapest moment, topping up Self-Sufficiency's 25 % extra "
                "for the night after it (all three engines agree on that).",
        "config": dict(grid_mode="from_grid", optimization_priority="self_consumption",
                       battery_capacity_kwh=74.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=38.5),
        "state": dict(battery_soc_pct=81.0,
                      slot_prices_today=[0.30] * 28 + [0.33] * 40 + [0.36] * 16 + [0.339] * 12,
                      slot_prices_tomorrow=([0.33] * 24 + [0.30] * 16 + [0.27] * 24
                                            + [0.40] * 20 + [0.36] * 12),
                      pv_hourly_kwh=pv_bell(30.7, sunrise=8, sunset=18),
                      pv_hourly_kwh_tomorrow=pv_bell(24.5, sunrise=8, sunset=18),
                      consumption_hourly_kwh={h: v for h, v in enumerate(
                          [1.6] * 7 + [2.5] * 10 + [2.0] * 7)},
                      pv_actual_today_kwh=10.8, pv_forecast_today=30.7,
                      pv_forecast_remaining=0.0, pv_forecast_tomorrow=24.5,
                      current_hour=21, current_minute=45, sunrise_hour=8.0, sunset_hour=18.0),
        "expect": lambda r, s: (
            not r["charge_slots"]
            and len(r.get("tomorrow_charge_slots", [])) <= 4
            and all(s["state"]["slot_prices_tomorrow"][i] <= 0.27
                    for i in r.get("tomorrow_charge_slots", [])),
            (f"nothing tonight at 81 % (got {r['charge_slots']}); tomorrow at most the "
             f"cheapest moment (got {r.get('tomorrow_charge_slots', [])})"),
        ),
    },

    {
        "name": "ev_min_soc_all_day_waits_for_battery",
        "desc": "MAINTAINER CARD (22 Dec 2026, 23:30): 60 kWh at 55 %, Min SOC 35 %, Save "
                "Money, 3.7 kWh of sun tomorrow.  The battery rides at Min SOC from 07:00 "
                "to 21:00 (0.31-0.36, storing does not pay) and charges in the 0.19-0.29 "
                "evening.  The smart EV used to run from 13:30 as well, because one battery "
                "slot at 0.31 made every slot at Min SOC up to 0.31 count as cheap.  Home "
                "battery first: the car runs only where the battery charges.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=59.88, battery_discharge_min_pct=35,
                       battery_charge_max_pct=100, efficiency=0.95,
                       safe_power_kw=8.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=37.2,
                       flexible_loads=[ev_charger(kw=3.7, amps=16)],
                       ev_charge_strategy="smart"),
        "state": dict(battery_soc_pct=55.0,
                      slot_prices_today=[0.33] * 94 + [0.336, 0.33],
                      slot_prices_tomorrow=[
                          0.372, 0.352, 0.356, 0.352, 0.352, 0.348, 0.348, 0.344, 0.348, 0.344, 0.344, 0.336,
                          0.332, 0.328, 0.324, 0.324, 0.32, 0.32, 0.32, 0.32, 0.324, 0.32, 0.32, 0.324,
                          0.328, 0.34, 0.348, 0.352, 0.348, 0.352, 0.352, 0.356, 0.352, 0.352, 0.36, 0.352,
                          0.352, 0.352, 0.352, 0.356, 0.352, 0.352, 0.348, 0.336, 0.344, 0.34, 0.332, 0.328,
                          0.332, 0.328, 0.324, 0.316, 0.32, 0.312, 0.312, 0.304, 0.312, 0.312, 0.312, 0.308,
                          0.312, 0.312, 0.312, 0.312, 0.312, 0.32, 0.324, 0.332, 0.316, 0.328, 0.332, 0.336,
                          0.332, 0.332, 0.328, 0.324, 0.328, 0.324, 0.316, 0.312, 0.308, 0.3, 0.288, 0.28,
                          0.292, 0.276, 0.263, 0.239, 0.263, 0.247, 0.247, 0.227, 0.219, 0.211, 0.203, 0.193,
                      ],
                      pv_hourly_kwh=pv_bell(3.7, sunrise=8, sunset=17),
                      pv_hourly_kwh_tomorrow=pv_bell(3.7, sunrise=8, sunset=17),
                      consumption_hourly_kwh=dict.fromkeys(range(24), 1.55),
                      pv_actual_today_kwh=3.9, pv_forecast_today=3.7,
                      pv_forecast_remaining=0.0, pv_forecast_tomorrow=3.7,
                      price_reference_eur_kwh=0.34,
                      current_hour=23, current_minute=30, sunrise_hour=8.0, sunset_hour=17.0),
        "expect": lambda r, s: (
            bool(r.get("tomorrow_charge_slots"))
            and set((r.get("tomorrow_load_slots") or {}).get(0, {}))
            == set(r["tomorrow_charge_slots"]),
            (f"battery charges tomorrow in {r.get('tomorrow_charge_slots')}; EV in "
             f"{sorted((r.get('tomorrow_load_slots') or {}).get(0, {}))} (must be the same)"),
        ),
    },

    # ── December 2026 code audit ─────────────────────────────────────────────

    {
        "name": "make_room_flag_no_dear_reshop",
        "desc": "AUDIT: today 0.45, tomorrow 0.10, 30 % SOC.  The selector defers to tomorrow "
                "(nothing today).  With 'discharge to make room for negative prices' ON the "
                "re-shop after validation ran without its price ceiling and bought four "
                "0.45 slots today.  The flag must change nothing here.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=24.0,
                       discharge_to_make_room_for_negative_price=True),
        "state": dict(battery_soc_pct=30.0, slot_prices_today=flat(0.45),
                      slot_prices_tomorrow=flat(0.10),
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      pv_forecast_tomorrow=0.0,
                      current_hour=14, current_minute=0),
        "expect": lambda r, s: (
            not r["charge_slots"] and bool(r["tomorrow_charge_slots"]),
            (f"nothing at 0.45 today (got {r['charge_slots']}), the night at 0.10 instead "
             f"(tomorrow {r['tomorrow_charge_slots']})"),
        ),
    },

    {
        "name": "two_charge_windows_small_battery",
        "desc": "AUDIT: 10 kWh battery at its 20 % floor, 30 kWh/day, no sun.  Night 0.05, "
                "morning 0.40, midday 0.04, evening 0.45.  The MILP charges in BOTH cheap "
                "windows (the house empties the battery in between); its slot extraction "
                "capped the day at one battery of room and kept only the midday.  Greedy "
                "plans one fill (its deficit model) — it must only stay out of dear slots.",
        "single_day": True,
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=30.0),
        "state": dict(battery_soc_pct=20.0,
                      slot_prices_today=[0.25] * 2 + [0.05] * 3 + [0.25] + [0.40] * 5
                      + [0.04] * 4 + [0.25] * 2 + [0.45] * 5 + [0.25] * 2,
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=0, current_minute=0),
        "expect": lambda r, s: (
            bool(r["charge_prices"]) and max(r["charge_prices"]) <= 0.05 + 1e-6
            and (r["engine"] != "milp"
                 or (any(2 <= i < 5 for i in r["charge_slots"])
                     and any(11 <= i < 15 for i in r["charge_slots"]))),
            (f"cheap slots only, and the MILP in the night AND the midday window "
             f"(engine={r['engine']}, slots={r['charge_slots']})"),
        ),
    },

    {
        "name": "reserve_above_max_soc_buys_nothing",
        "desc": "AUDIT: reserve target 90 % with Max SOC 80 %, battery AT 80 %.  Charging stops "
                "at Max SOC, so the reserve cannot be bought — yet greedy booked a charge slot "
                "in every plan (and a flexible load with it).  Nothing may be bought today.",
        "single_day": True,
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=80, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=6.0, reserve_target_pct=90),
        "state": dict(battery_soc_pct=80.0, slot_prices_today=flat(0.30),
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=12, current_minute=0),
        "expect": lambda r, s: (
            not r["charge_slots"] and r["reserve_pct"] == 90.0,
            (f"no charge at Max SOC (got {r['charge_slots']}); the reserve shown stays "
             f"the user's 90 % (got {r['reserve_pct']})"),
        ),
    },

    {
        "name": "to_grid_negative_prices_never_charge",
        "desc": "AUDIT: sell-only mode with 'charge to full on negative prices' ON.  The MILP "
                "marked every negative-price slot 'charge' after the solve, although to_grid "
                "may not buy.  No charge slot, today or tomorrow, in either engine.",
        "config": dict(grid_mode="to_grid", optimization_priority="cost",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=10.0,
                       charge_to_full_on_negative_price=True),
        "state": dict(battery_soc_pct=90.0,
                      slot_prices_today=[0.30] * 10 + [-0.05] * 4 + [0.30] * 10,
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=6, current_minute=0),
        "expect": lambda r, s: (
            not r["charge_slots"] and not r["tomorrow_charge_slots"],
            (f"sell-only never charges (today {r['charge_slots']}, "
             f"tomorrow {r['tomorrow_charge_slots']})"),
        ),
    },

    {
        "name": "full_battery_negative_tomorrow_no_phantom_charge",
        "desc": "AUDIT: full battery, a small house (2.4 kWh/day), three negative-price hours "
                "tomorrow, 'charge to full' OFF.  The MILP could buy energy and throw it away, "
                "which pays at a negative price: 12:00-15:00 all came out as 'charge' with the "
                "battery full after the first.  Only the hour that refills it may charge.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=10.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=2.4),
        "state": dict(battery_soc_pct=100.0, slot_prices_today=flat(0.20),
                      slot_prices_tomorrow=[0.20] * 12 + [-0.05] * 3 + [0.20] * 9,
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      pv_forecast_tomorrow=0.0,
                      current_hour=18, current_minute=0),
        "expect": lambda r, s: (
            not r["charge_slots"] and not {13, 14} & set(r["tomorrow_charge_slots"]),
            (f"no charge into a full battery (today {r['charge_slots']}, "
             f"tomorrow {r['tomorrow_charge_slots']})"),
        ),
    },

    {
        "name": "battery_above_max_soc_not_recharged",
        "desc": "AUDIT: the sun left the battery at 100 % with Max SOC (the grid-charge "
                "ceiling) at 80 %.  The MILP cut the battery to 80 % in its first slot — the "
                "energy gone from the plan — and bought it back at 02:00, the cheapest slot, "
                "with the battery really at 85 %.  Nothing is bought above Max SOC.",
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=20.0, battery_discharge_min_pct=20,
                       battery_charge_max_pct=80, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=24.0),
        "state": dict(battery_soc_pct=100.0, slot_prices_today=flat(0.30),
                      slot_prices_tomorrow=[0.30] * 2 + [0.10] + [0.30] * 21,
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      pv_forecast_tomorrow=0.0,
                      current_hour=23, current_minute=0),
        "expect": lambda r, s: (
            not r["charge_slots"] and all(
                r["tomorrow_trajectory"][i] <= 80.05 for i in r["tomorrow_charge_slots"]),
            (f"no charge while above Max SOC (today {r['charge_slots']}, tomorrow "
             f"{r['tomorrow_charge_slots']}, SOC there "
             f"{[r['tomorrow_trajectory'][i] for i in r['tomorrow_charge_slots']]})"),
        ),
    },

    {
        "name": "battery_below_min_soc_line_stays_put",
        "desc": "AUDIT: 60 kWh at 20 % with Min SOC 35 %, cheap slots only from 20:00.  No "
                "forced charge (maintainer decision) — and the SOC line must show that: it "
                "was drawn jumping from 20 % to 35 % in the first slot with nothing charging.  "
                "It may rise only in a charge slot.",
        "single_day": True,
        "config": dict(grid_mode="from_grid", optimization_priority="cost",
                       battery_capacity_kwh=60.0, battery_discharge_min_pct=35,
                       battery_charge_max_pct=100, efficiency=0.90,
                       safe_power_kw=5.0, inverter_max_power_kw=10.0,
                       consumption_est_kwh=12.0),
        "state": dict(battery_soc_pct=20.0,
                      slot_prices_today=[0.30] * 20 + [0.10] * 4,
                      pv_hourly_kwh={}, pv_actual_today_kwh=0.0,
                      pv_forecast_today=0.0, pv_forecast_remaining=0.0,
                      current_hour=8, current_minute=0),
        "expect": lambda r, s: (
            all(r["trajectory"][i + 1] <= r["trajectory"][i] + 1e-9
                for i in range(8, 23) if i not in r["charge_slots"]),
            (f"the line rises only in charge slots {r['charge_slots']} "
             f"(from 08:00: {r['trajectory'][8:]})"),
        ),
    },

]


# ── Two-day horizon by default ───────────────────────────────────────────────
# The scheduler's real horizon is today's remaining slots PLUS all of tomorrow,
# so — unless a scenario opts out — give it a realistic "tomorrow" and let the
# simulator render the full 48h view (today | tomorrow) the algorithm plans over.
# Tomorrow mirrors today's price shape and PV (a "typical similar day"); this was
# verified not to change any scenario's asserted outcome.  Exemptions:
#   • `price_mode == "manual"` — the manual lane is a threshold rule, today-only.
#   • `"single_day": True` — scenarios that specifically test the pre-tomorrow
#     (no next-day prices) path, e.g. `pv_daily_total_only_today`.
#   • scenarios that already define their own `slot_prices_tomorrow`.
def _add_default_tomorrow(scn: dict) -> None:
    st = scn["state"]
    if (scn.get("single_day")
            or scn["config"].get("price_mode") == "manual"
            or st.get("slot_prices_tomorrow")):
        return
    st["slot_prices_tomorrow"] = list(st["slot_prices_today"])
    if "pv_forecast_tomorrow" not in st:
        total = st.get("pv_forecast_today")
        if total is None and st.get("pv_hourly_kwh"):
            total = round(sum(st["pv_hourly_kwh"].values()), 1)
        st["pv_forecast_tomorrow"] = total or 0.0


for _scn in SCENARIOS:
    _add_default_tomorrow(_scn)
