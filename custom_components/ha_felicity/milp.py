"""Mixed-integer linear programming (MILP) scheduler for the EMS.

This is an *optional* alternative to the greedy scheduler in ``ems.py``.
It models the full remaining-today (+ tomorrow, when prices are known)
horizon as a single optimisation problem and lets a solver find the
cost-optimal charge/discharge plan, rather than the greedy
cheapest-first heuristic.

Why MILP
--------
The greedy scheduler picks charge and sell slots in separate passes.
That works in isolation but produces subtle bugs at the seams between
features — e.g. allocating all charge slots to a cheaper tomorrow while
today's expensive sell slots starve for energy.  A solver treats
"charge at slot A to sell at slot B" as a *single* joint decision, so
those cross-slot/cross-day interactions can't fall through the cracks.

Design
------
* Pure module: reads ``EMSConfig`` / ``EMSState`` by attribute, takes
  precomputed values (reserve target, PV confidence) as arguments.  No
  import of ``ems.py`` — keeps the dependency graph clean and the
  fallback bullet-proof.
* ``pulp`` is imported lazily inside :func:`solve_schedule`.  If it is
  not installed, or the solver fails / times out / is infeasible, the
  function returns ``None`` and the caller falls back to the greedy
  scheduler.
* Charge and discharge are **binary per-slot** decisions at full safe
  power — matching how the coordinator actually drives the inverter
  (a slot is charge / discharge / idle, never a partial power level).
  The SOC-bound constraints then prevent overflow and phantom charging
  for free.

The MILP produces both today's and tomorrow's ``scheduled_slots``
from the unified 2-day horizon.  The SOC trajectory and flexible-load
overlays are still computed by the existing ``ems.py`` machinery.
"""

from __future__ import annotations

import errno
import logging
from typing import Any

_LOGGER = logging.getLogger(__name__)

# Solver wall-clock cap (seconds).  A 192-slot binary model solves in
# well under this; the limit only guards against pathological inputs.
_SOLVE_TIME_LIMIT = 10

# Permanent MILP disable flag (process-lifetime).  When the CBC solver
# binary is missing or otherwise unrunnable, the failure is structural —
# it will recur on every 10s tick and never recover within this process.
# Retrying logs a full traceback ~8600×/day and wastes CPU building the
# model each time.  Once we detect an unrecoverable solver failure we set
# this flag so solve_schedule() short-circuits to greedy immediately.  It
# resets to False only on a fresh process start (HA restart / reload), so
# a genuine fix (installing CBC) is re-checked on the next boot — exactly
# the "only re-check on next boot" behaviour we want.
_MILP_DISABLED = False
_MILP_DISABLED_REASON = ""

# Last observed solver state, for user-facing diagnosis.  "Why is my card
# showing Greedy (fallback)?" used to be answerable ONLY from a single WARNING
# in the HA log — which has usually rotated away by the time anyone asks.  These
# are surfaced as the `milp_status` attribute on `schedule_status` (and in the
# EMS card's engine chip), so the reason is visible in the UI.
_MILP_SOLVER_NAME = ""      # solver actually used, e.g. "PULP_CBC_CMD"
_MILP_LAST_ERROR = ""       # most recent non-fatal failure (infeasible, timeout…)
_MILP_SOLVERS_TRIED: list[str] = []   # probe results from the last _pick_solver
# Solvers that passed .available() but whose program would not start (name →
# why).  pulp's bundled CBC is a glibc binary: inside Home Assistant OS's
# Alpine (musl) container the file exists and is executable, so .available()
# says yes, and starting it fails with "No such file or directory" (the
# missing glibc loader).  Such a solver is skipped from then on, and the next
# one (HiGHS, which runs in-process) is tried — it used to switch MILP off for
# the whole session even with a working solver installed.
_BROKEN_SOLVERS: dict[str, str] = {}
# What "the program will not start" looks like: not there (also a missing
# loader), not executable, or built for another machine.
_WILL_NOT_START_ERRNOS = (errno.ENOENT, errno.EACCES, errno.ENOEXEC)


def milp_status() -> dict[str, Any]:
    """Report why MILP is or isn't running, for the UI and diagnostics.

    Returns a dict with:
      ``state``   — "active" | "disabled" | "degraded" | "unknown"
      ``reason``  — human-readable explanation ("" when healthy)
      ``solver``  — the solver in use, when one was found
      ``tried``   — solver names probed and rejected (helps spot a missing CBC)
    """
    if _MILP_DISABLED:
        state, reason = "disabled", _MILP_DISABLED_REASON
    elif _MILP_LAST_ERROR:
        state, reason = "degraded", _MILP_LAST_ERROR
    elif _MILP_SOLVER_NAME:
        state, reason = "active", ""
    else:
        state, reason = "unknown", "MILP has not run yet"
    return {
        "state": state,
        "reason": reason,
        "solver": _MILP_SOLVER_NAME,
        "tried": list(_MILP_SOLVERS_TRIED),
    }


