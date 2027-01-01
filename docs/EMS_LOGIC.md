# EMS Decision Logic: How Felicity Decides What To Do

This document traces the complete decision path of the Felicity EMS, from raw inputs to inverter action, for each mode.

> **This is the behavioural SPECIFICATION.** It must be kept in sync with the
> code on every behaviour change (alongside CLAUDE.md). The body below predates
> June 2026; the **Recent behavioural decisions** section is the current
> authority where it conflicts with older text. Validate with
> `tools/ems_simulator.py`.

---

## Recent behavioural decisions (June–July 2026) — current authority

These refine/override the older sections below. Each is pinned by a simulator
scenario and/or `tests/test_ems.py`.

Both gates now run in CI (Sept 2026): `pytest tests/` and
`python tools/ems_simulator.py --no-plot`, the latter exit-code gated on every
scenario expectation. Previously CI ran lint only, so a behavioural regression
could merge unseen — and a test file that had stopped collecting entirely went
unnoticed for weeks (see CLAUDE.md, "Test harness"). If you change scheduling
behaviour, the simulator is the gate that decides whether you were right.

0. **Two engines: greedy (default) and MILP (maintainer, 31 Oct 2026).**
   The exact planner (`optimal`, 19-31 Oct 2026) was REMOVED: "Having 2
   models is already a stretch."  Installs on `optimal` move to greedy at
   setup; a MILP without a solver falls back to greedy.
   **The premise (README): the battery is kept above Min SOC and gets
   through the night; the EMS chooses the cheapest moments to make sure of
   that** — the reserve target (Min SOC + the night's need) covered by the
   cheapest known slots, as the steps below describe.
   - **At Min SOC the house runs on the grid** — the inverter's own
     behaviour at its minimum SOC.  **No forced charge below Min SOC**
     ("urgent recovery" removed from greedy and MILP, 31 Oct 2026; on 22 Oct
     it bought the 0.453 evening peak and flipped charge/idle every 1-3
     minutes for hours).  The gap is part of the deficit and is bought back
     in the cheapest known slots.  In MILP: one binary per hour, "battery at
     its floor" — only then may the grid feed the house (at the slot price);
     before Oct 2026 that was a slack at 5x the dearest price, i.e. Min SOC
     defended at any price.  A battery already below Min SOC starts where it
     is and stays there until the plan buys the gap back.
   - The EMS Min SOC is a planning value: it is not written to the inverter
     as a stop (register 8490 is never written), so in self-use the inverter
     feeds the house down to its OWN minimum.
   - **This week's price** (24 Oct 2026; greedy + MILP since 31 Oct): with
     3+ days of daily mean prices, `ems._store_for_coming_days` gives a bar
     `reference × eff² − cycle cost` and the kWh the next day can use after
     its sun.  Greedy (from_grid, any priority) adds today's slots at or
     below the bar after the deficit, capped by the horizon need (decision
     #15), and never when tomorrow has a cheaper slot; MILP rewards energy
     above the reserve, up to that kWh cap, at `bar / eff`.  The cheapest
     day of the week fills the battery; an ordinary day buys only what it
     needs.  The reason line says "storing cheap energy for the coming days
     (this week's average …)".
   **0b. Self-Sufficiency: the reserve by SUNRISE, not by midnight
   (maintainer, 31 Oct 2026).**  The purpose was that the new day does not
   start with an empty battery (on a sunny day PV only comes after sunrise).
   The deadline is now the next sunrise (`ems._next_sunrise`): greedy covers
   today's deficit with the cheapest slots before it — the rest of today and
   tomorrow's night slots; MILP prices the grid feeding the house between
   midnight and sunrise at the reserve penalty, so the battery carries those
   hours.  When tonight is cheaper than the night, tonight is still bought.
   Sunrise is a fixed time, so the reserve cannot slide into the next day
   ("tomorrow never comes").  On the 22 Oct evening (0.43 until midnight,
   0.25 night) the house now runs on the grid until midnight and the night
   charges the battery for the morning, instead of buying the 0.43 evening
   (~0.53 after losses).  Save Money / Battery Care unchanged.
   Pinned by `TestSelfSufficiencyReserveBySunrise` and the replay
   `test_self_sufficiency_reserve_by_sunrise_not_by_midnight`.
   Pinned by `TestNoUrgentRecovery`, `TestMILPHouseOnTheGridAtTheFloor`,
   `TestWeeklyPriceReference` (test_ems), the 8m replay and
   `test_the_cheapest_day_of_the_week_fills_the_battery_and_the_car_follows`.
1. **Engine default = greedy; MILP opt-in.** Greedy has a multi-month track
   record and no solver dependency. MILP is the joint 2-day optimiser but is
   validated per-scenario before it can become default again.
   **Selecting MILP is a request, not a guarantee** — when no LP solver is
   runnable the EMS falls back to greedy and the card's engine chip reads
   "Greedy (fallback)".  The schedule is still correct; only the optimiser
   differs.  Since Sept 2026 the *reason* is reported rather than buried in a
   log line: `milp.milp_status()` → the **`milp_status`** attribute on
   `schedule_status` → the chip's hover tooltip, with `state` one of
   `active` / `disabled` (structural, until restart) / `degraded` (a
   non-Optimal slot, cleared by the next healthy solve) / `unknown`, plus the
   solver in use and why every probed solver was rejected.
   `tools/check_milp.py` gives the same verdict standalone.
   Note `pulp` is pinned `<4.0`: PuLP 4.0 removes the bundled `PULP_CBC_CMD`,
   which would otherwise disable MILP for every install at once.
2. **Reserve is time-aware (from_grid + MILP all modes).** Past sunset the
   overnight reserve covers only the REMAINING hours to sunrise, not the full
   night — so a high-consumption house isn't forced to charge at peak evening
   prices to "maintain" a full-night reserve the battery should be discharging.
3. **Self-consumption boost dropped at night.** The ×1.25 boost (hold extra PV
   energy for self-use) is a daytime concept; at night the reserve is bare
   survival so the battery rides down and refills from tomorrow's PV.
4. **Overnight need is profile-aware.** The reserve SUMS the 7-day *hourly*
   consumption profile over the night hours (not flat daily/24). Critical for
   daytime-heavy loads (EVs): high daily average but low night use → small
   reserve → no phantom evening charging. Falls back to flat with no profile.
   The hourly profile is resolved via the entity registry (exact unique_id),
   not a guessed entity_id.
5. **MILP is provably feasible.** Reserve constraints are soft (shortfall slack
   + penalty) and the SOC dynamics carry a per-slot grid-passthrough slack, so
   the LP never returns Infeasible (which used to drop ~24% of runs to greedy).
6. **Manual price mode is a threshold rule, not the optimizer.** `scheduled_slots`
   in manual mode is rebuilt from the threshold (from_grid/both charge BELOW it,
   to_grid/both sell ABOVE it) — never the stale optimizer plan. It is also
   **SOC-aware**: a forward simulation (PV + consumption) stops marking 'charge'
   once the battery is full (a low-price slot then *holds* the battery full —
   grid serves the load) and stops marking 'sell' once it's empty — so the card
   never shows charging-while-full or selling-while-empty.
6b. **Both engines compute the SAME reserve** for the same inputs: the
   time-aware + night-boost-drop reserve is scoped to `from_grid` in BOTH greedy
   and MILP. (Earlier the MILP applied it to all modes, producing a different
   reserve % than greedy for the same both/to_grid scenario — confusing and
   unpredictable.) Greedy and MILP are still different optimizers and may pick
   different slots, but the reserve they protect is identical.
7. **No charge deferral in the coordinator.** Every scheduled charge slot
   executes; the cheapest-slot decision lives entirely in `ems.py`.
8. **Manual slot picks are grid-mode-aware.** from_grid → any picked slot is a
   charge slot (even above threshold); to_grid → any is a sell slot; both →
   threshold decides.
9. **Greedy re-shops charge energy dropped for overflow (from_grid).** When SOC
   validation drops a back-to-back charge slot that overflowed a small battery,
   `_schedule_from_grid` re-shops the dropped energy into a LATER slot where
   prior drain freed headroom — but only at a price **≤ the marginal price the
   selector already committed to**, and bounded by PV-aware headroom. So a
   heavy-load / undersized-battery day charges the second *cheap* slot (closing
   the greedy/MILP gap — both reach the same planned kWh), while a PV-fed small
   battery never buys an expensive evening peak to chase the deficit
   (cost-first / no-safety-swap: drawing the shortfall live from cheap night
   grid beats a lossy round-trip at a higher price). Pinned by
   `TestGreedyReshopAfterOverflow` + the `cons_heavy_flat` /
   `self_suff_flat_low_soc` simulator scenarios.

10. **MILP discrete-extraction is cost-ranked (July 2026).** The MILP solves a
   continuous LP, then collapses it to discrete full-power slots capped by
   battery physics.  That collapse now executes the most cost-effective
   subset:
   - **Sells dearest-first.** When the cap allows fewer sell slots than the LP
     spread energy across (the LP cycles PV — sell early to clear room, then
     sell again at the peak — so the early cheap slot and the peak tie on
     energy), the extraction keeps the **highest-price** slots.  Fixes MILP
     selling a cheap 0.18 slot instead of the 0.40 evening peak
     (`to_grid_sell_surplus`).
   - **Charges cheapest-first.** Within **today** the charge is capped at the
     battery's physical charge headroom (`(soc_max − current)/eff`) and the
     cheapest slots are taken first; an expensive reserve-top-off slot the
     cheaper slots + PV already cover is therefore dropped (fixes MILP charging
     a 0.30 evening peak to hit a high self_consumption reserve —
     `self_suff_flat_low_soc` now charges the 0.15 slots, like greedy).
     **Tomorrow** is capped at the energy the LP allocated to it, which
     preserves the reserve-by-sunrise split (self-sufficiency:
     charge today rather than defer everything to a cheaper tomorrow — a single
     global cheapest-first cap would let cheap tomorrow slots starve today).
     The dearest slot is reached only when the cheaper ones genuinely can't
     fill the battery (e.g. heavy load: `cons_heavy_flat` correctly charges
     both cheap night slots).
   Pinned by `test_milp_sells_evening_peak_not_cheap_early_slot`,
   `test_milp_no_peak_charge_to_hit_reserve`, and the two simulator scenarios
   (whose expectations now assert "no peak charge" / "sells the peak" for BOTH
   engines).
11. **MILP leftover-energy reward is capped at the reserve (July 2026).** The
    objective's terminal value (`avg·eff × soc[end]`) used to reward leftover
    SOC all the way to `soc_max`, so in pure **cost** mode the solver bought
    any slot below `avg·eff²` to push the battery toward 100% — over-buying
    cheap-ish energy with no modelled use (duck-curve cost day: charged an
    extra night slot to end 81% vs greedy's 52%, and cost MORE).  The reward is
    now `terminal × min(soc[end], reserve_target)`, and the today extraction
    target is capped at the LP's allocated charge energy.  The solver fills to
    the reserve but not beyond for leftover value, so cost mode stops
    over-buying (duck curve now charges just the two cheapest midday slots).
    Arbitrage (sell revenue) and self_consumption (high boosted reserve) are
    unaffected.
12. **Greedy keeps substantial partial charges (from_grid, July 2026).** When a
    charge slot causes overflow but the battery had room entering it, the
    inverter charges what fits and the rest spills — the slot still stores
    cheap energy.  The default validation dropped the whole slot, so on a
    no-PV / undersized-battery day (two cheapest night slots consecutive)
    greedy charged only 1 of 2 needed cheap slots and rode the floor through
    the expensive evening (~2× the MILP cost: 1.53 vs 0.77).
    `keep_partial_charges` (from_grid only) keeps a partial charge that stores
    ≥ half the slot; a near-full sliver top-off is still dropped.  Greedy now
    charges both cheap slots, matching MILP.  This is the greedy
    "consumption-arbitrage myopia" fix — greedy buys cheap night energy to
    displace pricier daytime/evening consumption, which the joint MILP did
    natively.
13. **MILP midnight reserve is self_consumption-only (July 2026).** The
    `soc[midnight] ≥ reserve` soft constraint is the self-sufficiency
    contract ("battery full tonight" / today-first).  Applied to ALL
    priorities it forced cost-mode to charge EXPENSIVE evening slots to hit
    the reserve by 00:00 even when cheap slots came right after midnight
    (low-SOC recovery at 18:00: MILP charged 3× 0.30 slots; greedy correctly
    charged 1 + cheap after midnight — the same no-safety-swap economics).
    Now cost/longevity keep only the per-slot `soc ≥ soc_min` hardware floor
    (which still forces SOME today charging for survival) and the
    end-of-horizon reserve; deferring the reserve fill to a cheaper tomorrow
    is allowed, mirroring greedy (`test_cost_mode_may_defer_to_tomorrow`).
    Self_consumption kept the midnight constraint — **replaced on 31 Oct
    2026 by "the reserve by sunrise", see decision 0b.**
14. **Spill reduction — equal-price charges placed to absorb PV (July 2026).**
    Shared post-processing (`_reduce_charge_spill`, both engines): a charge
    slot is relocated to an equal-or-cheaper-priced slot when that buys less
    grid for the same end/min SOC.  Charging just before a solar peak fills
    the battery so the PV surplus spills; the same-priced slot after the peak
    lets the sun fill first (measured 11% cheaper, zero spill on
    `self_suff_flat_low_soc`).  Guards: cost strictly drops, end SOC and
    minimum SOC never drop (the early-charge buffer is never traded away),
    never to a dearer slot, negative-price / currently-executing slots never
    move.  Best-improvement order keeps
    the earliest slot in place and moves the last redundant one past the
    peak.  Pinned by `TestSpillReduction`.
15. **Self-consumption top-off is bounded by the HORIZON NEED, not by
    physical headroom (Sept 2026).**  The top-off buys above the survival
    deficit to store energy for later self-use — but only while there IS a
    later shortfall for it to cover.  Before it buys, the greedy selector
    computes the two-day energy balance (`_topoff_horizon_need_kwh`):

        need = (rest-of-today + tomorrow consumption)
             - (rest-of-today PV + trusted tomorrow PV)
             - the battery's usable energy right now

    and caps the fill at `need`.  When `need <= 0` the house is already
    covered by the battery plus the forecast, so a kWh bought now has no
    consumer inside the horizon: it sits through a whole solar day, pays the
    round trip plus a cycle of wear, and then has to make room for PV that
    arrives free — ending up spilled or exported at midday prices.
    Customer case: 76.8 kWh battery at 78% SOC at 11:00, 9.4 kWh of PV left
    today but **47 kWh forecast for tomorrow**, cheapest remaining slot still
    0.30 EUR/kWh, deficit 0.0 kWh — greedy still booked 10 slots / 18 kWh
    (~EUR 6) purely to reach 100%.  MILP bought nothing on identical inputs
    (its terminal reward is capped at the reserve — decision #11 above), so
    this brings greedy in line rather than inventing new behaviour.
    **Scope is strictly discretionary**: the survival deficit and the reserve
    target are computed separately and are never reduced
    by the cap — it can lower what we buy for comfort, never what we buy to
    survive the night (`test_survival_deficit_still_covered_under_big_pv_tomorrow`).
    Tomorrow's PV is credited only up to tomorrow's OWN consumption (surplus
    beyond that displaces no purchase we were going to make) and only at
    `_TOMORROW_PV_TRUST = 0.8` of the forecast, so an optimistic forecast can
    never talk the EMS out of a genuinely-needed top-off.  With no tomorrow
    forecast the credit is 0 and behaviour is unchanged.  Same battery and
    prices with a DARK tomorrow still tops off — pinned in both directions by
    `TestTopOffHorizonNeed` and the `self_suff_big_pv_tomorrow_no_topoff` /
    `self_suff_dark_tomorrow_still_tops_off` simulator scenarios.
    `pv_forecast_tomorrow` was added to the coordinator's skip-recalc hash at
    the same time: tomorrow's forecast is now a first-class input to TODAY's
    plan, so a front moving in must re-plan immediately.

16. **The plan's inputs are real, and say so when they are not (Oct 2026,
    issue #218).**
    - **Consumption profile from the recorder.** Statistics rows carry `start`
      as a float timestamp; the parser called `.hour` on it, the exception was
      swallowed, and every install's hourly profile was FLAT — so decision 4
      (profile-aware reserve) and every other profile consumer ran on the flat
      average.  Days are now cut at LOCAL midnight, the recorder converts the
      unit (`units={"energy": "kWh"}`), the midnight bookkeeping records
      YESTERDAY (it used to ask for the hours of the day just begun), and the
      last 7 days are rebuilt from the recorder once at startup.  A day needs
      ≥ 20 hours of statistics to count; once any real day exists, flat days
      no longer shape the profile.
    - **An hour no house can draw is not consumption** — whether it comes
      from the recorder or from what an earlier version STORED.  Any hour
      above grid limit × 230 V × 3 + inverter rating is dropped on read, on
      store and on loading the store; a day's total is re-derived from its
      cleaned hours (a dropped hour counts as the day's average), and an hour
      no stored day still has gets the profile's average, never 0.  (Oct 2026:
      the stored days the old parser wrote kept a whole day in the 04:00
      hour, because the backfill keeps any day the recorder cannot replace.)
    - **More forecast formats.** `wh_hours` (Forecast.Solar), `wh_period`
      (Open-Meteo Solar Forecast, any period length), `detailedHourly` /
      `detailedForecast` (Solcast lists, kW × period).  Offset-aware
      timestamps are converted to local time (they had the offset stripped).
      Open-Meteo's tomorrow hours are read from the tomorrow entity.
    - **Synthetic curve follows the sun.** With only a daily total, the bell
      curve runs between today's sunrise and sunset from `sun.sun` (fractional
      hours), not a fixed 06:00–20:00 — which also moves the derived
      sunset/sunrise, i.e. the length of the night the reserve covers.
    - **Visible.** `schedule_status.input_sources` names the PV curve's source
      (attribute / `synthetic` / `none`), the consumption profile's
      (`history` / `partial` / `flat` / `none`), the entities and the MILP
      solver; the EMS card shows an amber chip when either input is a guess.
    - Side fix: the synthetic-PV rebuild of the state dropped every field it
      did not list, `predicted_soc_pct` among them — so the consumption-
      deviation correction (C7) was off whenever the curve was synthesized.
      It now uses `dataclasses.replace`.

17. **What the control loop does when something around the plan goes wrong
    (Dec 2026 audit).**  None of this changes a plan; it is about what reaches
    the inverter.  Pinned by `tests/test_control_loop_audit.py` (replays).
    - **No price → idle after 5 minutes.**  When the price entity is
      unavailable, or lacks its min / average / max, the plan and the state
      decision are skipped — and nothing used to end an action that was
      running: a 30-minute charge override ran for 2.5 hours at 0.45 in
      replay.  After `PRICE_OUTAGE_GRACE_S` (300 s) a charging or discharging
      inverter goes idle through the normal transition; status `no_price`.  A
      shorter outage (the price integration reloading) changes nothing.  The
      plan resumes on the first poll with a price.
    - **A planner failure is visible and idle.**  An exception in the plan
      step is logged with its traceback (the same error at most once per 10
      minutes), the plan and the flexible-load schedule are cleared, status
      `error`, reason "Planner error: <type> — inverter idle; see the log",
      and the state decision returns idle (also in manual price mode).  It is
      retried every poll.  Before, any `ValueError` anywhere in the control
      block was swallowed without a log line and the inverter stayed in its
      last state.
    - **Slot overrides are cleaned wherever they enter** (service call, the
      stored options at start, rotation): only `today` / `tomorrow` entries
      whose key is a slot number and whose value is `charge` or `discharge`
      survive; one WARNING names what was dropped.  `ems.merge_slot_overrides`
      skips a malformed entry too.
    - **A missed read is not a reading.**  A poll that did not read the grid
      current leaves safe power exactly as it was (no cut, no return to the
      Power Level, no load shed or let back) — it used to read 0 A and put a
      throttled battery back to full power.  A poll that did not read the SOC
      uses the last one read for `max(60 s, 3 polls)`; after that the SOC is
      unknown → idle, as before.  The staleness guard still counts from the
      last poll that READ a SOC.
    - **A failed safe-power write is retried next poll**; it used to be
      recorded as applied and followed by the 30 s settle wait.
    - **An override that is held back says so.**  A sell override at or below
      the reserve (auto) or Min SOC (manual), or a charge override on a full
      battery, is not executed — unchanged — and the reason now reads "Manual
      override: discharge held — battery at the reserve (50 %)".
    - **Flexible loads are scheduled in auto price mode only.**  Switching to
      manual clears their schedule (EV Boost still works), and a load schedule
      belongs to the day it was planned for: without a new plan it is dropped
      at the day change instead of being replayed.
    - **Rule 1 weekday mask on T-REX-25/50 and IVGM** is `eco_effectiveweek`,
      one mask for all six rules.  The EMS reads it for the window warning and
      never writes it: `rule1_weekday = auto` does nothing on those models
      and says so once.  The window check (section 8) now runs on those
      models at all — it read the T-REX-5/10 key and returned early.
    - **Read groups after a link drop.**  The run of silent reads on which a
      poll is given up is the link's, not the groups': it is not split or
      struck unless the same groups were also given up in the previous poll.
    - **Not fixed — the consumption-deviation correction does not engage.**
      Each re-plan starts its trajectory at the current SOC, and the SOC
      moving is what triggers the re-plan, so "actual below predicted" never
      holds for 30 minutes (0 of 1440 polls with 6 kW unplanned for 4 hours).
      Keeping a reference trajectory across re-plans made it engage — also on
      a sunny day without any unplanned load (forecast shape vs sky), on a
      throttled charge and on an EMS-scheduled car — so it was not shipped.
      It needs a measure of consumption itself, not SOC against a plan.

18. **Scheduler corrections (Dec 2026 audit).**  Every scenario that existed
    before gives the same plan; each item has a new scenario and/or test.
    - **"Discharge to make room for negative prices" changes nothing on a day
      without negative prices.**  With it on and nothing selected for today
      (today dear, tomorrow cheap), greedy's re-shop after validation ran
      without its price ceiling and bought today's dear slots.  No selection
      → no re-shop.  (`make_room_flag_no_dear_reshop`)
    - **A reserve target above Max SOC buys nothing it cannot store.**  The
      deficit is measured against what charging can reach (`min(reserve, Max
      SOC)`); the reserve shown on the card and the floor for selling stay
      what the user set.  Before, greedy booked the current slot as "charge"
      on every re-plan with the battery already at Max SOC.
      (`reserve_above_max_soc_buys_nothing`)
    - **MILP keeps every charge window the solver used.**  The slot
      extraction capped the whole day at one battery of room, cheapest first;
      on a battery the house empties between a cheap night and a cheaper
      midday it kept only the midday.  Each battery cycle of the solver's
      plan (cut where its SOC is at Min SOC) now gets its own room.  A day
      whose charge fits one battery is extracted as before.
      (`two_charge_windows_small_battery`)
    - **Spill reduction counts the house.**  A charge is moved to an
      equal-or-cheaper slot only when that still saves money once the grid
      the house draws at an empty battery is counted — a night charge is not
      moved into a marginally cheaper midday while the dear morning is left
      on the grid.  The pass is also ~30× cheaper to run (partial
      simulations); the search and its other guards are unchanged.
    - **Sell-only never charges.**  "Charge to full on negative prices"
      marked every negative slot as charge in the MILP also in `to_grid`; it
      now applies only where the mode may charge, as in greedy.
      (`to_grid_negative_prices_never_charge`)
    - **MILP: only unused solar can go unused.**  The solver's curtailment
      term is bounded by the slot's PV surplus, so grid energy cannot be
      bought and discarded (it paid at a negative price: a full battery came
      out as charge).  A battery above Max SOC keeps its energy; nothing is
      bought until the house has used it down to Max SOC.  Max SOC below Min
      SOC: Min SOC wins.  (`full_battery_negative_tomorrow_no_phantom_charge`,
      `battery_above_max_soc_not_recharged`)
    - **MILP availability.**  Only a solver program that is missing or cannot
      be executed disables that solver; any other OS error is one failed
      solve (greedy for that run).  A CBC "Infeasible" is solved once more
      without preprocessing — the model always has a solution, and CBC
      2.10's preprocessing gets it wrong on about 1 input in 1,000.
    - **The SOC line shows a battery below Min SOC where it is**, until a
      planned charge raises it (it jumped to Min SOC in the first slot).
      (`battery_below_min_soc_line_stays_put`)
    - **Bad input gives no plan or is skipped, never an exception**: a missing
      price in tomorrow's list with a flexible load, an efficiency of 0, a
      malformed slot override.
    - Not done: the Tomorrow preview still re-decides tomorrow's slots
      instead of showing the two-day selector's.

---

## 0. Which inverter the EMS is driving

The scheduling logic is model-independent — `ems.py` sees only kWh, kW and
prices. What *is* model-specific is how the plan reaches the hardware
(`type_specific.py`), and there are two shapes:

| Control path | Models | Enable sequence |
|---|---|---|
| `operating_mode` | T-REX-5 / 6 / 10 | `operating_mode=2` (Economic) then `econ_rule_1_enable` 0/1/2 |
| `ECO_TimeOfUse` | T-REX-25 / 50, **IVGM-8K / 15K / 20K** | `system_mode` + `eco_timeofuse=1` then `econ_rule_1_grid_charge_enable` |
| **none — monitor only** | **IVAM6048P1G1**, **IVGM100600** (HV battery, provisional, own risk) | Nothing.  Its protocol defines no setting registers, so every write is refused (`type_specific.async_write_registers`), no transition is attempted, safe power does not throttle, and `grid_mode` is held at `off` (setup migration + a Grid Mode select offering only `off`, no strategy presets).  The EMS does not run on it. |

Every model must belong to **exactly one** (`tests/test_model_coverage.py`).

**Inputs are filtered before the EMS sees them (issue #220).**  Each poll's
decoded values pass `plausibility.PlausibilityGuard` in the coordinator: an
energy counter that jumps faster than 5 × the inverter rating could fill it, a
lifetime total that falls or reads 0, a period counter that falls to anything
but a reset (a fall to 90 % or more of its value is a dip, never a reset), and
power beyond 10 × the rating are replaced by the last good
value (or left out), and a reply whose register count does not match its
request is discarded.  So PV-today, consumption-today and grid power — inputs
to PV confidence, the anti-conflict guard and safe power — can no longer carry a
one-poll garbage value into a plan.

The Economic-mode self-heal (re-apply the active state when the inverter reports
a non-Economic mode mid-action) follows the same two paths — `eco_timeofuse != 1`
or `operating_mode != 2` — for **every** model on them (Oct 2026: it used to cover
only T-REX-5/10/25/50 by name, leaving T-REX-6K and the IVGM family unprotected).
The T-REX-5/6/10 path is documented by Felicity's IVGM5048/10048 protocol
(`trex_documented_registers.json`); an IVGM5048/6048/10048 is driven exactly as a
T-REX-5K/6K/10K.

Power scaling is per model and **measured, never inherited from a sibling** — the
vendor documentation is wrong about it, and models sharing a document can still
differ (the T-REX-25's firmware was altered, so its field-proven scaling is
frozen and must not be harmonised with the T-REX-50's). The T-REX-5/6/10 report
raw **W**; the T-REX-25/50 and **all IVGM models** report **0.01 kW**.

The IVGM family is the one place a correction *does* cross models, and the
distinction matters: every map is generated from ONE document and **no 8K has
been field-tested**, so the 3-phase measurements showed the document's unit column
is wrong rather than that one model is special — the fix is applied to the family
map.

**Telemetry and setpoints are separate questions.** On the IVGM they have
different answers: its 4xxx telemetry counts 0.01 kW while its 8xxx setpoints
(`ECOn_Power`, peak-shaving power) are plain watts. So there are two mappings:
`const.POWER_UNIT_BY_MODEL` drives the telemetry read path and
`const.SETPOINT_POWER_UNIT_BY_MODEL` the setpoint read **and write** path. Both
are mappings rather than lists, so no model's unit is decided by omission. Getting
either wrong scales every power the EMS sees — or every setpoint it writes — by
10× or 1000×; conflating the two turned a 5 kW charge command into a 0.5 kW one.
See CLAUDE.md, "Power-register scaling", and `tests/test_power_scaling.py`.

**The cards resolve sensors by display NAME, not by map key** — `ha_felicity.js`
matches the end of an entity_id, which HA derives from the name. A new model must
therefore expose entities *named* for the card's keys (`total_pv_power`,
`battery_capacity`, `total_ac_input_power`, …); its registers keep their own
documented names and the **combined/aggregate layer** carries the shared ones.
Where several entities share a suffix the cards take the shortest match. None of
this affects the EMS itself — the EMS card reads only EMS-computed entities and
is model-agnostic — but a mismatch makes the energy-flow card silently show 0 W
or, worse, a same-suffixed setpoint. Pinned by `tests/test_card_contract.py`.

**Rating-only variants** (T-REX-6K, IVGM-10K, IVGM-15K) share their sibling's register map
by reference and differ only in `INVERTER_MAX_POWER_KW`. That number is not
cosmetic to the EMS: it caps the per-slot grid-charge energy
(`min(safe_power_kw, inverter_max − pv_kw)`) and the Power Level slider, so
configuring a 15K as a 20K makes the scheduler plan around 5 kW that does not
exist.

The IVGM family (added Sept 2026, **provisional**) cannot use
`econ_rule_N_sell_enable`, so **`to_grid` / `both` is unproven there**; see
`docs/IVGM_SUPPORT_GAPS.md`.

---

## 1. User Configuration: The Settings That Shape Every Decision

These are the user-configurable parameters. Every calculation in the algorithm traces back to one or more of these settings.

### Battery Settings

| Setting | Range | Default | How It's Used |
|---|---|---|---|
| **battery_capacity_kwh** | 1-200 kWh | 10 | The total usable battery size. All kWh calculations scale from this: `current_kwh = SOC% * capacity`. The integration multiplies nominal capacity by a SOH factor (see Section 12) to get the effective value — ems.py treats it as already-effective. A wrong value here corrupts every decision. |
| **battery_charge_max_level** | 30-100% | 100% | The SOC ceiling. The scheduler won't charge above this, and the inverter register is set to this value during charging. Lowering it (e.g., 90%) preserves battery longevity but reduces available storage. |
| **battery_discharge_min_level** | 10-70% | 20% | The SOC hard floor. In **manual mode**, this is written directly to the inverter Modbus register as the discharge limit. In **auto mode**, the inverter register is set to the higher `reserve_target` instead (see below), with `discharge_min_level` serving as the absolute backstop that the reserve target can never go below. |
| **efficiency_factor** | 0.70-1.00 | 0.90 | Single-direction charging efficiency. Round-trip = efficiency² (default 0.81). Affects: how much grid energy actually reaches the battery (`effective_per_slot = power * hours * efficiency`), the profitability filter in "both" mode (`min_sell_price = buy_price / efficiency²`), and how much sellable energy can be extracted (`sellable * efficiency`). A too-high value (e.g., 0.95) makes the system overestimate what's available, leading to deeper drain. |

### Voltage Settings (Inverter Protection)

| Setting | Range | Default | How It's Used |
|---|---|---|---|
| **voltage_level** | 48-60V (LV) / 300-448V (HV) | 58V | Written to the inverter when entering **charge** state. This is the target charge voltage — the inverter's constant-voltage phase begins here. Higher values charge fuller but stress the battery more. Range auto-adjusts based on detected battery system. |
| **discharge_min_voltage** | 48-55V (LV) / 300-448V (HV) | 50V | Written to the inverter when entering **discharge** state. This is the voltage floor below which the inverter stops discharging. Protects battery cells from over-discharge damage. |

These voltage settings are **not used by the scheduling algorithm** — they are pure inverter protection parameters written to Modbus registers during state transitions. The algorithm works in SOC percentages and kWh; the voltages are the inverter's own safety layer.

### Reserve & Self-Consumption

| Setting | Range | Default | How It's Used |
|---|---|---|---|
| **reserve_target_pct** | 0-100% | 0 (dynamic) | Controls how much battery to keep for self-consumption. **When 0** (default): the reserve is calculated dynamically as `discharge_min + overnight_consumption`. **When > 0**: uses this fixed percentage as the floor (e.g., 50% means always keep at least half the battery). Increasing this is the most direct way to prevent the battery draining too low in "both" mode — it raises the bar that the scheduler plans around. |
| **daily_consumption_estimate** | 0-120 kWh | 10 | Fallback when no 7-day average is available. Used to estimate overnight drain, hourly consumption, and deficit calculations. |

### Power & Grid

| Setting | Range | Default | How It's Used |
|---|---|---|---|
| **power_level** | 1 - max kW (model dependent) | 5 | Base charge/discharge power. Determines energy per slot: `energy_per_slot = power * slot_hours`. Higher = fewer slots needed but more grid stress. Model limits: TREX-5 = 5 kW, TREX-10 = 10 kW, TREX-25 = 25 kW, TREX-50 = 50 kW. |
| **safe_power_management** | auto/on/off | auto | When active, monitors grid amperage per phase and reduces power to prevent overload (see Section 9). The actual power used may be lower than `power_level`. |
| **max_amperage_per_phase** | 10-63A | 16A | Grid current limit for safe power management. |

### Pricing & Arbitrage

| Setting | Range | Default | How It's Used |
|---|---|---|---|
| **grid_mode** | off/from_grid/to_grid/both | off | The master switch. Determines which algorithm runs. "off" = no grid interaction **and no automatic Modbus writes**: no state transition, no rule-1 auto window/weekday. The one exception is stopping a charge/discharge this session started when the user switches the EMS off mid-action. (`safe_power_management = on` still writes the rule-1 power limit; that is its documented "always active" override.) |
| **price_mode** | manual/auto | manual | "manual" uses a price threshold (level 1-10); "auto" uses the optimizer to pick slots. All algorithm logic described in this document runs in "auto" mode. |
| **price_threshold_level** | 1-10 | 5 | Manual mode only: maps to a price point between min and max. Slots below this charge, above this sell. |
| **arbitrage_price_delta** | 0-0.50 EUR/kWh | 0 | **Both mode only.** The minimum buy→sell spread required to trade. When > 0: charge-to-full activates only if the day's spread (max - min) clears the delta, and every sell slot must beat the buy reference by at least the delta — below the bar, **nothing is sold**. When 0 (default): automatic profitability check (trade whenever the peak covers round-trip losses on the cheapest buy). |

### Optimization & Lifecycle

| Setting | Range | Default | How It's Used |
|---|---|---|---|
| **optimization_priority** | cost/longevity/self_consumption | cost | Multi-objective strategy. **cost**: minimizes grid spend (default). **longevity**: enforces a minimum 0.05 EUR/kWh cycle cost floor regardless of the `battery_cycle_cost` setting — fewer cycles, longer battery life. **self_consumption**: multiplies the dynamic overnight reserve by 1.25×, keeping more PV-stored energy for self-use instead of selling. |
| **battery_cycle_cost_eur_kwh** | 0-0.50 EUR/kWh | 0 | Estimated cost per kWh of battery wear. Added to the minimum sell price in the profitability filter: `min_sell_price = (buy_price + cycle_cost) / efficiency²`. If you know your battery cost per cycle, enter it here to prevent unprofitable trading. When `optimization_priority = longevity`, this is raised to at least 0.05 EUR/kWh. |

### Negative-Price Strategies

These three settings control behavior during negative electricity prices (when you get paid to consume energy). They are orthogonal to `grid_mode` and compose with all modes.

| Setting | Options | Default | How It's Used |
|---|---|---|---|
| **block_export_on_negative_price** | on/off | on | When `on`, prevents the EMS from scheduling battery discharge (sell) during negative price hours. Selling at negative prices means paying the grid to take your energy. Acts as a sell-price floor of 0.0 EUR/kWh. |
| **charge_to_full_on_negative_price** | off/on | off | When `on`, adds every negative-price slot to the charge schedule regardless of the reserve target or headroom cap. Phantom-charge slots (battery already full) are kept too — the inverter/BMS will gate it. The user accepts some forced PV curtailment in exchange for guaranteed revenue at every negative-price slot. |
| **discharge_to_make_room_for_negative_price** | off/on | off | When `on`, pre-emptively discharges at the most expensive positive-price slots before a negative-price PV window to create headroom. This allows PV + grid charging during the negative window to fill the cleared battery. Works even in `from_grid` mode (which normally never discharges). SOC must never drop below `discharge_min_pct` and end-of-day SOC must remain >= `reserve_target`. |

### Inverter Rule 1 Control

| Setting | Options | Default | How It's Used |
|---|---|---|---|
| **rule1_time_window** | manual/auto | manual | `auto` writes Rule 1 start=00:00, stop=23:59 every cycle. When `manual`, the user manages the inverter's Rule 1 time window — if it's too restrictive, the EMS plans actions the inverter silently ignores. |
| **rule1_weekday** | manual/auto | manual | `auto` writes Rule 1 effective_week=0x7F (all 7 days) every cycle — on T-REX-5/6/10. On T-REX-25/50 and IVGM the mask is shared by all six rules and is never written (decision 17). |

If scheduled actions fall outside the inverter's Rule 1 window, the integration detects this and surfaces a `rule1_window_warning` banner on the EMS card.

### How These Settings Interact

The settings form a hierarchy of constraints:

```
optimization_priority  -->  Modifies cycle cost floor and reserve multiplier
        |
        v
arbitrage_price_delta  -->  Trade trigger: charging target (reserve vs full)
        |                  AND sell gate (sells must beat buy + delta)
        |
        v
reserve_target_pct  -->  The floor for scheduling AND runtime discharge (auto mode)
        |                  Written to inverter register when discharging
        v
battery_cycle_cost  -->  Raises min sell price (profitability filter)
        |
        v
efficiency_factor  -->  How much energy is actually usable (scales everything)
        |                  Sellable energy further reduced by 15% safety margin
        v
battery_discharge_min_level  -->  Hard floor (manual mode) / absolute backstop (auto mode)
        |
        v
discharge_min_voltage  -->  Hardware protection (inverter stops here regardless)
```

In auto mode, the scheduler, the runtime discharge guard, and the inverter register all use `reserve_target` as the discharge floor. The `discharge_min_level` only acts as the absolute minimum that the reserve target cannot go below.

---

## 2. Live Inputs: What the EMS Reads Each Cycle

Every 10 seconds, the coordinator gathers these inputs and feeds them to the scheduler:

| Input | Source | Used For |
|---|---|---|
| **Electricity prices (today)** | Nordpool entity | Slot-by-slot price array (24, 48, or 96 slots/day) |
| **Electricity prices (tomorrow)** | Nordpool entity (available ~13:00) | Two-day unified optimization |
| **Battery SOC** | Inverter Modbus register | Current energy in battery (converted to kWh) |
| **PV forecast today** | Forecast entity (e.g., Forecast.Solar, Solcast) | Total expected solar kWh today |
| **PV forecast remaining** | Forecast entity | Solar kWh still expected today |
| **PV forecast tomorrow** | Forecast entity | Tomorrow's expected solar |
| **PV hourly breakdown** | Forecast entity `wh_hours` / `wh_period` / `detailedHourly` / `detailedForecast` | Per-hour solar production curve (filtered by date, local time); synthesized between `sun.sun` sunrise and sunset when absent |
| **Sunrise / sunset** | `sun.sun` (`next_rising` / `next_setting`) | Window of the synthetic PV curve |
| **PV actual today** | Inverter register (`pv_day_cost_energy`) | kWh actually produced so far |
| **Consumption estimate** | 7-day rolling average, or user-set fallback | Expected daily household consumption |
| **Consumption hourly profile** | 7-day HA recorder hourly statistics (local days, kWh): each hour = the difference of the counter's END-OF-HOUR values (a fall = a reset in that hour), never HA's `change` (which carries the counters' 04:05 rollover glitch — a whole day in the 04:00 hour); hours above what the house can physically draw are left out | Per-hour average consumption pattern; rebuilt at startup (heals polluted days) |
| **Yesterday's deficit** | Stored from previous day | Carried-over shortfall (reset on grid_mode change) |

### Derived Values

From these inputs, several intermediate values are calculated before any mode-specific logic runs:

#### Current Battery Energy (kWh)
```
current_kwh = (battery_soc_pct / 100) * battery_capacity_kwh
```

#### PV Confidence Factor
Compares actual production to forecast to detect cloudy days. Uses a two-window approach with EMA smoothing:
```
cumulative_confidence = actual_produced / expected_by_now
window_confidence = (actual - expected_before_3h_window) / expected_in_3h_window
raw_confidence = max(cumulative, window)
confidence = EMA(previous_confidence, raw_confidence, alpha=0.3)
```
- `evidence_weight` ramps from 0 to 1 as expected production reaches 20% of daily total (or 3 kWh minimum)
- Early morning: confidence stays near 1.0 (not enough data to judge)
- Cloudy morning + sunny afternoon: window confidence recovers even if cumulative is low
- EMA smoothing (alpha=0.3) dampens single-hour weather oscillations
- Clamped to [0.1, 1.0]

**Forecast.solar fallback**: when the forecast service is unavailable, a rough daylight-extrapolation from today's actual production is used so the algorithm doesn't default to PV=0 and over-aggressively grid-charge.

#### Net PV Surplus
Only counts hours where solar exceeds consumption (the battery can only charge from surplus):
```
for each remaining hour:
    pv_this_hour = forecast_hourly[hour] * pv_confidence
    surplus = pv_this_hour - consumption_per_hour
    if surplus > 0:
        net_pv += surplus
```
Hours where consumption exceeds PV contribute zero (the shortfall drains the battery but can't be "banked" as surplus).

#### Reserve Target
The battery level the algorithm tries to protect. This is NOT `discharge_min` — it's higher:

**Dynamic mode** (reserve_target_pct = 0, the default):
```
overnight_hours = (24 - sunset_hour) + sunrise_hour
overnight_reserve = (consumption_est / 24) * overnight_hours
reserve_target = discharge_min_kwh + overnight_reserve
```
Sunset/sunrise are derived from the PV hourly profile (last/first hour with >0.1 kWh) — the forecast's own curve, or the synthetic one, which since Oct 2026 runs between `sun.sun`'s sunrise and sunset.

When `optimization_priority = self_consumption`, the overnight reserve is multiplied by 1.25× to keep more PV energy for self-use.

**Fixed mode** (reserve_target_pct > 0):
```
reserve_target = max(reserve_target_pct * capacity, discharge_min_kwh)
```

**Example**: 60 kWh battery, 35% discharge min, 38.5 kWh/day consumption, sunset 19:00, sunrise 07:00
- discharge_min_kwh = 21.0 kWh
- overnight = (38.5/24) × 12 = 19.3 kWh
- reserve_target = 21.0 + 19.3 = 40.3 kWh (67% of battery)

**Important**: The reserve target is always computed, even when `grid_mode = off` or there's no price data. The frontend's "night target" line and "overnight need" stat read these values to show the user how much battery is needed for overnight, regardless of whether the scheduler is active.

#### SOC Trajectory Projection
Simulates battery level forward through every remaining slot, assuming NO charge/discharge actions — just PV production minus consumption:
```
for each remaining slot:
    pv_this_slot = hourly_pv[hour] * confidence * (slot_minutes / 60)
    consumption_this_slot = hourly_consumption[hour] * (slot_minutes / 60)
    projected_soc += pv_this_slot - consumption_this_slot
    track min_projected and max_projected
```

When calculating the charge energy per slot, the inverter's maximum power caps the grid contribution:
```
grid_kw = min(safe_power_kw, max(0, inverter_max_power_kw - pv_kw))
```
This prevents the SOC prediction from assuming unrealistic charge rates (e.g., 8 kW grid + 7 kW PV = 15 kW on a 10 kW inverter).

`safe_power_kw` is the user's **Power Level**, not the live safe-power limit. The grid-current protection's cut (down to 1 kW while the house draws heavily) governs what the inverter is told now and recovers by itself when the load goes; planning every remaining slot of today and tomorrow at it made each slot an eighth as useful, so the selector booked eight times the slots and reached into the evening and night for them. If the cut persists, the battery lags its plan and the next re-plan books what is missing.

This gives:
- `min_projected`: lowest SOC the battery will hit if we do nothing
- `max_projected`: highest SOC the battery will reach (usually midday from solar)

---

## 3. Mode: `from_grid` (Buy Only)

**Goal**: Charge the battery from the grid at the cheapest possible prices, but only enough to survive overnight.

> A battery below Min SOC is not charged by force: its gap is part of the
> deficit (decision 0).

### Step 1: Calculate Energy Deficit

Two deficit estimates are computed; the worse one wins:

**Snapshot deficit** (how short are we RIGHT NOW?):
```
battery_shortfall = max(0, reserve_target - current_kwh)
snapshot_deficit = max(0, battery_shortfall - net_pv)
```

**Predictive deficit** (will we dip below reserve at ANY future point?):
```
predictive_deficit = max(0, reserve_target - min_projected)
```

**Solar protection**: If `max_projected >= 95% of max_battery_kwh`, set `predictive_deficit = 0`. Rationale: solar will fill the battery, grid charging would waste money/energy.

```
base_deficit = max(snapshot_deficit, predictive_deficit)
```

**Yesterday's carryover**: If there was an unmet deficit yesterday AND the battery is still short:
```
carryover = min(yesterday_deficit, battery_shortfall - base_deficit)
energy_deficit = base_deficit + carryover
```

### Step 2: Select Cheapest Charge Slots (Unified Two-Day)

The algorithm pools today's remaining slots with tomorrow's slots (if prices are known), sorts by price, and accumulates the cheapest ones until their **actually-achievable** charge energy covers the deficit:

```
per-slot achievable energy:
    grid_kw  = min(safe_power_kw, max(0, inverter_max_kw - pv_kw_at_hour))
    slot_kwh = grid_kw * slot_duration_hours * efficiency

accumulate cheapest-first until sum(slot_kwh) >= energy_deficit
```

This is **power-aware**: with a high charge power the deficit is covered by just the few cheapest slots (the battery loads fast — no need to start early on more expensive slots), while midday slots where PV throttles or saturates the inverter count their reduced (or zero) deliverable energy. A PV-saturated slot is skipped entirely instead of being burned as a no-op "charge" slot.

All negative-price slots are always selected (you get PAID to charge).

**Headroom constraint**: Prevents over-charging when PV will also fill the battery:
```
headroom = max(0, max_battery_kwh - current_kwh - net_pv_surplus)
max_today_slots = floor(headroom / effective_per_slot)
```
Excess today slots are replaced with tomorrow slots when possible. Negative-price slots pass through the headroom cap (they are profitable to consume).

**Today vs tomorrow — keep today's charge when it beats tonight's grid**: When the unified pool hands today's deficit to cheaper tomorrow slots, each unused today slot is re-checked against what deferring really costs. Deferring is safe (the inverter switches the house to grid passthrough at `discharge_min_kwh`) but not free: the house buys from the grid at tonight's prices. The algorithm projects the battery without today's charging up to tomorrow's first planned charge and collects the grid kWh drawn at the floor. A today slot keeps the deficit when `price / efficiency²` is below the average price of the grid kWh it would displace (the earliest ones after it). Earliest slot first among equal prices — fill the battery as soon as possible. The same amount of tomorrow's dearest charging is then dropped. When today is dear (e.g. a 0.30 evening slot, 0.37 after losses, against a 0.30 night) charging still defers to tomorrow. `self_consumption` keeps its stronger rule: today's whole deficit is always charged today.

**Self-consumption top-off** (`optimization_priority = self_consumption` only): after the deficit is covered, the battery is filled toward max SOC from slots cheap enough to beat round-trip losses (`price <= efficiency² × mean remaining price`). It is bounded by **two** caps, and takes the smaller:

```
physical headroom = max_battery_kwh - current_kwh - net_pv_surplus - already committed
horizon need      = (rest-of-today + tomorrow consumption)
                  - (rest-of-today PV + min(0.8 × pv_forecast_tomorrow, tomorrow consumption))
                  - (current_kwh - min_kwh)
```

The horizon need answers "is there actually a shortfall left for this energy to cover before tomorrow's sun has refilled the battery?". When it is `<= 0`, nothing is bought: the energy would sit through a whole solar day, lose the round trip, and then displace free PV. This is what stops a big-solar-tomorrow day from filling the battery with expensive grid (see decision #15). It bounds the **discretionary** top-off (and the week's-price store, decision 0) only — the deficit and the reserve target are untouched.

**Charge-to-full on negative price**: When `charge_to_full_on_negative_price = on`, every negative-price slot in the remaining window is added to the charge set after normal selection (deduplicated).

### Step 3: SOC Validation

Simulates the battery forward through every slot WITH the selected charge actions. If any charge slot would push SOC above battery capacity, it's removed (most expensive first).

**Phantom-charge detection**: When a charge slot starts with the battery already at capacity (SOC >= capacity - 0.01 kWh), the slot is dropped regardless of price — the inverter physically cannot store the energy. Exception: when `charge_to_full_on_negative_price = on`, phantom-charge slots are kept (user explicitly accepts this).

**PV-caused overflow**: When PV alone would fill the battery (surplus >= 90% of remaining capacity), negative-price slots are preserved even during overflow — the overflow is PV-caused, not grid-caused, and the negative-price income is pure profit. When PV alone is insufficient, negative-price charge slots are pruned to prevent forced grid export at penalty rates.

### Step 4: Discharge-to-Make-Room (Optional)

When `discharge_to_make_room_for_negative_price = on`, a post-processing step runs after charge selection. It walks the SOC trajectory forward; whenever a negative-price slot with PV surplus would overflow the battery, it schedules discharge in the **most expensive earlier positive-price slot** to create headroom.

Constraints:
- SOC must never drop below `discharge_min_pct` (hardware safety)
- End-of-day SOC must remain >= `reserve_target` (overnight coverage)
- Temporary dips below reserve during the day are allowed — the negative-window PV will refill the battery

This is the only way `from_grid` mode can schedule discharge slots.

### Result
A set of slot indices marked "charge" (and optionally "discharge" for make-room).

---

## 4. Mode: `to_grid` (Sell Only)

**Goal**: Sell battery energy to the grid at the highest prices, while keeping enough for overnight self-consumption.

### Step 1: Calculate Sellable Energy

Uses the SOC trajectory projection to find the peak battery level, with a 15% safety margin to account for forecast/consumption errors and the gap between peak SOC time (midday) and discharge time (evening):
```
sellable = max(0, max_projected - reserve_target) * efficiency * 0.85
```

Key point: `max_projected` is the PEAK SOC from the passive trajectory. If PV pushes the battery to 95% at noon, that's the peak, even though by evening the battery may be at 60%. The sellable energy is the amount ABOVE the reserve target at that peak, scaled by efficiency and the safety margin.

### Step 2: Select Most Expensive Sell Slots

```
slots_needed = ceil(sellable / energy_per_slot)
sorted by price descending
select top N
```

Only positive-price slots are considered. When `block_export_on_negative_price = on` (default), negative-price slots are excluded (selling at negative prices means paying the grid).

### Step 3: SOC Validation

Simulates forward with discharge actions. **Critically, the floor used here is `reserve_target`, not `discharge_min_pct`.** If any discharge would cause SOC to drop below reserve_target, the least profitable discharge slot is removed. **Among equal prices the latest is removed** (likewise, overflow pruning removes the latest of equally-dear charge slots): the plan is re-made every poll, and removing the earliest made an equal-priced peak or cheap window slide forward with the clock — selling only in the last hour of the peak, dropping the slot being executed.

### Result
A set of slot indices marked "discharge".

---

## 5. Mode: `both` (Buy + Sell)

**Goal**: Buy cheap, sell expensive, while maintaining self-consumption reserve.

### Step 1: Calculate Energy Deficit (Same as `from_grid`)

Identical logic: snapshot + predictive deficit, solar protection, yesterday carryover.

### Step 2: Arbitrage Check (the trade trigger)

Two regimes, depending on whether you set an explicit spread requirement:

**`arbitrage_price_delta > 0`** — the delta is the explicit trade trigger:
```
if (max_remaining - min_remaining) >= arbitrage_price_delta:
    arbitrage_active = True
    energy_deficit = max(energy_deficit, max_battery_kwh - current_kwh - net_pv)
else:
    # No trading: no charge-to-full, and the sell side (Step 5) is
    # gated at buy_reference + delta — typically zero sells.
```
**This changes the goal from "charge to reserve target" to "charge to 100%"
— but only when the spread you demanded actually exists.**

**`arbitrage_price_delta = 0`** (default) — automatic profitability check:
arbitrage activates whenever the peak price covers round-trip losses on the
cheapest buy (`peak >= cheapest / efficiency²`). Selling then only needs to
clear the round-trip + cycle-cost floor per slot.

### Step 3: Calculate Sellable Energy

A 15% safety margin is applied to all sellable calculations to account for consumption/PV forecast errors:
```
if arbitrage_active:
    sellable = (max_battery_kwh - reserve_target) * efficiency * 0.85
else:
    sellable = (max_projected - reserve_target) * efficiency * 0.85
```

### Step 4: Select Charge Slots (Same as `from_grid`)

Uses `select_unified_charge_slots` with the (potentially inflated) deficit.

### Step 5: Select Sell Slots with Profitability Filter

This is the key difference from `to_grid`. A minimum sell price ensures round-trip profitability, including battery wear cost:
```
max_buy_price = max price among selected charge slots
min_sell_price = (max_buy_price + battery_cycle_cost) / (efficiency * efficiency)
```
Only slots with `price >= min_sell_price` are eligible for selling.

**Arbitrage delta sell gate**: when `arbitrage_price_delta > 0`, the floor is
raised to `max(min_sell_price, buy_reference + delta)`, where buy_reference
is the most expensive scheduled charge slot (or the cheapest remaining price
when nothing is scheduled to buy). A 20 ct delta with buys at 0.05 means no
slot below 0.25 is ever sold — if no slot qualifies, nothing is sold at all.

When `block_export_on_negative_price = on` (default), negative-price slots are additionally excluded.

**Example**: If cheapest charge was at 0.05 EUR/kWh, efficiency is 0.90, and cycle cost is 0.02 EUR/kWh:
- Round-trip efficiency = 0.81
- min_sell_price = (0.05 + 0.02) / 0.81 = 0.086 EUR/kWh
- Only sell at slots priced above 0.086

Then picks the most expensive eligible slots, up to `sell_needed`.

### Step 6: SOC Validation (Combined)

**This is the critical safety step.** Runs a single forward simulation with BOTH charge and discharge slots active:

```
for each remaining slot in time order:
    delta = pv_per_slot - consumption_per_slot
    if slot is charge: delta += energy_per_slot * efficiency
    if slot is discharge: delta -= energy_per_slot
    soc += delta

    if soc < reserve_target: remove least profitable discharge
    if soc > battery_capacity: remove most expensive charge
```

The validation iterates until no violations remain. The floor is `reserve_target` (not `discharge_min_pct`).

---

## 6. Two-Day Unified Optimization

When tomorrow's prices are available (typically from ~13:00), the algorithm creates a unified pool:

```
combined_pool = today_remaining_slots + tomorrow_all_slots
sort by price ascending
pick cheapest to cover total_deficit (today + tomorrow)
```

**Tomorrow's deficit** is calculated independently:
```
tomorrow_reserve_target = discharge_min_kwh + night_after_tomorrow   # midnight → sunrise
projected_midnight_soc = current_kwh + net_pv + today_charge - drain_to_midnight
daytime_gap = max(0, tomorrow_consumption - tomorrow_pv)
tomorrow_pv_surplus = max(0, tomorrow_pv - tomorrow_consumption)
tomorrow_deficit = max(0, tomorrow_reserve_target + daytime_gap - projected_midnight - tomorrow_pv_surplus)
```

The reserve is the one held at the **end** of tomorrow, so it covers that night only from **midnight** to sunrise — tomorrow's own evening is already in `tomorrow_consumption`. Consumption (tonight's drain, tomorrow's day and that night) comes from the **hourly profile** when one exists, the same profile today's reserve and the trajectory use; the flat daily average is the fallback. (Until Oct 2026 the reserve was a full sunset-to-sunrise night at the flat average: the evening was counted twice and a daytime-heavy house's night overstated — on a customer's inputs 18.7 kWh of need where the energy balance said about none, and self-sufficiency booked 28 slots for it. `self_suff_dull_tomorrow_*` scenarios.)

The tomorrow reserve target honours the same settings as today's: a fixed `reserve_target_pct` floor when set, and the `self_consumption` priority's 1.25× boost.

This means if tomorrow has very cheap overnight prices, the algorithm may delay charging to tomorrow rather than buying at today's more expensive prices.

---

## 7. Runtime Execution (Every 10 Seconds)

The schedule is recalculated periodically. Every 10 seconds, the coordinator:

1. Reads current battery SOC from inverter
2. Determines current time slot index
3. Checks if current slot is in the schedule
4. Determines desired state (charging/discharging/idle)
5. If state differs from current, writes Modbus registers

### Skip-Recalc Optimization

A hash of the schedule inputs (grid mode, SOC to 0.1%, today's and tomorrow's prices, today's and **tomorrow's** PV forecast, PV actual, yesterday's deficit, slot overrides, safe power, EV strategy, engine, this week's price) is computed each cycle. When the hash and the current slot index are both unchanged from the previous cycle, the expensive schedule recalculation is skipped entirely. The hash resets on grid_mode changes, and the recalc always runs on a slot boundary.

This is what makes the EMS react to new information as it arrives rather than on a fixed timer: tomorrow's prices publishing (~13:00), a revised solar forecast, or the SOC moving because an EV started charging all change the hash and trigger an immediate re-plan on the next 10 s tick. `pv_forecast_tomorrow` was added to the hash in Sept 2026 — it became a first-class input to *today's* plan when the self-consumption top-off gained the horizon-need cap (decision #15), so a front moving in must re-plan today immediately instead of waiting for the next slot boundary.

Sustained-load detection is separate and deliberately slower: the coordinator only hands the algorithm a `predicted_soc_pct` (which enables the consumption-deviation correction) once the actual SOC has run significantly below the predicted trajectory for `DEVIATION_MIN_DURATION_S` = **30 minutes**. That filters kettles and oven preheats while still catching a real EV or air-conditioning load, and it resets the moment consumption returns to trend. **In practice it does not engage (Dec 2026 audit, decision 17)**: the trajectory it compares with is replaced by every re-plan, and a moving SOC is what triggers the re-plan.

### Slot Override Validation

Users can manually override slot actions via the EMS card (click a slot to force charge/discharge; hovering or touching it shows its time and price). Overrides are the user's explicit intent and **outrank the EMS's own slots** (`ems.merge_slot_overrides`):

- Overrides the grid mode cannot execute are ignored (from_grid: charge only; to_grid: discharge only).
- The merged schedule is validated against the battery bounds (`_validate_schedule_soc`). If an override would be rejected, the EMS gives up its own slots first — its dearest charge (or cheapest discharge) slot, one at a time — and re-validates.
- **An override is never pruned**, even when overrides alone exceed what the battery can take. The inverter's rule-1 SOC register ends a charge at max SOC (and a discharge at the floor), so an override the battery cannot fully use simply ends early. EMS slots may never add to such an excess. (Pruning kept the *last* override slots and re-pruned the executing slot every poll — see CLAUDE.md 8f.)
- Overrides carry the **date** they were set on. At a day change, tomorrow's overrides become today's only when that date is yesterday; a restart on the same day leaves them where they are; older ones are cleared (HA was off for a day). Before this, every HA restart rotated tomorrow's overrides onto the current day.
- **Manual price mode executes overrides too**: an override on the current slot wins over the price threshold (charge needs from_grid/both and SOC below max; discharge needs to_grid/both and SOC above min), and the displayed manual schedule includes them.

### Charge Execution

When the current slot is a scheduled charge slot (or a charge override) the coordinator charges — there is no "defer for a cheaper later slot" check (removed June 2026; the optimiser already schedules only the cheapest slots it needs, see CLAUDE.md C3).

A started charge is held for at least 15 minutes or +5 % SOC (minimum charge commitment), so a re-plan cannot flicker it off and on.

**A full battery stays in charging for the rest of the slot.** Rule 1's SOC register (= max SOC) stops the inverter there and the house runs on grid, as the slot intended. Switching to idle instead would put the house back on the battery, drop it to 99.9 %, and re-arm the charge on the next poll — a full rule rewrite every poll. The same holds in manual price mode once charging. Entering charging still requires SOC below max.

### State Transitions (What Gets Written to the Inverter)

| State | econ_rule_1_enable | SOC limit | Voltage | Power |
|---|---|---|---|---|
| charging | 1 | `battery_charge_max_level` (e.g., 100%) | `voltage_level` (e.g., 58V) | `safe_max_power` (W) |
| discharging (manual) | 2 | `battery_discharge_min_level` (e.g., 20%) | `discharge_min_voltage` (e.g., 50V) | `safe_max_power` (W) |
| discharging (auto) | 2 | `reserve_target_pct` (e.g., 70%) | `discharge_min_voltage` (e.g., 50V) | `safe_max_power` (W) |
| idle | 0 | *(not written)* | *(not written)* | *(not written)* |

In auto mode, the inverter's SOC floor register is set to the computed `reserve_target_pct` rather than `discharge_min_level`. This means the inverter hardware itself enforces the same floor the schedule was planned around, even if the coordinator's polling cycle is delayed.

Secondary register writes (SOC, voltage, power, date) that fail are logged as warnings instead of silently ignored.

### SOC Boundary Enforcement in `_determine_energy_state`

Before entering a state:
- **Charging**: only if `battery_soc < charge_max` (e.g., < 100%)
- **Discharging (manual)**: only if `battery_soc > discharge_min` (e.g., > 20%)
- **Discharging (auto)**: only if `battery_soc > max(discharge_min, reserve_target_pct)` (e.g., > 70%). If SOC has dropped to or below the reserve target, the discharge slot is skipped and logged.

If SOC hits the limit mid-slot, the state transitions to idle on the next 10-second cycle.

### Anti-Conflict Guard (Discharge Hysteresis)

Prevents discharge during grid import (e.g., EV charging pulls from grid while the battery is selling — a wasteful round-trip). Uses three-tier hysteresis to avoid flipper behavior:

| Condition | Action |
|---|---|
| Small/moderate import (200–2000W) | Must persist ≥ 2 consecutive cycles (~20s) before suppression |
| Large import (> 2000W) | Suppresses immediately (genuine sustained draw) |
| After a suppression | Discharge is held off for 5 minutes, then retried once |
| Idle did not lower the import (below half the import that tripped the guard), two suppressions in a row | The guard is off until restart; discharge runs as planned |

This prevents the inverter from flipping between discharge → idle → discharge on short load spikes (kettle, microwave, EV startup) **and** under a sustained heavy load: once idle, the battery covers the house in self-use and the import disappears, so without the hold the guard would let discharge straight back in and suppress it again every poll for as long as the load runs.

That premise holds only for a house wired to the inverter's **output**.  A house wired on the **grid side** (between the meter and the inverter, issue #239) is covered by the battery only while rule 1 discharges; idle covers nothing and the import grows.  So, 30 s after a suppression, the guard averages two idle readings: below half the tripping import, idle helped and the hold stands; otherwise it resumes the discharge, and after two such suppressions in a row it stays off for the session.  One misleading reading (a load switching on just then) is forgotten when the next suppression shows idle helping.

### Midnight Rollover

The day-rollover block records **yesterday's** consumption (from the recorder's hourly statistics when it has them — that is also where the hourly profile comes from — else the day register spread flat), resets yesterday deficit and SOC history, and rotates slot overrides (by their date stamp, see Slot Override Validation) — but does NOT force the inverter to idle. The normal cycle re-determines the desired state, so valid charge/discharge actions continue across midnight (e.g., a customer selling overnight to clear the battery before negative-midday PV).

When an action is running at midnight, rule 1's start/stop **date** (T-REX-5/6/10) is rewritten to the new date — otherwise the rule would still carry yesterday's date and the inverter would stop obeying it while the EMS believes it is still active. The rollover bookkeeping also runs on the first poll after every start, but that first poll neither rotates same-day overrides nor rewrites the rule date.

The Economic-mode watchdog judges the inverter by the current poll's read, so it fires only on a real drop (the Felicity app, a power blip) and never right after the EMS's own transition.

### Modbus Staleness Guard

If the last successful Modbus read was more than a configurable threshold ago, the scheduler refuses to re-plan — it keeps the last valid schedule rather than making decisions on stale data.

A single poll that misses the SOC's register group is not "stale": the last SOC read is used for `max(60 s, 3 polls)` (decision 17).

### Unresponsive Inverter Backoff

When **3 consecutive** register reads get no response at all (a timeout, not a Modbus exception reply), the poll cycle is abandoned:

- **Nothing read this cycle** → the update fails (entities go unavailable, the EMS does not run, nothing is written) and polling pauses for 30 s, doubling per failed attempt up to 5 min. The Modbus socket is closed so the next attempt reconnects. During setup this makes HA retry the setup itself instead of hanging on it.
- **Some groups answered earlier in the cycle** → the rest of that cycle is skipped and the partial data is used; no pause.
- The first successful read clears the pause.

An exception *reply* (e.g. illegal address) counts as a live link and resets the streak.

### Non-Responding Read Groups

The full register map is always polled in large contiguous chunks — deliberately, because on 2400-baud T-REX links the request count dominates poll time. The register-set option does not change this.


When a read gets no response while other reads in the same poll succeed, the link is fine and that read is the problem (a silent address, or a frame too large for a slow gateway). It is split in half for the next poll; halves that answer stay split. A single register that still gets no response in 3 polls is no longer polled until the integration reloads (one warning). If both halves of a split block stay silent, the whole block is dropped after 3 polls (the model does not have it). A dead link never triggers this: with nothing answered, the backoff above applies instead.

**A register that has answered even once is never dropped** — then the misses are the link's, not a missing address. Misses count only when consecutive (a successful read resets them), and a block that answered before is split no further than 9 registers (one T-REX-5 ECO rule), so a flaky link polls it in short reads that get through instead of fragmenting it into single registers. (Oct 2026, #209: the T-REX-5's ECO block at 8568 exists — the reporter dumped all 4 rules × 9 registers — but a 2400-baud gateway link failed 36-register reads 80–95 % of the time and 9-register reads ~20 %. Misses used to accumulate over the whole uptime, so the old rule would eventually have dropped the block, and with it `econ_rule_1_enable`, the register the EMS controls a 5K through.)

Each poll records its duration, reads answered / timed out and pymodbus's silent retries; a poll slower than twice the update interval logs one warning per hour. Both are in Download diagnostics.

---

## 8. Rule 1 Window Conflict Detection

Every cycle, `_check_rule1_window_conflict` compares the set of intended action slots against the inverter's Economic Rule 1 time window (start_time, stop_time) and effective weekday mask.

- `start_time == stop_time` is treated as "all day"
- A full 0x7F weekday mask means "all days"
- The mask is read through the model's own register: `econ_rule_1_effective_week` on T-REX-5/6/10, `eco_effectiveweek` (all six rules) on T-REX-25/50 and IVGM.
- Weekday mapping: from the model's map (bit 0 = Sunday where the map names the days). Where it does not (IVGM — only 127 has been seen), a mask other than 0x7F is reported as "restricted" without naming days.
- The log gets the warning once a day per window; the card shows the banner for as long as the conflict lasts.

Any mismatch produces a `rule1_window_warning` attribute on `schedule_status`, rendered as a banner in the EMS card. This prevents the silent failure where the EMS plans to act, writes the register, but the inverter ignores it because the action falls outside its configured Rule 1 window.

---

## 9. Safe Power Management

Monitors grid current per phase and adjusts inverter power to prevent overcurrent. **While the battery charges, a car with current steps gives way first, then the battery, and loads are switched off last** (maintainer decision, 1 Jan 2027; until then the battery went first):

| Priority | Action | Detail |
|---|---|---|
| **1st** | EV charger current step-down | Battery charging, a phase over the limit, and the car is on that phase (`flexible_load_1_phase`; unknown = the busiest): down in **one step** to the highest current step that brings its phase to 90 %, else its lowest step.  A second step within `EV_STEP_AGAIN_S` (120 s) goes straight to the lowest.  **Not during an EV Boost** — then the battery gives way first. |
| **2nd** | Battery power reduction | What is still over after the car's step comes off the rule-1 power limit **in the same poll, in one step**: `ceil((expected current − 0.9 × limit) × 0.230 × phases)` kW, never below 1 kW.  Also when the car cannot help: no current steps, off, already at its lowest, on another phase, boost, or the battery is discharging. |
| **3rd** | Loads off | Only with the battery at its 1 kW minimum (or idle) and a phase still above 95 %: a car above its lowest step is stepped down first (one step, then 30 s for it to follow), then active flexible loads **on that phase** are turned off in shed-priority order — highest number sheds first (3 before 2 before 1). One load per cycle. |

**Maintainer rule (23 Oct 2026): the rule-1 power limit stays at the user's Power Level and is written only when a phase is over the limit; it returns to the Power Level as soon as that fits.**  **While it does not fit, the battery gets the highest level that does (1 Jan 2027: home battery before the car).**

| Grid Condition | Response |
|---|---|
| A phase > 100 % of max amperage, battery charging/discharging above 1 kW | While charging: car down first, the battery cut in the same poll for what is left; otherwise the battery alone.  Target: the busiest phase at 90 % (`SAFE_POWER_TARGET`) |
| A phase > 95 % of max amperage, battery at its 1 kW minimum (or idle) | Step the EV down / shed a load |
| Below the Power Level, battery charging/discharging | Back to the Power Level in one write once the measured current plus the restored kW (`1000 / (230 × phases)` A per kW) stays ≤ 90 % — a shed load that fits returns first |
| …and the Power Level does not fit | Up to the highest whole-kW level that keeps the busiest phase ≤ 90 %, sized on the **highest** current of the last `SAFE_POWER_ROOM_WINDOW_S` (120 s), so a load that cycles is not followed.  That series restarts after a cut, a raise, or a flexible load stepped down / shed (each + 30 s) |
| Within 30 s of a raise (battery limit, a load switched on, EV current up) | No further raise of either, and no shed load back (the EV current also waits while the battery still has room to take) — the current read does not show the raise yet.  A cut is still made at once |
| Battery idle (EMS on) | **Nothing written** — the limit does nothing in idle; the next charge/discharge transition writes the Power Level.  (The TREX-25/50/IVGM idle transition's deliberate `econ_rule_1_power = 0` stays.)  Loads may still be shed above 95 %. |
| Within 30 s of a cut or an EV step-down | Nothing — the inverter is still ramping down, so the current read is from before (`SAFE_POWER_SETTLE_S`) |
| Anything else | Nothing written |

With `grid_mode = off` and `safe_power_management = on` the EMS state is always idle while the inverter's own rules may be charging, so there the battery is treated as running: cut and return as above.

Before 23 Oct 2026 it cut from 80 % of the limit, aimed at 80 %, climbed back 1 kW per poll below 70 % (also in idle) and acted on readings taken before the inverter had followed the last write: on an 18 A install, 518 limit writes in an afternoon, the battery see-sawing 1 ↔ 8 kW.

**A shed load stays off.** A load switched off by safe power is held off for at least 5 minutes, and after that it is switched back on only when the grid current on **its phase** plus the load's own current (`rated kW / (voltage × phases)`) stays under 95 % of the limit — its phase is *EV Charger Grid Phase* (`flexible_load_1_phase`, L1/L2/L3) for a one-phase load 1, and the **busiest** phase when that is `unknown` (the default), for a three-phase load, and for loads 2-3; otherwise it is re-checked every minute. The schedule cannot override the hold. (Before Oct 2026 the flex-load actuation, later in the same cycle, switched a shed load straight back on, so the shed never took effect and the battery reduction it replaced never happened: 18 A limit, 23–28 A measured.)

Recovery runs in reverse: a shed load that fits comes back first, and only then does the battery limit go up: to the user's Power Level when it fits, else to the highest level that does.  In a charge slot with the EV on a tight connection that means the battery gets its Power Level back and the EV waits until it fits.

**Why one step.** A battery kW is spread over the inverter's phases, so cutting 1 kW lowers each phase by `1000 / (230 × phases)` A (4.3 A on a 1-phase model, 1.45 A on a 3-phase one; phases per model in `const.INVERTER_PHASES`). Cutting exactly the excess in one write brings the current inside the limit on the next cycle; the old 2 kW-per-cycle staircase took ~40 s to come down from 8 kW, over the limit the whole time. The way back up is one write too (23 Oct 2026; to what fits since 1 Jan 2027).

---

## 10. Flexible Load Control

Up to 3 controllable loads (EV charger, boiler, pool pump) can be managed by the EMS. Loads are assigned in the integration options flow (entity picker dropdowns for switch and current entities).

### Scheduling

`_schedule_flexible_loads()` in ems.py activates loads as an overlay on the battery schedule — they don't affect the battery plan itself. Each enabled load with a switch entity is scheduled into slots matching any of (per strategy, see `ev_charge_strategy`):

- **Battery charge slots** — the grid feeds the house, the battery and the load, at the cheapest prices of the plan. No other slot counts as cheap: elsewhere the inverter is in self-use, so the battery would serve the load and the cheap price would never be paid (issue #218). **A battery planned at Min SOC does not open a slot (Dec 2026)**: it used to, up to the dearest charge price, so one marginal 0.31 battery slot let the car charge from 13:30 at 0.31 ahead of the battery's own 0.19–0.29 evening — against "home battery first, the car after" — and it assumed the inverter stops at Min SOC, which the EMS does not make it do. With no charge slot at all nothing is cheap.
- **Negative-price slots** (paid to consume).
- **PV-surplus slots that fit the load (Oct 2026).** The surplus per slot is the forecast PV × today's confidence minus the house's **hourly profile** (flat average only without one), and a slot counts for a load only when it covers that load's **minimum power** — the lowest current step of a stepped charger, else its running power (default current / rated kW).  It used to be `pv_hour > consumption_est/24` for every load: on #218's install the EV ran 16 A from 07–08 h to 18–19 h and took 35 % of its energy from the battery.  Tomorrow's overlay uses the forecast as given (today's confidence says nothing about tomorrow).

**Planned current.** For a charger with current steps, `ScheduleResult.load_currents` gives the planned amps per slot: in a slot it runs for the sun alone, the highest step the surplus covers (capped at its default current); otherwise its default current.  The coordinator sets it when the charger switches on and once per slot after that; raising it must leave the measured current on its phase under 95 % of the limit (the same test a shed load's return uses), and within a slot safe power's step-down has the last word.

**Still additive.** The battery plan and `soc_trajectory` do not include the load.  With the fit rule a solar run no longer drains the battery, and the cheap-slot rule keeps a cheap run on the grid, so the remaining gap is a load running in a charge slot alongside the battery (both from the grid — the grid-current budget is safe power's, at run time).  Not done: a live guard that switches a solar-only charger off when the battery feeds it — it needs a battery-power reading whose sign and scale are verified per model.

### Actuation

`_actuate_flex_loads()` runs every 10-second cycle. For each load, it compares `should_be_on` (load scheduled for current slot?) with the current state and calls `switch.turn_on` / `switch.turn_off` via HA services.

For the EV charger (load 1), when turning on, the current is set to `default_current` via the assigned current entity (`number.set_value` or `select.select_option`).

**After a restart** the integration reads each load's real state from its switch entity before acting, the first time it sees the load (`on`/`off` only — `unavailable` leaves it unknown). A charger found on in a slot that is not scheduled is switched off; one found on in a scheduled slot is left alone. (The state used to be in memory only, so after a restart every load read as off: a charger left running was never switched off and the card showed it off.)

### EV Boost Override

A one-press "+1 hour" override that forces the EV charger on at maximum current regardless of the EMS schedule:

- **EV Boost +1h button**: Each press adds 1 hour from `max(now, current_boost_end)`, so presses stack.
- **EV Boost Cancel button**: Immediately cancels any active boost.

During a boost:
1. Charger is forced on at max current (highest step in `current_steps`).
2. Normal schedule is bypassed for the charger.
3. Safe Power Management can still step down current but will NOT fully shed the charger.
4. Boost expires automatically when the timer runs out.
5. The boost's end time is persisted (wall-clock), so a Home Assistant restart during a boost resumes it with the time that was left; a boost that ended while HA was down is not restored.

---

## 11. SOC History and SOH Tracking

### SOC History

The coordinator records battery SOC at each slot boundary in `_soc_history`. The frontend draws a solid line for actual past SOC and a dotted line for the projected future trajectory.

### Cycle Counting and SOH Estimation

`_track_cycle_throughput()` accumulates positive/negative SOC deltas (kWh) each cycle, with a 0.5% jitter floor to filter noise.

```
equivalent_full_cycles = min(total_charged_kwh, total_discharged_kwh) / battery_capacity_kwh
SOH = max(0.80, 1.0 - cycles × 5e-5)
```

This is a conservative LFP degradation curve. The SOH factor multiplies the nominal `battery_capacity_kwh` before EMSConfig is constructed — ems.py treats the capacity as already-effective. Persisted in the consumption store so it survives restarts.

---

## 12. Design Notes

### Sellable Energy Safety Margin

The sellable calculation uses `max_projected` (the peak SOC from the passive trajectory, usually midday). Discharge slots typically fire in the evening when prices are highest, by which time the battery has drained from afternoon consumption. To account for this timing gap, plus PV forecast uncertainty and consumption estimate errors, a 15% safety margin is applied:

```
sellable = max(0, peak_soc - reserve_target) * efficiency * 0.85
```

This means the system schedules fewer discharge slots than the theoretical maximum, leaving buffer for real-world conditions.

### Three Layers of Discharge Protection (Auto Mode)

In auto mode, three independent mechanisms prevent the battery from draining below the reserve target:

1. **Schedule planner** (`ems.py`): SOC validation simulates every slot forward and prunes discharge slots that would cause SOC to drop below `reserve_target`.
2. **Runtime guard** (`coordinator.py` — `_determine_energy_state`): Before entering discharge, checks `battery_soc > max(discharge_min, reserve_target_pct)`. If SOC has already fallen to the reserve, the slot is skipped.
3. **Inverter register** (`coordinator.py` — `_transition_to_state`): The inverter's `econ_rule_1_soc` register is set to `reserve_target_pct` (not `discharge_min_level`), so the inverter hardware itself stops at the intended floor even if polling is delayed.

In manual mode, `discharge_min_level` is used at all three layers.

### Arbitrage Mode Considerations

When the spread requirement is met (`arbitrage_price_delta > 0` and the day's spread clears it, or delta = 0 and the automatic profitability check passes), the system charges to full capacity and sells everything above reserve. This is inherently more aggressive than normal operation. The three protection layers above still apply, but margins are thinner. Users experiencing unwanted selling should consider:
- **Raising `arbitrage_price_delta`** — it is the trade trigger: sells must beat the buy price by at least the delta, so e.g. 0.15 EUR/kWh stops all trading on narrow-spread days
- Setting `battery_cycle_cost_eur_kwh` (or `optimization_priority = longevity`) to raise the per-slot sell floor
- Increasing `reserve_target_pct` to keep a larger buffer
- All changes can be combined

### Negative-Price Strategy Composition

When both `charge_to_full_on_negative_price` and `discharge_to_make_room_for_negative_price` are on:
1. Make-room discharges are scheduled before negative windows (sell at peak)
2. Charge slots fire during the negative windows (paid to consume)
3. Net effect: maximum profit on negative-price days (discharge at peak + buy at negative + PV fills the cleared battery)

---

## 13. Summary Decision Flowchart

```
START (every 10 seconds)
  │
  ▼
Read battery SOC, prices, PV, consumption
  │
  ▼
Input hash unchanged AND same slot? ──yes──▶ Skip recalc, use cached schedule
  │ no
  ▼
grid_mode == "off"? ──yes──▶ Compute reserve (informational) → IDLE
  │ no
  ▼
Recalculate schedule
  │
  ├── from_grid: deficit = max(snapshot, predictive) + carryover
  │     pick cheapest slots to cover deficit
  │     + make-room discharges (if enabled)
  │
  ├── to_grid: sellable = (peak_soc - reserve) * efficiency * 0.85
  │     pick most expensive slots
  │
  └── both: deficit + sellable with profitability filter
  │     charge cheap, sell expensive
  │     cycle cost raises min sell price
  │
  ▼
Negative-price post-processing
  │ charge_to_full → add all p<0 to charge set
  │ discharge_to_make_room → pre-discharge before p<0 PV windows
  │
  ▼
SOC validation (prune infeasible slots)
  │ phantom-charge detection
  │ PV-overflow exemption for negatives
  │
  ▼
Merge slot overrides → re-validate
  │
  ▼
Schedule flexible loads (overlay on cheap/negative/PV-surplus slots)
  │
  ▼
Current slot in schedule?
  │
  ├── charge slot (SOC < max, or already charging) → CHARGING
  │     inverter SOC register = charge_max
  │
  ├── discharge slot & SOC > reserve_target → anti-conflict check → DISCHARGING or IDLE
  │     inverter SOC register = reserve_target (auto) or discharge_min (manual)
  │
  └── not in schedule → IDLE
  │
  ▼
Actuate flexible loads (on/off based on slot schedule, EV boost override)
  │
  ▼
Safe power check (EV step-down → load shed → battery power reduction)
  │
  ▼
Write Modbus registers if state changed
  │
  ▼
Check Rule 1 window conflict → surface warning if needed
```

### PV Forecast: Remaining Energy

`pv_forecast_remaining` is the sum of TODAY's forecast hours from now on. Forecast.Solar's `wh_hours` spans several days; tomorrow's hours belong in `pv_hourly_kwh_tomorrow`, never in today's remaining energy.