def _pick_solver(pulp):
    """Return an available CBC-class LP solver, or None.

    pulp ships a prebuilt CBC binary, but it is not published for every
    platform/interpreter — on brand-new Python versions or uncommon CPU arches
    the path simply doesn't exist (real customer on Python 3.14:
    ``.../pulp/apis/../solverdir/cbc/linux/i64/cbc`` → FileNotFoundError).
    Rather than hard-disable MILP the moment the bundled binary is missing, try
    in order:

      1. ``PULP_CBC_CMD`` — pulp's bundled CBC (the common case).
      2. ``COIN_CMD`` — a SYSTEM-installed CBC (e.g. ``apt install coinor-cbc``,
         or ``pip install pulp[cbc]``), which pulp's own deprecation notice now
         recommends over the bundled path.
      3. anything ``pulp.listSolvers(onlyAvailable=True)`` reports.

    ``.available()`` only checks that the binary exists / is on PATH (it does
    not solve), so this probe is cheap and side-effect-free.  Returns the first
    solver that is actually runnable, so MILP works wherever ANY solver exists
    instead of giving up on the bundled-binary gap.
    """
    global _MILP_SOLVER_NAME, _MILP_SOLVERS_TRIED

    tried: list[str] = []

    def _try(name: str, **kw):
        if name in _BROKEN_SOLVERS:
            tried.append(f"{name}(broken: {_BROKEN_SOLVERS[name]})")
            return None
        cls = getattr(pulp, name, None)
        if cls is None:
            # Not even present in this pulp build.  PULP_CBC_CMD is deprecated
            # and slated for REMOVAL in PuLP 4.0, so this branch is how a future
            # pulp upgrade would look — record it rather than failing silently.
            tried.append(f"{name}(absent)")
            return None
        try:
            solver = cls(msg=0, **kw)
            if solver.available():
                return solver
            tried.append(f"{name}(not available)")
        except Exception as err:  # pragma: no cover - defensive: probe never solves
            tried.append(f"{name}({type(err).__name__})")
            return None
        return None

    # Explicit order: pulp's bundled CBC, a system CBC (apt coinor-cbc or
    # `pip install pulp[cbc]`, which pulp's own deprecation notice recommends),
    # then HiGHS (`pip install pulp[highs]` — a pure pip wheel, so it is the
    # easiest solver to add inside an HA container).
    for name in ("PULP_CBC_CMD", "COIN_CMD", "HiGHS", "HiGHS_CMD"):
        solver = _try(name, timeLimit=_SOLVE_TIME_LIMIT)
        if solver is not None:
            _MILP_SOLVER_NAME = name
            _MILP_SOLVERS_TRIED = tried
            return solver

    try:
        available = list(pulp.listSolvers(onlyAvailable=True) or [])
    except Exception:  # pragma: no cover - defensive
        available = []
    for name in available:
        if any(t.startswith(f"{name}(") for t in tried):
            continue
        # Keep the wall-clock cap on fallback solvers too — without it a slow
        # or pathological solver blocks the executor thread indefinitely.
        solver = _try(name, timeLimit=_SOLVE_TIME_LIMIT) or _try(name)
        if solver is not None:
            _LOGGER.info("MILP using fallback LP solver: %s", name)
            _MILP_SOLVER_NAME = name
            _MILP_SOLVERS_TRIED = tried
            return solver

    _MILP_SOLVERS_TRIED = tried
    _LOGGER.warning(
        "MILP found no usable LP solver. Probed: %s. Install HiGHS with "
        "`pip install highspy` in the Home Assistant environment (on Home "
        "Assistant OS the integration does this itself while the engine is "
        "MILP), then restart HA.  Greedy runs in the meantime.",
        ", ".join(tried) or "nothing",
    )
    return None


def solve_schedule(
    config: Any,
    state: Any,
    *,
    remaining: list[tuple[int, float]],
    current_kwh: float,
    num_slots: int,
    current_slot: int,
    minutes_per_slot: float,
    reserve_target: float,
    pv_confidence: float,
    store_value: float = 0.0,
    store_cap_kwh: float = 0.0,
    sunrise: tuple[int, int] | None = None,
) -> tuple[dict[int, str], dict[int, str]] | None:
    """Solve the EMS schedule as a MILP.

    Returns ``(today_slots, tomorrow_slots)`` where each is
    ``{slot_index: "charge"|"discharge"}``, or ``None`` if the solver
    is unavailable or fails (caller falls back to greedy).
    """
    global _MILP_DISABLED, _MILP_DISABLED_REASON

    # Short-circuit: a prior unrecoverable failure disabled MILP for the
    # lifetime of this process.  No retry, no traceback spam — greedy runs.
    if _MILP_DISABLED:
        return None

    try:
        import pulp
    except Exception as err:  # pragma: no cover - import guard
        _MILP_DISABLED = True
        _MILP_DISABLED_REASON = f"pulp import failed: {err}"
        _LOGGER.warning(
            "pulp not installed or broken — MILP disabled for this session "
            "(greedy fallback active; re-checked on next restart). "
            "Install with: pip install pulp>=2.7.0  Error: %s", err,
        )
        return None

    try:
        return _solve(
            pulp, config, state,
            remaining=remaining,
            current_kwh=current_kwh,
            num_slots=num_slots,
            current_slot=current_slot,
            minutes_per_slot=minutes_per_slot,
            reserve_target=reserve_target,
            pv_confidence=pv_confidence,
            store_value=store_value,
            store_cap_kwh=store_cap_kwh,
            sunrise=sunrise,
        )
    except FileNotFoundError as err:
        # The CBC solver binary is missing / unrunnable on this platform
        # (common on uncommon CPU arches or new Python versions where the
        # prebuilt binary path doesn't exist).  This is unrecoverable for
        # the process lifetime — disable MILP so we don't rebuild the model
        # and raise the same traceback every 10s (was logged 1100+ times).
        _MILP_DISABLED = True
        _MILP_DISABLED_REASON = f"CBC solver binary unavailable: {err}"
        _LOGGER.warning(
            "MILP CBC solver binary not found — disabling MILP for this "
            "session, using greedy (re-checked on next restart). "
            "The greedy scheduler is fully functional. Error: %s", err,
        )
        return None
    except Exception as err:  # pragma: no cover - solver guard
        global _MILP_LAST_ERROR
        _MILP_LAST_ERROR = f"{type(err).__name__}: {err}"
        _LOGGER.warning("MILP solve failed — falling back to greedy", exc_info=True)
        return None


def _solve(
    pulp,
    config: Any,
    state: Any,
    *,
    remaining: list[tuple[int, float]],
    current_kwh: float,
    num_slots: int,
    current_slot: int,
    minutes_per_slot: float,
    reserve_target: float,
    pv_confidence: float,
    store_value: float = 0.0,
    store_cap_kwh: float = 0.0,
    sunrise: tuple[int, int] | None = None,
) -> dict[int, str] | None:
    global _MILP_LAST_ERROR

    slot_hours = minutes_per_slot / 60.0
    cap = config.battery_capacity_kwh
    eff = config.efficiency
    soc_max = (config.battery_charge_max_pct / 100.0) * cap
    soc_min = (config.battery_discharge_min_pct / 100.0) * cap
    # Max SOC set below Min SOC (the two settings allow it): the battery
    # cannot satisfy both, and the model would have no solution.  Min SOC wins.
    soc_max = max(soc_max, soc_min)
    safe_kwh = config.safe_power_kw * slot_hours  # full-power slot energy

    if cap <= 0 or safe_kwh <= 0 or not remaining:
        return None

    # --- Build the optimisation horizon: today's remaining slots, then
    # all of tomorrow when those prices are known.  Each entry carries
    # the data needed to model one slot's energy balance. ---
    horizon: list[dict[str, Any]] = []

    def _add_day(prices: list[float | None], pv_hourly: dict[int, float],
                 confidence: float, day: str, start_idx: int) -> None:
        for idx in range(start_idx, len(prices)):
            price = prices[idx]
            if price is None:
                continue
            hour = int((idx * minutes_per_slot) / 60) % 24
            pv_kw = pv_hourly.get(hour, 0.0) * confidence  # kW ≈ kWh/h
            pv_slot = pv_kw * slot_hours
            if state.consumption_hourly_kwh and hour in state.consumption_hourly_kwh:
                load = state.consumption_hourly_kwh[hour] * slot_hours
            else:
                load = config.consumption_est_kwh / num_slots
            # Grid-side charge ceiling: inverter headroom after PV.
            grid_kw = min(config.safe_power_kw,
                          max(0.0, config.inverter_max_power_kw - pv_kw))
            horizon.append({
                "day": day,
                "slot": idx,
                "hour": hour,
                "price": price,
                "net": pv_slot - load,          # natural SOC delta
                "charge_cap": grid_kw * slot_hours,  # grid-side kWh if charging
                "discharge_cap": safe_kwh,      # battery-side kWh if discharging
            })

    _add_day(state.slot_prices_today, state.pv_hourly_kwh or {},
             pv_confidence, "today", current_slot)
    if state.slot_prices_tomorrow:
        _add_day(state.slot_prices_tomorrow, state.pv_hourly_kwh_tomorrow or {},
                 1.0, "tomorrow", 0)

    if not horizon:
        return None

    K = len(horizon)
    grid_mode = config.grid_mode
    allow_charge = grid_mode in ("from_grid", "both")
    allow_discharge = grid_mode in ("to_grid", "both")

    # Effective per-kWh cycle wear (longevity priority enforces a floor).
    cycle_cost = config.battery_cycle_cost_eur_kwh
    if config.optimization_priority == "longevity":
        cycle_cost = max(cycle_cost, 0.05)

    # Arbitrage delta (both mode): block trades that can't clear the
    # user's required spread.  Approximated as per-slot price gates
    # against the horizon's cheapest buy / most expensive sell.
    delta = config.arbitrage_price_delta if grid_mode == "both" else 0.0
    prices_h = [h["price"] for h in horizon]
    cheapest = min(prices_h)
    most_exp = max(prices_h)

    prob = pulp.LpProblem("ems_schedule", pulp.LpMinimize)

    # Charge / discharge energy per slot are continuous within the slot's
    # power cap.  The slot is *marked* charge/discharge for execution if the
    # planned energy is meaningful; the inverter then runs at safe power and
    # naturally stops at the SOC floor.  Round-trip efficiency loss makes
    # charging and discharging the same slot never optimal, so no binary
    # "exclusive" variable is needed — this stays a fast, robust LP.
    # At Min SOC the house runs on the GRID, at that slot's price (maintainer,
    # 31 Oct 2026: "if the minimum SOC is reached but the price is high, you
    # do not charge the battery extra — the house runs on grid").  The
    # inverter does exactly that at its own minimum.  Modelled with one binary
    # per hour, z = "the battery is at its floor": then the grid may feed the
    # house (imp[k], up to what the house draws beyond PV, paid at the slot
    # price) and the battery ends the hour at or below Min SOC; without it the
    # battery feeds the house and stays at or above Min SOC.  The
    # binary is what stops the plan "parking" a fuller battery while the grid
    # feeds the house — the inverter's self-use cannot do that.
    #
    # Until Oct 2026 imp[k] was a feasibility slack at 5x the dearest price,
    # i.e. Min SOC was defended at ANY price: a battery reaching it at the
    # 0.30 evening was charged at 0.30 rather than run the house on the grid
    # until the 0.05 night — MILP's own "urgent recovery".
    #
    # A battery ALREADY below Min SOC starts where it is (soc_lo) and stays
    # there with the house on the grid until the plan buys the gap back, in
    # the cheapest slots (the soft reserve below pulls it up).
    soc_lo = max(0.0, min(soc_min, current_kwh))
    # A battery ABOVE Max SOC (the sun charges past the grid-charge ceiling)
    # keeps what it holds - it used to be cut to Max SOC in the first slot,
    # the energy thrown away.  The ceiling starts where the battery is and
    # comes down as the house uses the energy, to Max SOC; until it is there
    # nothing is bought.  (Constants, so no extra binaries.)
    ceiling = max(soc_max, current_kwh)
    soc_hi = ceiling
    c, d, spill, soc, imp, z, zk = {}, {}, {}, {}, {}, {}, {}
    for k, h in enumerate(horizon):
        price = h["price"]
        charge_ub = h["charge_cap"] if allow_charge else 0.0
        if ceiling > soc_max + 1e-6:
            charge_ub = 0.0  # still above Max SOC: no grid charge
        ceiling = max(soc_max, ceiling + min(0.0, h["net"]))
        if delta > 0 and price > most_exp - delta:
            charge_ub = 0.0  # too expensive to be a profitable buy
        discharge_ub = h["discharge_cap"] if allow_discharge else 0.0
        if config.block_export_on_negative_price and price < 0:
            discharge_ub = 0.0
        if delta > 0 and price < cheapest + delta:
            discharge_ub = 0.0  # spread too small to sell

        c[k] = pulp.LpVariable(f"c_{k}", lowBound=0, upBound=charge_ub)
        d[k] = pulp.LpVariable(f"d_{k}", lowBound=0, upBound=discharge_ub)
        # Only solar the house does not use can go unused.  Unbounded, the
        # solver could buy grid energy and throw it away - at a negative price
        # that paid, so a full battery came out as "charge".
        spill[k] = pulp.LpVariable(f"spill_{k}", lowBound=0, upBound=max(0.0, h["net"]))
        soc[k] = pulp.LpVariable(f"soc_{k}", lowBound=soc_lo, upBound=ceiling)
        drain = max(0.0, -h["net"])        # what the house draws beyond PV
        imp[k] = pulp.LpVariable(f"imp_{k}", lowBound=0, upBound=drain)
        # One binary per HOUR (the four quarters of an hour share it): the
        # solve stays well under a second on a small CPU, where one per
        # quarter took seconds.
        zkey = (h["day"], int((h["slot"] * minutes_per_slot) // 60))
        if zkey not in z:
            z[zkey] = pulp.LpVariable(f"floor_{zkey[0]}_{zkey[1]}", cat="Binary")
        zk[k] = z[zkey]

    # SOC dynamics.  soc[k] is the level at the *end* of slot k.
    prev = current_kwh
    span = soc_hi - soc_lo
    for k in range(K):
        prob += soc[k] == prev + horizon[k]["net"] + eff * c[k] - d[k] - spill[k] + imp[k]
        drain = max(0.0, -horizon[k]["net"])
        prob += imp[k] <= drain * zk[k]                                 # grid only at the floor
        prob += soc[k] >= soc_min - (soc_min - soc_lo) * zk[k]          # else at/above Min SOC
        if k == K - 1 or zk[k + 1] is not zk[k]:
            # ... and an hour with the grid feeding the house ends at/below
            # Min SOC (checked at the hour's end, so the battery may reach the
            # floor during that hour).
            prob += soc[k] <= soc_min + span * (1 - zk[k])
        prev = soc[k]

    # Reserve constraints are SOFT (slack + penalty), never hard.  A hard
    # `soc >= reserve_target` can be INFEASIBLE — e.g. late evening with the
    # reserve near capacity and only a few low-power slots before the
    # boundary, the battery physically cannot charge fast enough against
    # consumption to reach it (real customer log: "MILP non-optimal
    # (Infeasible) — falling back to greedy", repeatedly).  Infeasibility
    # made the whole MILP plan collapse to greedy.  With a slack the solver
    # instead gets AS CLOSE to the reserve as physically possible and the LP
    # is always feasible.  The penalty is set well above any per-kWh charge
    # cost so the solver still charges to reach the reserve whenever it CAN —
    # the slack only absorbs the genuinely-unreachable remainder.
    reserve_clamped = min(reserve_target, soc_max)
    reserve_penalty = max(1.0, most_exp) * 5.0
    reserve_shortfalls = []

    # End-of-horizon reserve (overnight coverage).
    end_short = pulp.LpVariable("reserve_short_end", lowBound=0)
    prob += soc[K - 1] + end_short >= reserve_clamped
    reserve_shortfalls.append(end_short)

    # Self-Sufficiency: the battery carries the house until SUNRISE
    # (maintainer, 31 Oct 2026).  The new day must not start with an empty
    # battery — above all on a sunny day, whose PV only arrives after sunrise.
    # So from midnight until the next sunrise (`sunrise` = (day, hour), from
    # ems._next_sunrise) the grid feeding the house costs the reserve penalty
    # instead of the slot price: the solver buys what those hours need, in
    # the cheapest slots before them — tonight's or the night's own.
    #
    # Until 31 Oct 2026 this was a checkpoint `soc[midnight] >= reserve`, which
    # bought the evening peak ahead of a cheaper night (0.43 tonight, ~0.53
    # after the losses, for energy the house used before midnight where the
    # grid would have cost 0.43).  The checkpoint was SELF-CONSUMPTION ONLY,
    # and so is this: Save Money / Battery Care may run the house on the grid
    # at the floor whenever that is cheaper (cost mode relies on the
    # end-of-horizon reserve for the night after).
    carry = set()
    if config.optimization_priority == "self_consumption" and sunrise is not None:
        sr_day, sr_hour = sunrise
        sr_name = "today" if sr_day == 0 else "tomorrow"
        carry = {k for k in range(K)
                 if horizon[k]["day"] == sr_name and horizon[k]["hour"] < sr_hour}

    # Value energy left in the battery at the horizon end so the solver
    # doesn't pointlessly dump it at the last positive price.  Reference:
    # the average horizon price (× efficiency).  This makes the solver
    # charge any slot whose price is below avg·eff² (round-trip-profitable)
    # to store energy for later — i.e. it already tops off the battery from
    # the cheapest slots without ever charging at a loss.  This matches the
    # greedy self-consumption top-off gate (price <= eff² · mean), so the
    # two engines agree.  No per-priority boost: pushing the terminal value
    # higher (e.g. P90) would charge at uneconomic prices, which an EMS must
    # never do.  Self-consumption differentiates via the reserve floor
    # (1.25× in reserve_target), not by over-charging.
    avg_price = max(0.0, sum(prices_h) / len(prices_h))
    terminal_value = avg_price * eff

    # Reward leftover SOC only UP TO the reserve target — the energy genuinely
    # needed for overnight survival (and, in self_consumption, the boosted
    # reserve).  Rewarding ALL leftover SOC (up to soc_max) made the solver
    # buy any slot below avg·eff² to push the battery toward FULL, even in pure
    # cost mode where that is over-buying: it spends money now to store energy
    # the horizon has no modelled use for.  Real symptom: on a duck-curve cost
    # day MILP charged an extra night slot and a 3rd midday slot to end at 81%
    # where greedy ended at 52% — and cost MORE (0.895 vs 0.600).  Capping the
    # reward at the reserve makes the solver fill to the reserve (driven by
    # reward + soft penalty) but never beyond it for the sake of leftover
    # value, so it stops over-buying.  Arbitrage (both mode) is unaffected:
    # energy above the reserve is sold for the explicit sell REVENUE term, not
    # the terminal reward, so the solver still cycles the battery when a peak
    # pays for it.  Self-consumption still fills high because its reserve is
    # the 1.25× boosted value.
    reward_soc = pulp.LpVariable("reward_soc", lowBound=0, upBound=reserve_clamped)
    prob += reward_soc <= soc[K - 1]

    # The week's price memory (ems._store_for_coming_days): energy ABOVE the
    # reserve, up to what the next day can use after its sun, is worth this
    # week's grid price after the loss.  So the solver stores energy for the
    # coming days only from slots cheaper than the week, after the round-trip
    # loss — the cheapest day of the week fills the battery, an ordinary day
    # does not.  0 without a weekly price (no change).
    reward_store = pulp.LpVariable(
        "reward_store", lowBound=0,
        upBound=max(0.0, min(store_cap_kwh, soc_max - reserve_clamped)) if store_value > 0 else 0.0)
    prob += reward_store <= soc[K - 1] + end_short - reserve_clamped

    # Earliness preference: when several slots share the SAME price, charge the
    # EARLIER one.  The cost objective is indifferent between equal-price slots,
    # so the solver would otherwise pick arbitrarily (often the latest, right
    # before a sell) — leaving the battery low for hours and exposed to a sudden
    # unexpected load (less buffer, less ability to anticipate).  A tiny per-
    # slot deferral penalty on charging (scaled far below any real price
    # granularity, so it NEVER flips a genuine price difference — only breaks
    # ties) nudges charging earlier, giving the same-cost plan a safety buffer.
    early = (avg_price + 0.01) * 1e-4
    prob += (
        pulp.lpSum(horizon[k]["price"] * c[k] for k in range(K))           # buy cost
        - pulp.lpSum(horizon[k]["price"] * eff * d[k] for k in range(K))   # sell revenue
        + pulp.lpSum(cycle_cost * d[k] for k in range(K))                  # wear
        - terminal_value * reward_soc                                      # leftover value (≤ reserve)
        + pulp.lpSum(reserve_penalty * s for s in reserve_shortfalls)      # soft reserve
        + pulp.lpSum((reserve_penalty if k in carry else horizon[k]["price"]) * imp[k]
                     for k in range(K))                                    # house on the grid at the floor
        - store_value * reward_store                                       # week's price: energy for the coming days
        + pulp.lpSum(early * k * c[k] for k in range(K))                   # charge earlier (tie-break)
    )

    while True:
        solver = _pick_solver(pulp)
        if solver is None:
            # No usable LP solver on this platform — structural, so the caller
            # disables MILP for the session (one warning, greedy runs).
            # Reuse the FileNotFoundError path in solve_schedule for the flag.
            raise FileNotFoundError(
                "no LP solver that runs here — tried "
                + (", ".join(_MILP_SOLVERS_TRIED) or "nothing")
                + "; install HiGHS: pip install highspy"
            )
        try:
            prob.solve(solver)
            if (pulp.LpStatus[prob.status] == "Infeasible"
                    and _MILP_SOLVER_NAME in ("PULP_CBC_CMD", "COIN_CMD")):
                # The model always has a solution (do nothing, the house on
                # the grid at the floor), so "Infeasible" is the solver's own
                # mistake: CBC 2.10's preprocessing makes it on about 1 input
                # in 1,000.  Once more without that step.
                prob.solve(getattr(pulp, _MILP_SOLVER_NAME)(
                    msg=0, timeLimit=_SOLVE_TIME_LIMIT, options=["preprocess off"]))
                _LOGGER.debug("MILP: %s called the model infeasible; without "
                              "preprocessing: %s", _MILP_SOLVER_NAME,
                              pulp.LpStatus[prob.status])
            break
        except OSError as err:
            # Only a program that is missing or cannot be executed is a broken
            # solver.  Any other OSError (out of memory starting it, a full
            # temp directory) is one failed solve: greedy for this run, the
            # solver stays in use.  One such error used to switch MILP off
            # until Home Assistant restarted.
            if not (isinstance(err, (FileNotFoundError, PermissionError))
                    or err.errno in _WILL_NOT_START_ERRNOS):
                raise
            # Its program would not start (see _BROKEN_SOLVERS): skip it and
            # try the next one.  Each failure removes a candidate, so this ends.
            _BROKEN_SOLVERS[_MILP_SOLVER_NAME] = f"{type(err).__name__}: {err}"
            _LOGGER.warning("MILP solver %s will not start here (%s) — trying the next",
                            _MILP_SOLVER_NAME, err)

    status = pulp.LpStatus[prob.status]
    if status != "Optimal":
        _MILP_LAST_ERROR = (
            f"solver returned {status} (not Optimal) — using greedy for this slot"
        )
        _LOGGER.warning("MILP non-optimal (%s) — falling back to greedy", status)
        return None
    # Healthy solve: clear any stale "degraded" note so the status reflects NOW
    # (a single infeasible slot must not pin the UI to a warning all day).
    _MILP_LAST_ERROR = ""

    # --- Extract slot decisions ------------------------------------------------
    # The LP uses continuous variables, so it may spread energy thinly across
    # many slots — each marginal kWh is technically profitable.  But the
    # real inverter runs at full power per slot, so a "spread thin" plan
    # can't execute as computed and produces an unrealistic interleaved
    # charge/discharge pattern.
    #
    # Fix: use the LP's *ranking* (which slots got the most energy allocated)
    # to decide which slots to activate, but cap the count using battery
    # physics — how many full-power slots are needed to fill/drain the
    # available SOC range.  This produces a concentrated plan the inverter
    # can actually execute, while preserving the LP's cost-optimal ordering.
    MIN_FRAC = 0.15  # ignore slots where LP allocated <15% of capacity

    charge_candidates: list[tuple[int, dict, float]] = []   # (k, h, kWh)
    discharge_candidates: list[tuple[int, dict, float]] = []

    for k, h in enumerate(horizon):
        cv = pulp.value(c[k]) or 0.0
        dv = pulp.value(d[k]) or 0.0
        slot_charge_cap = h["charge_cap"] or safe_kwh
        slot_discharge_cap = h["discharge_cap"] or safe_kwh
        if cv > slot_charge_cap * MIN_FRAC:
            charge_candidates.append((k, h, cv))
        if dv > slot_discharge_cap * MIN_FRAC:
            discharge_candidates.append((k, h, dv))

    # Rank for the capped, discrete, full-power execution.  The LP spreads
    # energy across more slots than the inverter can run at full power, so we
    # take a *subset* up to the physical headroom (below).  Among the slots the
    # LP chose to use, execute the most COST-EFFECTIVE subset: most-expensive
    # slots to SELL (charge is ranked per-day in the extraction below, to
    # respect the today/tomorrow split).  Ranking discharge by LP-allocated
    # energy instead (the old behaviour) could keep an early CHEAP-priced sell
    # over the evening PEAK when both got similar energy — the LP cycles PV
    # (sell early to make room, then sell again at the peak), so both tie on
    # energy and the cheaper one used to win.  Price is the primary key; LP
    # energy is the tiebreaker (conviction).
    discharge_candidates.sort(key=lambda x: (-x[1]["price"], -x[2]))

    # Compute energy caps from battery physics.  The LP's continuous
    # totals include marginal fractional allocations the inverter can't
    # execute; capping by physical headroom prevents the slot-count
    # explosion that turns every marginally-profitable slot into an action.
    #
    # Charge cap: how much grid energy can the battery absorb?
    # (headroom from current SOC to max, divided by efficiency)
    charge_headroom_kwh = max(0.0, soc_max - current_kwh) / max(eff, 0.5)
    # Discharge cap: how much can we sell? (SOC above reserve)
    discharge_headroom_kwh = max(0.0, current_kwh - reserve_target)

    # In arbitrage, energy is cycled: charged first, then sold.  The
    # discharge headroom grows as charging fills the battery.  Use the
    # LP's final SOC to estimate the peak SOC the battery will reach.
    peak_soc = current_kwh
    for k, h in enumerate(horizon):
        cv = pulp.value(c[k]) or 0.0
        dv = pulp.value(d[k]) or 0.0
        peak_soc = min(soc_max, peak_soc + h["net"] + eff * cv - dv)
    discharge_headroom_kwh = max(discharge_headroom_kwh,
                                  max(0.0, peak_soc - reserve_target))

    charge_target_kwh = charge_headroom_kwh
    discharge_target_kwh = discharge_headroom_kwh

    today_scheduled: dict[int, str] = {}
    tomorrow_scheduled: dict[int, str] = {}

    # --- Charge execution: per day, cheapest-first ---
    # Collapse the LP's continuous charge plan to discrete full-power slots.
    # WITHIN each day, execute the CHEAPEST slots first; stop once the
    # delivered energy reaches the day's target.  TODAY is capped at the
    # battery's physical charge headroom (so an expensive reserve-top-off slot
    # the cheap slots already cover gets dropped — #2: a 0.30 evening slot used
    # to be added after the two 0.15 slots had filled the headroom).  TOMORROW
    # is capped at the energy the LP allocated to it, which preserves the
    # midnight-reserve TODAY-FIRST split (self-sufficiency: charge today rather
    # than defer everything to a cheaper tomorrow — a single global cheapest-
    # first cap would let cheap tomorrow slots starve today).  Cheapest-first +
    # the headroom cap means the dearest slot is reached only when the cheaper
    # ones (plus PV) genuinely can't fill the battery.
    #
    # One headroom PER BATTERY CYCLE.  The cap above is the room the battery
    # has now.  A day on which the solver charges, lets the house empty the
    # battery, and charges again (a cheap night AND a cheaper midday with a
    # dear morning between them) holds more than one battery of charge: with
    # the one cap, cheapest-first over the whole day kept the midday window
    # and dropped the night, and since a battery at its floor has the same
    # room at every re-plan, the night was never charged.  So when the
    # solver's charge today exceeds the cap, today is cut where the solver's
    # own battery level is down at Min SOC, and each stretch gets the same
    # rule with the room the battery has at its start.  A day that never
    # empties in between is one stretch: exactly the rule above.
    def _take_cheapest(cands, target, sched):
        accum = 0.0
        for h, cv in cands:
            if accum >= target - 0.01:
                break
            accum += (h["charge_cap"] or safe_kwh) * eff
            sched[h["slot"]] = "charge"

    for day, sched in (("today", today_scheduled),
                       ("tomorrow", tomorrow_scheduled)):
        day_cands = sorted(
            ((k, h, cv) for (k, h, cv) in charge_candidates if h["day"] == day),
            key=lambda x: (x[1]["price"], -x[2]),
        )
        cands = [(h, cv) for _, h, cv in day_cands]
        # Target = the effective energy the LP actually allocated to this day.
        # Because the terminal reward is capped at the reserve, that allocation
        # is the cost-correct amount (fill to the reserve, not toward 100% just
        # to bank cheap leftover).  Cap TODAY additionally by the battery's
        # physical charge headroom so a non-slot-multiple LP allocation can't
        # pull in one slot too many.
        target = eff * sum(cv for _, cv in cands)
        if day == "today" and target > charge_target_kwh + 0.01:
            cycle = 0
            cycle_of: dict[int, int] = {}
            room = {0: charge_target_kwh}
            for k, h in enumerate(horizon):
                if h["day"] != "today":
                    break
                cycle_of[k] = cycle
                level = pulp.value(soc[k]) or 0.0
                if level <= soc_min + 0.01:     # empty: what follows is a new cycle
                    cycle += 1
                    room[cycle] = max(0.0, soc_max - level) / max(eff, 0.5)
            for n_cycle in sorted({cycle_of[k] for k, _, _ in day_cands}):
                part = [(h, cv) for k, h, cv in day_cands if cycle_of[k] == n_cycle]
                _take_cheapest(
                    part, min(eff * sum(cv for _, cv in part), room[n_cycle]), sched)
            continue
        if day == "today":
            target = min(target, charge_target_kwh)
        _take_cheapest(cands, target, sched)

    # charge_to_full_on_negative_price: the user has explicitly opted to grab
    # EVERY negative-price slot for the revenue (you're paid to charge),
    # accepting that some PV may be curtailed.  The LP only charges negatives
    # up to the SOC-max bound (it can't model charging a battery past full), so
    # on its own it stops once full and may take fewer than all of them.  Mirror
    # greedy's explicit behaviour: force every remaining p<0 slot to charge.
    # Only where the mode charges at all: in to_grid (sell only) the flag
    # books nothing, as in greedy.
    if allow_charge and getattr(config, "charge_to_full_on_negative_price", False):
        for k, h in enumerate(horizon):
            if h["price"] < 0:
                sched = (today_scheduled if h["day"] == "today"
                         else tomorrow_scheduled)
                if sched.get(h["slot"]) != "discharge":
                    sched[h["slot"]] = "charge"

    accum = 0.0
    for k, h, kw in discharge_candidates:
        if accum >= discharge_target_kwh:
            break
        accum += safe_kwh
        if h["day"] == "today":
            today_scheduled[h["slot"]] = "discharge"
        else:
            tomorrow_scheduled[h["slot"]] = "discharge"

    _LOGGER.debug(
        "MILP solved: today %d slots (%d charge, %d discharge), "
        "tomorrow %d slots (%d charge, %d discharge), horizon=%d, "
        "energy targets: charge=%.1f kWh, discharge=%.1f kWh",
        len(today_scheduled),
        sum(1 for v in today_scheduled.values() if v == "charge"),
        sum(1 for v in today_scheduled.values() if v == "discharge"),
        len(tomorrow_scheduled),
        sum(1 for v in tomorrow_scheduled.values() if v == "charge"),
        sum(1 for v in tomorrow_scheduled.values() if v == "discharge"),
        K,
        charge_target_kwh,
        discharge_target_kwh,
    )
    return today_scheduled, tomorrow_scheduled
