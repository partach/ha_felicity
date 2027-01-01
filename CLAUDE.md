# CLAUDE.md — ha_felicity Integration Reference

This document is a mental model for understanding, debugging, and improving the ha_felicity Home Assistant integration. It covers architecture, algorithm logic, known issues, and improvement recommendations.

---

## ⚠️ READ THIS FIRST — Every Session, Before Any Work

**At the start of every session, read this entire CLAUDE.md before making
any change, answering any question, or proposing any fix.** This document
is the source of truth for the project's architecture, the algorithm, every
configuration setting, and the current implementation status. Do not rely on
memory or assumptions from training — the facts and status are HERE. If
something you intend to do contradicts this document, stop and reconcile it
first.

### Maintainer decisions — do NOT change any of these without the maintainer's explicit OK

The maintainer, 31 Oct 2026: *"learn to remember why choices were made and
stick to it until there is an absolute good reason to change."*  Every entry
below is a decision the maintainer made or confirmed, with its reason.  Before
changing behaviour, check this list.  If a change would contradict an entry —
even to fix something — **stop and ask**; say which entry and why.  When the
maintainer makes a new decision, add it here in the same commit.

**What the EMS is for (the premise)**
- **Two engines: greedy (default) and MILP.  The exact planner ("optimal")
  is REMOVED** (31 Oct 2026: "Get rid of the optimal engine, it makes no
  sense.  Having 2 models is already a stretch.").  It was introduced on
  19 Oct when the maintainer had asked for MILP to run on their HA machine —
  not for a third engine.  Don't add an engine without the maintainer.
- **The battery is kept above Min SOC and gets through the night; the plan
  only chooses the cheapest moments to make sure of that** (the README's
  premise; the reserve target = Min SOC + the night's need, bought in the
  cheapest known slots).
- **At Min SOC the house runs on the grid — the inverter's own behaviour at
  its minimum.  Never charge extra at a high price because the battery is
  low** (31 Oct 2026: "If the inverter and/or integration minimum SOC is at
  its minimum, but the price is high, you do not charge the battery extra.
  The only thing is you allow the house to run on grid electricity").  No
  "urgent recovery" in greedy or MILP; a battery below Min SOC is bought back
  in the cheapest known slots (Known Issues 8m: the forced charge bought the
  0.453 evening peak and toggled every 1-3 min).
- **The week's price memory stays and is used by greedy and MILP** (31 Oct
  2026: "I like the weekly price memory.  Can we improve greedy and milp with
  it").  Energy for the coming days is bought only below this week's average
  after the round-trip loss (`ems._store_for_coming_days`).
- **Register 8490 (battery discharge depth on-grid) is never written by the
  EMS.**  It was never written before, its meaning (stop SOC or depth of
  discharge) is undocumented, and nobody knows what writing it would do
  (31 Oct 2026: "don't change without knowing what it does or should do").
  Applies to every register: don't start writing one without knowing what
  it does.
- **Ties: fill as soon as possible** (charge the earliest of equal prices).
- **Today vs tomorrow: keep today's charge when it beats tonight's grid.**
- **Self-Sufficiency: the reserve by SUNRISE, not by midnight** (31 Oct
  2026).  Purpose (maintainer): "when starting the new day at midnight, you
  did not start with an empty battery … on sunny days you only get a PV
  charge early in the morning".  The deadline is the next sunrise; the
  cheapest slots before it (tonight's or the night's own) are used.  Sunrise
  is a fixed time, so the reserve can't slide into the next day ("tomorrow
  never comes").  Save Money / Battery Care never had the rule.

**Inverter control**
- **Safe power: the car steps down first, then the battery is cut, loads are
  switched off last** (1 Jan 2027; replaces "battery power first, flexible
  loads second", Oct 2026).  Only a car with current steps, on the overloaded
  phase, while the battery charges.  **During an EV Boost the battery gives
  way first.**  At its lowest current (6 A) the car keeps charging and the
  battery is cut only as far as needed; the car goes off only with the battery
  at 1 kW and still no room (8x).
- **Rule 1 power is written only when a phase is over `max_amperage_per_phase`;
  otherwise it stays at the user's Power Level** (23 Oct 2026); one-step cut;
  nothing written while the battery is idle (24 Oct 2026).  **While the Power
  Level does not fit, the battery gets the highest level that does** (1 Jan
  2027, "the battery has precedence": the limit had stayed at 1 kW beside a car
  at 6 A with L2 at 10 A — 8w).
- **`grid_mode = off` writes nothing to the inverter** (8c).
- **Anti-conflict guard: the 5-minute hold stays, but only where idle helps**
  (6 Nov 2026, issue #239, option A chosen over a setting): when going idle
  does not lower the import, twice in a row, the house is on the grid side
  and the guard is off for the session (8r).  No topology setting.
- **`HA_FelicityNumber` writes `int(value)`** — give number entities a
  whole-number step instead (Oct 2026).
- **Polling reads the full map in big chunks** — 2400 baud makes the number of
  requests, not registers, the cost (8d).
- **Never write `econ_rule_N_sell_enable` on an IVGM**; selling there is unproven.
- **The EMS does not write T-REX-10 zero export mode (0x2176) or power
  (0x2177)** (22 Nov 2026, PR #246, option 2).  A contributor measured that
  with "To CT" a rule-1 discharge only covers the house (no export), with
  "To load" it exports at the rule-1 power — so on "To CT" an EMS sell slot
  does not sell.  The maintainer keeps today's behaviour ("do not want the
  current behaviour that seems to work to suffer without rigorous testing"):
  the README tells T-REX-10 users to set "To load" in the Felicity app for
  selling.  PR #246 (entities for both registers + a signed-write change) was
  closed so no write-path change waits in the queue; switching the mode from
  the EMS — or even exposing it — is only considered after the hardware tests
  listed on that PR (self-use and PV export under "To load", switching while
  running, whether the setting is stored in non-volatile memory), reported in
  an issue.

**Register maps and scaling**
- **T-REX-25 scaling is FROZEN** (field-proven, altered firmware).
- **A measurement on one model says nothing about another**: T-REX-5/6K are
  not corrected from the T-REX-10 dump; never assert two maps agree.
- **An IVGM / IVAM address must come from its own protocol document.**
- **T-REX-10 rule value 3 is labelled "ECO mode (AC Couple)"** (29 Oct 2026,
  discussion #230); T-REX-5/6K keep "ECO mode" until their app is checked.
- **A 0 on an energy counter is believed only once it holds** (6 Nov 2026,
  issue #214): as a starting point after 3 polls, as a day/month/year reset
  after `RESET_HOLD_IN_WINDOW_S` (60 s) near its reset time or
  `RESET_CONFIRM_S` (15 min) otherwise — all models (8s).
- **IVGM100600 is its own model, MONITORING ONLY, provisional, at the user's
  own risk** (31 Oct 2026, issue #206).  It reads like a T-REX-10 but is not
  register-identical, and its battery is high-voltage while every EMS voltage
  setting is for 48 V.  The T-REX-10 map is NOT corrected from its dump.
- **T-REX-50 telemetry power is 0.1 kW (/10); the IVGM-50K is its own entry
  at 0.01 kW (/100)** (5 Nov 2026, issue #237).  The Sept 2026 /100 came from
  an IVGM-50K on the T-REX-50 map; a real T-REX-50KHP3G01 read 10× low with
  it.  Split rather than bend one map to fit both — the same rule as the
  IVGM100600.

**Flexible loads / EV**
- **Home battery first, the car after** (24 + 30 Oct 2026).  "Car after" on a
  connection too small for both is NOT built yet: it needs a hold below max
  SOC, unverified on hardware (test pending with the maintainer).  A flexible
  load's "cheap" is a battery charge slot, never "the battery is at Min SOC"
  (23 Dec 2026, 8u).

**Process**
- **Strategy presets set only `grid_mode` and `optimization_priority`** —
  never a user-owned knob.
- **Options flow: an absent field is not a clear.**
- **Tagging and releasing is the maintainer's action**, never move a tag.
- **The 26 Oct 2026 "house on the grid while charging" model was reverted**
  (31 Oct 2026), and then the whole exact planner was removed (above).

### The Documentation Set — keep ALL of it current (do not let it float)

There are TWO authoritative docs and they must BOTH be read and kept in sync:

| Doc | Role | Update when |
|---|---|---|
| **CLAUDE.md** (this file) | Architecture, status, every fix's rationale, known issues, settings matrix | every change |
| **docs/EMS_LOGIC.md** | The behavioural SPECIFICATION — what the EMS should do per mode/knob, traced from inputs to action | every change that alters behaviour |

A past session updated only CLAUDE.md and let `docs/EMS_LOGIC.md` go stale —
that is the "floating basis" failure.  **Before concluding any work, update
BOTH** (CLAUDE.md for the what/why/status, EMS_LOGIC.md for the behavioural
contract).  The old `EMS.md` (Mar 2026) and the old root `EMS_LOGIC.md`
(Apr 2026) are in `docs/archive/` with an "out of date" banner — history, not
current.  User guides: `README.md` (setup, models) and `FLEXIBLE_LOADS.md`
(root; the wiki links to it — merged from the two flexible-load guides,
Nov 2026).  `README.md`, `CHANGELOG.md`, `CLAUDE.md` stay in the root:
GitHub/HACS show the README, and Claude Code reads CLAUDE.md from there.

### Validate behaviour with the simulator — don't assert from memory

`tools/ems_simulator.py` runs `ems.calculate_schedule` on a library of named
scenarios (`tools/scenarios.py`) for BOTH engines, checks expectations, and
renders charts.  When you change scheduling behaviour: add/adjust a scenario
that encodes the intended outcome, run `python tools/ems_simulator.py`, and
confirm it's green before claiming a fix works.  Reproduce customer reports as
scenarios so they become permanent, readable regression tests.

**The simulator plans; the day-replay harness EXECUTES.**  The simulator calls
`calculate_schedule` once at a fixed moment and charts the plan.  It cannot see
what happens when that plan is re-made every poll for hours and executed through
the coordinator and the registers — and that is where the October 2026 bugs
were (plans sliding forward with the clock, toggling, restart and midnight
handling).  `tests/day_replay.py` replays hours through the real coordinator
against a fake inverter (Known Issues 8f/8g); `REPLAY_PLOT_DIR=<dir> python -m
pytest tests/test_day_replay.py` charts every replay (needs matplotlib).  Use
the simulator for "is this the right plan?", the replay for "does the inverter
actually do it?".

⚠️ **The harness only sees what it extracts.**  Until Sept 2026 the simulator
collected `charge_slots` / `sell_slots` / `soc_trajectory` and nothing else, and
**no scenario configured a flexible load** — so the whole flex-load overlay was
invisible.  Two runs differing only in whether a 3.7 kW EV charger ran produced
byte-identical result dicts and byte-identical charts.  A real customer bug lived
there unseen (see "Flexible loads are invisible to the battery plan").  It now
extracts `load_slots` / `tomorrow_load_slots` and draws them (cyan strip = load
on; dashed cyan line = consumption + that load, against the yellow PV fill).
**When you add a feature, ask what the chart would have to show for its bugs to
be visible — and extract that too.**

### Engine default = GREEDY; MILP opt-in; the exact planner is GONE (31 Oct 2026)

`scheduler_engine` is `greedy` (default) or `milp`.  MILP falls back to greedy
when no solver runs (`scheduler_active = "greedy_fallback"`).  `__init__` moves
any other stored value (an install on `optimal`) to greedy at setup and drops
the `_scheduler_optimal_migrated` marker.

History: from 19 to 31 Oct 2026 a third engine, `optimal` (an exact dynamic
program over SOC, `ems.plan_optimal_from_grid`, ~700 lines, tested by
`tests/test_planner.py`), was the default.  The maintainer had asked for MILP
to run on their HA machine; the planner was not asked for.  It first
minimised money only (planned the battery "flat at Min SOC" with the house on
the grid — the owner had to start charges by hand for days, Known Issues 8p),
was then given hard Min SOC / night goals (31 Oct), and was removed the same
day at the maintainer's request.  What it brought that stays: the week's price
memory (now in greedy and MILP) and no forced charge below Min SOC.  What went
with it: partial-step charging, the start-cost, the inverter-rating cap on
the battery's share, the quarter-hour skip-recalc key, `EMSState.charging_now`.

The fix for MILP on the maintainer's HA OS machine (a glibc CBC in a musl
container) is in "MILP on Home Assistant OS" below — that was the actual
request.

### The One Rule That Keeps Breaking — Single Point of Truth

**`ems.py` is the SINGLE SOURCE OF TRUTH for all scheduling logic. It must
REMAIN so.** This has been re-established three separate times because the
code kept drifting back to duplicated logic. Do not reintroduce drift.

- All scheduling/optimization logic lives in `ems.py` (`calculate_schedule`).
- `coordinator.py` ONLY constructs `EMSConfig` + `EMSState` and calls
  `ems.calculate_schedule()` (in an executor thread). It must NOT contain
  a second copy of any scheduling decision.
- `milp.py` is an alternative *slot selector* invoked by `ems.py`; the
  shared post-processing (SOC trajectory, tomorrow schedule, flex-load
  overlay) stays in `ems.py` for both engines.
- The frontend JS card is a *preview only* — it uses backend-provided
  `slot_schedule` / `backend_soc_trajectory` whenever no slider override is
  active. It is never authoritative.

**When you change the algorithm: change `ems.py` only.** Add/adjust tests in
`tests/test_ems.py`. The coordinator and frontend inherit the change. If you
ever feel tempted to "just tweak it in the coordinator," that is the drift
this rule exists to prevent — don't.

### Before Concluding Any Work

- Run `python -m pytest tests/` (must stay green; currently **1282**: 1279 pass + 3 documented skips; ~2.5 min serial, most of it the replays; `-n auto` ~40 s; 14 of them run the cards in Node and skip without it) — the whole
  directory, not just `test_ems.py`.  A broken harness once stopped
  `test_coordinator.py` collecting entirely while the rest still said "passed";
  `tests/test_harness_integrity.py` now guards against that, but only if you run it.
- Run `python tools/ems_simulator.py --no-plot` (exit 0 = all scenarios green).
  Both are now CI steps, so a red build tells you which one broke.
- If you added a setting, update the **Settings Traceability Matrix** below
  and confirm it is consumed by the algorithm (no "optimized-out" settings).
- Keep this document in sync with the code. If status changed, update it.

---

## Project Overview

**ha_felicity** is a Home Assistant integration for Felicity solar inverters — **T-REX-5 / 6 / 10 / 25 / 50**, the **IVGM family (8K / 15K / 20K, provisional)**, the **IVAM6048P1G1 (monitoring only — no control registers, see below)** the **IVGM100600 (10 kW HV, monitoring only, provisional — see below)** and the **IVGM-50K (the T-REX-50 layout with power in 0.01 kW)**. It combines Modbus-based inverter monitoring with an Energy Management System (EMS) that optimizes battery charge/discharge based on electricity prices, solar forecasts, and consumption patterns.

**Version**: see `custom_components/ha_felicity/manifest.json` — the only copy
that matters.  A number written here goes stale the first time someone bumps the
manifest without reading this far; it said "0.9.9.6" while the integration
shipped 1.3.x.
**Communication**: Modbus TCP/RTU via pymodbus
**Architecture**: Local polling (10-second update cycle)

---

## File Structure

```
custom_components/ha_felicity/
├── __init__.py              # Integration setup, platform loading
├── config_flow.py           # Config flow + options flow (UI setup wizard)
├── const.py                 # Constants, register groups, model registry
├── coordinator.py           # Main coordinator (1501 lines) — polling, scheduling, state machine
├── ems.py                   # Pure EMS algorithm (1004 lines) — testable scheduling logic
├── milp.py                  # Optional MILP/LP scheduler (solver-based alternative to greedy)
├── sensor.py                # All HA sensor entities (price, schedule, PV, inverter registers)
├── number.py                # Number entities (power level, SOC limits, capacity, etc.)
├── select.py                # Select entities (grid_mode, price_mode, safe_power_management)
├── type_specific.py         # Model-specific Modbus translation layer
├── trex_five.py             # TREX-5 register map
├── trex_ten.py              # TREX-10 register map
├── trex_twenty_five.py      # TREX-25 register map
├── trex_fifty.py            # TREX-50 register map
├── ivgm.py                  # IVGM family map (8K + 3-phase, derived from ONE table)
├── ivgm_documented_registers.json # Frozen transcript of the IVGM protocol document
├── ivam.py                  # IVAM6048P1G1 map — MONITOR-ONLY (telemetry; no control registers)
├── ivam_documented_registers.json # Frozen transcript of the IVAM protocol document
├── ivgm_hv.py               # IVGM100600 (10 kW HV) — MONITOR-ONLY, derived from the T-REX-10 map
├── ivgm_fifty.py            # IVGM-50K — the T-REX-50 map with telemetry power at 0.01 kW (#237)
├── trex_documented_registers.json # Frozen transcript of the IVGM5048/10048 document = T-REX-5/6/10 layout
├── plausibility.py          # HA-free guard: impossible readings never reach sensors/EMS (#220)
├── register_dump.py         # HA-free read-only register dump (diagnostics + tools/ivgm_dump.py)
├── diagnostics.py           # "Download diagnostics" → full register dump
├── date.py                  # Date entities
├── time.py                  # Time entities
└── frontend/
    ├── ha_felicity.js       # energy-flow card
    ├── ha_felicity_ems.js   # LitElement EMS dashboard card
    └── ha_felicity_lit.js   # Lit 3.3.3, bundled — the cards import it (no CDN, 8v)

tests/
├── conftest.py              # Shared HA-free bootstrap: stubs HA/pymodbus, loads the
│                            #   REAL const.py (never a hand-typed replica — see below)
├── test_ems.py              # 355 tests for the pure EMS algorithm (greedy + MILP)
├── old_reduce_charge_spill.py # the pre-Dec-2026 spill pass, kept as the reference its rewrite is tested against
├── test_milp_solver_install.py # HiGHS installed at setup for MILP; a failed install never stops loading
├── test_lovelace_resources.py # each card registered once, whoever rewrote its URL (Marketplace)
├── test_coordinator.py      # Coordinator resilience (loaded against HA stubs)
├── test_select.py           # Select-entity optimistic update (async)
├── test_harness_integrity.py # Guards the harness itself can't silently stop testing
├── test_register_dump.py    # Dump decodes like the coordinator; reads only documented addresses
├── test_ivgm_controls.py    # IVGM: only the ECO-rule settings are writable, power capped, whole volts
├── test_model_coverage.py   # Every model in exactly ONE control path; IVGM address +
│                            #   name provenance against the frozen protocol transcript
│                            #   (custom_components/ha_felicity/ivgm_documented_registers.json)
├── test_power_scaling.py    # Per-model telemetry/setpoint scaling — measured, never inherited
├── test_card_contract.py    # The cards' name-based coupling to the register maps
├── test_ivam_support.py     # IVAM: provenance vs its document; no write ever reaches the bus
├── test_ivgm_hv_support.py  # IVGM100600: own map vs the #206 dump; monitor-only; T-REX-10 untouched
├── test_trex_documented_registers.py # T-REX-5/6/10 maps vs the IVGM5048/10048 document
├── test_write_register_service.py    # the write_register service, through the real write path
├── test_plausibility.py     # #220 guard, judged by HA's own total_increasing sum rule
├── test_sensor_startup.py   # sensors show the first poll at once; energy counters restore
├── test_reconfigure_connection.py # change IP / serial port in place; tested before it is stored
├── test_control_loop_audit.py # Dec 2026 audit, replayed: price outage, missed reads, failed writes (8v)
├── test_cards_js.py         # the cards in Node (tests/card_harness.mjs); skips without node
├── test_time_date_entities.py, test_number_voltage_range.py, test_sensor_recorder.py  # 8v
├── day_replay.py            # Day-replay HARNESS: real coordinator + fake clock/inverter/HA
└── test_day_replay.py       # Replays: what actually reaches the inverter registers

tools/
├── ems_simulator.py         # Runs scenarios through BOTH engines, checks expectations,
│                            #   renders a chart per scenario (CI-gated)
├── scenarios.py             # The scenario library — customer cases live here
├── check_milp.py            # Standalone solver probe for "why is MILP not loading?"
├── ivgm_dump.py             # Read-only register dump without HA (same code as diagnostics)
└── sim_output/              # Generated charts

pytest.ini                   # testpaths + asyncio mode
requirements-test.txt        # pytest, pytest-asyncio, pulp (no Home Assistant)
ruff.toml                    # explicit lint rule set (see "Lint & CI" below)

FLEXIBLE_LOADS.md            # user guide for flexible loads / EV (the wiki links here)
docs/EMS_LOGIC.md            # the behaviour specification (authoritative, see above)
docs/IVGM_SUPPORT_GAPS.md, docs/IVAM_SUPPORT_GAPS.md  # open questions per model family
docs/archive/                # superseded documents, kept for history only
```

---

## Architecture: Single Source of Truth

**`ems.py` is the single source of truth for all scheduling logic.**

| Location | Role | Authoritative? |
|---|---|---|
| `ems.py` — `calculate_schedule()` | Pure scheduling algorithm, both greedy and MILP dispatch | **YES — the algorithm** |
| `coordinator.py` — `_calculate_schedule()` | Constructs `EMSConfig` + `EMSState`, delegates to `ems.calculate_schedule()` via executor thread | Wrapper only |
| `milp.py` — `solve_schedule()` | Alternative LP optimizer, called by `ems._run_milp_or_none()` | Slot selection only |
| `frontend/ha_felicity_ems.js` — `_simulateSchedule()` | Client-side preview for slider interaction | Visual fallback only |

**How it works**: The coordinator builds `EMSConfig` (from `config_entry.options`)
and `EMSState` (from runtime data), then calls `ems.calculate_schedule(config, state)`
in an executor thread (PuLP writes blocking `.mps` files).  The coordinator NEVER
duplicates scheduling logic — it only handles inverter control, state transitions,
and safe power management.

**When making algorithm changes**: modify `ems.py` only.  The coordinator and
frontend inherit the change automatically.  The JS card uses backend-provided
`slot_schedule` and `backend_soc_trajectory` when no slider overrides are active;
client-side simulation only runs during live slider preview.

**History**: the coordinator previously duplicated ~340 lines of scheduling logic
from ems.py.  That duplication was eliminated.  The coordinator still calls two
ems.py private functions (`_validate_schedule_soc`, `_calculate_pv_confidence`)
for override re-validation — this is coupling but not logic drift.

---

## The week's price memory — greedy and MILP (24 Oct 2026; both engines 31 Oct)

The coordinator keeps each day's mean grid price (`_daily_price_history`,
persisted in the consumption store as `price_history`; rebuilt once at startup
from the price entity's hourly recorder statistics where it has a state class)
and passes `price_reference` — the mean of the last 7 days' means, once 3 are
known — as `EMSState.price_reference_eur_kwh` (also in the skip-recalc hash and
`input_sources.price_reference`).

`ems._store_for_coming_days(config, state)` turns it into `(bar, cap)`:
`bar = reference × eff² − cycle cost` (a kWh bought now and used later is
worth the week's price after the round-trip loss), `cap` = what the next day
can use after its sunrise less 0.8 × tomorrow's forecast.  from_grid only;
(0, 0) without a weekly price.
- **Greedy**: `select_unified_charge_slots(store_price_bar=bar)` — after the
  deficit, today's slots at or below the bar are added in ANY priority (the
  self-consumption top-off code: same horizon-need cap, cheapest first), but
  the bar never exceeds tomorrow's cheapest price (tomorrow's own plan buys
  there).  Tomorrow's slots are not stored for on the evening before: the next
  day's plan does that.
- **MILP**: energy above the reserve, up to `cap`, is rewarded at `bar / eff`
  per stored kWh (`reward_store`), so the solver stores only from slots
  cheaper than the week after losses.
- Reason line: "… to store cheap energy for the coming days (this week's
  average x/kWh)".
Pinned by `TestWeeklyPriceReference` (test_ems: cheapest day fills for both
engines, ordinary day stores nothing, a cheaper tomorrow stores nothing
today, a sunny next day caps it, selling modes ignore it),
`TestWeeklyPriceMemory` (test_coordinator) and the replay
`test_the_cheapest_day_of_the_week_fills_the_battery_and_the_car_follows`
(Sunday 05:00, Save Money: 88 % vs 64 % by noon, €5.98 vs €7.10).

## Optional MILP Scheduler (`milp.py`)

The greedy scheduler picks charge and sell slots in separate passes,
which produces subtle bugs at the seams between features (e.g. allocating
all charge slots to a cheaper tomorrow while today's expensive sell slots
starve for energy — the "sell coverage" bug). The MILP scheduler models
the whole remaining-today + tomorrow horizon as a single optimisation and
lets a solver find the cost-optimal plan, so cross-slot/cross-day
interactions can't fall through the cracks.

**Engine selection**: `scheduler_engine` config option (`greedy` default /
`milp`), exposed as a select entity ("Scheduler Engine") and in the EMS
card's Advanced settings ("Scheduler"). When `milp`, `calculate_schedule`
calls `_run_milp_or_none()`, which tries the solver and **falls back to
greedy** on any failure (pulp missing, infeasible, timeout, non-optimal) —
MILP failures never break the EMS.

**What MILP is actually for**: the greedy two-day reconstruction
(`_compute_tomorrow_schedule`) is the fragile, non-deterministic part — on a
real arbitrage it scheduled 1 charge slot where the MILP scheduled 10, and a
1.4% reserve change flipped its tomorrow decisions on/off.  The MILP optimises
the whole remaining-today + tomorrow horizon jointly, so cross-slot/cross-day
and cross-mode behaviour is uniform and deterministic.  That is also why the
night-aware reserve + boost-drop apply to ALL modes in the MILP but only to
from_grid in greedy — the MILP stays robust with them everywhere; the greedy
two-day path destabilised in both/to_grid.  So MILP is the better engine on
cross-day arbitrage and is worth switching to deliberately; greedy is the
default because it is dependency-free and field-proven, **not** because it is
better at everything.

**MILP feasibility guarantee** (fixed): a customer log showed ~24% of MILP
runs returning `Infeasible` (158/672, clustered 16:00–18:00) → falling back to
the fragile greedy.  Cause: the reserve constraints (`soc[midnight] >= reserve`,
`soc[end] >= reserve`) and the per-slot `soc >= soc_min` bound were HARD; in the
evening with a near-capacity reserve and few low-power slots left — or any time
consumption drains faster than charging can offset — there was no feasible LP.
Two fixes make the LP **provably feasible for any input**: (1) the reserve
constraints are SOFT (shortfall slack + heavy penalty — reach the reserve when
physically possible, get as close as possible otherwise); (2) a per-slot
emergency import slack `imp[k]` on the SOC dynamics (grid passthrough — the
house draws from grid when the battery is at min) absorbs any otherwise-
infeasible drain.  Both slacks carried a high penalty (`5× max price`).
Pinned by `test_milp_never_infeasible_extreme_drain`.

**At Min SOC the house runs on the grid at the slot price (31 Oct 2026,
maintainer decision).**  The 5×-max-price `imp[k]` meant Min SOC was defended
at ANY price — MILP's own urgent recovery: a battery reaching Min SOC at the
0.30 evening was charged at 0.30 instead of running the house on the grid
until the 0.05 night.  Now `imp[k]` (≤ what the house draws beyond PV) costs
the slot price, but only while the battery is at its floor: one binary per
HOUR, `z` ("at the floor"): `imp ≤ drain·z`, `soc ≥ soc_min` when `z = 0`,
and the hour's last slot ends at/below Min SOC when `z = 1`.  Without the
binary the LP would "park" a fuller battery while the grid feeds the house
(the inverter's self-use cannot do that) and buy too little.  One binary per
quarter took 3-5 s per solve (HiGHS, x86); per hour 0.1-0.3 s.  A battery
already below Min SOC starts at its real SOC (`soc_lo`) and stays there until
the plan buys the gap back in the cheapest slots.  Still provably feasible
(`z = 1`, `imp = drain` holds the SOC).  Pinned by
`TestMILPHouseOnTheGridAtTheFloor` and `TestNoUrgentRecovery`.

**Multi-solver selection** (`_pick_solver`): pulp ships a prebuilt CBC binary,
but it is not published for every platform/interpreter — on brand-new Python
versions or uncommon CPU arches the path simply doesn't exist (real customer on
Python 3.14: `.../pulp/apis/../solverdir/cbc/linux/i64/cbc` → FileNotFoundError).
Instead of hard-disabling MILP the moment the bundled binary is missing,
`_pick_solver` probes solvers in order — `PULP_CBC_CMD` (bundled),
`COIN_CMD` (a SYSTEM CBC, e.g. `apt install coinor-cbc` or `pip install
pulp[cbc]`; also what pulp's own deprecation notice now recommends), then
anything `listSolvers(onlyAvailable=True)` reports — using each solver's cheap
`.available()` check (path/PATH existence, no solve).  MILP runs wherever ANY
solver exists.  Only when none is available does it fall through to the disable
path below.

**Permanent disable on unrecoverable failure** (`_MILP_DISABLED` module
flag): when NO solver is available (bundled CBC missing AND no system CBC) or
the solver binary is unrunnable (`FileNotFoundError` from `subprocess.Popen`)
or pulp import fails, the failure is **structural** — it recurs on every 10s
tick and never recovers within the process.  Without a guard it logs a full
traceback ~8600×/day (one user saw 1100+).  `solve_schedule` sets a process-
lifetime flag on these unrecoverable errors and short-circuits to greedy
immediately on subsequent calls — no rebuild, no traceback spam (one clean
warning: "MILP CBC solver binary not found — … greedy is fully functional").
The flag resets only on a fresh process start (HA restart/reload), so
installing CBC is re-checked on the next boot.  Non-optimal/infeasible results
do NOT set the flag (they can be input-dependent and recover next slot).

**Model** (`milp.solve_schedule`; an LP plus one binary per hour, see above):
- Horizon = today's remaining slots + all of tomorrow (when prices known).
- Per-slot continuous vars: `c[k]` (grid kWh to charge, ≤ inverter
  headroom after PV), `d[k]` (battery kWh discharged to sell, ≤ safe
  power), `spill[k]` (PV curtailment), `soc[k]`.
- SOC dynamics: `soc[k] = soc[k-1] + net_pv[k] - load[k] + eff·c[k] - d[k] - spill[k]`.
- Bounds: `soc_min ≤ soc[k] ≤ soc_max` (with the house on the grid at the
  floor, above); `soc[end] ≥ reserve_target` (soft).
- **Self-Sufficiency carries the house until sunrise (31 Oct 2026)**: from
  midnight to the next sunrise (`sunrise=(day, hour)` from
  `ems._next_sunrise`) the grid feeding the house costs the reserve penalty
  instead of the slot price, so the solver buys what those hours need in the
  cheapest slots before them.  Replaced the July 2026 checkpoint
  `soc[midnight] ≥ reserve_target`, which bought the evening peak ahead of a
  cheaper night.  Self-consumption only (it always was — in cost mode the
  midnight checkpoint had forced 3× 0.30 evening slots ahead of 0.05 night
  slots).
- Objective: minimise `Σ price·c − Σ price·eff·d + cycle_cost·Σd − terminal_value·soc[end]`.
  Terminal value = `avg_price × efficiency`.  No per-priority boost — pushing
  terminal value higher (e.g. P90) would charge at uneconomic prices.
  Self-consumption differentiates via the reserve floor (1.25×), not the
  terminal value.  The base `avg × eff` already makes the solver charge
  any slot priced below `avg × eff²` (round-trip profitable), matching
  the greedy self-consumption top-off gate.
- Grid mode gates charge/discharge; `block_export_on_negative_price` and
  `arbitrage_price_delta` become per-slot price gates.
- Round-trip efficiency loss makes charging+discharging the same slot
  never optimal, so no binary "exclusive" var is needed — stays a fast LP.
- SOC-bound constraints prevent overflow / phantom charging for free.

**Integration surface is tiny**: the MILP produces both today's and
tomorrow's `scheduled_slots` from the unified 2-day horizon. When
tomorrow slots are provided by the MILP, `_compute_tomorrow_schedule`
(greedy reconstruction) is skipped — only the SOC trajectory is
computed from the MILP's decisions. Flexible-load overlays are still
computed by `ems.py`. `milp.py` reads `EMSConfig`/`EMSState` by
attribute and takes precomputed reserve_target + pv_confidence —
**zero import dependency on ems.py**, keeping the fallback bullet-proof.

**Blocking I/O**: PuLP writes a `.mps` model file and runs the CBC solver
as a subprocess — both are blocking operations.  The coordinator runs
`calculate_schedule` in an executor thread (`async_add_executor_job`)
so the MILP never blocks the HA event loop.

**Dependency**: `pulp>=2.7.0,<4.0`. Lazy-imported so `ems.py` works without it.
On hardware where the CBC binary won't run, the fallback keeps the EMS
functional on greedy.

⚠️ **The `<4.0` bound is deliberate (Sept 2026).** PuLP 3.2+ deprecates
`PULP_CBC_CMD` and **removes it in PuLP 4.0** — the bundled CBC binary moves to
a separate `cbcbox` package (`pip install pulp[cbc]`). The manifest previously
read `pulp>=3.2.0` with no upper bound, so the day PuLP 4.0 ships, HA would
install it and MILP would break for **every** user at once (no bundled solver,
and no system CBC inside the HA container). Before relaxing the bound, add
`pulp[cbc]` or `pulp[highs]` to `requirements` and verify the extra installs on
ARM. `_pick_solver` already probes `HiGHS`/`HiGHS_CMD` after the two CBC
variants — HiGHS is a pure pip wheel (`pip install pulp[highs]`), so it is the
easiest solver to add inside an HA container.

**MILP on Home Assistant OS (Oct 2026, maintainer's diagnostics: HA OS 18.3,
Python 3.14, x86_64, `state: disabled`, `tried: []`).**  The bundled CBC is a
glibc binary; HA's container is Alpine (musl).  The file exists and is
executable, so `PULP_CBC_CMD.available()` says yes, and starting it fails with
`FileNotFoundError` (the missing glibc loader).  That used to disable MILP for
the session WITHOUT trying another solver — so installing one changed nothing.
Now `_solve` marks such a solver broken (`_BROKEN_SOLVERS`, shown in `tried`
as `NAME(broken: …)`) and takes the next.  `pulp[cbc]` (cbcbox) ships glibc
builds only — same failure; HiGHS (`highspy`) has musl wheels (cp314
musllinux x86_64/aarch64 on PyPI) and runs in-process.  While the engine is
`milp`, `__init__.async_ensure_lp_solver` installs `highspy` at setup through
HA's own requirement installer (before the first refresh — pulp detects HiGHS
once, at import), so it survives HA updates that replace the container.
Deliberately NOT a manifest requirement: a failed install there stops the
integration loading (no wheel on 32-bit ARM).  Pinned by
`test_a_solver_that_will_not_start_is_skipped_for_the_next` (test_ems) and
`tests/test_milp_solver_install.py`.  **This is the fix for the maintainer's
"MILP refuses to run on my HA" (asked before the exact planner was built;
cherry-picked from the unmerged branch `claude/nice-brahmagupta-y7jxse` on
31 Oct 2026).**  After updating: select MILP, restart HA once, check
`milp_status` → `state: active, solver: HiGHS`.  **Confirmed running on the
maintainer's HA OS machine (x86_64, Python 3.14) on 31 Oct 2026, after PR
#233.**

**Diagnosing "Greedy (fallback)"** (`milp.milp_status()`): the engine can fail
four distinct ways — pulp missing, no runnable solver, the solver binary absent
despite `.available()`, or a non-Optimal solve. Each logged ONE warning and then
threw the reason away, so by the time a user asked "why is MILP not loading?"
the log had rotated and the answer was unrecoverable. `milp_status()` now keeps
it as `{state, reason, solver, tried}` — `state` is `active` / `disabled`
(process-lifetime, structural) / `degraded` (a non-Optimal slot; cleared by the
next healthy solve) / `unknown`. The coordinator snapshots it into
`self.milp_status` whenever `scheduler_engine == "milp"`, `sensor.py` exposes it
as the **`milp_status`** attribute on `schedule_status`, and the card's engine
chip carries it as a hover tooltip (`_milpTooltip`) including the install hint.
`tried` lists every probed solver with WHY it was rejected
(`PULP_CBC_CMD(absent)`, `COIN_CMD(not available)`, …) — that one line
distinguishes "pulp is too new" from "no solver on this arch".
`tools/check_milp.py` is a standalone probe users can run inside the HA
interpreter for an immediate verdict without updating first.
Pinned by `TestMILPStatusDiagnosis` (incl. that a disabled engine re-probes
exactly **once**, never per-tick).

**Tests**: `TestMILPScheduler` in `test_ems.py` (skipped when pulp absent).
Loads `milp.py` via the same spec-loader trick as `ems.py` and registers
it in `sys.modules` so the lazy `import milp` resolves.

---

## Data Flow

```
Nordpool Entity ──┐
PV Forecast     ──┤
Battery SOC     ──┼──▶ Coordinator (10s cycle) ──▶ Schedule Optimizer
Consumption     ──┤        │                            │
Grid Current    ──┘        │                            ▼
                           │                   _determine_energy_state()
                           │                        │
                           ▼                        ▼
                     Sensor entities        _transition_to_state()
                           │                Write Modbus registers
                           ▼                (econ_rule_1_enable, etc.)
                     EMS Card (frontend)
                     Client-side simulation
```

---

## Inverter Control

The integration controls the inverter via **Economic Rule 1** Modbus registers. It does NOT schedule individual time slots on the inverter. Instead:

1. The scheduler selects which time slots should charge/discharge
2. Every 10 seconds, the coordinator checks if the current slot is in the schedule
3. If the desired state differs from current state, it writes registers

**Rule 1 registers always written by `_transition_to_state`**:
`econ_rule_1_enable` (0/1/2), `_voltage`, `_soc`, `_power`, `_start_day`,
`_stop_day`.

**Rule 1 registers written only when auto mode is enabled** (via
`_apply_rule1_auto_settings`, called every cycle, idempotent — only
writes when the register already differs from the target):
- `rule1_time_window=auto` → `econ_rule_1_start_time=00:00`,
  `econ_rule_1_stop_time=23:59` (Felicity's 24-hour convention; the
  firmware doesn't accept stop=00:00 or stop=24:00).
- `rule1_weekday=auto` → `econ_rule_1_effective_week=0x7F` (all 7 days).

Both default to `manual` so the integration doesn't touch user-set
values unless they explicitly opt in.  When still on `manual` and the
inverter's rule 1 window is restrictive, the inverter silently ignores
the enable command outside the window — the EMS plans to act, writes
the register, and nothing happens.  The `rule1_window_warning` check
surfaces this in the EMS card.

*(Dec 2026, 8v: on T-REX-25/50 and IVGM the weekday mask is `eco_effectiveweek`,
shared by all six rules — read for the warning, never written; `rule1_weekday =
auto` does nothing there.)*

**Rule 1 window warning** (`coordinator._check_rule1_window_conflict`):
runs every cycle.  Builds the set of intended action slots (auto mode:
`scheduled_slots` + tomorrow; manual mode: today's remaining slots
crossing the threshold in the active direction) and checks each against
the rule 1 time-of-day window and effective-weekday mask read back from
the inverter.  `start_time == stop_time` is treated as "all day"; a full
0x7F mask as "all days".  Any mismatch is exposed as the
`rule1_window_warning` attribute on `schedule_status` and rendered as a
banner in the EMS card.  Weekday bit mapping: inverter bit0=Sunday..
bit6=Saturday, mapped from Python via `isoweekday() % 7`.

**Charge execution** (`coordinator._determine_energy_state`): when the
current slot is flagged `charge` (and SOC < charge_max), the coordinator
executes it — full stop.  It does **not** second-guess the plan with a
"defer for a cheaper later slot" check; that logic was removed (see C3
below) because it fought the power-aware optimiser and stalled charging.
The cheapest-slot decision lives entirely in `ems.py`: a slot is scheduled
only if it's one of the cheapest-N slots needed to cover the deficit, so by
the time the coordinator sees it, charging now is the correct action.

### State Transitions (coordinator.py `_transition_to_state`, ~1425-1482)

| State | econ_rule_1_enable | Voltage | SOC | Power |
|---|---|---|---|---|
| charging | 1 | voltage_level (default 58V) | charge_max (default 100%) | safe_max_power (W) |
| discharging | 2 | discharge_min_voltage (default 50V) | discharge floor (see below) | safe_max_power (W) |
| idle | 0 | *(not written)* | *(not written)* | *(not written)* |

**Economic-mode atomicity (all models)**: the inverter only obeys Rule 1
when it's in "Economic mode".  The register differs by model: TREX-25/50 use
`eco_timeofuse` (1=Economic), TREX-5/10 use `operating_mode` (2=Economic,
0=General).  When in General mode the inverter **silently ignores** the
rule-1 charge enable — `econ_rule_1_enable`/`_grid_charge_enable=1` but
nothing charges.  `_transition_to_state` writes the operating mode FIRST and
now **checks the result**: if the mode write fails it aborts and does NOT
write `econ_rule_1_enable`, so the inverter is never left in the inert
"enable=charge, mode=General" state.  The transition returns False and the
next cycle retries atomically.  `_handle_operating_mode` likewise propagates
the Economic-mode write result (eco_timeofuse on TREX-25/50, operating_mode
on TREX-5/10) instead of always returning True.

**Economic-mode self-heal** (`_ensure_economic_mode_when_active`): the
inverter can drop out of Economic mode *after* a successful transition
(firmware quirk, Felicity app, power blip) while the coordinator still
believes it's charging/discharging.  No state change → nothing re-writes the
mode → battery sits inert.  This check runs every cycle: when in an active
state but the Economic-mode register reads off (`eco_timeofuse`!=1 on
TREX-25/50, `operating_mode`!=2 on TREX-5/10), it re-applies the state.
Idempotent (only fires when the register actually shows General).

⚠️ **It branches on the control path (`ECO_TIMEOFUSE_MODELS` /
`OPERATING_MODE_MODELS`) — fixed Oct 2026.**  It used to list its models by hand,
`(TREX_25, TREX_50)` and `(TREX_5, TREX_10)`, with no else — so **T-REX-6K and
the whole IVGM family had no self-heal at all**: the same "hand-listed model
pair" failure `type_specific.py` was rid of, surviving in the coordinator.
Found while checking the IVGM5048 document.  Pinned per model by
`test_every_controllable_model_is_healed` (replay; the 4 models the old lists
missed fail on the old code).  The replay harness now publishes telemetry only
where a model's map has the register (`FakeInverter._publish`), so it runs every
controllable model, not just T-REX-10/25.

**It re-applies the FULL state, not just the mode (fixed Sept 2026).** The heal
used to write only the operating mode.  But whatever knocked the inverter out
of Economic mode can also have cleared `econ_rule_1_enable` and the rule's
SOC/voltage/power parameters — and restoring only the mode then leaves Rule 1
*disabled*: the battery stays inert **and the watchdog goes quiet**, because the
mode register now reads Economic again.  That's a silent failure that persists
until the next real state change.  The heal now calls `_transition_to_state(
current_state)` — the single atomic write path (mode → enable → rule params),
every write idempotent — so Rule 1 genuinely resumes.  The trigger is unchanged
(mode register non-Economic), so it adds no write traffic in the normal case.
The warning now also reports the observed `econ_rule_1_enable`.

⚠️ **The watchdog register must be POLLED or the self-heal silently does
nothing.** It reads the mode from `self.data`; when the register isn't in the
selected register set it reads `None` and returns early — protection absent,
no log.  The shipped sets had real gaps: `operating_mode` was missing from
`basic_plus` (TREX-5/10) and `eco_timeofuse` from **both `basic` (the DEFAULT)
and `basic_plus`** on TREX-25/50 — i.e. TREX-25/50 users on the default set had
**no self-heal at all**, on exactly the models where the inert
"enable=charge, mode=General" bug was first reported.  Fixed centrally in
`__init__.async_setup_entry` (step 3b), which force-includes
`operating_mode` / `eco_timeofuse` / `econ_rule_1_enable` into the selected
register set regardless of the chosen set — a handful of registers, negligible
poll cost, and it can't drift when a future register set is added.  **If you
add a register the control loop depends on, add it there too.**
*(Today every set polls the full map anyway — see Known Issues 8d — so this
force-include is belt-and-braces; keep it in case the sets ever take effect.)*

**Minimum charge commitment (anti flip-flop)**: when SOC hovers near the
reserve target, the schedule's marginal deficit can flip in/out of "charge"
every tick, producing a charge→off storm on `econ_rule_1_enable` that
hammers the grid current (seconds-scale toggling, real customer report on a
TREX-10 at ~34% SOC).  Once charging starts, the coordinator commits to it
until SOC rises ≥ `MIN_CHARGE_SOC_GAIN` (5%) **or** `MIN_CHARGE_DURATION_S`
(15 min, one slot) elapses — whichever first.  While committed, a schedule
flip to idle is overridden back to charging, so each charge episode is a
real block, never a micro-burst.  Released early when SOC reaches
`charge_max` (never overcharges) and capped at 15 min (never infinite).
Armed/disarmed on the transition edge; the held-charge ticks still run the
Economic-mode self-heal, so a held charge actively keeps the inverter in
Economic mode.  (From 19 to 31 Oct 2026 it was skipped under the exact
planner, which priced a start itself; the planner is gone, so it applies to
both engines again.)

**Discharge SOC floor**: in auto mode (grid_mode active) the discharging
SOC register is written from the *computed* `_reserve_target_pct`
(the planned reserve target), not the raw `battery_discharge_min_level`.
This makes the inverter's hardware floor match the schedule's intended
reserve rather than the absolute minimum. When the EMS is off it falls
back to the user's `discharge_min` setting.

### Model Differences

| Aspect | TREX-5 | TREX-10 | TREX-25 | TREX-50 |
|---|---|---|---|---|
| Max inverter power | 5 kW | 10 kW | 25 kW | 50 kW |
| Enable register | Single `econ_rule_1_enable` (0/1/2) | Same | `econ_rule_1_grid_charge_enable` + peak shaving | Same |
| Power unit | Watts | Watts | Kilowatts (÷1000) | Kilowatts (÷1000) |
| SOC source | Single register | Single register | `min(bat1_soc, bat2_soc)` | `min(bat1_soc, bat2_soc)` |
| Date registers | Written | Written | Not used | Not used |

Rating-only variants are not separate rows because they are not separate maps:
**T-REX-6K** is the 5K column with a 6 kW cap, and **IVGM-15K** / **IVGM-10K** are
the 20K with a 15 / 10 kW cap.  See "Rating-only variants" below.

### ⚠️ Power-register scaling — measured, never inherited (Sept 2026)

Power scaling is the highest-consequence number in a register map, the vendor
documentation is **wrong** about it, and two models that share a document do
**not** necessarily share a scale.

| Model | Telemetry power (4xxx) | Setpoint power (8xxx) | Evidence |
|---|---|---|---|
| T-REX-5/6/10 | raw **W** | **W** | long-standing; T-REX-10 telemetry confirmed by physics in a dump (Oct 2026) |
| T-REX-25 | **/100 → kW**, precision 1 | kW (index 1) | **FROZEN — do not touch.** Proven in the field; firmware was altered, so it legitimately differs from the 50 |
| T-REX-50 | **/10 → kW**, precision 1 | kW (index 1); rated power reads 50.0 = nameplate | issue #237 dump, Nov 2026 — PV1 raw 32 at 616.9 V × 5.3 A, Bat1 raw 27 at 640.2 V × 4.2 A |
| IVGM-50K (T-REX-50 layout) | **/100 → kW**, precision 2 | kW (index 1), as the T-REX-50 | customer B, Sept 2026 — /10 read **10× too high** |
| IVGM-8K/15K/20K | **/100 → kW**, precision 2 | raw **W** | customers A + C, measured — see the IVGM section |

⚠️ **Telemetry and setpoint power are two separate questions, and on the IVGM the
answers DIFFER.**  `const.POWER_UNIT_BY_MODEL` answers the first (consumed by
`WATT_POWER_MODELS` → `determine_grid_power`); `const.SETPOINT_POWER_UNIT_BY_MODEL`
answers the second (consumed by `SETPOINT_WATT_MODELS` → `determine_rule_power`
and `_handle_econ_rule_1_power`).  They were ONE list until Sept 2026, and
collapsing them is not a hypothetical hazard: it made a 5 kW charge command write
raw **500** into a register that wants **5000** — a tenth of the intended charge
power, with nothing in the log.  If you ever find yourself reaching for
`WATT_POWER_MODELS` on a write path, you want the setpoint list.

⚠️ **Corrected 5 Nov 2026 (issue #237): the report below was an IVGM-50K on the
T-REX-50 map, not a T-REX-50.**  The fix went onto the T-REX-50 map, and the
first dump from a real T-REX-50KHP3G01 (firmware master 227 / slave 109 / comm
207; the dump's own physics check said `SCALE SUSPECT`, ratio 0.1) read 10×
LOW: PV1 raw 32 vs 616.9 V × 5.3 A = 3270 W, PV2 25 vs 2500 W, Bat1 27 vs
2689 W, Bat2 28 vs 2789 W.  So the T-REX-50 is back at /10, precision 1, and the
IVGM-50K has its own entry (`ivgm_fifty.py`, derived from the T-REX-50 map at
import — only the 30 telemetry power registers differ; control path, setpoints
and writes are the T-REX-50's, as its owner ran them).  IVGM-50K owners must
re-add the device as IVGM-50K.  Pinned by `test_power_scaling.py`
(`_DUMP_237`, and the IVGM-50K differing in power scale only).

**The (IVGM-50K) report**: all 30 telemetry power registers used index 8 (/10), so a
50 kW inverter reported up to 500 kW — a single PV string of 6.65 kWp read
~50 kW.  Root cause is Felicity's own document: the "Multiple" column says `-1`
for every Kw/KVA row (V01 2025-03-27, V02 2025-05-16, and the IVGM variant
V02 2026-07-23), but the device uses `-2`.  Corroborated four ways by the
reporter: nameplate impossibility, Riemann-integrated power vs the (correct)
day-energy registers, an external sub-meter, and the fact that power factor and
frequency in the *same table* already use `-2`.

**`precision` is not cosmetic here.** `coordinator._async_update_data` applies
`round(value, precision)` **before the EMS sees the number**, so precision 1 on
an 0.01 kW register hands the scheduler 1.6 kW for a 1.56 kW reading.  Index 9
therefore pairs with precision 2.

⚠️ **The 9 kW SETPOINT registers are deliberately untouched** on T-REX-50
(`max_export_power_to_grid`, `grid_peak_shaving_power`, `econ_rule_1..6_power`,
`geninputratepower` — all index 1).  Nobody has measured them; they are
**written**, and they control export limiting and peak shaving.  Guessing a
write scale is how you ask an inverter for ten times the power you meant.
Pinned by `test_trex_fifty_setpoints_are_left_alone` so changing them is a
deliberate act with evidence attached.

⚠️ **T-REX-25 is FROZEN — maintainer decision, Sept 2026.**  Its scaling is
proven on real installations, and its firmware was **altered**, so it can
legitimately differ from the T-REX-50 despite sharing a protocol document.  Do
not "harmonise" the two — it is a tempting tidy-up (the maps sit side by side and
differ by one digit) and an actively harmful one.

Note the asymmetry is deliberate: T-REX-25 keeps **precision 1** where the
T-REX-50 now uses 2.  If the altered firmware reports at 0.1 kW resolution then
precision 1 is *correct* for it and 2 would invent a digit.  Nobody has measured
it, so it stays as shipped.  `test_trex_twenty_five_scaling_is_frozen` enforces
this; changing it means changing that test in the same commit with the
measurement in the message.

⚠️ **Never assert that two models' maps agree.**  Cross-map equality looks like a
free consistency check but encodes a false premise — see above.
`tests/test_power_scaling.py` pins each map *independently*, against what was
measured on *that* hardware, with the evidence recorded in the test.  Same rule
as the IVGM addresses rule.

⚠️ **Nor that one model's registers agree with each other.**  The same trap one
level down, and it bit us: `test_ivgm_power_registers_are_internally_consistent`
asserted a single convention across every power register on a model.  The premise
was false (telemetry ≠ setpoints) and it failed in the dangerous direction — it
passed *because* the setpoints had been "made consistent" with the telemetry, so
the tidy-up that broke them was the thing the test was blessing.  It is now
`test_ivgm_telemetry_and_setpoint_blocks_each_have_one_convention`: consistent
WITHIN each block, deliberately different BETWEEN them.

**Rating-only variants** (`T-REX-6K` ← 5K, `IVGM-15K` and `IVGM-10K` ← 20K): a model that is
electrically a sibling with a different nameplate gets **no map of its own**.  It
aliases the sibling's whole `MODEL_REGISTRY` entry by reference, and the only
thing that differs is `INVERTER_MAX_POWER_KW`.  The alias is deliberate — two dict
literals drift the moment one is edited and the other is forgotten.
`test_rating_only_variant_shares_its_siblings_map` asserts `is`, not `==`, so
equal-but-separate copies fail.  The rating matters on its own: it caps the EMS's
grid-charge planning and the Power Level slider, so a 15K configured as a 20K gets
plans assuming 5 kW it does not have.  **If a variant ever proves not to be
register-identical, give it its own entry — do not edit the shared one.**

**IVGM-10KLP3G1 (issue #249, 26 Nov 2026)** joined as the third rating of the
20K map on the evidence of its own dump, not by analogy: read on the 15K profile
(1.4.0, Elfin gateway, TCP) it answered 475 addresses with none failed, 74/74
groups and no illegal address; Grid A raw 2313 / 65520 / 65500 = 231.3 V,
-1.6 A, -0.36 kW (V × I 370 W, ratio 0.97 — the 0.01 kW telemetry scale); and
`grid_peak_shaving_power` = `max_sell_power` = 10000 W, its nameplate, as the
15K's 15000 was.  Battery and PV read 0 in that dump (none connected or no sun),
so those scales rest on the family's earlier measurements.  The ECO power
controls keep the shared map's 20000 W ceiling, like the 15K's.  Pinned by
`test_the_ivgm_ten_dump_fits_the_three_phase_map`.

### ⚠️ The cards' contract with the register maps (Sept 2026)

**The cards couple to the maps through a string neither file mentions.**
`ha_felicity.js` resolves a sensor by matching the END OF ITS ENTITY_ID, and HA
derives the entity_id from the **display NAME**.  So the card's `total_pv_power`
finds whichever entity is *named* "Total PV Power" — the map's dict key is
irrelevant (the T-REX-10 keys it `pv_total_power` and it resolves fine).  Nothing
fails when the two stop agreeing: the tile renders 0 W, forever, silently.

Adding the IVGM family demonstrated the whole failure class at once.  Its
registers are named from its own protocol document ("Grid Total Power", "Load
APhase Power", "Bat1 SOC"), every existing test passed, and on real hardware the
energy-flow card showed:

| Card tile | What actually happened |
|---|---|
| grid / load / generator power | nothing resolved → 0 W |
| battery SOC (and the icon) | nothing resolved → blank |
| battery voltage | **"SmartLoad Open Battery Voltage"** — a 54 V *setpoint* |
| battery current | **"Grid Charge Battery Current"** — a limit reading 0.0 A |
| PV / battery power | 1000× low (see below) |

The wrong-entity cases are the dangerous ones: 54.0 V on a 48 V pack looks
entirely believable, so nobody reports it.

**Three rules came out of it:**

1. **A new model must expose entities NAMED for the card's keys.**  Its registers
   keep their own documented names (the provenance test requires that); the
   **combined/aggregate layer** carries the shared names.  `ivgm._combined` now
   mirrors the T-REX-25/50 aggregate set, built from the IVGM's own keys.
2. **A combined power sensor must CONVERT its sources, not just add them.**  The
   IVGM aggregates were a plain sum labelled `"W"` — correct while its telemetry
   was raw watts, silently wrong the moment the measured 0.01 kW scale landed
   (reporting 1.46 where the truth was 1460, still labelled W).  The T-REX maps
   had always done the ×1000 inside their own `calc`, so nothing compared the
   two.  `_sum_w` now reads each source's unit from the map and derives the
   factor, so the two cannot disagree again.
3. **Entity resolution prefers the SHORTEST suffix match.**  Several entities can
   end with `_battery_voltage`; `.find()` returned whichever HA listed first.
   The shortest match has the least extra wording in front, i.e. the entity
   actually named for the quantity.  Applied in both cards.

`tests/test_card_contract.py` pins all three (**170 tests**) — it fails on
`main`-before-the-fix with 49 failures, all IVGM.  ⚠️ **The EMS card is
deliberately model-agnostic**: it reads only EMS-computed entities
(`schedule_status`, `energy_state`, prices, the config numbers/selects), which is
why a new inverter family cannot break it.  `test_ems_card_uses_no_raw_register_sensors`
keeps it that way.

*(Known dead code, harmless: the inverter card's `pv_total_power` fallback
matches no entity on any model — `total_pv_power` always resolves first.)*

### Verifying a register map against hardware — the register dump (Oct 2026)

**Ask for a dump, not screenshots.**  Every IVGM scaling bug so far was found
from raw register values plus physics (P vs V×I, a setpoint equal to the
nameplate).  A screenshot shows a decoded number, which hides exactly the thing
being checked.

- **In HA**: Settings → Devices & services → Felicity → ⋮ → **Download
  diagnostics** (`diagnostics.py`).  Reads the model's FULL map (not the
  selected register set) through the integration's own Modbus client — no
  second client slot, HA keeps running.  On IVGM it also reads every address
  the protocol document defines, so unmapped registers come along too.
- **Without HA**: `tools/ivgm_dump.py --host <ip>` (pymodbus only; `--framer rtu`
  for RTU-over-TCP gateways, `--serial` for USB-RS485).
- Both are thin wrappers around `register_dump.py` (HA-free).  The output keeps
  the **raw words** per address, the decoded values, `physics_checks`
  (`SCALE SUSPECT` when P/(V×I) is outside 0.7–1.3) and the decoded ECO windows.

⚠️ **Read-only, and only documented addresses.**  Function 3 only; `plan_reads`
never spans a gap (an undefined address can fault a whole batch).  A failed
batch is retried register-by-register, giving up after 3 consecutive failures
so a dead link can't hang the diagnostics download.

⚠️ **"Download diagnostics" failed with a browser network error — FIXED
(Oct 2026).**  The download is one HTTP request that answers only after the
whole bus read, and the read's time budget was checked only *between batches*.
After a failed batch the register-by-register retry ignored it, and on a flaky
link the "3 consecutive failures" give-up never triggered (a success in between
resets it) — one 60-register batch could cost 60 reads × ~20 s.  The browser
waited, then reported a network error, with the file named after the
config-entry id (the tell: no response headers ever arrived — a normal download
is `ha_felicity-<entry>.json.txt`).  "Resume" cannot help: HA's signed download
link expires after ~30 s and a retry re-runs the read.  Now: the deadline
(`DIAGNOSTICS_BUDGET_S`, 25 s) is checked before **every** read, so the worst
case is the budget plus one read's own timeout; mapped registers are read
first, documented-only extras after; while polling is paused for a silent
inverter (8b) the dump answers at once without touching the bus; the outcome is
logged at INFO ("Diagnostics register dump: N words read …") and recorded in the
file (`budget_s`, `not_read_budget_exhausted`, `skipped`).  Pinned by
`test_a_flaky_link_cannot_run_past_the_time_budget` and two diagnostics tests.  The decoder mirrors
`coordinator._apply_scaling`; `test_scaling_matches_the_coordinator` keeps the
two from drifting.  Pair a dump with a photo of the inverter display taken at
the same moment — that is how the enum values (gaps doc item 0) get confirmed.

**Found by writing it:** the shipped IVGM map contained a register at **0xAAAA**
— a PDF-extraction artifact (the document's prose example of a write frame) with
a ~1,500-character name.  On the `full` register set the integration polled it
every 10 s and created a junk entity.  Removed;
`test_ivgm_map_is_covered_by_the_document` keeps it out (the provenance test
couldn't, because the transcript itself contains the example).

### IVGM family (PROVISIONAL — Sept 2026)

`IVGM-8KLP1G1`, `IVGM-15KLP3G1` and `IVGM-20KLP3G1` are a **different product
line**, added from the Felicity "Inverter Communication Protocol — Series RS485"
document (v01, 2025-03-13).  They appear in the setup dropdown labelled
"(provisional)" and read `docs/IVGM_SUPPORT_GAPS.md` before enabling `grid_mode`
on one — but the family is **no longer entirely unvalidated**: two customer dumps
(Sept 2026) have now confirmed the power scale, the `HH<<8|MM` time packing and
the weekday mask against real hardware.  Everything else in the gaps doc still
stands, and **selling is still unproven**.

The 15K and 20K are **register-identical** — one map, aliased (see "Rating-only
variants" above).  The 15K dump that produced most of the evidence below came from
a unit the owner had configured *as a 20K*, which is itself a demonstration that
only the nameplate distinguishes them.

**The addresses rule: an IVGM address must come from the IVGM document.**  Never
borrowed from a TREX map because the families "look similar" — they are different
product lines and the layouts genuinely differ (`10minovptime` is 0x2205 on IVGM
but 0x2206 on TREX-25/50; the telemetry block is offset by one vs TREX-5/10).  A
borrowed address doesn't fail loudly — it reads or writes a *neighbouring*
register and yields a plausible wrong number.  Enforced, not just intended:
`custom_components/ha_felicity/ivgm_documented_registers.json` freezes every address the document
defines (477 of them, each with the document's own text) and
`test_model_coverage.py` fails on any IVGM register whose address — or name —
isn't in it.  All 363 shipped addresses are document-sourced, zero borrowed (two more, 0xAAAA
and 0x122F, were PDF-extraction artifacts — a prose example and a section
heading — and were removed Oct 2026).
The name check is what actually catches a mis-transcribed address, since a typo
usually still lands on a *valid* address and so slips past the address check.
It asserts **containment**, not equality (`test_ivgm_register_names_match_the_document`):
our name must appear within the document's, normalised.  That is deliberate —
it lets us trim the document's noise (the High/Low suffixes on 32-bit pairs, and
the "(8K donot support)" annotations) while still failing if the name points at a
different register.  Two display names were trimmed in Sept 2026 for exactly that
reason, and the guard stayed green because trimming is legal and re-pointing is
not.  Key *names* are shared with the TREX maps deliberately (handlers look
up by key); the key is the interface, the **address is per-model data**.

⚠️ **The document defines no enum VALUES.**  Address, word size and unit only —
not one value table.  So `system_mode`=0/1/2, `eco_timeofuse`=1,
`ECO1_GridChargeEnable`=1 and the `HH<<8|MM` time packing are all *assumed* from
TREX-25/50.  Unavoidable (something must be written) but they are assumptions;
gaps doc item 0 says how to confirm each from the inverter's display.

**One family map, two models** (`ivgm.py`): the document is 8K-scoped but
documents the family map, annotating 41 registers "(8K donot support)" (phase C,
PV3/PV4, battery 2).  So `_REGISTERS_IVGM_FAMILY` is defined ONCE and both models
derive from it — the 3-phase map is the family, the 8K is the family minus
`_IVGM_EIGHT_UNSUPPORTED`.  Hand-copying into two files is the duplication that
caused the const-stub drift; `test_ivgm_eight_is_a_strict_subset_of_the_three_phase_map`
pins it.  **The 3-phase map is INFERRED — the document never mentions a 20K.**

⚠️ **The IVGM mixes the two existing conventions, and that is the trap:**

| | Register LAYOUT | Power UNIT |
|---|---|---|
| TREX-5/10 | `operating_mode`(0x2103) + `econ_rule_1_enable`(0x2178) | **W** |
| TREX-25/50 | `ECO_TimeOfUse`(0x2207) + `ECOn_GridChargeEnable`(0x2209…) | **kW** |
| **IVGM** | **TREX-25/50 layout** (0x2103/0x2178 are absent entirely) | telemetry **kW** (0.01 kW/count — the document says W and is **wrong**); setpoints **W** (the document is right there) |

Inheriting the layout without the unit would request **1000× the intended charge
power**.  `const.POWER_UNIT_BY_MODEL` is the single place that decides W vs kW —
a *mapping*, so every model declares its unit explicitly and none can acquire one
by being left off a list (`test_every_model_declares_a_power_unit`).
`WATT_POWER_MODELS` is derived from it; `type_specific` consults it in
`determine_rule_power`, `determine_grid_power` (incl. the CT-phase fallback) and
`_handle_econ_rule_1_power`.

⚠️ **The IVGM TELEMETRY unit is a correction to the DOCUMENT, so it covers the
whole family.**  A 20K read `bat1_power` raw **156** for a true **1560 W**, and a
15K confirmed it twice from physics (`bat1_power` 80 vs 53.6 V × 15.1 A = 809 W;
`pv1_power` 146 vs 361.8 V × 4.0 A = 1447 W — both ratios 10).  So 1 count =
0.01 kW, not the watts the document claims.  `_as_centi_kilowatt_power` is applied
to `_REGISTERS_IVGM_FAMILY`, so **every** model gets it.  That is not the
cross-model inference the T-REX-25 freeze forbids — there the two models genuinely
diverge (altered firmware, field-proven scaling, so copying the 50's number would
overwrite a measurement with a guess).  Here no 8K has ever been field-tested and
all maps are generated from one document's one "W" column, so the measurement is
evidence about the source, and a wrong source does not stop at whichever model was
plugged in first.  Split the family only when an 8K is measured — in the same
commit as the measurement.

⚠️ **But the 8xxx SETPOINTS really are watts, and the conversion is gated on the
address** (`_IVGM_SETTING_BLOCK_START = 8192`).  The 15K's factory defaults settle
it: `grid_peak_shaving_power` = **15000** = exactly its 15 kW nameplate (as
0.01 kW, 150 kW); `ECOn_Power` = 7500 = 7.5 kW (as 0.01 kW, 75 kW on a 15 kW
inverter); `max_pv_input_power` = 4850 = 4.85 kW.  A default equal to the
nameplate is the tell.  The first cut of this fix converted *every* power-classed
register and so made the 8xxx block 10× wrong **in both directions** — displaying
75 kW, and writing a 5 kW charge command as raw 500 where the register wants 5000.
Caught before release by this second dump.  This is the same telemetry-vs-setpoint
asymmetry the T-REX-50 map preserves on purpose; the IVGM just makes it
load-bearing on the write path too.  Pinned by
`test_ivgm_telemetry_and_setpoint_blocks_each_have_one_convention`,
`test_ivgm_setpoint_defaults_are_only_plausible_as_watts` and
`test_ivgm_telemetry_is_kilowatt_but_setpoints_are_watt`.

**Two more scale fixes from the same dump** (Sept 2026):
- **Temperatures were raw, not /10** — `environment_temperature` read **410 °C**,
  boost 329, inverter 349, BMS cells 210/200.  Now index 8 (signed /10) +
  precision 1 → 41.0 / 32.9 / 34.9 / 21.0 / 20.0.  The map had contradicted
  itself: `lead_acid_tempe` in the same block was already index 8 and read
  correctly.  Signed matters — ambient goes below zero.  The customer had built
  "Temperatur korrigiert" template sensors to divide by 10 by hand, which is how
  the bug surfaced at all.
- **`bms_total_voltage` (4621) is 0.01 V per count**, not 0.1 — it read **536.0 V**
  on a 48 V pack where `bat1_voltage` read 53.6 V.  Only that one register: the
  neighbouring BMS charge/discharge voltage *limits* (57.6 / 48.0 V) were already
  right at index 1 and must not be swept along.

**Confirmed against hardware** (was assumed from TREX-25/50 — gaps doc item 0):
the `HH<<8|MM` time packing and the weekday mask.  The 15K's six ECO windows
decode to a perfect contiguous day — 00:00→08:00, 08:00→12:00, 12:00→14:00,
14:00→18:00, 18:00→21:00, 21:00→00:00 — and `ECO_EffectiveWeek` = 127 = 0x7F =
all seven days.  Its `ECO_TimeOfUse` also read 1 with all six rules active.

⚠️ **Never write `econ_rule_N_sell_enable` on an IVGM.**  The TREX-25/50 discharge
path writes 0x21FF; the IVGM document does not define 0x21FF–0x2204, and in the
IVGM map those addresses sit **inside the grid under-frequency protection block**.
A stray 0/1 there is not a no-op.  Blocked by `const.IVGM_UNSUPPORTED_WRITES` +
`type_specific._write_if_defined()`.  Consequence: **selling is unproven on IVGM**
(gaps doc item 2).  Note the maintainer's field experience is that the TREX-10
path is the stable one and TREX-25 less so — the IVGM is *forced* onto the
less-proven shape, because its protocol offers nothing else.

**`type_specific.py` now branches on CAPABILITY, not on a hand-listed model pair.**
Every method used to read `if model in (TREX_FIVE, TREX_TEN) … elif model in
(TREX_25, TREX_50)` with **no else**, so a new model silently returned
`None`/`False` from every accessor — the integration would load, entities would
appear, and the EMS would quietly be unable to read the battery or drive the
inverter.  The branches are now `OPERATING_MODE_MODELS` / `ECO_TIMEOFUSE_MODELS`,
and `tests/test_model_coverage.py` fails if any supported model is missing from
exactly one control path, from `MODEL_REGISTRY`, from `INVERTER_MAX_POWER_KW`, or
lacks the registers its own control path writes.  (Verified by removing IVGM from
`ECO_TIMEOFUSE_MODELS`: two tests fail.)

**The maintainer's own IVGM-20K is on the bench (8 Dec 2026) — hardware work
in progress.**  Rules for it (maintainer): read-only first; enum values are
confirmed by changing them in the Felicity app while the raw words are read;
no register write until what the register does is confirmed, then one at a
time; every finding becomes a test with the raw words and an entry in
`docs/IVGM_SUPPORT_GAPS.md` (item 5c holds the first dump).  First dump: no
battery / PV / load connected, so NO telemetry scale was checked; setpoints
20000 W = nameplate, SubTypeID 1062, the inverter clock unset (2023), grid
frequency reading 40.0 Hz unexplained.

### IVAM6048P1G1 — MONITOR-ONLY (Oct 2026)

Added from Felicity's *IVAM High-Frequency Inverter External Communication
Protocol RS485* (v01, 2026-07-06; 9600 8N1, slave 1–31), frozen as
`ivam_documented_registers.json`.  **The document has one register table and it
is read-only telemetry** — no operating/economic mode, no time-of-use rule, no
power limit.  So there is nothing for the EMS to drive, and the model is the
first member of a third category, `const.MONITOR_ONLY_MODELS`:

- `TypeSpecificHandler.async_write_registers` — the bottom of EVERY write path
  (coordinator, number/select/time/date entities, a future write service) —
  refuses on a monitor-only model, logs once, returns False.
- The coordinator never calls `_transition_to_state` for it (reports `idle` /
  self-use instead of warning "transition failed" every poll), and
  `_transition_to_state` refuses too; safe power returns the Power Level
  without throttling (there is no power register).
- `__init__` forces `grid_mode = off` at setup; the Grid Mode select offers only
  `off`; the strategy select is not created.  The EMS does not run, so flexible
  loads do not either.
- `type_specific` reads it through the shared keys (`bat1_soc`, `bat1_voltage`,
  `grid_a_phase_power`, `grid_a_current`) and reports the mode "Monitoring only".

**Why a third category, not "in neither control path":**
`test_model_has_exactly_one_control_path` exists to catch a model someone forgot
to plumb.  A declared absence keeps that test meaningful; an implicit one would
make every future forgotten model look like a deliberate monitor-only install.
The inverse is pinned too: a monitor-only map must contain **no** control
register and no writable entity (`test_control_path_registers_exist_in_the_model_map`).

⚠️ **Its telemetry sits at the IVGM / T-REX-25/50 addresses** (31 of 34 match —
SOC 0x1138, PV1 0x1128, grid 0x1173 …), but 0x118C is *Smart Load power* (W)
where the IVGM has *Micro-inverter total energy* — same block, not the same map.
That match does **not** license borrowing their SETTING addresses: the
addresses rule above applies, and `tests/test_ivam_support.py` fails on any
address or name not in the IVAM document.

⚠️ **The power scale is the document's (W) and unmeasured.**  The IVGM document
also said W and was 10× off.  Monitor-only makes a wrong scale a wrong reading,
not a wrong command; the diagnostics dump's physics checks (now including
`Grid A` and `Load A`) settle it.  Open questions: `docs/IVAM_SUPPORT_GAPS.md`.

Not mapped: the "inquiry – Day/Month/Year" registers (0x1260–0x1269,
0x1294–0x1298) — undocumented period; in the transcript, so the dump reads them.

The card contract exempts two keys on this model only, with reasons
(`_ABSENT_ON` in `test_card_contract.py`): `loadpower_lineside` (no grid-side
meter) and `battery_discharge_depth_on_grid_bms` (no BMS limit registers).  The
replay harness models a monitor-only inverter (`FakeInverter.monitor_only`):
`test_a_monitor_only_inverter_is_never_written` runs a day with the EMS and
safe power ON and asserts zero writes.

### IVGM100600 — 10 kW HV, MONITOR-ONLY, provisional (31 Oct 2026, issue #206)

Felicity Benelux support said the IVGM100600 (10 kW three-phase, battery
180-580 V) is "the same as the T-REX-10K", and the owner ran it on the T-REX-10
profile.  The diagnostics dump (1.3.13, 2026-10-31, Waveshare RS485 TO POE
ETH (B) in "Modbus TCP to RTU", "Auto query storage" mode, 2400 8N1) shows it
answers the T-REX-10 telemetry layout — battery 212.5 V (0.1 V), −148 W, 98 %,
AC 229.6 V / 49.95 Hz, a 6.6 s poll with no timeouts — but is NOT
register-identical:
- **0x1225–0x1238** (line-load / total-load "consumption energy inquiry"
  totals) answer exception 2, ILLEGAL DATA ADDRESS (the maintainer's T-REX-10
  answers them);
- **0x120C TotalCurrent is signed**: raw 65530 = −6 → −0.6 A; physics:
  −148 W / 212.5 V = −0.70 A;
- **0x120D TotalVoltage is 0.1 V**: raw 2130 → 213.0 V beside a 212.5 V
  battery (the document's 0.01 V gives 21.3 V).
- **0x119C–0x11A3 are not implemented** — settled by a second dump (1.4.0,
  2026-11-27, gateway in "Simple Modbus TCP to RTU", 30/30 groups): they read
  4501–4508, a count that tracks the address (address − 7), in BOTH gateway
  modes, so it is the inverter and not the gateway's cache (the first guess).
  So `parallel_system_state` (4501), `load_power_line_side` (4502/4503 →
  295 MW) and `g_uw_exist_num_parallel` (4504) are dropped
  (`ivgm_hv._ADDRESS_ECHO`).  The same pattern at 0x11D0–0x11D6 and
  0x11F9–0x11FD (address − 2) and 0x21AF–0x21C5 (= the address) — none mapped.
  ⚠️ **A plausible-looking small number can be an address echo**: 4501 as a
  "parallel system state" passed every guard.  On a new model's dump, check
  for runs whose value minus address is constant.
- **No household load on this model**: 0x1160–0x1169 read 0 in both dumps and
  the Felicity app shows "–" for household load, so the four
  `load_consumption_energy_*` keys are dropped too (`_NO_LOAD`) — a 0 that
  looks like a measurement is worse than no entity.  The card's line-side load
  tile is exempt on this model (`_ABSENT_ON` in test_card_contract).
- Not a map issue, same dump: `ac_generated_energy_month` read 57551 Wh (=
  the app) while the guard kept 58365 Wh — the counter FELL 814 Wh during the
  night, and the 8s dip rule holds the higher value until the counter passes
  it, which is what keeps HA from counting the climb back twice.  Why the
  inverter's month counter falls is not known (the T-REX-10 day counter did
  the same on 11 Nov).

So, per the rating-variant rule, it has **its own entry** (`ivgm_hv.py`,
`INVERTER_MODEL_IVGM_HUNDRED = "IVGM100600"`), derived from the T-REX-10 map at
import time (never a hand copy): telemetry (0x1xxx), version words (0xF8xx)
and the BMS discharge depth (0x212A, read-only for the card) only; the
0x1225–0x1238 keys, the address echoes and the load counters dropped; the
two corrections applied; every writable entity
type stripped (`status` stays — read-only enum).  **The T-REX-10 map is not
changed** (`test_the_t_rex_ten_map_is_not_changed_by_this_measurement`).

**MONITOR-ONLY, at the user's own risk** (maintainer decision): the battery is
high-voltage, and every EMS voltage (Rule 1 charge 58 V / discharge 50 V) and
every battery setting in the T-REX-10 map is for a 48 V pack.  It is in
`MONITOR_ONLY_MODELS` (no write ever reaches the bus, EMS forced off), and in
the new `TREX_TELEMETRY_MODELS` (= `OPERATING_MODE_MODELS` + IVGM100600), which
type_specific's READ accessors branch on (SOC from `battery_capacity`, grid
power from `total_ac_input_power`, phase currents from `ac_input_current*`);
the WRITE paths still branch on the control path.  The setup label says
"monitoring only, provisional — own risk".  A unit set up as a T-REX-10 must be
removed and re-added as IVGM100600.  `INVERTER_PHASES` = 3 (the id has no P3;
`_PHASES_NOT_IN_ID` in test_model_coverage).  Control needs its own evidence
from a high-voltage unit first.  Pinned by `tests/test_ivgm_hv_support.py` (the
dump's raw words; mutation: dropping it from MONITOR_ONLY_MODELS fails 7) and
the monitor-only replay (parametrised over both monitor-only models).

### T-REX-5/6/10 = IVGM5048 / IVGM6048 / IVGM10048 — documented (Oct 2026)

Support sent *Inverter Communication Protocol — Series RS485*, **V02
2025-09-30** (V01 2025-03-18; V02 adds only 0x21BF–0x21C5), titled for the
**IVGM5048 / IVGM10048**; its machine-code register (0x21B5) also lists the
**IVGM6048** (5048 = 101, 6048 = 401, 10048 = 201).  Same title as the IVGM-8K
document, **different product and layout**: this one is the T-REX-5/10 layout
(`operating_mode` 0x2103, `econ_rule_1_enable` 0x2178, telemetry from 0x1101,
2400 baud), the 8K one the T-REX-25/50 layout.  Never borrow an address across
the two because the titles match.

It is frozen as `trex_documented_registers.json` (458 registers, the document's
name/size/unit/remark; economic-rule rows carry `rule`, since the document names
them only "Start time", "SOC" …).  `tests/test_trex_documented_registers.py`
holds the T-REX-5/6/10 maps to it like the IVGM maps are held to theirs:
every mapped word is documented, names match (spelling-normalised — the
document writes "Convertion", "temperautre", "Operated mode"), every rule row
belongs to its rule.  Result on first run: **all 250 documented addresses in
`trex_ten.py` (178 in `trex_five.py`) carry the document's quantity** — the
AI-generated map was right.  Exceptions, each with its reason in the test:
`setting_data_sn` (0x1100) is not in the document; `min_cell_temperature`
keeps its name where the document repeats "Maximum" (typo).  (The six version
words were a second exception — settled by the dump below.)  Mutation-checked: a rule-2 SOC moved to rule 3, a battery
voltage typed one address on, a dropped select value and an invented address
each fail.

**Select values added** (the document enumerates them, our lists stopped at 2):
`operating_mode` **3 = Oil engine (generator) mode** (5048 firmware 2203+,
10048 firmware 207+) and `econ_rule_N_enable` **3 = ECO mode** — before, a
register holding 3 rendered as an unknown option and the rule summary sensor as
`Unknown(3)`.  The EMS never writes 3; while it is active the self-heal returns
`operating_mode` to 2 (Economic), as for any other non-Economic value.
**On the T-REX-10, rule value 3 is labelled "ECO mode (AC Couple)"** (Oct
2026, maintainer): the Felicity app shows that value as "AC Couple" / "Para
AC" — discussion #230, a T-REX-10K-P3G01 with rules 1-2 set to AC Couple in
the app read raw 3 at 0x2178 / 0x2181 in its diagnostics dump.  A label only
(the select writes the option's position).  T-REX-5/6K keep the document's
"ECO mode" until someone checks their app (`_VALUE_THREE` in
`test_trex_documented_registers.py`).  If AC Couple is wanted with the EMS on,
use rules 2-4: the EMS rewrites rule 1's enable on every transition.

**Setup dropdown** labels the entries `T-REX-5K-P1G01 / IVGM5048`,
`T-REX-6KLP1G01 / IVGM6048`, `T-REX-10K-P3G01 / IVGM10048` — labels only, no
new model ids, so existing entries are untouched.  **Download diagnostics** on
these models now reads every documented address (`register_dump.
load_trex_documented_addresses`), so the unmapped settings come along.

**Settled by a T-REX-10 dump (maintainer's unit, Download diagnostics on
1.3.13, 2026-10-19, charging 8.8 kW from the grid; 534 words, 0 failed,
7.6 s).**  Each answer is a raw word compared with a register that reports the
same quantity — not a guess at the document:
- `line_power_conversion` (0x1195) raw **8430** = `total_ac_input_power` 8430 =
  2877 + 2755 + 2798 over the phases; `bat_power_conversion` (0x1199) raw
  **8825** = `battery_power` 8825 = 55.3 V × 159.6 A; `load_power_conversion`
  (0x1197) raw **495** = `load_power_line_side` 495.  So they are raw **W** as
  the document says; our /10 showed 843 / 882 / 50 W.  Now index 3 / 3 / 0 —
  each the same scaling as its twin.
- `battery_capacity_secondary` (0x11B0) raw **94** beside a 56.7 V pack in the
  same snapshot: whole %, as the document says (0x1110 is the 0.1 % one).  Now
  index 0.  ⚠️ The "secondary" block (0x11AB–0x11CD) is **not a second unit**:
  it follows the Log Type/Index/Time registers, and on this unit its AC input
  read 0 and its timestamp July 2025 — it is the snapshot stored with the last
  log event.  Names left as they are (renaming changes entity names).
- Version words: 0xF83C–0xF841 read 65535 / 523 / 5 / 0 / 0 / 65535; the
  document's 0xF80A–0xF80F read 213 / 311 / 112 / 100 / 100 / 100 (2.13, 3.11,
  1.12, 1.00 …) — where the T-REX-25/50 maps already read.  Moved there on the
  T-REX-10 ("Control panel hardware version" renamed "Control board …" to match
  the document).
- The T-REX-10 telemetry scale itself is confirmed by physics: battery 1.00,
  PV1 1.06, PV2 1.05, grid L1 1.01.  The dump's `physics_checks` used to be
  EMPTY on a T-REX (it only knew IVGM/IVAM key names); it now has T-REX rows and
  `_SAME_QUANTITY` twin checks, so the next dump checks itself.
Pinned with the dump's raw words in `tests/test_trex_documented_registers.py`
(`_DUMP_T10`); a /10 put back or the old version address each fail two tests.

⚠️ **T-REX-10 ONLY — the T-REX-5/6K map is deliberately NOT corrected
(maintainer, Oct 2026: "this is the trex10 only … don't make assumptions").**
A first cut applied the same fixes to the 5K because the two share the
document; it was reverted.  A measurement on one model says nothing about
another — the same rule that freezes the T-REX-25 against the T-REX-50 — and
"they share a document" is exactly the premise that rule rejects.  The 5K keeps
its /10 conversion registers and its 0xF83C version words (listed as the 5K's
own undocumented exception) until a 5K is dumped;
`test_the_t_rex_five_is_not_corrected_from_the_ten` pins it.  The new dump
checks match T-REX-5/6/10 key names only (no other map has them), so a 5K dump
will show `SCALE SUSPECT` on the twins if the 10's finding applies there too —
that is the evidence to act on.  **Still open:** `econ_rule_N_power` is signed per the document
(−rated..+rated W), unsigned in ours — the dump only had positive values
(8000 / 5100), so nothing to measure; harmless for what we write.  ~150 settings
registers stay unmapped on purpose — mostly grid-code protection; the candidates
if ever wanted are zero-export mode/power (0x2176/0x2177, read 2 / 0),
charging mode PV-only/PV+grid (0x21B8, read 0), max AC power (0x21B9, read 0).

*(Dec 2026: the service is admin-only and both services have a schema — 8v.)*

**`ha_felicity.write_register` service — FIXED (Oct 2026, maintainer: "keep the
service via write_type_specific_register").**  The service called
`coordinator.async_write_register`, which the coordinator lost on 2026-01-18
(853c446) when the write logic moved to `TypeSpecificHandler`.  The service had
been added a month earlier (f7e22cd / e9a2c68), and the first tag, v.0.8.1,
already carried both — so it raised `AttributeError` in **every release that
had it**.  Nothing caught it because nothing ran the handler.  It now calls
`coordinator.TypeSpecificHandler.write_type_specific_register(key, int(value))`
— the same path, scaling and whole-number rule as the register entities — so
it also inherits the monitor-only refusal.  The value is in the register's
engineering units (56 for 56 V), as `services.yaml` now says.
`tests/test_write_register_service.py` drives the real handler from
`__init__.py` against the real `TypeSpecificHandler` with a coordinator that is
a **plain object**: a MagicMock answers any method name and would have hidden
exactly this bug.

`INVERTER_MAX_POWER_KW` in `const.py` maps each model to its max power.
The power_level slider range and SOC trajectory calculations use this to
cap grid charge when PV is active: `grid_kw = min(safe_power_kw, inverter_max - pv_kw)`.
This prevents the SOC prediction from assuming unrealistic charge rates
(e.g., 8 kW grid + 7 kW PV = 15 kW on a 10 kW inverter).

---

## EMS Algorithm Deep Dive

### Config Parameters (EMSConfig in ems.py)

| Parameter | Default | Description |
|---|---|---|
| grid_mode | "off" | off / from_grid / to_grid / both |
| battery_capacity_kwh | 10.0 | Effective capacity (coordinator scales nominal × SOH) |
| battery_charge_max_pct | 100.0 | Max SOC limit for charging |
| battery_discharge_min_pct | 20.0 | Min SOC floor for discharging |
| efficiency | 0.90 | Single-direction efficiency (round-trip = 0.81) |
| safe_power_kw | 5.0 | Charge/discharge power limit |
| inverter_max_power_kw | 10.0 | Total inverter power limit (model-specific) |
| consumption_est_kwh | 10.0 | Daily consumption (or 7-day rolling avg) |
| yesterday_deficit_kwh | 0.0 | Carried forward from previous day; reset on grid_mode change |
| reserve_target_pct | 0.0 | 0=dynamic; >0=monotonic floor, max(fixed, dynamic) — only raises |
| arbitrage_price_delta | 0.0 | Min buy→sell spread to trade in 'both' mode (>0 gates sells at buy+delta; 0 = automatic profitability check) |
| battery_cycle_cost_eur_kwh | 0.0 | Wear cost; added to min sell price |
| optimization_priority | "cost" | cost / longevity / self_consumption |
| block_export_on_negative_price | True | Skip sell scheduling at p < 0 |
| charge_to_full_on_negative_price | False | Schedule every p<0 slot (revenue at p<0); accepts forced PV curtailment |
| discharge_to_make_room_for_negative_price | False | Pre-emptively discharge before p<0 PV windows so PV can fill the battery |

The coordinator applies a SOH factor to nominal `battery_capacity_kwh`
before constructing `EMSConfig` — ems.py treats the capacity as
already-effective.  SOH is estimated from cumulative cycle throughput
(see "Cycle counting + SOH" below).

### Core Concept: Reserve Target

The algorithm does NOT try to fill the battery to 100%. It calculates a **reserve target** — the minimum SOC to maintain at all times. By default that's "just enough to survive overnight"; the user can raise it with `reserve_target_pct`:

```
dynamic_reserve = discharge_min_kwh + overnight_reserve × boost
  where overnight_reserve = consumption_per_hour × overnight_hours
        boost = 1.25 if optimization_priority == "self_consumption" else 1.0

Dynamic (reserve_target_pct = 0):
  reserve_target = dynamic_reserve

Fixed (reserve_target_pct > 0):
  reserve_target = max(reserve_target_pct × capacity, dynamic_reserve)
```

**Time-aware `overnight_hours` (from_grid only, fixed July 2026)**:
`calculate_self_consumption_reserve` takes the current time.  During the day
`overnight_hours = (24 − sunset) + sunrise` (the full night — charge up before
sunset).  But once we're PAST sunset, it covers only the REMAINING hours to
sunrise.  Without this, a high-consumption house keeps demanding a full-night
reserve at e.g. 22:30 — which (×1.25 boost, capped at capacity) pins the
target at ~100% of a small battery and forces grid charging at PEAK evening
prices to "maintain" a reserve the battery is meant to be DISCHARGING through
overnight (then tomorrow's PV refills it for free).  Real customer report:
72 kWh/day house, 48 kWh battery at 85% SOC at 22:31, MILP booked 4 charge
slots at ~18 €/kWh.  Scoped to **from_grid** (`_schedule_from_grid` and the
MILP reserve when `grid_mode == "from_grid"`): in both/to_grid the reserve
also gates SELLING, where shrinking it at night changes trade economics and
caused two-day-optimization regressions, so those keep the full-night reserve.
The tomorrow-side reserve in `select_unified_charge_slots` is always
full-night (tomorrow's whole night is still ahead).

**Boost dropped at night (from_grid)**: the time-aware reserve alone wasn't
enough — the 1.25× self_consumption boost re-inflated the (shrunk) night
reserve to ~84%, so the battery was still topped up at peak (1 residual
slot).  `_compute_reserve_target(apply_boost=...)` now suppresses the boost
when `_is_night(...)` (past sunset / before sunrise).  Rationale: the boost
exists to hold extra *PV* energy for self-use — a daytime concept.  At night
there's no PV to preserve; the battery just needs survival to sunrise, then
tomorrow's PV refills it.  With both fixes the customer scenario charges 0
slots (reserve 69% < 85% SOC).  `_is_night` / `_sunset_sunrise_hours` are
shared helpers.  Pinned by `test_self_consumption_boost_dropped_at_night`
and `test_time_aware_no_expensive_night_charge`.

**`reserve_target_pct` is a MONOTONIC FLOOR — it can only RAISE the target,
never lower it.** This is the whole point of the setting: "keep AT LEAST this
much in the battery at all times." A higher value keeps the battery fuller
and pulls more charging into *today* (the deficit / midnight-constraint logic
charges to reach the reserve).

⚠️ **Fixed June 2026** (was a real, user-reported bug): the old formula was
`max(reserve_target_pct × capacity, discharge_min_kwh)` — it ignored the
dynamic overnight reserve and the self_consumption boost entirely. So a fixed
reserve *below* the dynamic value would **lower** the target and charge the
battery LESS full than `reserve_target_pct = 0` would. Setting "I want more
reserve" produced "charge less full." Now `max(fixed, dynamic)` makes it
monotonic. Lives in `_compute_reserve_target` (single source) → greedy and
MILP both inherit it; the tomorrow-side reserve in `select_unified_charge_slots`
and both JS-card mirrors apply the same `max(fixed, dynamic)` rule.

Example: 60 kWh battery, 35% min, 38.5 kWh/d consumption, sunset 19:00, sunrise 7:00
- min_kwh = 21 kWh
- overnight = (38.5/24) × 12h = 19.25 kWh → rounds to ~19.3 kWh
- dynamic reserve_target = 21 + 19.3 = 40.3 kWh (~67% of 60 kWh)
- A user setting reserve_target_pct=35% (21 kWh) does NOT lower it to 21 —
  `max(21, 40.3) = 40.3 kWh` stands. Setting 80% (48 kWh) raises it to 48.

**Reserve exposed even when scheduler is disabled**: `calculate_schedule`
short-circuits when `grid_mode == "off"` (or no price data), but it still
computes `self_consumption_reserve` and `reserve_target_pct` before the
early return. Otherwise the frontend's "night target" line and "overnight
need" stat would collapse to the bare discharge-min floor (the line would
read e.g. "35% night target" — just Min SOC — instead of the true dynamic
target). The card also has a client-side fallback (`_overnightReserveKwh`,
mirroring `calculate_self_consumption_reserve`) that kicks in when the
backend value is 0 — relevant in `price_mode = manual`, where the optimizer
isn't run at all.

### Deficit Calculation (all modes)

```python
# Snapshot: how much are we short RIGHT NOW?
battery_shortfall = max(0, reserve_target - current_kwh)
snapshot_deficit = max(0, battery_shortfall - net_pv)

# Predictive: simulate SOC through all remaining slots
_, min_projected, max_projected = _project_soc_trajectory(...)
predictive_deficit = max(0, reserve_target - min_projected)

# Solar protection: if solar fills battery to 95%+ capacity, no grid needed
if max_projected >= max_battery_kwh * 0.95:
    predictive_deficit = 0.0

# Consumption-deviation correction: detect unexpected loads (car charger,
# oven, etc.) draining the battery faster than the trajectory predicted.
# Compare predicted SOC (from previous schedule's trajectory) with actual.
deviation = _consumption_deviation_kwh(state, current_kwh, reserve_target, capacity)
# Guards: >1 kWh floor (noise),
# 0.5× damping (avoids over-reaction on transient loads like kettles).

# Use the worse case + deviation + carryover
energy_deficit = max(snapshot_deficit, predictive_deficit) + deviation + carryover
```

### PV Confidence Factor

Scales forecast by actual-vs-expected production to handle cloudy days:

```python
pv_confidence = actual_produced_so_far / forecast_expected_by_now
# Clamped to [0.1, 1.0]
# Only activates when >1 kWh was expected (avoids early-morning noise)
```

### Net PV Surplus (Hourly Model)

Only counts hours where PV > consumption (battery can only charge from surplus):

```python
for each remaining hour:
    surplus = pv_hourly[hour] × pv_confidence - consumption_per_hour
    if surplus > 0:
        total_surplus += surplus
```

### Slot Selection

**from_grid**: Pick cheapest slots to cover deficit
**to_grid**: Pick most expensive slots to sell surplus above reserve
**both**: Do both, with profitability filter:
```python
min_sell_price = max_buy_price / (efficiency × efficiency)
# Only sell if revenue > round-trip cost
```

### Unified Two-Day Optimization

When tomorrow's prices are available, merges today+tomorrow slots, picks cheapest from combined pool. The tomorrow-side reserve target honours `reserve_target_pct` and the `self_consumption` 1.25× boost, same as today's.

**Today vs tomorrow: keep today's charge when it beats tonight's grid
(maintainer decision, Oct 2026 — replaces the unconditional "no safety
swap").**  The inverter switches the house to grid passthrough once SOC hits
`min_kwh`, so deferring today's charge to a cheaper tomorrow is never unsafe —
but it is not free either: the house then buys from the grid at TONIGHT's
prices.  `select_unified_charge_slots` therefore projects the battery without
today's charging up to tomorrow's first planned charge, collects the grid kWh
the house would draw at the floor, and keeps a today slot when
`price / eff²` is below the average price of the grid kWh it would displace
(the earliest ones after it — later kept slots displace the next ones).
Earliest first among equal prices, so the battery fills as soon as possible.
An equal amount of tomorrow's dearest planned charging is dropped.  Still
defers when today is dear: `test_safety_swap` (0.30 evening = 0.37 after
losses vs a 0.30 night) passes unchanged.  Real replay: 13:30, today's midday
0.08 vs tomorrow 0.075, evening 0.40 / night 0.20 — the old rule charged
nothing today and cost €3.44 to noon the next day, now €1.38 (MILP, which
already modelled this through its horizon, €1.42).  Pinned by
`TestKeepTodaysChargeWhenTonightsGridIsDearer` and
`test_cheap_today_is_not_deferred_to_a_marginally_cheaper_tomorrow`.

**Exception — `self_consumption` priority: the reserve by SUNRISE** (31 Oct
2026, maintainer decision; was "by midnight" until then).
`select_unified_charge_slots` makes sure today's `energy_deficit` is covered
by slots BEFORE THE NEXT SUNRISE (`_next_sunrise`: today's when it is still
ahead, else tomorrow's from tomorrow's PV curve, 07:00 by default): the rest
of today plus tomorrow's night slots, cheapest first, ties earliest.  Without
any deadline the user saw "tomorrow never comes" — every day deferred to the
next day's cheaper slots; sunrise is a fixed time, so that cannot return.
"By midnight" bought the evening peak ahead of a cheaper night (22 Oct 2026
evening: 0.43 tonight, ~0.53 after losses, for energy used before midnight
where the grid cost 0.43; now the house runs on the grid until midnight and
the 0.25 night charges the battery for the morning).  The MILP: from midnight
to sunrise the grid feeding the house costs the reserve penalty (see the MILP
model).  Known simplification (greedy): the amount is still today's whole
deficit (reserve = Min SOC + the night's need), so when it is bought after
midnight a little is left at sunrise for the morning.  Pinned by
`TestSelfSufficiencyReserveBySunrise` (both engines; mutation-checked for
each), `TestSelfSufficiencyTodayFirst` and the replay
`test_self_sufficiency_reserve_by_sunrise_not_by_midnight`.

### Per-Slot SOC Validation

After selecting slots, simulates battery forward through every slot. Drops slots that would violate bounds:
- Charge pushing SOC > capacity → drop most expensive non-negative charge first, then negative-price charges if needed
- Discharge pulling SOC < minimum → drop least profitable discharge

Negative-price slots are preserved when PV alone would fill the battery
(surplus ≥ 90% of remaining capacity).  In that case the overflow is
PV-caused — pruning negative-price slots won't prevent it, and the
negative-price income is pure profit.  When PV is insufficient to cause
overflow on its own, negative-price charge slots are still pruned to
prevent forced grid export at penalty rates.

**Partial-charge keep (greedy from_grid — consumption arbitrage, July 2026)**:
when a charge slot *causes* an overflow but the battery had real room entering
it (`soc_before < capacity`), the inverter physically charges what FITS
(`capacity − soc_before`) and the rest spills — the slot still stores cheap
grid energy.  The default validation drops the whole slot; in from_grid that
threw away a genuinely-useful partial charge and left the battery to ride the
floor through expensive hours (greedy "myopia": a 10 kWh battery, zero PV,
12 kWh/day load charged only **1 of 2** cheap night slots because the two
cheapest were consecutive and the 2nd overflowed — then paid 0.30 evening
grid, ~2× the MILP cost).  `keep_partial_charges` (passed True only by
`_schedule_from_grid`, off for to_grid/both/override validation) keeps a
**substantial** partial charge (stores ≥ half the slot's energy); a near-full
battery where the slot would store only a sliver still falls through to the
normal drop, so we never schedule a charge for a negligible top-off.  Greedy
now charges both cheap slots (matching MILP) on no-PV / undersized-battery
days.  Pinned by `TestGreedyPartialChargeNoSun`.

**Phantom-charge detection**: when a charge slot is scheduled at a
moment the battery is already at capacity (`soc_before >= capacity - 0.01`),
the inverter physically cannot store the energy (BMS rejects).  These
slots are dropped regardless of price — even negative-price slots,
because the income doesn't materialise if no grid energy is drawn.
The validation simulates forward through PV-only overflows (clamping
soc and continuing) instead of breaking on the first PV-caused
violation, which lets it detect phantom charges later in the day.

**Re-shop after overflow drop (greedy from_grid, July 2026)
— `_fill_charge_to_deficit`**: the greedy selector picks the cheapest slots
cheapest-first.  When the two cheapest slots land *back-to-back* on a small
battery, charging them consecutively overflows capacity, so SOC validation
drops one — and the dropped energy was previously never re-allocated, leaving
the overnight deficit half-covered.  Real symptom: a 20 kWh battery under a
40 kWh/day load charged only **1 of 2** needed cheap night slots, then rode
the floor ~9 h earlier than the MILP plan (which placed its second charge
*later*, after consumption had freed headroom).  After validation,
`_schedule_from_grid` now re-shops: it walks the remaining slots
cheapest-first and adds each candidate that (a) is priced **≤ the marginal
price the selector already committed to**, (b) survives a fresh validation
against the kept set, and (c) increases delivered charge energy — until the
deficit is covered.  Two guards keep it cost-first:
- **Price ceiling** (`max_price` = max price of the selected set): we only
  re-shop into a slot as cheap as the ones already chosen.  We must NOT reach
  for a pricier slot to chase the deficit — bridging an overnight need by
  charging a 0.30 evening peak (while the chosen slots were 0.15, or while
  cheap 0.05 night grid follows after midnight) costs MORE than drawing the
  shortfall from the grid live (round-trip loss on a higher price).  Same
  no-safety-swap economics the two-day selector applies.
- **PV-aware headroom cap** (`min(deficit, max_battery − current − net_pv)`):
  when PV surplus will fill the battery, the target shrinks so we don't
  over-charge.
Scoped to greedy `from_grid` and skipped for
`charge_to_full_on_negative_price` (its negative-slot handling is outside the
deficit model).  No-op for healthy schedules (validation dropped nothing →
delivered energy already meets the target).  Pinned by
`TestGreedyReshopAfterOverflow` (re-shops a cheap slot; never an expensive
one).  This closes most of the greedy/MILP gap on undersized-battery /
heavy-load days without touching MILP.

### Top-Off Horizon Cap (self_consumption, Sept 2026)

**Physical headroom is not a reason to buy.** The self-consumption top-off
fills the battery toward max SOC for later self-use — but storing energy only
pays when there IS a later shortfall for it to cover.  Before it buys, the
selector computes the two-day energy balance (`_topoff_horizon_need_kwh`):

```
need = (rest-of-today consumption + tomorrow consumption)
     - (rest-of-today PV + min(0.8 × pv_forecast_tomorrow, tomorrow consumption))
     - (current_kwh - min_kwh)                 # the battery's usable energy
room = min(physical headroom - committed, need)
```

When `need <= 0` the house is already covered by the battery plus the
forecast, so a kWh bought now has **no consumer inside the horizon**: it sits
through a whole solar day, pays the round-trip loss and a cycle of wear, and
then has to make room for PV that arrives free — ending up spilled or exported
at midday prices.

**Real customer report (the screenshot this was built from):** 76.8 kWh
battery at **78% SOC at 11:00**, dull day (9.4 kWh PV left) but **47 kWh of sun
forecast for tomorrow**, on a curve whose cheapest remaining slot was still
**0.30 €/kWh**.  Survival deficit **0.0 kWh** — yet greedy booked **10 slots /
18 kWh (~€6)** purely to reach 100%.  The MILP bought **nothing** on identical
inputs (its terminal reward is capped at the reserve), so this cap brings
greedy into line rather than inventing new behaviour.  After the fix greedy
also buys nothing and the card explains why: *"Battery (78%) plus 47 kWh of sun
forecast for tomorrow already covers what we'll use — buying now would only
displace free solar."*

**Scope is strictly discretionary.** The survival deficit and the reserve target
are computed separately and are never reduced by this cap —
it can lower what we buy for comfort, never what we buy to survive the night.
Measured gradient on the customer's inputs (greedy, 11:00):

| SOC | sunny tomorrow (47 kWh) | dark tomorrow (4 kWh) |
|---|---|---|
| 90% | 0 slots · €0.00 | 0 slots · €0.00 |
| 78% | **0 slots · €0.00** | **6 slots · €3.63** |
| 60% | 4 slots · €2.41 | 17 slots · €10.56 |
| 45% | 12 slots · €7.33 | 20 slots · €12.60 |
| 22% | 20 slots · €12.60 | 20 slots · €12.60 |

Guards that keep it conservative:
- Tomorrow's PV is credited only up to **tomorrow's own consumption** (surplus
  beyond that displaces no purchase we were going to make anyway).
- Only `_TOMORROW_PV_TRUST = 0.8` of the forecast is credited — a forecast is a
  prediction, not a measurement, so one optimistic sunny forecast can never
  talk the EMS out of a genuinely-needed top-off.  (Today's remaining PV needs
  no haircut: it is already confidence-scaled from actual-vs-expected output.)
- **No tomorrow forecast → credit 0 → behaviour unchanged** (back-compat for
  new installs and installs without a forecast entity).
- Profile-aware when `consumption_hourly_kwh` exists, flat average otherwise.

Because tomorrow's forecast now drives TODAY's plan, `pv_forecast_tomorrow` was
added to the coordinator's skip-recalc hash — a front moving in (47 kWh forecast
dropping to 10) re-plans immediately instead of waiting for the next slot
boundary.  Pinned in both directions by `TestTopOffHorizonNeed` /
`TestTopOffHorizonNeedUnit` and the `self_suff_big_pv_tomorrow_no_topoff` /
`self_suff_dark_tomorrow_still_tops_off` simulator scenarios.

### Arbitrage Price Delta (both mode) — the TRADE TRIGGER

`arbitrage_price_delta` is the explicit minimum buy→sell spread required
to trade.  Two regimes:

**delta > 0** — the delta *replaces* the automatic profitability check:
- Charge-to-full activates only when `max_remaining - min_remaining >= delta`
- Every sell slot must clear `buy_reference + delta`, where buy_reference =
  the most expensive scheduled charge slot (or the cheapest remaining price
  when nothing is scheduled to buy).  When no slot clears the bar, **no
  sells are scheduled at all** — "don't trade unless the spread is ≥ X".
- The round-trip + cycle-cost floor still applies on top (the gate is
  `max(round_trip_floor, ref_buy + delta)`).

**delta == 0 (default)** — automatic profitability check (legacy): trade
whenever the peak price covers round-trip losses on the cheapest buy
(`peak >= cheapest / efficiency²`), with the cycle-cost filter on top.

History: before June 2026 the delta could only *widen* activation (the
automatic check ran unconditionally first), so it could never suppress
selling — users setting 20 ct were still sold at 9 ct spreads.  The
sell-gate semantics fixed that.  Mirrored in `_compute_tomorrow_schedule`
and in both JS sims (`_simulateSchedule`, `_simulateScheduleTomorrow`).

### Headroom Constraint

Prevents over-scheduling when PV will fill the battery:
```python
headroom = max(0, max_battery_kwh - current_kwh - net_pv_surplus)
max_today_slots = floor(headroom / effective_per_slot)
# Negative-price slots pass through here (profitable to consume).
# SOC validation prunes only when PV alone wouldn't fill the battery.
```

### Power-Aware Charge Slot Selection

`select_unified_charge_slots` accumulates each candidate slot's
*actually-achievable* grid charge energy instead of a flat
`ceil(deficit / effective_per_slot)` count:

```python
grid_kw  = min(safe_power_kw, max(0, inverter_max_kw - pv_kw_at_hour))
slot_kwh = grid_kw × slot_hours × efficiency
# accumulate cheapest-first until deficit covered
```

Consequences:
- High charge power → deficit covered by just the few cheapest slots
  (fixes "starts charging too early, already full when the cheapest
  slots arrive").
- Midday slots where PV saturates the inverter deliver 0 grid kWh and
  are **skipped** (previously they were counted as full-power slots,
  inflating the selection).
- PV-throttled slots count their reduced energy, so enough companions
  are selected to actually cover the deficit.
- Falls back to the flat count when power params aren't supplied
  (legacy/test callers).  The tomorrow-schedule reconstruction in
  `_compute_tomorrow_schedule` mirrors the same accumulation.
- The JS card's client-side slider preview still uses the flat count
  (documented divergence; backend is authoritative when no sliders
  are active).

### Negative-Price Strategies (charge_to_full / discharge_to_make_room)

Two orthogonal opt-in flags that change how negative-price slots are
handled.  Both are off by default and compose with all grid modes
(from_grid, to_grid, both).

**`charge_to_full_on_negative_price`** — acts *during* p<0 slots
- In `_schedule_from_grid` / `_schedule_both`, after the normal
  cheapest-slot selection, every negative-price slot in the remaining
  window is added to the charge set (deduplicated).
- `_validate_schedule_soc` is called with `keep_all_negative_charges=True`.
  When set, negative-price slots are exempt from overflow pruning even
  when PV alone wouldn't fill the battery (the legacy `pv_fills_battery`
  exemption is broadened to "all negatives").
- Phantom-charge slots (battery already at capacity entering the slot)
  are kept too — the inverter may try to charge and the BMS will gate
  it.  No harm; the schedule reflects user intent.
- Trade-off: the user accepts some forced PV curtailment in exchange
  for guaranteed revenue at every p<0 slot.

**`discharge_to_make_room_for_negative_price`** — acts *before* p<0 slots
- New helper `_select_discharges_for_pv_headroom` runs after charge
  selection.  Walks the SOC trajectory forward; whenever a negative-
  price slot with PV surplus would overflow the battery, schedules
  discharge in the *most expensive* earlier positive-price slot to
  create headroom.
- Validity: SOC must never drop below the absolute `min_kwh` floor
  (hardware safety), and end-of-day SOC must remain >= reserve_target
  (overnight coverage).  Temporary dips below reserve during the day
  are allowed — the negative-window PV will refill the battery.
- Works in `from_grid` mode (which normally never discharges) as well
  as `to_grid` / `both`.  In `both` mode, the make-room discharges
  are merged with the regular sell-side selection (sells take
  precedence on conflicting slots).

**Composition**: when both flags are on, make-room discharges are
scheduled before negative windows, then charge slots fire during the
negatives.  Net effect: maximum profit on negative-price days
(discharge at peak + buy at p<0 + PV fills the cleared battery).

Exposed as off/on select entities (`HA_FelicitySpecialModeSelect`)
in the UI.

---

## Safe Power Management (coordinator.py `_check_safe_power`, ~1307-1424)

Monitors grid current per phase and adjusts inverter power.

**Maintainer rule (23 Oct 2026): the rule-1 power stays at the user's Power
Level and is written ONLY when a phase is over `max_amperage_per_phase`; it
goes back to the Power Level as soon as that level fits again** (Known Issues
8n).

| Condition | Action |
|---|---|
| A phase > 100 % of max_amperage, battery charging/discharging above 1 kW | While charging, step the EV down first (8x); cut battery power for the rest in the same poll, in ONE step, so the busiest phase lands at `SAFE_POWER_TARGET` (90 %): `ceil((I − 0.9·Imax) × 0.230 × phases)` kW, min 1 kW |
| A phase > 95 % of max_amperage, battery at its 1 kW minimum (or idle) | Step EV current down / shed loads |
| Below the Power Level, battery charging/discharging | Back to the Power Level in one write when `I + (level gap) × 1000/(230 × phases)` ≤ 90 %; else up to the highest whole kW that fits, sized on the highest current of 120 s (8w); a shed load that fits returns first |
| Battery idle (EMS on) | **Nothing written** — no sync, no restore; loads may still be shed above 95 %.  The next charge/discharge transition writes the Power Level (24 Oct 2026, 8n) |
| Within `SAFE_POWER_SETTLE_S` (30 s) of a CUT | Nothing: the inverter is still ramping down, the reading is stale-high |
| Anything else | Nothing written |

**Order — the car's current first, the battery second, loads off last
(maintainer decision, 1 Jan 2027 — 8x; from Oct 2026 until then the battery
went first).**  Not during an EV Boost, and only while the battery charges.
Loads are switched off only once the battery is at its minimum and the
current is still above 95 %.

Also detects external changes (user adjusting via inverter app).

With flexible loads configured, loads are switched off only after the battery
is at its minimum — see "Safe power priority chain" under Flexible Load Control
and Known Issues 8h (the protection was defeated whenever a flexible load ran).

**One-step cut (maintainer decision, Oct 2026).**  The battery cut used to be
2 kW per poll above 95 % and 1 kW above 80 %, so 8 kW took four polls (~40 s)
to come down.  It now jumps straight to the level that brings the measured
phase current back to 90 % of the limit (80 % until 23 Oct 2026): `cut =
ceil((I − 0.9·Imax) × 0.230 kV × phases)` kW, never below 1 kW.  The battery's power is spread over the
inverter's phases, so a kW cut lowers each phase by `1000 / (230 × phases)` A;
`const.INVERTER_PHASES` declares the phase count per model (1 for T-REX-5/6 and
IVGM-8K, 3 for the rest — `test_every_model_declares_its_phases` checks it
against the model id).  ~~Recovery +1 kW per poll below 70 %~~ — replaced
23 Oct 2026 by the one-write return to the Power Level once it fits (8n).

---

## Frontend Card (ha_felicity_ems.js)

### Display Elements
- Battery indicator (10-segment, color-coded by SOC)
- Price chart (canvas) — bars per slot, colored by action
- **Price under the pointer** (Jan 2027, maintainer: the chart is "very small
  and hard to read"): hovering, tapping or sliding shows the slot's time and
  price in large text above the chart (`_showSlotPrice`, HTML over the canvas,
  no redraw).  It and the override click use ONE slot lookup (`_slotAtPointer`),
  so the price shown is that of the slot a click picks.  Not in the PV-only
  preview (no prices).  A lifted finger leaves it for 3 s
- **PV production overlay** (very light yellow solar hump) — drawn on top of
  the price bars but UNDER the SOC line, so the SOC visibly rises as the sun
  produces.  Per-slot PV from `sim_params.pv_hourly_kwh` (× pv_confidence),
  SYNTHESIZED from the daily forecast total when no hourly breakdown exists
  (`_synthPvHourly`, mirrors `ems._synthesize_pv_hourly`) so PV is never
  invisibly flat.  Toggled by the **☀ PV** button in the chart header
  (`_showPv`, persisted to localStorage; default on).  Not drawn in the
  tomorrow PV-only preview (which already shows PV bars).  Mirrors the
  day-simulator's PV visualization.
- SOC trajectory line (blue dotted)
- Projected overnight-minimum line (purple dashed) — the lowest SOC% the
  battery is predicted to reach before tomorrow's sun refills it
  (`_projectedOvernightMinPct`: min of the future SOC trajectory + tomorrow's
  early-morning slots).  Replaced the old "night target"/reserve line, which
  showed an aspirational floor the SOC frequently sat *below* (cost-
  optimisation declines to top off at peak prices) and so told the user
  little.  The "overnight need" kWh stat still shows the reserve energy.
- Threshold line (yellow dashed)
- PV stats (actual, remaining, forecast today, forecast tomorrow)
- Schedule stats (charge/discharge counts, planned kWh, reserve)

### Tomorrow PV-Only Preview
When tomorrow's prices are not yet available (typically before ~13:00)
but a PV forecast exists, the Tomorrow tab is enabled with a solar-only
preview instead of being greyed out.  Shows:
- Warm-yellow PV production bars (kWh per slot, distributed 06-18h)
- Baseline SOC trajectory (PV + consumption, no grid actions)
- Reserve target line — user can immediately see whether solar alone
  keeps the battery above overnight reserve
- Banner: "Without grid actions · Prices expected ~13:00"
- No price axis, no charge/discharge actions, no slot click overrides
When prices arrive the tab automatically switches to the full schedule
view with all normal features.

### Strategy Presets
The card shows a Strategy dropdown as the primary user-facing control.
Selecting a strategy auto-configures the underlying knobs. Individual
knobs remain accessible behind an "Advanced settings" toggle.

| Strategy | grid_mode | optimization_priority | Notes |
|---|---|---|---|
| Save Money | from_grid | cost | Buy cheap grid power, no selling |
| Self-Sufficiency | from_grid | self_consumption | Maximize PV self-use (1.25× reserve) |
| Battery Care | from_grid | longevity | Minimize cycling (0.05 €/kWh floor) |
| Trader | both | cost | Buy cheap, sell expensive (auto profitability) |
| Custom | (unchanged) | (unchanged) | User manages all knobs manually |

**Presets set ONLY the two knobs that DEFINE a strategy** — `grid_mode` and
`optimization_priority`.  They must NOT touch any user-owned preference:
`reserve_target_pct`, `arbitrage_price_delta`, `battery_cycle_cost_eur_kwh`,
or the negative-price flags (`block_export_on_negative_price`,
`charge_to_full_on_negative_price`,
`discharge_to_make_room_for_negative_price`).  **Bug (fixed twice):** the
presets used to also write those five, so re-selecting a strategy (or the card
re-applying one, or the user re-picking their strategy after a re-install)
silently reset the user's tuning every time — the reported "arbitrage_price_delta
/ negative-price / cycle-cost settings aren't remembered" symptom.  All five
removed from `STRATEGY_PRESETS` in `select.py`; they now persist independently.
`battery_care` still works with only `optimization_priority=longevity` because
both engines enforce a 0.05 €/kWh cycle-cost floor from the priority itself
(`max(cycle_cost, 0.05)`); `self_sufficiency` applies its 1.25× reserve boost
from the `self_consumption` priority, so neither needs an explicit numeric
knob in the preset.  Install-time defaults still come from
`config_flow._get_default_options` / the `__init__` `defaults_to_set` migration
(which only fill MISSING keys, never overwrite).  **Audit (all writers
checked):** the number/select/text entities each write only their own key via
`dict(options)` + one update; the two `slot_overrides` writers use
`{**entry.options, …}` (preserve everything); `defaults_to_set` fills missing
only.  The strategy preset was the sole clobbering path.

### Schedule Reason ("Why" Line)
Below the chart, a one-line explanation of the current schedule decision
is shown. Examples:
- "Charging to cover a 4.2 kWh shortfall"
- "Storing cheap energy for the coming days (this week's average 0.478/kWh)"
- "Not trading: spread 0.09 < your 0.20 minimum"
- "Buying up to 0.080, selling from 0.280 — spread 0.200/kWh"
- "Solar fills battery to 95% — no grid charging needed"
- "EMS is off — select a strategy to start optimizing"

**The reason says WHY, and repeats nothing the card already shows (Dec
2026, maintainer: "too much double info").**  No engine name (the MILP badge
says it — the MILP reasons used to start "MILP plan: buying 1+32 slot(s)"),
no slot counts (the stats row has them) and no "up to <price>" for a plain
charge (THRESHOLD shows the dearest charge price).  Prices stay where they
explain a trade (the spread, a sell range).  Pinned by
`test_reason_repeats_neither_the_engine_nor_the_slot_counts` (both engines,
all three modes; restoring the old MILP prefix fails 6).

**The stats row shows only what is happening** (`_renderStats`): no
"0 sell", no "0/1 loads active"; charge, sell, planned kWh, overnight need
and running loads each appear only when non-zero, and an empty row is not
drawn.  The Today tab shows charge slots as `today+tomorrow`; the Tomorrow tab
shows tomorrow's own count and kWh (it said "12+12" for 12 slots until 8u).

Backend populates `schedule_reason` on `ScheduleResult`. Exposed as
`schedule_reason` attribute on the `schedule_status` sensor. The card
reads it from `_getAttr("schedule_status", "schedule_reason")`.

### Interactive Controls
- **Strategy dropdown** (save_money/self_sufficiency/battery_care/trader/custom)
- **Advanced settings toggle** — shows/hides:
  - Grid Mode dropdown (off/from_grid/to_grid/both)
  - Price Mode dropdown (manual/auto)
  - Max SOC / Min SOC dropdowns
  - Power Level slider (live preview)
  - Price Threshold Level slider (live preview)

**Manual slot override intent is grid-mode-aware** (`_handleCanvasClick`):
- `from_grid`: every picked slot becomes a **charge** slot, even above the
  price threshold — a strict threshold otherwise blocks the user from
  forcing charge slots they need.
- `to_grid`: every picked slot becomes a **sell** slot, regardless of
  threshold.
- `both`: the threshold decides — below = charge, above = sell.
The coordinator's override merge mirrors this (from_grid accepts only
charge, to_grid only discharge, both accepts either), so the picked slots
pass through and execute (subject to SOC-overflow validation).  Charge
slots above the threshold are intentional and are NOT price-filtered.

### Client-Side Simulation
Mirrors coordinator logic for instant preview when dragging sliders. Uses `sim_params` from `schedule_status` sensor attributes.

**Backend as single source of truth**: For both today and tomorrow views,
when no slider or slot overrides are active, the card uses
backend-provided `slot_schedule` / `slot_schedule_tomorrow` (with actions)
and `backend_soc_trajectory` / `backend_soc_trajectory_tomorrow` for the
SOC line. Client-side simulation (`_simulateSchedule`,
`_simulateScheduleTomorrow`, `_computeSocTrajectory`) only runs when the
user is actively previewing via sliders.

**SOC line always uses the backend when slot overrides are active**: manual
slot overrides are committed to the backend and the SOC trajectory is
recomputed server-side with them merged (`coordinator._calculate_schedule`
re-runs `_compute_scheduled_soc_trajectory` on the override-merged schedule).
The client-side `_computeSocTrajectory` diverges (flat-PV fallback when
`pv_hourly_kwh` is absent, no SOC validation) and could draw a *lower* curve
even though the user just ADDED charge slots.  The trajectory gate therefore
prefers the backend whenever slot overrides exist, even if a slider preview
is also active.  Also: the Max-SOC / Min-SOC dropdown previews now CLEAR
their `_simOverrides` entry after 2 s (like `_commitPower` does for
`powerKw`) — previously they stuck forever, keeping `hasSliderOverrides`
true and pinning the card to the client trajectory permanently.

**Override recompute must mirror calculate_schedule's PV synthesis**: when
the forecast has no hourly breakdown, `calculate_schedule` internally
rebuilds `state` with `_synthesize_pv_hourly(daily_total)` so the trajectory
accounts for solar — but that rebuilt state is NOT returned.  The
coordinator's override recompute therefore re-applies the same synthesis
(`dataclasses.replace(state, pv_hourly_kwh=_synthesize_pv_hourly(...))`)
before calling `_compute_scheduled_soc_trajectory`.  Without it the override
trajectory "forgets PV" entirely and draws a far-too-low curve (real
customer report: 12 charge slots + big PV remaining, SOC line barely rose).
This is a documented coupling/duplication smell — the clean long-term fix is
to pass overrides INTO `calculate_schedule` so ems.py owns the whole merge +
trajectory, but that's a larger refactor.

### Past Slot History
Fetches `energy_state` history from HA API (throttled 60s), shows what actually happened vs what was planned.

---

## Flexible Load Control

Up to 3 controllable loads (EV charger, boiler, pool pump, etc.) can be
managed by the EMS.  Each load has an enable toggle, switch entity, rated
power, and shed priority.  Load slot 1 has additional EV charger support
(current stepping).

### Architecture

Loads use an **overlay** approach — they're scheduled into the same cheap /
negative-price / PV-surplus slots as the battery, but they don't affect the
battery schedule itself.  They're additive consumption.

**Scheduling**: `_schedule_flexible_loads()` in `ems.py` activates loads
during (Oct 2026, issue #218 — see Known Issues 10 / 8j):
- Battery charge slots (the grid feeds both).  No other slot counts as cheap
  (`grid_fed_slots` = the charge slots): elsewhere the battery would serve the
  load (self-use).  **Not "planned at Min SOC" either (Dec 2026)** — see Known
  Issues 8u.
- Negative-price slots
- PV-surplus slots that FIT the load: `_flex_pv_surplus_kw` = forecast PV ×
  today's confidence − the hourly consumption PROFILE, and the slot counts only
  when that covers the load's `min_power_kw` (lowest current step, else its
  running power).  A stepped charger gets the step that fits
  (`ScheduleResult.load_currents`); the coordinator applies it per slot, and a
  raise must pass the same 95 %-of-limit test a shed load's return uses
  (`_ev_current_raise_fits`) — without it, each slot boundary re-raised a
  charger safe power had stepped down (a 20 A spike every 15 min on an 18 A
  limit, caught by `test_grid_current_limit_holds_with_a_current_controlled_ev`).

**Actuation**: `coordinator._actuate_flex_loads()` runs every 10s cycle,
turning loads on/off via `hass.services.async_call` (switch.turn_on/off).
EV charger current is set via its current_entity (number.set_value or
select.select_option).  For `select`/`input_select` current entities the
option string is resolved by matching the numeric amperage against the
entity's real `options` attribute (`_match_select_option`) — charger
integrations format options inconsistently ("16", "16 A", "16A"), and
passing the bare number raises `ServiceValidationError` when the entity
expects "16 A".  Falls back to the bare number when the entity isn't
loaded yet; skips (with a warning) when no option matches.

**Fault isolation**: `_actuate_flex_loads` is wrapped in a top-level
try/except at the call site (line 2212) and per-load try/except within
the method, so a flex-load failure (entity unavailable, service call
timeout, bad config) never kills the main coordinator update cycle.
Without this, a charger entity going offline would cause `UpdateFailed`,
making all entities unavailable and taking the inverter out of eco mode.
`_safe_power_shed_loads` has the same isolation.

**Safe power priority chain** (in `_check_safe_power`) — **maintainer decision,
1 Jan 2027: the car's current first** (8x):
0. EV current step-down, one step to what its phase needs, while the battery
   charges and no EV Boost runs (`_current_after_ev_gives_way`)
1. Battery power reduction for the rest, same poll — one step, straight to the level the current needs
   (only when a phase is over the limit; back to the Power Level once it fits — 8n), while the battery is charging/discharging and above its 1 kW minimum
2. EV charger current step-down (boost, or battery idle), then 30 s to follow — only once (1) cannot help
3. Load shed, only loads on the phase that is over (3=least important, shed first; 1=most important, shed last)

Recovery runs in reverse: a shed load that fits (`current on its phase + its
amps ≤ 95 %`, its phase from `flexible_load_1_phase`, else the busiest — 8i)
comes back before the battery power is raised (`_shed_load_waiting_to_fit`).
**A shed load is held off** (`_flex_load_shed_until`, 5 min) and returns only
with room for it (`_shed_load_may_return`) — see Known Issues 8h.  (The
previous order — loads first, battery last — was reversed at the maintainer's
request: the power limit is the inverter's own lever, the loads are the
user's.)

### Configuration (per load)

| Option | Type | Load 1 | Load 2-3 |
|--------|------|--------|----------|
| `flexible_load_N_enabled` | select (off/on) | yes | yes |
| `flexible_load_N_name` | text | yes | yes |
| `flexible_load_N_switch_entity` | text (entity ID) | yes | yes |
| `flexible_load_N_power_kw` | number (0.5-25 kW) | yes | yes |
| `flexible_load_N_priority` | number (1-3) | yes | yes |
| `flexible_load_1_current_entity` | text (entity ID) | EV only | — |
| `flexible_load_1_current_steps` | text ("6,10,13,16,20,25") | EV only | — |
| `flexible_load_1_phases` | number (1-3) | EV only | — |
| `flexible_load_1_voltage` | number (110-400V) | EV only | — |
| `flexible_load_1_default_current` | number (6-32A) | EV only | — |
| `flexible_load_1_phase` | select (unknown/L1/L2/L3) | yes | — (busiest phase) |
| `ev_charge_strategy` | select (smart/solar_only/cheap_only/always_on) | EV only | — |

### EV Charge Strategy

`ev_charge_strategy` (config option + select entity, gated on
`flexible_load_1_switch_entity`) shapes *when* the EV charger runs in
`_schedule_flexible_loads`.  It applies only to the load with
`is_ev_charger`; loads 2-3 always use the `smart` overlay.

**`is_ev_charger` = `bool(current_entity)` (fixed).** A load is an EV charger
as soon as it has a **current-control entity** — the amp-step list
(`current_steps`) is OPTIONAL and only enables *current stepping* (variable-amp
smart charging, safe-power step-down, boost-to-max).  It used to require BOTH
(`current_entity and current_steps`), so a blank/mistyped steps text field
silently disabled the ENTIRE EV feature — the EV Boost button vanished and
`ev_charge_strategy` stopped applying — even though the user had wired up a
switch + current entity (real customer report).  All `current_steps` consumers
already degrade gracefully when empty (they guard or fall back to
`default_current`: boost force-turns the charger on without setting amps,
stepping/step-down no-op, the sensor uses `default_current`), so recognising
the charger from the current entity alone is safe.  Add `current_steps` to get
variable-amp control; without it the charger runs on/off and Boost forces it on.
**Steps typed with units are read (31 Oct 2026, ported from the unmerged
`d7d702b`).**  `coordinator._parse_current_steps` takes the whole number in
each comma-separated item, so "6 A,10 A,16 A" gives [6, 10, 16].  It used to
count only bare digits — a list typed with units parsed as NO steps and
silently switched current stepping off.  Pinned by `TestEvCurrentStepsParsing`
(mutation-checked).  The rest of `d7d702b` (EV need by a ready-by time, the
"holding" state) is NOT ported: it writes a hold below max SOC, unverified on
hardware (decisions register, "car after").

| Strategy | Slots scheduled |
|---|---|
| `smart` (default) | cheap ∨ negative ∨ PV-surplus ∨ battery-charge |
| `solar_only` | PV-surplus only |
| `cheap_only` | at/below threshold ∨ negative |
| `always_on` | every remaining slot (safe-power then throttles current) |

`always_on` differs from EV Boost: it's a persistent schedule at the
scheduled current (not time-limited, not forced to max current).  Plumbed
through `EMSConfig.ev_charge_strategy` → `_schedule_flexible_loads`.

### Frontend

- Cyan strip at bottom of bars where loads are scheduled
- "loads" entry in legend (only when loads configured)
- "N/M loads on" (or "1 load on") in the stats row — only while a load runs
- **Flexible Loads panel** (`_renderFlexLoads`, below the stats row, only
  when loads configured): **folded by default** like Advanced settings
  (`_showLoads`, Dec 2026); the toggle line reads "Flexible loads", plus
  "· X kW now" while a load runs.  Opened: a note that loads are shed only
  when lowering battery power is not enough (see "Safe
  power priority chain"), then one row per load showing on/off state (dim
  when off, cyan glow when on), the live power draw with a fill bar
  (`active_power_kw / max_power_kw`), the EV charger's active current
  detail (`A · φ · V`), a `BOOST` chip during EV boost, and a colour-coded
  shed-priority badge ("Sheds 1st/2nd/last").
- `flex_load_schedule`, `flex_load_states`, `flex_load_configs` in
  `schedule_status` attributes.  `flex_load_configs` entries carry
  `on`, `active_power_kw`, `max_power_kw`, `priority`, and (EV only)
  `current_a`, `phases`, `voltage` — built by
  `HA_FelicityScheduleStatusSensor._build_flex_load_attr`.  EV
  `active_power_kw` is the *real* draw (`current_step × voltage × phases`),
  falling back to the startup current when no step has been set yet.

### EV Boost Override

One-press "+1 hour" override that forces the EV charger on at maximum
current, regardless of the EMS schedule.  Designed for "I need to leave
soon" scenarios.

**Buttons** (`button.py`):
- `HA_FelicityEVBoostButton` — each press adds +1h from
  `max(now, current_boost_end)`, so presses stack.
- `HA_FelicityEVBoostCancelButton` — immediately cancels any active boost.

**Coordinator behaviour** (`coordinator.py`):
- `_ev_boost_until_ts`: epoch timestamp; 0 = inactive.
- `ev_boost_active` / `ev_boost_remaining_min`: exposed as
  `schedule_status` attributes for the frontend.
- During boost, `_actuate_flex_loads()` forces the EV charger on at
  max current (last step in `current_steps`), overriding the normal
  flex-load schedule.
- `_safe_power_shed_loads()` can still step down the EV current during
  a boost (grid safety), but will not fully shed the EV charger.
- Boost expires automatically when `now >= _ev_boost_until_ts`.
- The end time is persisted (`_persist_ev_boost`, own Store) and restored on the
  first actuation after a restart (`_restore_ev_boost`) — 8i.

**Frontend** (`ha_felicity_ems.js`):
- Cyan banner above the chart: "EV Boost active — Xh Ym remaining"
- **Override +1h button** in the card header (next to the battery
  indicator), shown only when an EV charger is configured.  Resolves the
  `button.*_ev_boost_*` entity (excluding the cancel button) and calls
  `button.press` — each press adds an hour via the coordinator.
- Status bar shows a **Boost Xh Ym** chip while active.
- Auto-refreshes every minute while boost is active.

### EMS Card Status Bar

Below the Strategy dropdowns the card renders a status chip row
(`status-bar`): operational mode, current price, the **Rule 1 power chip**
(the live `safe_max_power` = the value in `econ_rule_1_power`; labelled
"Grid charge limit" while charging, "Discharge limit" while discharging,
"Rule 1 power" otherwise, with a tooltip), **Peak Amp. X A** (`peak_grid_current_now`),
and the boost chip.  The Active-power and Peak-Amp chips turn red when
the inverter is being throttled (`safe_max_power < power_level`),
surfacing safe-power current limiting at a glance.  The energy-state chip
was removed (it duplicated the header badge).  This merges the status
info that used to live in the inverter card's grey bottom bar.

**Renamed Oct 2026 (was "Active power").**  A user saw "Active power 1.0 kW"
next to a battery charging at 6.19 kW and could not reconcile them.  The value
is right — it is what Rule 1 holds — but the inverter applies the Rule 1 power
to *grid* charging (and discharging) only; solar charges the battery on top of
it (that screenshot: 6.32 kW PV → 6.19 kW battery, the grid feeding the house).
The inverter card's bar is now "Eco Rule Power (Max)": left number = Rule 1,
bracketed = Power Level.

---

## Entity Reference

### Configuration Entities (stored in entry.options)

| Entity | Type | Range | Default | Description |
|---|---|---|---|---|
| ems_strategy | select | save_money/self_sufficiency/battery_care/trader/custom | save_money | Strategy preset — auto-configures underlying knobs |
| grid_mode | select | off/from_grid/to_grid/both | off | Main EMS switch |
| price_mode | select | manual/auto | manual | Price threshold mode |
| safe_power_management | select | auto/on/off | auto | Amperage protection |
| power_level | number | 1-N kW (model max) | 5 | Charge/discharge power |
| price_threshold_level | number | 1-10 | 5 | Manual price level |
| battery_charge_max_level | number | 30-100% | 100 | Max SOC for charging |
| battery_discharge_min_level | number | 10-70% | 20 | Min SOC for discharging |
| battery_capacity_kwh | number | 1-200 kWh | 10 | Usable battery capacity |
| efficiency_factor | number | 0.70-1.00 | 0.90 | Round-trip efficiency |
| daily_consumption_estimate | number | 0-120 kWh | 10 | Fallback consumption |
| reserve_target_pct | number | 0-100% | 0 | Monotonic reserve floor — max(fixed, dynamic), only raises (0=dynamic) |
| arbitrage_price_delta | number | 0-0.50 €/kWh | 0 | Min buy→sell spread to trade (0=auto profitability) |
| battery_cycle_cost_eur_kwh | number | 0-0.50 €/kWh | 0 | Battery wear cost (profitability filter) |
| optimization_priority | select | cost/longevity/self_consumption | cost | Multi-objective strategy |
| block_export_on_negative_price | select | on/off | on | Skip sell scheduling at p < 0 |
| max_amperage_per_phase | number | 10-63 A | 16 | Grid current limit |
| voltage_level | number | 48-60 V | 58 | Charge voltage setpoint |
| discharge_min_voltage | number | 48-55 V | 50 | Discharge voltage floor |
| charge_to_full_on_negative_price | select | off/on | off | Charge at every p<0 slot (revenue) |
| discharge_to_make_room_for_negative_price | select | off/on | off | Pre-discharge before p<0 PV windows |
| rule1_time_window | select | manual/auto | manual | Auto writes rule 1 start=00:00, stop=23:59 |
| rule1_weekday | select | manual/auto | manual | Auto writes rule 1 effective_week=all days |
| scheduler_engine | select | greedy/milp | greedy | greedy (default) or MILP (falls back to greedy when no solver runs) |

All `HA_FelicityInternalNumber` configuration entities render as
input boxes (`NumberMode.BOX`) so users can type precise values.
Sliders are awkward for fractional / fine-grained settings like
`efficiency_factor` (step 0.01) or `arbitrage_price_delta` (step
0.01 €/kWh).  Pass `mode=NumberMode.SLIDER` to the constructor for
entities that benefit from scrubbing.

### Key Sensor Entities

| Sensor | Description |
|---|---|
| energy_state | Current state: charging/discharging/idle |
| schedule_status | Optimizer status + rich attributes for card |
| charge_likelihood | on_track/tight/at_risk/insufficient |
| current_price | Real-time electricity price |
| price_threshold | Calculated threshold |
| safe_max_power | Current power after safety adjustment |
| pv_forecast_today/remaining/tomorrow | Solar forecasts |
| weekly_avg_consumption | 7-day rolling average |

### Settings Traceability Matrix (Audit: June 2026)

Every configuration setting must flow through the system.  This matrix
traces each setting from `config_entry.options` through to its consumers.
**Status: ALL settings verified active — none orphaned or "optimized out".**

#### Settings → EMSConfig (scheduling algorithm in ems.py)

| Option key | EMSConfig field | Greedy | MILP | Notes |
|---|---|---|---|---|
| `grid_mode` | `grid_mode` | ✅ | ✅ | |
| `battery_capacity_kwh` | `battery_capacity_kwh` | ✅ | ✅ | SOH-scaled by coordinator before construction |
| `battery_charge_max_level` | `battery_charge_max_pct` | ✅ | ✅ | Upper SOC bound |
| `battery_discharge_min_level` | `battery_discharge_min_pct` | ✅ | ✅ | Lower SOC bound; at it the house runs on the grid (no forced charge) |
| `efficiency_factor` | `efficiency` | ✅ | ✅ | |
| `power_level` | `safe_power_kw` | ✅ | ✅ | Charge power per slot — the plan uses Power Level, never the live safe-power cut (8i) |
| `daily_consumption_estimate` | `consumption_est_kwh` | ✅ | ✅ | Fallback when no profile available |
| `reserve_target_pct` | `reserve_target_pct` | ✅ | ✅ via arg | max(fixed, dynamic) |
| `arbitrage_price_delta` | `arbitrage_price_delta` | ✅ | ✅ | Selling only (both) |
| `battery_cycle_cost_eur_kwh` | `battery_cycle_cost_eur_kwh` | ✅ | ✅ | Also lowers the week's-price bar |
| `optimization_priority` | `optimization_priority` | ✅ | ✅ | longevity → 0.05 cycle floor; self_consumption → 1.25× reserve + top-off |
| `block_export_on_negative_price` | `block_export_on_negative_price` | ✅ | ✅ | Selling only |
| `charge_to_full_on_negative_price` | `charge_to_full_on_negative_price` | ✅ | ✅ | Every p<0 slot added |
| `discharge_to_make_room_for_negative_price` | `discharge_to_make_room_for_negative_price` | ✅ | implicit | Greedy: `_select_discharges_for_pv_headroom`; MILP: joint optimisation |
| `scheduler_engine` | `scheduler_engine` | — | — | greedy (default) / milp; ems.py dispatches |
| `ev_charge_strategy` | `ev_charge_strategy` | ✅ | ✅ | Applied in flex-load overlay (runs after every engine) |
| `flexible_load_*` | `flexible_loads` | ✅ | ✅ | Applied in flex-load overlay (runs after every engine) |
| n/a | `yesterday_deficit_kwh` | ✅ | implicit | current_kwh already reflects yesterday's shortfall |
| n/a | `inverter_max_power_kw` | ✅ | ✅ | From INVERTER_MAX_POWER_KW[model], not a user setting |
| n/a | `price_reference_eur_kwh` | ✅ | ✅ | The week's price memory (coordinator), from_grid: `_store_for_coming_days` |

#### Settings → Coordinator only (inverter control, not scheduling)

| Option key | Used in | Purpose |
|---|---|---|
| `voltage_level` | `_transition_to_state` | Charge voltage register (default 58V) |
| `discharge_min_voltage` | `_transition_to_state` | Discharge voltage register (default 50V) |
| `max_amperage_per_phase` | `_check_safe_power` | Grid current limit for power throttling |
| `flexible_load_1_phase` | `_current_on_load_phase` | Phase a shed load 1 is tested on before it may return (8i) |
| `safe_power_management` | `_check_safe_power` | auto/on/off — enables power monitoring |
| `price_mode` | `_determine_energy_state` | manual (threshold) vs auto (schedule) |
| `price_threshold_level` | manual mode calc | Price level 1-10 for manual mode threshold |
| `rule1_time_window` | `_apply_rule1_auto_settings` | Auto-write rule 1 start/stop time |
| `rule1_weekday` | `_apply_rule1_auto_settings` | Auto-write rule 1 weekday mask |
| `ems_strategy` | frontend card only | Strategy dropdown auto-configures other knobs |
| `update_interval` | coordinator `__init__` | Polling interval (seconds) |

#### MILP vs Greedy: Known Behavioral Differences

| Feature | Greedy | MILP | Impact |
|---|---|---|---|
| `charge_to_full_on_negative_price` | Explicit: forces ALL p<0 slots + phantom-charge exemption | Explicit: forces ALL p<0 slots in the extraction (the LP alone stops at SOC-max) | Both engines now grab every negative slot when the flag is on (user opted in for the revenue, accepting PV curtailment) |
| `discharge_to_make_room_for_negative_price` | Explicit: `_select_discharges_for_pv_headroom` helper | Implicit: joint optimization sees both sell revenue + negative-buy revenue | MILP may be more or less aggressive depending on price spread |
| `yesterday_deficit_kwh` | Added as carryover to deficit | Not used; current_kwh already reflects yesterday's shortfall | No impact — same result |
| Cross-day slot selection | Unified pool; self_consumption: today's deficit covered before the next sunrise | Single unified horizon; self_consumption: battery carries midnight→sunrise | MILP sees the whole picture; greedy needs explicit guards |
| Slot count capping | Fixed count from deficit ÷ per-slot energy | LP energy-based with MIN_FRAC + headroom caps | MILP avoids over-scheduling marginal slots |

---

## Complete Algorithm Flow (ems.py `calculate_schedule`)

This is the authoritative description of the scheduling algorithm.  Both
greedy and MILP paths share the same entry point and post-processing.

### 1. Entry and Early Exit

```
calculate_schedule(config: EMSConfig, state: EMSState) → ScheduleResult
```

- Determines `num_slots` from `slot_prices_today` length (24/48/96).
- Computes `self_consumption_reserve` and `reserve_target_pct` ALWAYS
  (even when grid_mode=off) so the frontend's night target line works.
- **Early exit** on `grid_mode == "off"` or no price data: returns a
  result with only reserve info populated.

### 2. Common Pre-computation

- `remaining`: list of `(slot_idx, price)` from current slot onward.
- `net_pv`: net PV surplus via `calculate_net_pv_surplus` (hourly
  PV × confidence − consumption, positive hours only).
- `pv_confidence`: `_calculate_pv_confidence` with sliding window +
  EMA smoothing from `state.previous_pv_confidence`.
- `energy_per_slot`: `safe_power_kw × slot_hours` (raw inverter energy).

### 3. Engine Dispatch

```
if scheduler_engine == "milp":
    result = _run_milp_or_none(...)    # try MILP
    if result is None:                  # no solver / failed
        result = _run_greedy()
        result.scheduler_active = "greedy_fallback"
else:
    result = _run_greedy()              # the default
```

### 4. Greedy Path (`_schedule_from_grid` / `_schedule_to_grid` / `_schedule_both`)

All three modes follow the same structure:

#### 4a. Reserve & Deficit

```
min_kwh = discharge_min_pct × capacity
reserve_target = _compute_reserve_target(config, overnight_reserve)
  → if reserve_target_pct > 0: fixed floor
  → else: min_kwh + overnight_hours × consumption/24
           × 1.25 if self_consumption priority
```

Deficit = max(snapshot_deficit, predictive_deficit) + yesterday_deficit:
- **Snapshot**: max(0, reserve_target − current_kwh − net_pv)
- **Predictive**: simulate SOC through remaining slots → min projected
- **Solar protection**: if max_projected ≥ 95% capacity → predictive = 0

#### 4b. Charge Slot Selection (`select_unified_charge_slots`)

- Merges today + tomorrow price pools (if tomorrow available).
- Sorts cheapest-first.
- **Power-aware accumulation**: each slot's actual grid charge =
  `min(safe_power, inverter_max − pv) × hours × efficiency`.
  Midday PV-saturated slots deliver 0 grid kWh → skipped.
- Accumulates until deficit covered (+ headroom cap).
- **Self-consumption reserve by sunrise**: today's deficit is covered by
  slots before the next sunrise (rest of today + tomorrow's night slots)
  when `optimization_priority == "self_consumption"`.
- **Self-consumption top-off**: after deficit covered, fills toward max
  SOC from cheap slots only: `price ≤ efficiency² × mean_remaining`.
  Never charges at uneconomic prices.  **Also capped by the horizon
  energy need** (`_topoff_horizon_need_kwh`) so it never buys what the
  battery + forecast already cover — see "Top-off horizon cap" below.
- **Headroom cap**: `max(0, max_battery − current − net_pv_surplus)`.
  Negative-price slots pass through; SOC validation prunes later.

#### 4c. Sell Slot Selection (to_grid / both)

- Sell slot count from sellable energy above reserve.
- Profitability filter: `min_sell_price = max_buy / efficiency² + cycle_cost`.
- **Arbitrage delta > 0**: replaces auto profitability check.
  Every sell must beat `buy_reference + delta`.  No sells if nothing
  clears the bar.
- **block_export_on_negative_price**: filters p<0 sells.

#### 4d. Negative-Price Strategies (opt-in)

- **charge_to_full**: adds ALL remaining p<0 slots to charge set.
- **discharge_to_make_room**: `_select_discharges_for_pv_headroom` adds
  pre-emptive discharge before p<0 PV windows at expensive positive
  prices.

#### 4e. SOC Validation (`_validate_schedule_soc`)

Forward-simulates SOC through every slot.  Drops violations:
- Overflow (charge → SOC > capacity): drop most expensive non-negative
  charge first, then negative-price charges unless PV alone fills battery.
- Underflow (discharge → SOC < minimum): drop least profitable discharge.
- Phantom charges (SOC already at capacity): always dropped.

### 5. MILP Path (`milp.solve_schedule`)

- Builds horizon: today's remaining + all of tomorrow.
- Per-slot continuous vars: charge energy `c[k]`, discharge `d[k]`, spill, soc.
- **Constraints**: SOC dynamics, `soc_min ≤ soc ≤ soc_max`,
  `soc[end] ≥ reserve_target` (soft); Self-Sufficiency: the battery carries
  the house from midnight to sunrise (see model section above).
- **Objective**: min `Σ price·c − Σ price·eff·d + cycle_cost·Σd − terminal·min(soc[end], reserve)`
  where `terminal = avg_price × efficiency`.  **The leftover-energy reward is
  capped at the reserve target** (not all the way to `soc_max`).  Rewarding
  every leftover kWh up to full made the solver buy any slot below `avg·eff²`
  to push the battery toward 100% even in pure **cost** mode — over-buying
  cheap-ish energy the horizon has no modelled use for (real symptom: a
  duck-curve cost day charged an extra night slot + 3rd midday slot to end at
  81% where greedy ended 52%, and cost MORE: 0.895 vs 0.600).  Capping the
  reward at the reserve makes the solver fill to the reserve (reward + soft
  penalty) but not beyond for leftover value, so it stops over-buying.
  Arbitrage is unaffected (energy above reserve is sold for the explicit sell
  *revenue* term, not the terminal reward); self_consumption still fills high
  because its reserve is the 1.25× boosted value.  The today extraction target
  is also capped at the LP's allocated charge energy (not just headroom) so the
  discrete schedule reflects the cost-correct intent.
- **Earliness tie-break**: a tiny per-slot deferral penalty on charging
  (`(avg+0.01)·1e-4 · k · c[k]`, far below any real price granularity) makes
  the solver charge the EARLIER of two equal-price slots.  Without it the LP is
  indifferent between same-price slots and tends to charge at the LAST cheap
  slot before a sell — leaving the battery low for hours and exposed to a
  sudden unexpected load.  Charging earlier gives the same-cost plan a safety
  buffer (a real customer preference: "don't hold off to the last minute").
  Never flips a genuine price difference (only breaks ties).
- **Price gates**: `arbitrage_price_delta` → charge/discharge UB = 0 for
  slots outside spread.  `block_export_on_negative_price` → discharge UB = 0.
- **Post-solve (cost-ranked discrete extraction)**: the continuous LP is
  collapsed to discrete full-power slots, capped by battery physics (charge /
  discharge headroom) to prevent over-scheduling.  The collapse executes the
  most cost-effective subset of the slots the LP used:
  - **Discharge: dearest-first.**  When the cap allows fewer sell slots than
    the LP spread energy across (the LP cycles PV — sell early to clear room,
    then sell again at the peak, so the early cheap slot and the peak tie on
    energy), keep the **highest-price** slots.  (Ranking by LP energy used to
    keep the cheap early slot over the 0.40 peak — `to_grid` bug #3.)
  - **Charge: cheapest-first.**  **Today** is capped at the battery's physical
    charge headroom (`(soc_max − current)/eff`) and the cheapest slots are
    taken first, so an expensive reserve-top-off slot the cheaper slots + PV
    already cover gets dropped (MILP charging a 0.30 peak to hit a high
    self_consumption reserve — bug #2).  **Tomorrow** is capped at the energy
    the LP allocated to it, preserving the midnight-reserve **today-first**
    split (a single global cheapest-first cap would let cheap tomorrow slots
    starve today).  The dearest slot is reached only when cheaper ones can't
    fill the battery (heavy load: `cons_heavy_flat` charges both cheap night
    slots — a per-day half-slot rule was tried and removed because it dropped
    the genuinely-needed 2nd cheap slot when the remainder fell just under half
    a slot).
  Pinned by `test_milp_sells_evening_peak_not_cheap_early_slot`,
  `test_milp_no_peak_charge_to_hit_reserve`, and the `to_grid_sell_surplus` /
  `self_suff_flat_low_soc` simulator scenarios.
- Returns `(today_slots, tomorrow_slots)` or `None` → greedy fallback.

### 6. Post-Processing (both engines)

- **Spill reduction** (`_reduce_charge_spill`, July 2026): relocate a charge
  slot to an equal-or-cheaper-priced slot when that buys LESS grid for the
  same end/min SOC — i.e. charging right before a PV peak fills the battery so
  the solar surplus spills, while the same-priced slot after the peak lets the
  sun fill first.  Slot selectors rank by price, so equal-price placement was
  arbitrary (and the earliness tie-break preferred early); on a small battery
  under a solar hump that bought energy the sun was about to deliver free
  (measured: slots 11+12 = 7.3 kWh bought / 0.7 kWh spilled vs 11+15 =
  6.5 kWh / zero spill — 11% cheaper, same SOC).  Hard guards: simulated grid
  cost must strictly drop, end-of-day SOC must not drop, minimum SOC must not
  drop (the early-charge safety buffer is never traded away), target price ≤
  source price, negative-price and currently-executing slots never move.
  Best-improvement-first, so the LAST redundant slot moves past the peak and
  the earliest stays put.  Pinned by `TestSpillReduction` (both engines).
- **No urgent recovery** (removed 31 Oct 2026, both engines): a battery below
  Min SOC is not charged at once at the current price; the gap is part of the
  deficit, bought in the cheapest known slots (Known Issues 8m).
- **SOC trajectory**: `_compute_scheduled_soc_trajectory` for today.
- **Tomorrow schedule**: MILP provides it directly; greedy runs
  `_compute_tomorrow_schedule` reconstruction.
- **Flexible loads**: `_schedule_flexible_loads` overlays loads into
  cheap / PV-surplus / negative / battery-charge slots (controlled by
  `ev_charge_strategy` for the EV charger).

### 7. Coordinator Execution (every 10s)

```
_determine_energy_state(battery_soc):
  if auto mode + slot in scheduled_slots:
    if charge slot:
      - charge now (no deferral — trust the power-aware optimiser; see C3)
    if discharge slot:
      - skip if SOC ≤ reserve_target (not just discharge_min)
  if manual mode:
    - simple price vs threshold comparison with hysteresis

_transition_to_state(new_state):
  - writes econ_rule_1_enable, _voltage, _soc, _power
  - discharge SOC floor = reserve_target in auto mode (not discharge_min)
```

---

### Releasing — the Marketplace (and HACS) installs RELEASES, not `main`

Since Home Assistant 2026.11 HACS is built in as the **Marketplace**
(Settings → Marketplace); HACS itself only exists on 2026.10 and older.  Both
read the same `hacs.json` and the same catalog (`hacs/default`, which lists
`partach/ha_felicity`), and validation is still `hacs/action`.  The README's
install button deliberately uses the older `hacs_repository` My link: it opens
the Marketplace on 2026.11+ and HACS before, while `marketplace_repository`
exists from 2026.11 only.  The README parts between
`<!-- ha-marketplace:exclude-start -->` and `…exclude-end -->` are left out of
the Marketplace page (HA 2026.12+).  Source: contributors.home-assistant.io/marketplace.
A release must be a **published GitHub release; a tag alone is not enough**.

`hacs.json` has `zip_release: false`, so users are offered the repository's
**releases**.  Merging to `main` ships nothing.  `manifest.json` version and
the newest tag drift apart constantly — at the time of writing `main` is on
**1.3.11** while the newest tag is **v1.3.9**, i.e. two versions of merged work
that no user can install.  When someone says "the customer can't select the new
model", check `git ls-remote --tags origin` before debugging any code; that is
exactly what the "customer can't select IVGM" report turned out to be.

**Never move a published tag.**  Two incidents in one session:

- `v1.3.8` already existed, pointing at the commit *before* a scaling fix.
  Re-tagging it would have changed what every existing installer had.  The fix
  shipped as `1.3.9` instead.
- `v1.3.9` was then tagged at a commit that predated the IVGM **setpoint** fix,
  so the released 1.3.9 carries a known 10× setpoint error.  The CHANGELOG had
  to be split afterwards, because its `[1.3.9]` section described work that
  landed after the tag.

So: **write the changelog entry for what a tag actually contains**, verified with
`git log --oneline <prev-tag>..<tag>`, not for what was in flight when it was
written.  An entry that over-claims is worse than none — it tells a user a fix is
in a release that does not have it.

Tagging and releasing is the **maintainer's** action, not an agent's: it is
outward-facing and irreversible for anyone who has already installed it.  (This
session also could not push tags at all — GitHub returned `HTTP 403` on tag refs
while branch pushes to the same repo succeeded.)

---

## Known Issues and Gotchas

### 1. Code Duplication Between coordinator.py and ems.py — FIXED
The coordinator used to duplicate ~300 lines of ems.py; it now only builds
`EMSConfig` / `EMSState` and calls `ems.calculate_schedule` (see "The One Rule
That Keeps Breaking").  Kept as a warning: don't let it come back.

### 2. Frontend Simulation Divergence
The JS card has a simplified version of the algorithm. It doesn't do SOC
trajectory projection or per-slot validation. Complex scenarios (predictive
deficit, SOC validation pruning) won't match the backend.

Settings now mirrored in the card's simulation: `reserve_target_pct`,
`arbitrage_price_delta`, PV-aware headroom for negative-price slots.
Backend-computed SOC trajectory (`backend_soc_trajectory` in `sim_params`)
is now used for the today-view line chart when no slider overrides are
active. The card falls back to client-side trajectory only during live
slider preview. Still missing in client-side sim: validation pruning, PV
confidence sliding window. The backend-provided `slot_schedule` attribute
is authoritative — the card overlays its
own simulation only for live slider previews.

### 3. PV Confidence Can Over-React
The confidence factor can drop to 0.1 early in the day on partially cloudy mornings, causing excessive grid charging. It doesn't recover when clouds clear.

### 4. Consumption Estimate Sensitivity — PARTLY FIXED

⚠️ **Until Oct 2026 the hourly profile this section relies on was always FLAT
in the field** (recorder parsing bug, Known Issue 8j) — the profile-aware
behaviour below was correct code fed a flat input.  Fixed; check
`input_sources.consumption_profile` reads `history` on an install.
The SOC trajectory (`_project_soc_trajectory`) uses the 7-day **hourly**
consumption profile (`consumption_hourly_kwh`) when available, so it handles
non-flat days (evening peaks, daytime EV charging) accurately.

**Overnight-need now profile-aware too** (fixed July 2026): the reserve
(`calculate_self_consumption_reserve`) used to compute the overnight need as
`consumption_est/24 × overnight_hours` — a FLAT average.  For a daytime-heavy
load (e.g. 2 EVs charging during the day → 72 kWh/d average but low night
consumption) this hugely OVER-estimated the night need (~30 kWh vs a real ~12
kWh base load), pinning the reserve near 100% and forcing evening grid
charging — even though the trajectory (already profile-aware) showed the
battery barely draining overnight.  That mismatch was a phantom deficit
(`predictive_deficit = reserve[flat,high] − min_projected[profile,high]`).
Now the reserve SUMS the hourly profile over the night hours (when the
profile is supplied), making it consistent with the trajectory.  Falls back
to the flat average when no profile exists (new installs).  Wired into the
from_grid greedy and MILP reserve calls (`consumption_hourly_kwh=` arg).
Real customer report: 2-EV house, 80% SOC, MILP booked 5 evening charge
slots; with the profile-aware reserve the phantom deficit vanishes.

### 5. Anti-Conflict Guard Hysteresis — IMPLEMENTED
Previously the 200W grid import check suppressed discharge on a single
tick, causing flipper behaviour (discharge → idle → discharge every
~16s) on short load spikes (kettle, microwave, EV start).  Two writes
per flip is brutal on the inverter and customers notice.

Now uses thresholded hysteresis:
- Small/moderate import (200–2000W) must persist for ≥ 2 consecutive
  cycles (≈ 32s) before suppression triggers.
- Large import (> 2000W) suppresses immediately (genuine sustained
  draw like EV charging or oven preheat).
- A suppression **holds discharge off for 5 minutes** (`ANTICONFLICT_HOLD_S`),
  then allows one retry.  (Until Oct 2026 it was a 60 s cooldown that only
  blocked *re-suppression* — so once idle, the battery covered the house in
  self-use, the import vanished, discharge went straight back on, the import
  returned: on/off every minute for as long as the load ran.  See 8g.)
- **…but only where idle covers the house (Nov 2026, 8r).**  A house wired
  on the grid side is not covered by idle self-use; the guard learns that
  from the import and switches itself off for the session.
- Each cycle now logs the grid_power + state decision at DEBUG level
  so the flipper pattern is easy to spot in retrospect:
  `State decision: desired=X, current=Y, soc=%, price=, threshold=, grid_power=W`

### 6. Generator-Port Solar Workaround — IMPROVED
TREX-25/50 with micro-inverters on the generator port need special handling.
PV registers read 0 and `generator_day_cost_energy` is unreliable (known
Felicity firmware bug).  Three-tier fallback in `pv_actual_today_kwh`:
1. PV string registers (`pv1-4_day_energy`) — used when > 0.1 kWh
2. Generator/micro-inverter day register — used when > 0.1 kWh
3. **Software-integrated PV** (`_pv_integrated_today_kwh`) — coordinator
   accumulates instantaneous power (`total_generator_power` + PV string
   power) every 10s tick using trapezoidal integration.  Reset at midnight.
   This gives an accurate PV-today reading even when both day-energy
   registers are stuck at zero.  Prevents `pv_confidence` from collapsing
   to 0.1 (which distorts the SOC trajectory and over-schedules grid
   charging) on generator-port installations.

### 7. Forecast.Solar `wh_hours` date handling
*(Oct 2026: the same filter was missing from `pv_forecast_remaining` — it
summed every future hour, tomorrow included — see 8g item 4.  Also Oct 2026:
`wh_period` (Open-Meteo) and Solcast's `detailedHourly` / `detailedForecast`
lists are parsed too, through the same date filter, and offset-aware times
are converted to local — see 8j.)*
`_retrieve_pv_forecast` now filters `wh_hours` entries by today's date before
bucketing them into `pv_hourly_kwh[hour]`. Without that filter, a multi-day
forecast would sum today's + tomorrow's + day-after's values into the same
hour slot. This was especially painful at midnight when stale
`state.state` combined with hour-merged buckets broke the schedule. When
`state.state` still reports the previous day's stale total, the coordinator
falls back to the filtered hourly sum.

**Consequence — tomorrow's PV is daily-total-only.** Because `wh_hours` is
filtered to *today's* date, `pv_hourly_kwh_tomorrow` arrives empty; only the
daily total `pv_forecast_tomorrow` is known.  The MILP reads
`pv_hourly_kwh_tomorrow` directly (no internal synthesis), so when it's empty
the solver plans the WHOLE next day with **PV = 0** and over-buys grid to fill
a battery the sun would fill for free — even a Trader with a big forecast
(real customer: "buying 18/24 slots tomorrow with 42.9 kWh PV coming").  Fixed
in `calculate_schedule`: tomorrow's hourly PV is now synthesized from the daily
total **unconditionally** (`_synthesize_pv_hourly(pv_forecast_tomorrow)` via
`dataclasses.replace`) whenever it's absent — not only inside the today-rebuild
branch (which is skipped in the evening when today's hourly is present).
Greedy's `_compute_tomorrow_schedule` already synthesized internally; this
makes both engines consistent.  Pinned by
`test_milp_synthesizes_daily_only_tomorrow_pv`.

### 8. Midnight should not force inverter to idle
The day-rollover block in `_async_update_data` used to unconditionally
call `_transition_to_state("idle")` and then skip the normal cycle for
that tick.  This cancelled valid charge/discharge actions that should
continue across midnight (e.g., a customer selling overnight to clear
the battery before negative-midday PV refills it next day).  The block
now does only the bookkeeping (yesterday deficit, daily consumption,
SOC history reset, slot overrides rotation) and falls through to the
normal cycle, which re-determines the desired state and only writes a
transition if the state actually changes.

### 8b. A silent inverter hung HA setup — FIXED (Oct 2026)
A read that gets **no response** costs the client's timeout × retries (5 s × 3 →
~20 s).  The poll loop logged it and moved on to the next group, so a silent
inverter on the `full` set (74 groups on IVGM) turned one poll into ~25 min —
and `async_config_entry_first_refresh`, which `async_setup_entry` awaits, never
returned.  Real report on an IVGM-20K: "Read error … No response received after
3 retries" for 10 min, HA stuck in startup, and therefore no *Download
diagnostics* entry either (the platform registers only once setup finishes).

Now `_async_update_data` aborts after `MAX_CONSECUTIVE_READ_TIMEOUTS` (3)
no-response reads.  With nothing read this cycle it raises `UpdateFailed` (→
`ConfigEntryNotReady` during setup, so HA retries the setup itself), closes the
socket, and pauses polling `READ_BACKOFF_INITIAL_S` (30 s) doubling to
`READ_BACKOFF_MAX_S` (300 s); paused polls fail fast without touching the bus.
If groups answered earlier in the cycle it just skips the rest of the cycle
(partial data, no pause).  A Modbus **exception reply** resets the streak — the
link is alive.  `except UpdateFailed: raise` sits first in the handler chain so
the abort isn't re-wrapped as "Unexpected error".  Also fixed:
`await self.client.close()` in the `ConnectionException` path — `close()` is
synchronous in pymodbus 3.x, so that path raised `TypeError` instead of
`UpdateFailed`.  Pinned by `TestUnresponsiveInverterBackoff`.

### 8c. `grid_mode = off` still wrote the inverter on every start — FIXED (Oct 2026)
`_current_energy_state` starts as `None`.  With the EMS off,
`_determine_energy_state` returns `"idle"`, `"idle" != None`, so the first tick
with price data called `_transition_to_state("idle")` — on **every HA start, on
installs that had never enabled the EMS**.  TREX-5/10: `operating_mode=0`
(General — silently undoing an Economic mode set in the Felicity app) and
`econ_rule_1_enable=0`.  TREX-25/50/IVGM: `system_mode=2`,
`zero_export_to_ct_sell_enable=0`, `grid_peak_shaving_enable=1`,
`econ_rule_1_power=0`, `econ_rule_1_grid_charge_enable=0`,
`grid_peak_shaving_power=0`.  On IVGM, `system_mode` is 0x2144 *Work Mode*
whose values are undocumented (gaps doc item 0) — so the "read-only while
provisional" advice was not actually read-only.  Surfaced by an IVGM-20K owner
asking whether anything could have been written with `grid_mode` off.

Fix (single guard, all callers): `_transition_to_state` refuses to write when
`grid_mode == "off"` unless the current state is `charging`/`discharging` — i.e.
it may only undo an action this session started.  `_apply_rule1_auto_settings`
is gated on `grid_mode != "off"` too.  The remaining write paths with the EMS
off are all explicit: user-edited register entities (number/select/time/date),
the `ha_felicity.write_register` service, and `safe_power_management = on`.
Pinned by `TestGridModeOffNeverWrites` (3 of its 6 cases fail on the old code).

Also removed a second PDF-artifact register: **0x122F** "4. Communication frame
format 4.1 8K Setting Quantity Information…" — the section heading after the
last telemetry row, not a register.  `register_dump.NOT_REGISTERS` lists both
artifacts, so `test_ivgm_map_is_covered_by_the_document` keeps them out.

**IVGM controls (Oct 2026):** the IVGM map shipped all-sensor because the
document defines no enum values.  `ivgm._with_eco_controls` now exposes only the
ECO-rule settings whose encoding needs no enum table: the six rules' start/stop
time (`time8bit`, `HH<<8|MM` hardware-confirmed), voltage (40–60 V, whole volts — see below), SOC
(0–100 %), power (W, capped at the nameplate — 8000 on the 8K map, 20000 on the
shared 15K/20K map) and the Grid/GenChargeEnable flags, plus `ECO_TimeOfUse`
(0/1; read 1 with rules active on two units).  Still read-only on purpose:
`system_mode` (Work Mode values unknown) and `eco_effectiveweek` (only 127 seen,
so the bit order is unknown).  It copies entries, so `_REGISTERS_IVGM_SCALED`
stays all-sensor.  Pinned by `tests/test_ivgm_controls.py`.

⚠️ **`HA_FelicityNumber` writes `int(value)` — keep it (maintainer decision,
Oct 2026).**  Registers take whole numbers, and models differ in which values are
pre-scaled (/10) and which are not, so the number entity deliberately hands the
write path an int.  A session changed it to pass floats for scaled registers
(so 56.4 V would not truncate to 56 V); it was **reverted** at the maintainer's
request.  Consequence: give number controls a whole-number `step` — the IVGM ECO
voltages use `step: 1` for exactly this reason
(`test_voltage_controls_step_in_whole_volts`).  Do not "fix" the truncation
without the maintainer.

### 8d. Polling design, slow serial links, and the T-REX-5 ECO block (Oct 2026)

**Report — [partach/ha_felicity#209](https://github.com/partach/ha_felicity/issues/209):**
T-REX-5KLP1G01 behind a Waveshare RS485-to-Ethernet gateway (FW V1.523,
"Modbus TCP to RTU", **2400 baud**), register set "Basic", 15 s interval.  Every
poll logs `Read error at address 8568, count: 36 … No response received after 3
retries`, and a full poll takes **257–298 s** (debug "Finished fetching Felicity
data in 297.7 s").  The 8568 read itself costs only ~10 s; the poll durations
differ in **steps of ~5 s = the client timeout**.  ~35 reads per poll.  Some
sensors flip to `unknown` between polls.  Gateway tweaks (instruction timeout
0→1024 ms, conflict gap 20→100 ms, multi-host) changed nothing.

**Polling design — DELIBERATE, do not "fix" (maintainer decision, Oct 2026).**
The coordinator always polls the **full** register map in contiguous chunks
(`const.build_groups` on the full map; `__init__` step 3 re-adds every key those
groups reference), whatever register set is chosen — "basic"/"basic_plus" have
no effect on polling or entities.  This is intended: the T-REX family runs at
**2400 baud from the factory**, and on such a link the number of *requests*, not
the number of registers, dominates poll time, so a few large chunks beat many
small reads.  Do not make the register sets effective or split the chunks to
"save traffic" without the maintainer.

**The likely cause of the minutes: pymodbus's silent retries.**  pymodbus retries
a request (`retries=3`) without logging and only logs when every attempt failed.
Each retry waits the full 5 s timeout, so a link that drops or delays some
replies adds 5 s per retry invisibly — matching the 5 s steps.  Not yet proven:
each poll now records `poll_stats` (duration, reads answered/timed out, silent
retries from `response.retries`, dropped registers), a poll slower than
`SLOW_POLL_FACTOR` (2) × the interval logs one warning per hour, and
`poll_stats` + `read_groups` are in Download diagnostics.  Ask the reporter for
that after updating.

**RESOLVED — the T-REX-5 HAS the ECO-rule block at 8568, laid out as mapped.**
`trex_five.py` was AI-generated, not taken from a Felicity document, so this was
an open question.  The #209 reporter then read 8568 with raw pymodbus
(integration disabled) and got 4 rules × 9 registers that decode cleanly with
our layout — rule 1: Charge, 00:00–07:00 (`0`, `1792`), 1 Jan–31 Dec (`257`,
`3103`), all days (`127`), 56.0 V (`560`), 60 %, 1000 W; rule 4: 19:30–22:00
(`4894`, `5632`), 29 Sep (`2333`), 1500 W.  This matches the four ECO modes in
the Felicity app.  ~~The rest of `trex_five.py` is still unverified.~~  It now
has a document — see "T-REX-5/6/10 = IVGM5048/6048/10048" below.

**The cause is the link, not the map or the integration.**  Same raw test,
success per single attempt by read length: 9 registers ≈ 80 %, 18 ≈ 50–100 %,
27 ≈ 30–65 %, 36 ≈ 5–20 %.  Several gateway modes changed nothing.  A
36-register reply is 77 bytes = 0.32 s at 2400 baud, well inside every timeout.
A healthy RS485 link fails ~0 %; failing 20 % even at 9 registers, and
faster-than-random with length, points at wiring/termination or the gateway
splitting long replies.  The other blocks only *look* fine: pymodbus's 3
silent retries make 80 % per attempt into 99.8 % per read — and each hidden
retry costs a 5 s timeout, which is where the 5 s steps in poll time came from.

**Mitigation in code — `_adapt_read_groups`** (runs only when other reads in
the same poll succeeded, so a dead link never triggers it):
- a multi-register group that gets no response is split in half for the next
  poll — a frame-size problem clears after one poll, a silent address is
  bisected down in ~5 polls;
- a single register still silent after `DEAD_REGISTER_STRIKES` (3) polls is
  dropped (`dead_register_keys`, one warning, until reload);
- **if BOTH halves of a split stay silent, the whole block is dropped** after 3
  polls in total (once whole, then twice as a silent pair) — the model lacks it.
  Pure bisection of a fully absent 36-register block would cost >100 timeouts.
  The warning names the range and first/last key, so the reporter's log will
  show either "8568–8603 never respond" (block absent → fix the map) or a single
  register (one bad address in the map).
- `self._address_groups` is the coordinator's own copy; the shared
  `MODEL_REGISTRY` lists are never mutated.

**Intermittent links (fixed Oct 2026, from the #209 data above).**  The rules
above were written for an address that NEVER answers, and on a flaky link they
were wrong in a dangerous direction: strikes accumulated over the whole uptime
(a success never reset them), every miss split the group again down to single
registers, and two "both halves silent" polls ever dropped the whole block —
on a 5K, the block holding `econ_rule_1_enable`, i.e. the EMS's only lever.
Now (`_note_group_answered` / `_answered_keys`):
- a register that has **answered once is never dropped** — it exists, so its
  misses are the link's;
- strikes count **consecutive** misses: any answer from a group (or either
  half of a split) clears them;
- a block that answered before is split no further than
  `FLAKY_MIN_REGISTERS` (9 — one T-REX-5 ECO rule), so a flaky link settles on
  short reads that get through within pymodbus's retries instead of
  fragmenting into single reads (more requests = slower at 2400 baud).
Replaying the reporter's measured rates for 800 polls (5 seeds) the block
settles at 4 × 9 (or 9/9/18), nothing is dropped, and ≤ 1 % of polls miss
part of it; the old code dropped registers on 4 of the 5 seeds.  A healthy link
is untouched (nothing ever misses).

Pinned by `TestNonRespondingGroupIsolation` (one silent address, whole block
absent = 5 timeouts total, frame too large, dead link never splits, an
intermittent block is never dropped or fragmented, a register that answered
once is never dropped).

**ILLEGAL DATA ADDRESS is handled the same way (31 Oct 2026, issue #206).**  A
read answered with Modbus exception 2 means the inverter has no such address
(the IVGM100600 lacks 0x1225–0x1238) — it used to log "Read error … skipping
group" every poll for ever.  Those groups now go through `_adapt_read_groups`
with the silent ones: split to isolate, dropped after `DEAD_REGISTER_STRIKES`
polls (a block whose halves both fail goes whole), never dropped once it has
answered.  Only code 2 — a busy device (6) or a gateway failure (10/11) says
nothing about the map.  `poll_stats.groups_illegal_address` lists them.
Pinned by `TestIllegalDataAddressIsolation` (mutation-checked).

Diagnostics on a 5K also help: `register_dump.async_read_all` retries a failed
batch register-by-register, so the dump shows which of 8568–8603 answer.

⚠️ **OPEN — T-REX-25/50 ECO1_Power entity writes 0.**  The entity is kW
(index 1); `type_specific._handle_econ_rule_1_power` expects WATTS (the
coordinator's unit) and divides by 1000 on kW models, so setting 5 kW from the
entity writes `round(0.005)` = 0.  Rules 2–6 have no handler and are fine; the
IVGM is fine (its entity is already watts).

### 8e. Manual slot overrides silently not executed — FIXED (Oct 2026)

Report: charge overrides set the evening before for 02:00–05:00 (rotated to
"today" at midnight) — next morning the battery sat at 66 %, the card still
showed the override hatching and "IDLE · NO ACTION NEEDED".  Three separate
defects, all on the coordinator/card side of the plan → inverter path that the
test suite barely covered:

1. **Overrides were pruned first on any projected overflow.**  The coordinator
   merged overrides into the EMS schedule and validated the merged set once.
   `_validate_schedule_soc` resolves an overflow by dropping the **dearest**
   charge first — and overrides are usually placed above the threshold, so
   they are the dearest.  With the EMS also planning cheap midday charging on a
   sunny day, the projection overflowed and **every** override was dropped
   (reproduced: 91 kWh, 45 % at 02:00, 12 override slots + 24 cheap midday EMS
   slots → zero overrides kept; `test_old_single_pass_validation_dropped_every_override`
   documents it).  The only trace was a WARNING `Override SOC validation:
   dropped …`.  **Fix:** `ems.merge_slot_overrides` (the merge now lives in
   ems.py, the single source of truth; the coordinator passes a bound validator
   closure).  On a violation the EMS gives up its own dearest charge /
   cheapest discharge slot, one at a time, and re-validates.  (First version
   still dropped an override when overrides alone violated the bounds — that
   was wrong too, see 8f; overrides are now never pruned.)  Pinned by
   `TestManualOverridesWinValidation`.
2. **Manual price mode ignored overrides entirely.**  `_determine_energy_state`
   compared price vs threshold only; overrides were merged solely inside
   `_calculate_schedule`, which runs only in auto mode.  The card accepted the
   click and drew it.  Now an override on the current slot wins over the
   threshold (grid-mode and SOC limits respected) and `_build_manual_schedule`
   shows them.  Pinned by `TestManualModeExecutesOverrides`.
3. **The card's "actual" SOC line drew the plan.**  The solid past line used
   `soc_history[i]` but fell back to `socTrajectory[i]` (the PLAN) where history
   was missing — and `soc_history` is in-memory, so after any HA restart most
   of the morning was plan.  A planned override charge therefore looked like it
   had happened (45 % → 100 % → 66 % in the report, physically implausible).
   Gaps now stay gaps; only the current slot uses the live SOC.

**Why these kept slipping through (answer to "do we have too few tests?"):**
the count is fine (600) but the coverage is lopsided — almost all of it pins
`ems.py`'s pure planning.  The path that turns a plan into inverter writes —
override merge, `_determine_energy_state`, `_transition_to_state`, the
day rollover, the card's rendering — has only resilience tests (see "Still not
covered" under Testing).  Every report this month landed there.  The missing
piece was a **coordinator day-replay harness** — built the same week, see 8f.
Its first run found the likely real root cause of this report (8f item 1),
which none of the three fixes above touched.

### 8f. What the day-replay harness found on its first run (Oct 2026)

`tests/day_replay.py` replays real wall-clock hours through the **real**
coordinator and the **real** `TypeSpecificHandler`: a fake clock drives
`datetime.now()`/`time.time()` inside the coordinator, a fake inverter is a
Modbus register memory whose battery moves **only when the registers say so**
(Economic mode, rule 1 enabled, inside its time window/weekday/**date range**,
below/above the rule SOC — else self-use, or `hold` when full under an active
charge rule), and a fake HA serves a Nordpool-shaped price entity (tomorrow's
prices appear at 13:00), persists options and runs executor jobs inline.  The
coordinator is loaded as a **private copy** with its own HA stubs, so
test_coordinator.py's module-level MagicMock of type_specific cannot leak in.
`tests/test_day_replay.py` holds the scenarios; 11 of its 13 original tests
fail on the code before these fixes.  Five defects, all invisible to the
planning tests:

1. **Every HA restart moved tomorrow's overrides onto the wrong day.**  The
   first tick after a start runs the "new day" bookkeeping (`_current_day` is
   `None`), and that called `_rotate_slot_overrides()` — so tomorrow's
   overrides became *today's* (already past) and the real midnight then cleared
   them.  Set overrides in the evening, install an update before midnight →
   02:00–05:00 never charges.  **Most likely the actual cause of the 8e
   report.**  Fix: the overrides carry the date they were set on
   (`coordinator.set_slot_overrides`, called by the `set_slot_overrides`
   service, stamps `"date"`); `_rotate_slot_overrides(first_boot=…)` keeps
   them on a same-day restart, rotates them when the stamp is yesterday, and
   clears them when older (HA off for a day).  Unstamped (legacy) overrides are
   kept on a restart and rotated at a real midnight, as before.  The card only
   ever sends `today`/`tomorrow` and ignores the extra key.
2. **Overrides were still pruned when "overrides alone" exceeded the
   battery.**  At 82 % with three hours of override charge, the projection says
   the battery fills after ~45 min; validation then dropped the overflowing
   slots — keeping the **last** ones (04:00–05:00), because it is the charge
   that ends full that overflows.  Worse, the check re-runs on every recalc
   (SOC moves 0.1 % → new input hash) assuming a whole slot of energy is still
   to come, so it dropped the **executing** slot a few minutes in: charge off at
   :13, on at :15, every slot, with a WARNING every poll.  Fix:
   `ems.merge_slot_overrides` never prunes an override — the inverter's rule-1
   SOC register already ends a charge at max SOC (and a discharge at the
   floor), so there is nothing to protect.  EMS slots still give way, and may
   never add to an override excess.  It now returns `(schedule, dropped_ems)`.
3. **A full battery in a charge slot toggled the rule every poll.**
   `_determine_energy_state` required `soc < charge_max` to keep charging; at
   100 % it went idle, the house drained the battery to 99.9 %, the next tick
   re-armed the charge — a full rule rewrite (7 registers) every poll for the
   rest of the slot.  Fix: once charging, stay charging while the slot is a
   charge slot (auto plan, manual override, or manual price below threshold);
   rule 1's SOC holds the battery full and the house runs on grid, which is
   what the slot intended.
4. **Every transition was followed by a false self-heal.**
   `_ensure_economic_mode_when_active` read `self.data` — the PREVIOUS poll,
   taken before the transition that switched Economic mode on — so one tick
   after every switch into charging/discharging it logged "Self-heal: inverter
   dropped out of Economic mode" and rewrote the whole rule.  Fix: it (and
   `_apply_rule1_auto_settings`, same staleness → one duplicate write) now gets
   this poll's `new_data`.  A genuine drop is now healed one poll sooner.
5. **A charge spanning midnight went inert on T-REX-5/6/10.**  Rule 1 there has
   a start/stop DATE, written as today's date on each transition.  An action
   running at 23:59 has no transition at 00:00, so the rule kept yesterday's
   date and (assuming the firmware honours the range — which is why we write
   it) the inverter stopped obeying it while the coordinator still believed it
   was active; the watchdog can't see it (mode still Economic).  Fix:
   `_restamp_rule1_date()` in the rollover rewrites both dates when an action
   is in progress.  Unconfirmed on hardware whether the firmware enforces the
   date range; the rewrite is harmless either way.

**Also seen, NOT fixed here (EMS planning, queued separately):** with
tomorrow's prices equal to or a cent above today's, the greedy two-day
selector books the current slot for tomorrow's need — ignoring round-trip loss
— and re-books it at every slot boundary ("Charging 1 slot … to cover 0.0 kWh
deficit").  The replay scenarios use a price that falls a cent per day to stay
clear of it.

**Using the harness:** `DayReplay(model, start, options, prices_for, soc_pct,
capacity_kwh, load_kw=…, pv_kw=…)`, then `set_overrides(...)` /
`coordinator.set_slot_overrides(...)`, `await run_until(datetime)` (one poll
per simulated minute), and assert on `writes_after(key, t)`,
`inverter_actions(t0, t1)`, `rule_driven(t0, t1)`, `soc_at(t)`;
`timeline()` makes a readable assertion message.  Mutate the fake inverter
between polls (`r.inverter.set("operating_mode", 0)`) to simulate the app or a
power blip.  **When a customer reports "the inverter didn't do what the card
showed", reproduce it here first.**

**Overrides are arbitrary — test them that way.**  An override is manual: any
slot, any length, today or tomorrow, set at any time, with or without a restart
before it runs.  The fixed 02:00–05:00 window in the first scenarios is only how
the October report's screenshot read; nothing in the code is tied to it.
`test_random_override_runs_exactly_when_set` draws 40 seeded scenarios
(set time, start, 15 min–8 h length, today/tomorrow, ~25 % straddling
midnight, restart or not, T-REX-10/25, auto/manual price mode) and asserts the
rule is driven for the whole window, switched on exactly at its first slot and
off at its end.  The house is made frugal (2 kWh/day, estimate and actual) so
the EMS's own plan buys nothing and every charge is the override's.  The test
id names the scenario, and the seed reproduces it exactly.  13 of its 20
restart cases fail on the pre-8f code.

### 8g. Discharge and PV-day replays (Oct 2026)

The harness gained discharge and PV: the fake inverter now models energy flows
(PV serves the house, then the battery, then export; rule-1 discharge exports),
publishes grid power / PV power / PV energy today back into its registers (so
the anti-conflict guard and PV confidence see realistic values), and serves a
Forecast.Solar-shaped forecast entity.  It also tracks import/export kWh and
money, and `DayReplay.plot()` charts a replay.  Scenarios: sell override,
Trader evening peak (both models), heavy load during a sale, one-poll spike,
sunny day, cloudy day under a sunny forecast, charge override at sunny noon,
negative midday with charge-to-full, sunny Trader day.  Findings:

1. **An equal-priced sell peak slid forward with the clock.**  When the
   projection dips below the reserve, `_validate_schedule_soc` gives up the
   cheapest discharge — `min(…, key=price)`, which among equal prices is the
   EARLIEST.  Re-planned every poll, the plan moved one slot later each time:
   with 18:00–21:00 all at 0.40 and a full battery, selling began at 20:00,
   the executing slot was dropped at :12 and re-sold at :15, and the rest went
   at the 0.20 night price.  Fix: among equal prices give up the LATEST.  Now
   one continuous sale from 18:00.
2. **The same on the charge side.**  Overflow pruning gives up the dearest
   charge — among equal prices the earliest — so a cheap midday window slid
   forward (11:00 → 12:45 → 13:45) until 13:00, when tomorrow's prices
   arrived and took the whole deficit (item 5).  Fix: same tie-break.  On the
   cloudy-day replay the battery now charges 10:00–13:00 at 0.08 to 94 %
   instead of stopping at 50 % and riding into the 0.40 evening peak.
   `_reduce_charge_spill` still moves a charge past a PV peak when that
   genuinely buys less grid.  Simulator: trader_arbitrage and
   pv_cloudy_low_confidence now pick an earlier equal-priced slot (greedy now
   matches MILP on the latter); all expectations still pass.  Pinned by
   `TestValidationTieBreaksKeepTheEarliestSlot`.
3. **Anti-conflict guard toggled every minute under a heavy load.**  See
   Known Issues 5: 156 rule writes in two hours for an 8 kW load during a
   5 kW sale.  Now one retry per 5 minutes (57 writes, less import).
4. **`pv_forecast_remaining` counted tomorrow's sun.**  `_retrieve_pv_forecast`
   date-filtered the hourly buckets (Known Issues 7) but the remaining total
   summed every future `wh_hours` entry — on a two-day Forecast.Solar entity
   ~2× the real remaining PV (71 kWh "remaining" on a 36 kWh day at 09:00), so
   the EMS under-bought exactly when the sun fell short.  Fix: today only.
5. **RESOLVED (maintainer: "keep today's charge when cheaper than tonight's
   grid; favour the battery filled asap") — see the "Today vs tomorrow"
   paragraph in Unified Two-Day Optimization.**  Original finding: **the no-safety-swap rule ignored
   tonight's grid price.**  When tomorrow's prices publish (13:00) and
   tomorrow's cheapest slot is even marginally cheaper than today's, the
   two-day selector moves today's whole deficit to tomorrow (`today_slots=0`).
   The rule's rationale ("Two-Day" section, `test_safety_swap`): skipping
   today's charge costs nothing because the house runs on grid passthrough.
   But that passthrough is paid at tonight's prices — on the replay 0.40 at the
   evening peak and 0.20 overnight, against 0.08 now (≈0.10 after round-trip
   loss).  Economically a today slot should keep the deficit when
   `p_today / eff² < the price the house would otherwise pay tonight`.
   The tie-break fix above hides it on that replay (the battery fills before
   13:00), but it remains whenever today's cheap window lies after 13:00.
   Replays at 35 / 45 / 55 % SOC from 13:30: old €3.95 / €3.44 / €2.90,
   new €1.50 / €1.38 / €1.17.

### 8h. Grid current protection was defeated by a running flexible load — FIXED (Oct 2026)

Field report: `max_amperage_per_phase` = 18 A, L2 measured **23 A, then 28 A**,
"Active power 8.0 kW" — safe power never cut the battery.  1-phase EV charger
(Phoenix, 16 A) on L2 as flexible load 1, a manual charge override running.

Above 95 % of the limit `_check_safe_power` first calls
`_safe_power_shed_loads` and skips the battery reduction when that reports an
action.  It switched the charger off — and `_actuate_flex_loads`, which runs
later in the **same poll**, switched it straight back on (at its 16 A default)
because the schedule still wanted it.  So every poll: "shed" the EV (action
reported → battery untouched), EV back on, current unchanged.  A switch toggle
every poll and no protection at all, for as long as any flexible load was
scheduled on.  Not a recent regression — present since load shedding was added;
it only shows on an install with a flexible load, a high charge power and a low
current limit.

Fixes (all in the coordinator; no scheduling logic involved):
1. **A shed load is held off** — `_flex_load_shed_until[idx]` = now + 5 min;
   `_actuate_flex_loads` cannot switch it on during the hold.  After the hold,
   `_shed_load_may_return` lets it back only when the measured current plus the
   load's own current (`rated kW / (V × phases)`) stays under 95 % of the limit,
   otherwise it re-checks every minute — no 29 A spike every 5 minutes.
2. **Battery first, loads second (maintainer decision).**  The old chain shed
   loads BEFORE touching the battery.  Now the battery power limit is cut
   first, in one step (see item 3); EV step-down and load
   shedding start only when the battery is at its 1 kW minimum (or idle) and
   the current is still above 95 %.  Recovery is the reverse: a shed load that
   fits returns before the battery is raised.  On the replay at 18 A the
   battery drops 8→1 kW in one write, then the EV is shed (20.4 A → back under the limit); at
   22 A / 25 A the battery cut alone suffices and the EV keeps charging
   (`test_battery_power_is_cut_before_any_load_is_shed`).

Replay (`test_grid_current_limit_holds_*`, both models, binary and
current-stepped EV): old code holds **30.6 A** for the whole hour; now the
current is inside the limit within two polls (one battery cut, then the shed),
and stays there.
3. **One-step cut.**  The battery goes straight to the needed level instead of
   2 kW per poll — see "One-step cut" under Safe Power Management.  Pinned by
   `test_battery_power_is_cut_in_one_step` (one power write, 8 → 1 kW, on both
   models; fails on the stepped code).  The harness now publishes
per-phase grid current (inverter power over three phases + a 1-phase load on
L2) and switches loads through a fake `switch`/`number` service, so safe power
and flex-load actuation are exercised for real.

**CI note:** `.github/workflows/ci.yml` runs only on pushes to `main`, PRs into
`main`, weekly and manually — pushes to a feature branch run nothing until a PR
is opened.  It is rationed since Nov 2026 (see "Lint & CI").

### 8i. A self-sufficiency plan buying for a need that wasn't there; a charger lost across a restart — FIXED (Oct 2026)

Customer card (live install, T-REX-10, 76 kWh at 79 % at 14:00, Self-Sufficiency,
12 kWh of sun tomorrow): *"Charging 20 slots (up to 0.359/kWh) to cover 0.0 kWh
deficit"*, 28 more tomorrow, the SOC line already near full by the evening; and
the EV charger off after a restart while its slot was scheduled.  Reproduced in
the simulator (`self_suff_dull_tomorrow_battery_covers_it` and its low-battery
mirror) and the replay harness.  Four defects:

1. **The plan ran at the current-protection throttle.**  The coordinator handed
   `safe_max_power` — safe power's cut for *this moment* (1 kW while the house
   drew 14 A on a phase) — to the planner as the charge power of every
   remaining slot of today and tomorrow.  Each slot delivered an eighth of its
   energy, so the selector booked eight times the slots and reached into the
   late evening and the night for them.  `_plan_power_kw()` is the Power Level
   now, in all three places that built an `EMSConfig`; the throttle still
   governs the inverter, and if it persists the battery lags its plan and the
   next re-plan books the rest (the self-correcting direction).  Pinned by
   `test_the_plan_charges_at_power_level_while_safe_power_throttles`.
2. **Tomorrow's need was overstated twice.**  `select_unified_charge_slots`
   asked tomorrow to end at a full **sunset-to-sunrise** reserve on top of
   tomorrow's **whole-day** consumption, so tomorrow evening was counted twice;
   and it used the **flat daily average** where today's reserve and the
   trajectory use the hourly profile (the Known Issue 4 fix had reached today
   only).  18.7 kWh of need on inputs where the balance says about none.  The
   reserve now runs from **midnight** to sunrise and every consumption term uses
   the profile when one exists.  Greedy now matches the MILP on the customer's
   inputs (nothing) and at 30 % / 45 % SOC (cheap midday only); before, greedy
   bought tonight's 0.33 and tomorrow's 0.30 night.
3. **Flexible-load state was memory-only.**  After a restart every load read as
   off: a charger left running was never switched off in an unscheduled slot,
   and the card showed it off.  `_seed_flex_load_states` reads each switch
   entity once (`on`/`off` only).  The **EV Boost** end time was memory-only
   too — a restart during a boost cancelled it; it is persisted (wall-clock) in
   its own Store and restored on the first actuation.
4. **A shed load's return was tested against the BUSIEST phase.**  On an 18 A
   connection a 16 A one-phase charger then fits back only when every phase
   carries under ~1 A, so once safe power had switched it off it stayed off
   while its own phase had room.  `flexible_load_1_phase` (select *EV Charger
   Grid Phase*: unknown/L1/L2/L3, default unknown = the old safe assumption)
   tells `_current_on_load_phase` which phase to read;
   `determine_phase_currents` supplies them.  Three-phase loads and loads 2-3
   keep the busiest phase, which is right for them.

**Not established:** whether the customer's charger was switched off by safe
power at the restart — the log line `Safe power: shedding load` would say.  On
that connection (18 A limit, 14 A on the busiest phase) a 16 A charger and the
battery cannot both run on one phase, so the protection keeping it off can be
correct; item 4 only stops it being kept off when it is on a *different* phase.

The harness gained a shared `storage` dict (pass the same one to a second
`DayReplay` to simulate a restart), switch entities that report their state,
`async_create_task`, a yield between polls (a store save scheduled in a tick
never ran before), and `l1_load_kw` — a one-phase house load on L1.

### 8j. The plan ran on fabricated inputs — FIXED (Oct 2026, issue #218)

Owner's analysis of a live install (60 kWh, self_sufficiency, 8 kW, 18 A, ten
days of history): charge timing was good, but the planner silently used made-up
consumption and solar data, and the EV paid for it.  Five defects:

1. **The hourly consumption profile was always flat** (see the data path under
   C): `start.hour` on a float, swallowed.  Also UTC day boundaries, a
   `> 100` Wh/kWh guess, and the midnight bookkeeping recording under the NEW
   day's date and querying the hours of a day that had just begun — so even a
   fixed parser returned nothing, and a daily meter already reset to 0 left no
   daily entry.  Everything "profile-aware" (Known Issue 4's reserve, the
   trajectory, last week's tomorrow-need fix in 8i) had only ever run on the
   flat average outside tests.  Fixed + 7-day backfill at startup.  ⚠️ This
   changes plans for every install the day it lands — that is the point, but
   it is a behaviour change, not a refactor.
2. **Only `wh_hours` was parsed.**  Open-Meteo Solar Forecast's `wh_period`
   and Solcast's `detailedHourly` (a LIST — the old code looked it up but
   required a dict) fell to the synthetic curve; offset-aware timestamps had
   the offset stripped.  `_forecast_points` handles all four attributes;
   tomorrow's hours are also read from the tomorrow entity.
3. **The synthetic curve was 06:00–20:00 in every season.**  Now
   `sun.sun` → `EMSState.sunrise_hour/sunset_hour` → `_synthesize_pv_for`
   (fractional hours; integer bounds give the old curve exactly).  The card's
   `_synthPvHourly` mirrors it from `sim_params`.  Because `_sunset_sunrise_hours`
   derives the night from the PV curve, this also lengthens the October night
   the reserve covers (10 h → ~13 h).
4. **EV solar runs drained the battery** — Known Issue 10, now mostly fixed.
5. **Nothing showed any of it** → `input_sources` + amber card chip.

Side find: the synthetic-PV rebuild in `calculate_schedule` built a NEW
`EMSState(...)` listing fields by hand and dropped the rest —
`predicted_soc_pct`, so C7's deviation correction was off on every install
without an hourly forecast (`sunrise_hour` would have been dropped next).  Now
`dataclasses.replace`.  **Prefer `replace` whenever a dataclass is "copied with
changes" — a hand-listed copy is a second definition that drifts.**

Pinned by `TestConsumptionProfileFromRecorder`, `TestForecastParsing`
(test_coordinator), `TestSyntheticPvSunWindow`, `TestFlexLoadSurplusFitsTheLoad`
(test_ems), `test_a_solar_ev_runs_only_where_the_sun_covers_it` (replay) and the
`ev_issue218_*` scenarios.  Mutation-checked: float `start` (4 fail), UTC day
cut, stripped offset, dropped `predicted_soc_pct`, surplus ignoring the load's
power (replay + 2 scenarios), planned current not applied (replay), profile
ignored in the surplus.

**Not done (deliberately):** `highspy` as a requirement (a failed pip install
would stop the whole integration loading; `_pick_solver` already uses HiGHS
when present), and grid-limit budgeting at plan time (v1.3.12's one-step
battery cut handles the stacking; check the history after 11 Oct first).

### 8k. Long-term statistics inflated 3–8.5×; totals unknown at startup — FIXED (Oct 2026, issue #220)

Maintainer's own install (T-REX-10, since Dec 2025, statistics corrected by hand
20+ times).  The decisive fact is how HA's recorder sums a `total_increasing`
sensor: any value below **0.9 × the previous** is a meter RESET, and the next
value is counted again **in full**.  So one wrong reading on an energy counter
adds the counter's whole value — a year of energy on a year counter.  `unknown`
/ `unavailable` are skipped, so a missing reading is harmless; a wrong one is not.
On a failed read the integration never published 0 (the key is absent → unknown);
every inflation came from a wrong number in a *successful* read.  Three sources
and three fixes, **all models** (maintainer: "more a HA fix"), `state_class`
kept so the statistics continue:

1. **The inverter's rollover glitch** (T-REX-10, observed): at its period change
   it answers the previous period's total for one poll, then 0 — the day counter
   read 34,309 Wh at 04:05 every day; month counters the same on the first days
   of a month.  250–310 such spikes per statistic since Dec 2025.
2. **A reply decoded against the wrong request.**  pymodbus 3.x RTU forces the
   transaction id to 0 and accepts any reply from the right slave; the
   coordinator never checked the length.  After a late reply and a silent retry
   a poll can run one reply behind — a 4-register lifetime total decoded into
   the 6-register year/month/day block (0 in the year counter, the lifetime in
   the month counter).  Plausible source of the one-poll garbage too
   (`total_ac_input_power` 1.25e8 W, `loadpower_lineside` 3.9e9 W, a year
   counter +3,858,109 kWh).  **Fix:** a reply whose register count differs from
   the request is discarded, never decoded (`_reply_count_mismatches` in
   `poll_stats`).
3. **No plausibility check anywhere.**  **Fix:** `plausibility.PlausibilityGuard`,
   applied in the coordinator to each poll's decoded values — so the EMS is
   protected too, not only the sensors.  Bounds come from the register's unit and
   the model's `INVERTER_MAX_POWER_KW`, nothing model-specific:
   - an energy counter may rise at most `5 × rating × elapsed + 0.5 kWh`;
   - a lifetime total never falls and never reads 0 — unless it has never
     counted: a 0 with no baseline yet becomes the baseline after
     `CONFIRM_POLLS` polls (#237: `microinverter_total_energy` with nothing
     on that port was rejected 4,943 times, the sensor stuck at unknown);
     a period counter
     (`day`/`month`/`year` in its key) may fall only to what it could have
     counted since a reset — that IS its reset — and only once the fall has
     held (8s: 60 s near its reset time, 15 min otherwise); a fall to
     ≥ `HA_RESET_SHARE` (0.9) of its value is a dip, never a reset (8s,
     second follow-up);
   - a rejected reading publishes the last good value; a new level that holds,
     consistently, for `CONFIRM_POLLS` (3) polls is accepted (a bad first
     reading is not frozen for ever) — **except a FALL of a lifetime total
     whose level a later reading has confirmed, which is never accepted**
     (8s follow-up, 9 Nov 2026);
   - power beyond `10 × rating` is dropped (last good value for ≤ 60 s, then
     unknown).
   Rejections are counted per key in `poll_stats.implausible_readings`
   (diagnostics).
4. **Unknown for a poll after every restart.**  The first refresh runs before
   the platforms load and `CoordinatorEntity` does not replay it.  Register and
   combined sensors now take the data in memory in `async_added_to_hass`;
   `total_increasing` registers use `HA_FelicityEnergySensor` (a `RestoreSensor`)
   and show their pre-restart value until the inverter has answered for them.

**Item 3 of the issue (signedness) is the T-REX-10 dump fix in 8 above**, and
the issue's suggested index 8 would have been wrong: the dump shows the
conversion registers are raw W, so index 8 (signed /10) reads 10× low.  They
are index 3 (signed, raw) on the T-REX-10 only.

Not done: existing inflated statistics are not repaired by code — the user
adjusts them once (Developer tools → Statistics), or clears the conversion
statistics that never held a meaningful value.  A garbage FIRST reading after
a restart is accepted as the baseline (nothing to compare it with); the
confirm-after-3 rule then recovers, but that one poll is published.

Pinned by `tests/test_plausibility.py` (every scenario judged by `lts_sum`, a
model of HA's reset rule — the old readings inflate it, the published ones do
not), `TestRepliesOfTheWrongLength` (test_coordinator) and
`tests/test_sensor_startup.py`.  Mutation-checked: guard not applied (2 fail),
length check removed (1), startup value not taken (4).

### 8l. The 04:00 "dip": a whole day of consumption in one hour — FIXED (Oct 2026)

Card, 19 Oct 2026 21:45 (74 kWh at 81 %, Self-Sufficiency): tomorrow's SOC line
fell from ~95 % to the floor between 04:00 and 04:30, "84.8 kWh overnight need"
on a 74 kWh battery, "Avg 104 kWh/d" against a house of ~50, and it was buying
7 slots at 0.34-0.36 tonight "to cover 14.0 kWh deficit".

Cause: the hourly consumption profile (8j) is built from the recorder's
long-term statistics of the inverter's load **day** counter — and that counter
has the #220 rollover glitch (~04:05 CEST it reads the previous day's total
for one poll).  HA's `change` follows every state, so the 04:00 hour carried a
whole day, every day: averaged over 7 days, a ~52 kWh hour.  The planner spent
it at 04:00 (the dip), the reserve summed it (the 84.8), the 7-day average
doubled (104).  #220's guard protects new sensor states, not statistics HA
already stored — and the startup backfill re-read 7 polluted days.

Fix (coordinator data path, `_hourly_from_statistics`): an hour's consumption
is the difference of the counter's **end-of-hour values** (the statistics
row's `state`), which a one-poll glitch never touches; a fall is a reset in
that hour (counted from it — the inverter's day resets at 01:00 CEST in
summer, its RTC ignores DST); the query starts one hour early for hour 0's
baseline; `change` is the fallback only where no state exists; and an hour
above what the house can physically draw (`_max_household_kwh_per_hour`: grid
limit × 230 V × 3 + inverter rating) is left out.  The backfill re-reads the
last 7 days at startup, so existing installs heal on the first restart.
Pinned by `TestConsumptionProfileFromRecorder` (glitch rows modelled with HA's
own reset rule, resets at 00:00 / 01:00 / 04:05, the physical bound, end to
end through the backfill; mutation-checked).

**Follow-up, 20 Oct 2026 — the polluted days survived the fix.**  After
updating, the card still showed "Avg 96.0 kWh/d", "96.3 kWh overnight need",
"Consumption profile partial" and "Battery runs empty at tomorrow 04:15 —
buying those 54.5 kWh live".  The backfill replaces a stored day only when
the recorder returns ≥ 20 hours for it, and otherwise **keeps the stored day
as it is** — so every day the old `change`-based parser had written (a whole
day in the 04:00 hour, its daily total with it) stayed, and so did the 7-day
average built from them.  Two fixes:
1. **The store is cleaned, whatever the recorder says**
   (`_sanitize_consumption_history`, on load and inside
   `_store_consumption_day`): any hour above `_max_household_kwh_per_hour` or
   below 0 is dropped, each day's total is re-derived from its cleaned hours
   (dropped hours counted as the day's average, not zero), and a daily total
   above 24 × the cap is dropped.  An hour that no stored day still has gets
   the profile's average hour, not 0.  One WARNING says how many readings
   were removed.
2. **The planner cannot drain faster than the inverter** (see "The exact
   planner"): a second, independent line of defence — the profile is an
   input, and an input can be wrong in ways no cap anticipates.
The backfill now logs ONE line per start naming what it rebuilt, which days
it could not (with the hour count), any query error, the 7-day average and
the profile source — "partial" on the card was otherwise unexplainable.
Pinned by `test_polluted_stored_days_are_cleaned_on_load`,
`test_a_polluted_day_the_recorder_cannot_replace_is_still_cleaned`,
`test_a_new_day_with_an_impossible_hour_is_stored_without_it`,
`test_an_hour_every_day_lost_gets_the_average_not_zero`,
`test_backfill_reports_every_day` and
`test_the_battery_never_drains_faster_than_the_inverter_delivers`
(mutation-checked: removing the cap fails it).  **Lesson: a fix to how data
is READ does nothing for data already STORED** — when a parser changes, ask
what it wrote before, and clean that too.

**Why the tests did not catch it** (answer to the report): the profile tests
fed clean rows (they tested parsing, not data); every EMS test and scenario
hands the planner a hand-made profile; nothing asked whether a plan's SOC can
fall faster than a house can draw; the simulator has no recorder in it.  And
the old planner turned the bad input into expensive buying — the exact
planner, even on the glitched profile, prices the 04:30 shortfall at the night
price and does not buy at 0.34 tonight
(`test_customer_case_even_on_the_glitched_profile_tonight_is_not_bought`).

### 8m. Urgent recovery bought the evening peak and toggled at the floor — FIXED (Oct 2026)

*31 Oct 2026: urgent recovery is now removed from greedy and MILP too
(maintainer decision, top of this file), and MILP's 5×-max-price passthrough
slack — the same forced charge inside the solver — is a slot-priced
passthrough at the floor.  Below, "the planner" is the removed exact planner.*

Maintainer's install, 22 Oct 2026 (60 kWh, floor 25 % = 15.0 kWh,
Self-Sufficiency, T-REX-10, 18 A, Phoenix EV charger as flexible load 1).
The house drew 3.1 kW from 17:00 to 20:00 (EV and heat pump at 0 W) and
emptied the battery to the floor; the inverter's self-use let it read
**14.8 kWh**.  At 20:10:57 the log said "Urgent recovery: battery at 14.8 kWh
(min=15.0), forced 1 immediate charge slot(s)" — a charge at **0.453 €/kWh**.
A few tenths of a kWh later SOC was back at 15.0, the rule no longer applied,
the plan went idle, the house drained it, and so on: CHARGING/IDLE every 1-3
minutes until past 23:20, each charge also switching the EV charger on (the
flex overlay runs loads in charge slots) — 64 `turn_on`s — and each charge
tripping safe power (18.5-19.4 A).

*(31 Oct 2026: the planner now buys a battery under Min SOC back in the
cheapest slots — see 8p.  This entry's "below the floor the house runs on the
grid" was not true of the inverter; the no-forced-peak-charge decision stands.)*

Cause: the urgent-recovery post-step (force a charge in the current slot
whenever SOC < discharge_min, whatever the price) still ran after the exact
planner.  Below the floor the inverter runs the house on the grid anyway, and
the planner already prices that — a forced charge is a special-case rule the
cost model does not contain, so it could only make the plan dearer, and its
on/off threshold sat exactly where a battery at the floor hovers.  Fix:
`calculate_schedule` skips urgent recovery when `scheduler_active` starts with
`optimal`; greedy / MILP keep it.  The planner still charges below the floor
when that is cheaper than buying live.

Pinned by `TestNoUrgentRecoveryUnderThePlanner` (test_ems; 2 of 3 fail on the
old code), `test_a_battery_under_the_floor_is_not_charged_at_the_peak_nor_toggled`
(replay: the old code made **65** charge episodes in 19:30-23:30, the field
log 64 EV switch-ons; now none) and the `low_soc_urgent_recovery` scenario
(the planner's expectation is now "no forced charge at the 0.30 evening").

**Why ~2,200 tests missed it:** the planner tests stop at
`plan_optimal_from_grid` — they never see the post-steps `calculate_schedule`
applies afterwards; `TestUrgentRecoveryCharge` and the simulator scenario
asserted the forced charge as *correct* (written for greedy, never re-judged
when the planner became the default); and the replay's fake inverter stopped
exactly at its own 10 % self-use floor, below every replay's EMS floor and
never reached, so no replay ever sat a hair under the floor.  The new replay
sets `inverter.self_use_floor_pct` just under the EMS floor, as on the real
unit.

**Seen in the same data, not changed here:** at 13:00 a planned charge
(0.241) with the EV running pushed the grid to 26.6 A; safe power cut the
battery and shed the EV, and at 13:45 the plan ended the charge and switched
the EV off with it although the owner had switched it on by hand at 10:38
(flexible loads take over a manually started charger).  And the coordinator
logs `grid_power=?` in every State decision line.

### 8n. Safe power swung the rule-1 limit 1 ↔ 8 kW — FIXED (Oct 2026)

Same install as 8m (18 A, Power Level 8, house load mostly on L1).  The
Rule 1 Power history swung between 1000 and 8000 W for hours (22 Oct 20:00 →
23 Oct ~10:00, again 13:40–15:40).  The 22 Oct log has 518 limit writes after
12:00 (122 cuts, 386 "recovering" steps).

**Maintainer rule (23 Oct 2026): "it only needs to be written if the amps on
one of the phases is too high.  Else always leave at max setting by user."**
`_check_safe_power` now:
- cuts only when a phase is **over** `max_amperage_per_phase` (was: over
  80 %), in one step aimed at `SAFE_POWER_TARGET` (90 %) of it;
- puts the limit back to the **Power Level in one write** as soon as that
  fits — while the battery runs, when the measured current plus the restored
  kW (`1000 / (230 × phases)` A per kW per phase) stays ≤ 90 %.  No +1
  kW-per-poll climb;
- **leaves the register alone while the battery is idle** (24 Oct 2026) —
  no write, no "external change" sync; `safe_max_power` resets internally to
  the Power Level, so the next charge/discharge transition writes that.  The
  TREX-25/50/IVGM idle transition writes `econ_rule_1_power = 0` on purpose
  (a stop-gap against the inverter acting on the rule while idle —
  `eco_timeofuse` stays 1); safe power read it back one poll later as
  "External change detected … (likely via app)" and wrote the Power Level
  again, every idle transition (also before 23 Oct).  "Idle" counts only
  while the EMS drives the inverter: with `grid_mode = off` and
  `safe_power_management = on` the inverter's own rules may be charging, so
  the battery is treated as running (cut and restore as above).  That case
  had **no battery cut at all since `a2ef7f0`** (battery-first gated the cut
  on the EMS state, always idle there) — only load shedding;
- after a **cut**, waits `SAFE_POWER_SETTLE_S` (30 s) before acting on the
  current again.  The inverter ramps, so the next poll still measures the old
  power: "20.7 A — cutting to level 3", 16 s later "19.5 A — cutting to level
  1", where level 3 was enough; on the way up the stale-low readings raised it
  again, so a steady charge see-sawed 1 ↔ 4 kW.  A raise starts no wait (its
  stale reading is low and cannot over-cut);
- writes nothing otherwise.  A user Power Level change applies at once.

Replay (`test_a_cut_waits_for_the_inverter_before_cutting_again`, 2 kW of house
on L1, 8 kW charge for an hour, inverter lag 10 s, 16 s polls): old code
**151** limit writes see-sawing 1–4 kW, new code **2** (8 → 4) and holds at
4 kW, storing ~1 kWh more in the hour.
`test_the_limit_is_written_only_when_a_phase_is_over_it`: two charges with an
idle spell — each starts at the Power Level, one cut per charge, nothing in
idle.  `test_the_idle_zero_on_eco_models_is_kept_and_the_next_charge_runs_at_power_level`
(TREX-25) and `test_safe_power_on_with_the_ems_off_still_cuts`.  All fail on
the old code; the fake inverter gained `power_lag_s`.

**Consequence to know:** a charge slot with the EV running on an 18 A
connection — the battery is cut, then the EV is shed (battery at minimum),
then the battery's Power Level fits again and returns; the EV waits until it
fits (`test_grid_current_limit_holds_while_an_ev_charges` now asserts this).
Before, the battery stayed throttled in the 70–80 % band.

**What this did NOT cause:** the 22 Oct evening drop.  From 17:00 to 20:00
the limit stayed at 8000 W and the battery was idle (no transition between
13:45 and 20:10); the house drew 3.1 kW from it.  The swings from 20:10 to
23:20 (where the log ends) were the urgent-recovery flip-flop (8m) — each
forced charge spiked and was cut, each idle spell raised the limit again; the
overnight ones most likely too (SOC at the floor), but there is no log for them.
The 13:00–14:00 cuts were real protection (EV + 8 kW charge on 18 A; at 13:08
the house put 2.4 kW on L3).

### 8o. The cheapest day of the week bought only for the night — FIXED (24 Oct 2026)

Maintainer's card, Saturday 20:30 (60 kWh at 89 %, Self-Sufficiency): Sunday
the cheapest day of the week and falling all day, yet "Battery (89%) lasts
until the end of tomorrow — no grid charging needed", and the EV (smart) got
no slot either — it runs in the battery's charge slots and in grid-fed cheap
slots, and with no battery charge there are none.  Maintainer: "home battery
always first.  But if you are so cautious and not charging the home battery,
the car battery never gets a chance … keep track of the weekly cost and
charge at the cheapest part of the week".

Cause: the exact planner valued nothing beyond the night after its horizon,
and on Saturday evening Monday's prices are unknown.  So Sunday's 0.10 could
never be stored for Monday's ~0.25.  (MILP would not have helped: its
terminal reward is capped at the reserve, Optional MILP section.)

Fix (see "The week's price" under The exact planner):
- `coordinator._record_daily_prices` keeps each day's mean price
  (`_daily_price_history`, persisted in the consumption store as
  `price_history`); `_backfill_price_history` rebuilds the past days once at
  startup from the price entity's hourly recorder statistics (`mean`; only
  where the entity has a state class — one INFO line says what it found);
  `price_reference` = mean of the last 7 days' means once 3 are known.
  Passed as `EMSState.price_reference_eur_kwh`, in the skip-recalc hash, and
  shown as `input_sources.price_reference` / `price_history_days`.
- `plan_optimal_from_grid`: next-day shortfall priced at `reference × eff`
  (capped by what the next day can use after its sun), the unknown night
  never below that.  The reason line adds "stores cheap energy for the
  coming days (this week's average …)".
- Battery first stays: the EV overlay is unchanged; it simply finds charge
  slots now.

Replay `test_the_cheapest_day_of_the_week_fills_the_battery_and_the_car_follows`:
Saturday 21:00 plan books 35 Sunday slots (62 kWh) instead of 13, the EV in
each; Sunday ends ≥ 95 % with the car charged 5 h+, only while the battery
charges.  Unit: `TestWeeklyPriceReference` (an ordinary 0.22 day against a
0.25 week still buys only for the night), coordinator:
`TestWeeklyPriceMemory`; `test_planner.py`'s independent model, LP bound and
fine optimiser carry the same terminal cost, and half its situations now
draw a weekly price.

**Known limit:** a sunny next day caps the stored energy via tomorrow's
forecast; when the horizon already includes tomorrow, tomorrow's forecast
stands in for the day after.

*31 Oct 2026: the exact planner was removed; the week's price now works in
greedy and MILP — see "The week's price memory" near the top.  The text
above describes the planner's version.*

### 8p. The planner drifted from the premise; restored (31 Oct 2026)

*Later on 31 Oct 2026 the maintainer had the exact planner removed entirely
("Get rid of the optimal engine … Having 2 models is already a stretch");
greedy is the default again.  This entry is kept for the reasons.*

**What the owner saw** (maintainer's install, last week of October: 90 kWh,
Min SOC raised to 45 % "because I want some reserve", Save Money): charges
had to be started by hand in cheap slots for days; the card drew the battery
"flat" at 45 % from 01:45 to 13:00 (*"this is fiction"*); the car got 40
minutes overnight (see "Flexible loads" — the car only charges where the
battery charges).  Maintainer: *"we have been drifting away from the
original software … it has not improved."*

**Why.**  The README's premise is: keep enough in the battery to get through
the night, buy it in the cheapest slots, Min SOC = "the EMS will not
discharge below this level".  The exact planner (19 Oct 2026, `394b25a`)
replaced that with pure cost minimisation: it charged only when cheaper,
after losses, than the grid it displaced later, and modelled the battery
at Min SOC as "the house runs on the grid at that hour's price".  With
prices of 0.40-0.51 and 0.9 efficiency that almost never pays, so it planned
the battery empty and the house on the grid — and the inverter does NOT stop
at Min SOC (nothing tells it to; register 8490 is not written), so in reality
the battery drained further, the planner then started from Min SOC as if
nothing were missing (`i0` was clipped to the floor), and bought too little.
Removing urgent recovery (8m, 22 Oct) rested on the same false passthrough
assumption.  Measured on the owner's inputs: battery really at 30 % → the
planner bought 5 slots, greedy (the old reserve logic) 33.

**Fix** (see "The exact planner"): Min SOC and the night are hard goals priced
at the shortfall price; a battery under Min SOC is planned from its real SOC
and bought back in the cheapest slots; plus three lattice fixes the stricter
goal exposed — rounding carried from midnight (re-plans agree), a lattice
point that divides a charging quarter exactly (no promise above the
inverter), one point of margin above Min SOC.  The 26 Oct house-on-grid
change was reverted.  On the owner's inputs: 50 % at 21:00 → kept above
45 %; 30 % → the 14 kWh gap bought back tomorrow at 0.397-0.43, not tonight
at 0.44-0.51.

**Lessons, kept in the decisions register at the top:** the premise is a
maintainer decision, not a modelling detail an engine may redefine; a plan
must not assume the inverter does something nobody told it to do.

**Still open:** the car (24/30 Oct: battery first, car after) — needs a
hold below max SOC, not verified on hardware; the maintainer's test is
pending.  Until then, under "smart" the car still only runs where the
battery charges; with Min SOC defended that can include a dear hour.

### 8q. A duplicate Lovelace resource on every restart (HA 2026.11 Marketplace) — FIXED (2 Nov 2026)

Reported on protocol_wizard (issue 82), which shares the construct.  HA
2026.11's Marketplace (the successor of HACS) serves dashboard resources from
`/local/community/` and rewrites existing `/hacsfiles/...` entries in place,
keeping their ID.  `async_register_card` compared the full URL with
`/hacsfiles/ha_felicity/<card>.js`, no longer found its own entry and added
another — one per card per restart (Spook: `lovelace_duplicate_resources`;
browser: "the name felicity-ems-card has already been used").  Now
(`__init__._is_card_resource`) an entry is matched on the path's end
(`/ha_felicity/<file>`, query string ignored), new entries go under
`/local/community/ha_felicity/` (resolves with or without HACS, since
`async_install_frontend_resource` copies both cards to `www/community/`),
duplicates from earlier versions are removed keeping the first, and YAML mode
writes nothing.  Both cards guard `customElements.define` and the
`customCards` push, so a double load is harmless.  Pinned by
`tests/test_lovelace_resources.py` (all 7 fail on the old code).

### 8r. The anti-conflict hold kept a grid-side house on the grid all evening — FIXED (6 Nov 2026, issue #239)

T-REX-10, 15 kWh, house wired on the **grid side** of the inverter (no loads
on its AC output), Trader-like (`both`, manual price), Power Level 2 kW, 2–3 kW
of house in the evening.  Discharging still imported >200 W, so the guard
tripped after two polls and — since 8g's fix — held discharge off for 5
minutes.  8g assumed idle self-use covers the house; on this wiring idle covers
nothing and the import grows.  Measured by the reporter: 6–17 % of 16:00–24:00
discharging on 1.3.14 (battery 100 → 84 %), ~53 % on 1.1.6 (its 60 s cooldown
toggled every ~64 s instead).  The right behaviour here is to discharge
continuously: 2 kW into a 2–3 kW house exports nothing.

Fix (`_anticonflict_idle_helped`, module constants `ANTICONFLICT_*`): after a
suppression, wait `ANTICONFLICT_SETTLE_S` (30 s), average
`ANTICONFLICT_IDLE_SAMPLES` (2) idle readings; idle **helped** when they are
below `ANTICONFLICT_IDLE_HELPED_SHARE` (0.5) × the tripping import.  Output
wiring: import ≈ 0 → hold stands (8g unchanged).  Grid-side: import level or
up → the hold ends at once, and after `ANTICONFLICT_NO_COVER_EVIDENCE` (2)
such suppressions in a row `anticonflict_idle_covers_house = False`: the
guard never suppresses again until restart (WARNING logged once).  A share,
not "any drop": the reading that trips a resumed sale is often the idle poll
before the discharge took effect, i.e. equal to the idle import.  Re-learnt
after each restart (two short idle spells).

**What `total_ac_input_power` measures on that wiring is not established** —
with the house between meter and inverter and no CT the inverter's grid port
would show export while discharging and the guard would never trip; it does
trip, so a CT is likely.  The fix judges the reading itself, whatever it is.

Pinned by the replay `test_a_house_on_the_grid_side_is_covered_by_the_discharge_all_evening`
(`FakeInverter.house_on_output=False`; 0 % discharging on the old code, now
≥ 95 % after 18:20, ≤ 3 rule episodes), the output-side
`test_a_heavy_load_while_selling_is_not_toggled_every_poll` (hold kept, guard
on) and `TestAntiConflictLearnsWhereTheHouseIs` (one misleading reading is
forgotten; mutation: evidence 1 fails 2).

### 8s. Energy counters answering 0 in some polls stuck at 0 or inflated the statistics — FIXED (6 Nov 2026, issue #214)

IVAM6048P1G1 on 1.3.15 (Elfin EW41B, 9600 8N1, 30/30 groups, 2.6 s polls):
the diagnostics dump read the load counters as day 2.6 / month 8.0 / year
81.2 kWh (raw 26 / 80 / 812; year = lifetime on a new unit), while
`last_poll` showed 0.0 for all three and `implausible_readings` counted
6-7 rejections each (lifetime total 7, PV totals 31 ≈ the polls since
start).  So these registers answer **0 in some polls** — each a separate
small read (0x11A9, 0x11E5, 0x11E6-0x11E9) zeroing on its own polls; why is
not known.  The #220 guard turned that into two failures: (a) a 0 first
reading became a period counter's baseline, and the true value was then a
2.6 kWh "jump" rejected for ever (three consistent polls never came, zeros
in between cleared the pending); (b) once the true value was the baseline, a 0
was accepted at once as the day's reset and the true value then counted again
— a Home Assistant reset per glitch, the #220 inflation through another door.
Replaying the counts through the 1.3.15 guard: no pattern with all four
counters zeroing together reproduces them; independent per-register zeros do.

Fix (`plausibility.py`, all models):
- **A starting 0 is believed after `CONFIRM_POLLS` (3) polls** — extends the
  #237 lifetime rule to day/month/year counters; when zeros came first, a
  non-zero start must also agree with itself for 3 polls (`_start`), so the
  T-REX-10 rollover glitch (one poll of the previous total between zeros) is
  never a baseline.
- **A period counter's fall must hold** (`_reset_confirmed`):
  `RESET_HOLD_IN_WINDOW_S` (60 s) when it starts near the counter's own reset
  time (`in_reset_window`: 22:00-03:00 local for day; that, on the 1st, for
  month; on 1 Jan for year — generous because the inverter's clock decides),
  `RESET_CONFIRM_S` (15 min) otherwise; a reading back at the old level ends
  it.  A real reset is published a minute late; HA's sum is the same.
- Lifetime totals: unchanged (never to 0; a new non-zero level after 3).
- **`poll_stats.implausible_last`** = `{key: {rejected, kept}}`: the next
  download shows what the inverter sent.
Local time is the process's (as the coordinator's slots), tz-aware.

Not settled: what the inverter sends when (only the counts are known); if a
counter answers 0 most of the time the guard keeps its last good value but
cannot conjure the true one.  Pinned by `test_plausibility.py` (#214 pattern
at noon and in the reset window, a start of zeros, the 15-min hold, the reset
windows; the three new pattern tests fail on the old guard) and the updated
#220 tests (rollover glitch, real reset, zero-before-total).

**Follow-up, 9 Nov 2026 — a lifetime total that answers TWO counters.**  The
next two #214 dumps (1.3.18, 20:01 and 20:03, charging and discharging) had
the day/month/year counters right and `load_total_cost_energy` publishing
**97.3 at 20:01 and 28.9 at 20:03**, with `implausible_last` showing the
other value rejected each time.  The register dump read the pair 0x11A9/0x11AA
as `0, 973` / `0, 974`, so 97.3/97.4 is what 0x11A9 answers in some stretches
and 28.8/28.9 in others — and **both count up** (0.1 kWh in the same two
minutes).  Not a reply from another read group: no 2-register group read in
that poll holds 288/289, and the length check rules out the rest.  The year
counter read 97.3/97.4 at the same moments.  **The ~97 kWh counter is the
real one**: the Felicity app (Data → All → 2026) shows *Backup Load Energy
97.5 kWh* (reporter, 9 Nov 2026; the same screen: battery charging 97.8,
battery discharging 66.7, grid input 160.6 kWh).  What the 28.9 counter is,
is not known.  For the statistics both rise identically, so what matters is
**never switching** — and the fix below settles on the higher one, which is
the right one here.  The guard
switched: a lower level that held `CONFIRM_POLLS` polls was a "re-baseline",
so every stretch of the other counter was a Home Assistant reset (+28.9) and
the climb back (+68.5) — ~97 kWh into the statistics per round trip, the #220
inflation through a third door.

Fix (`plausibility.py`, all models): `_Track.confirmed` is set when a later
reading agrees with the level (a plausible step, equal included) and cleared
on every (re-)baseline.  **A lifetime total whose level is confirmed never
falls**; an unconfirmed one (a bad first reading, or a jump nobody has agreed
with since) can still be replaced by a lower level that holds — that is the
#220 recovery, kept.  A restart re-baselines from the first reading, so a
restart during the low stretch costs one climb (the higher level is accepted
as a rise) and then it sticks.  Trade-off, stated: a lifetime counter really
cleared on the inverter is frozen at its old value until a restart (the
restart then books one reset, which is correct).  Period counters are
unchanged (their falls are resets and keep the 8s hold).  Pinned by
`test_a_lifetime_total_answering_two_counters_never_falls`,
`test_a_restart_in_the_low_stretch_converges_up_and_stays` and
`test_a_re_baselined_level_is_not_confirmed_until_a_reading_agrees`
(test_plausibility; three mutations: the fix removed, `confirmed` never set,
`confirmed` kept across a re-baseline — each fails at least one).

**Second follow-up, 14 Nov 2026 — a small dip on a day counter.**  Home
Assistant on the maintainer's T-REX-10 logged
`ac_generated_energy_inquiry_day` (0x117C, Wh) going **439 → 425** at
02:10 UTC on 11 Nov ("state class total_increasing, but its state is not
strictly increasing").  A fall to ≥ 0.9 × the previous value is not a reset in
Home Assistant's own rule — it only warns, and the climb back is counted again
— but the guard took any period-counter fall that held as the counter's reset.
Now such a fall is a **dip**: `HA_RESET_SHARE` (0.9), never published, the
last good value stands until the counter is past it again, at any hour.  A
real reset (to near nothing) is unaffected.  **Not established:** why the
register fell.  It is the inverter's AC-output counter, so it may count net
(down while the inverter charges the battery from the grid at night); if so it
is not a `total_increasing` quantity at all, and the right fix is its state
class — evidence first (its history around 03:00 that night next to the
battery power).  Pinned by `test_a_small_dip_on_a_period_counter_is_never_published`
(noon and the reset window; both fail without the rule) and
`test_a_real_reset_is_still_accepted_after_the_dip_rule`.

### 8t. A new IP address meant deleting the integration — FIXED (22 Nov 2026)

Some routers hand the Modbus gateway a new DHCP address, and the only way to
follow it was to delete the entry and add it again — losing the options, the
EMS tuning and the continuity of every entity's history.
`config_flow.async_step_reconfigure` (HA's Reconfigure menu item; HA ≥ 2025.6,
per hacs.json) changes the **link only**: host/port/slave id for TCP, or
port/slave id/line settings for serial.  The connection type, the inverter model
(a different model is a different register map) and the name stay.

- The new link is tested with the same `_async_test_*_connection` the setup
  uses and **stored only when the inverter answers**; a failure comes back on
  the form holding what was typed (`cannot_connect` / `read_error` / `unknown`).
- It writes `entry.data` through `async_update_reload_and_abort`, which
  **reloads the entry itself** — necessary, because `update_listener` reloads
  only on structural *option* changes and never sees a data change.  The
  reload closes the old hub (`hub_key` is built from host/port or the serial
  line) and opens the new one.
- An entry stored without a model is tested with `DEFAULT_INVERTER_MODEL` (as
  setup does), but that default is not written into the entry.
- The serial port list always offers the current port, even when the scan does
  not list it (a by-id path, an unplugged adapter), and accepts a typed path.

Not done: switching serial ↔ TCP (a different set of fields; delete and re-add
for now), and translations — the integration has no `strings.json` /
`translations/`, so this step shows raw field keys like every other step.
Pinned by `tests/test_reconfigure_connection.py` (the real `config_flow.py`
against a stand-in for HA's flow API; mutation-checked: saving on a failed
test, a form that forgets what was typed, a serial link tested as TCP, the
default model written into the entry).  `voluptuous` was added to
`requirements-test.txt` for it.

### 8u. The car charged all afternoon while the battery waited at Min SOC — FIXED (23 Dec 2026)

Maintainer's card, 22 Dec 23:30 (MILP, Save Money, 60 kWh at 55 %, Min SOC
35 %, 3.7 kWh of sun tomorrow): the battery "flat" from 07:00 to 21:00 and the
EV (smart) scheduled from 13:30.  Rebuilt from the screenshot's price bars.

- **The flat line is the plan working as decided**: it is Min SOC (35 %), not
  empty.  With 0.31-0.36 all day, storing night energy to stay above it costs
  €0.35-0.55 more than running the house on the grid until the 0.19-0.29
  evening.
- **The car was wrong.**  A load's "cheap" slots were those priced ≤ the
  dearest battery charge slot where the grid feeds the house, and that
  included every slot planned at Min SOC (#218).  One marginal 16:00 battery
  slot at 0.31 therefore opened 13:30-16:00 and 19:45-21:00.  Against "home battery
  first, the car after", and it assumed the inverter stops at Min SOC — with a
  lower minimum of its own the car would drain the battery.  Now only the
  battery's charge slots count (today and tomorrow, `smart` and `cheap_only`).
- **"12+12 charge" on the Tomorrow tab**: `_simResult` holds the viewed day,
  and tomorrow's count was added to it again.

Pinned by `test_a_battery_at_min_soc_does_not_open_the_day_for_the_car` (both
engines, today and tomorrow) and the scenario
`ev_min_soc_all_day_waits_for_battery`; both fail on the old rule (MILP).

### 8v. The December 2026 audit — what was fixed, what was not (27 Dec 2026)

The maintainer asked for a check of the code for bugs, security and possible
upgrades, then for every confirmed finding to be fixed.  "Confirmed" = shown
by a replay, a script or a real-HA run; each fix below has a test that fails
on the old code.  **Four choices in here are defaults taken without the
maintainer; they are marked ⚠️ and are his to overrule.**

**Control loop** (`coordinator.py`, `type_specific.py`; all pinned by the
replays in `tests/test_control_loop_audit.py`):

1. **No price → the inverter stayed in its last state.**  The whole control
   block (plan, state decision, transition, self-heal) sits behind "the price
   entity has a number and min / average / max".  When it did not, nothing
   ended a running action: in replay a 30-minute charge override ran 2.5 h at
   0.45 €/kWh (battery 65.6 % against 46.7 %).  Now `_on_price_unusable`:
   after `PRICE_OUTAGE_GRACE_S` (300 s) a charging/discharging inverter goes
   idle through `_transition_to_state("idle")`, one WARNING per outage, status
   `no_price`.  ⚠️ **Default: idle after 5 minutes** — consistent with "price
   unknown → idle" in `_determine_energy_state`; a short outage (the price
   integration reloading) changes nothing.
2. **`except ValueError` around the whole control block.**  It was meant for
   `float(price_state.state)` and swallowed every `ValueError` raised in the
   planner or the state decision, without a log line.  A slot override keyed
   `"abc"` (the service took any JSON, and it was persisted in the options)
   froze the inverter in its last state for as long as it stayed stored.
   Now: the try covers the conversion only; `_run_plan_step` catches a
   planner failure, logs the traceback (same error at most once per
   `PLANNER_ERROR_LOG_INTERVAL_S`, 10 min), clears the plan and the load
   schedule, sets status `error`, and `_determine_energy_state` returns idle
   while `_planner_error` is set; `sanitize_slot_overrides` cleans overrides
   on every assignment (the `slot_overrides` property), and
   `ems.merge_slot_overrides` skips a malformed entry.
3. **A missed read was a reading.**  `determine_max_amperage` defaulted a
   missing phase current to 0.0 A, so one poll without that register group
   made safe power put a throttled battery back to the Power Level (27.5 A on
   an 18 A limit in replay); a missed SOC read was "SOC unknown → idle", which
   switched a running charge off and on.  Now both accessors return None when
   nothing was read (safe power then does nothing at all that poll), and
   `_soc_or_last_good` uses the last SOC read for `max(SOC_HOLD_MIN_S = 60 s,
   3 polls)`.  The staleness guard still counts from the last poll that read
   a SOC.
4. **T-REX-5/6/10 Operating Mode "Backup" was written as Economic.**  The
   entity's write went through the EMS's enable→mode translation (1 and 2
   both mean Economic there).  `write_type_specific_register("operating_mode",
   v)` now writes `v`; the transition calls `apply_rule1_mode(enable_value)`
   and writes what it always wrote.  While the EMS is active the self-heal
   still returns the mode to Economic — by design.
5. **`rule1_weekday = auto` and the rule-1 window warning on T-REX-25/50 /
   IVGM** used `econ_rule_1_effective_week`, a key those maps do not have
   (theirs is `eco_effectiveweek`, ONE mask for all six rules): an ERROR
   every poll, nothing written, and the window check returned early — time
   window included.  Now the mask is READ through the model's key
   (`TypeSpecificHandler.rule1_weekday_register`), the check runs on every
   model, and ⚠️ **the mask is NOT written on those models** ("don't start
   writing a register nobody wrote"; on IVGM it is read-only on purpose and
   its bit order is unknown — a restricted mask is reported without naming
   days).  `auto` says so once per session.  **Visible consequence: T-REX-25/50
   and IVGM owners whose rule 1 window is restrictive (an IVGM-15K's factory
   window was 00:00–08:00) now get the banner the T-REX-5/10 always had.**
   Whether those inverters really ignore rule 1 outside its window is the
   same assumption `rule1_time_window = auto` already acts on there.  The
   WARNING is logged once a day per window instead of every poll.
6. **Flexible loads followed a stale plan.**  `_flex_load_scheduled` is
   written only by the auto plan; after a switch to manual price mode the
   loads kept following the last auto plan's slot numbers, every day.  Loads
   are scheduled in auto mode only: the manual schedule clears it, and a load
   schedule is dropped when its day ends without a new plan
   (`_flex_load_schedule_day`).  EV Boost is unaffected.
7. **A failed safe-power cut was recorded as applied** and started the 30 s
   settle wait with the phase still over its limit.
   `_handle_econ_rule_1_power` returned True whatever the write did; it now
   returns True / None (this model's write failed) / False (not handled), and
   the dispatcher no longer falls back to a raw write after a failed one
   (that put the unconverted WATT value into a T-REX-25/50 kW register).
8. **Read groups were split for good by a link drop in the middle of a
   poll** (a dozen short outages: 37 → 44 groups on a T-REX-10).  The run of
   silent reads on which a poll is given up is now the link's
   (`_groups_to_adapt`) unless the same groups were given up in the previous
   poll too.  A silent tail of one or two reads in a poll that completes
   still counts against the group — the 8d tests need that (the T-REX-5 ECO
   block is the last group of its map).
9. **A held override said it was running.**  A sell override at or below the
   reserve is not executed (unchanged) and the card said "Manual override:
   discharge this slot".  It now says "… discharge held — battery at the
   reserve (N %)".  ⚠️ **Default: text only** — whether an override should
   sell below the reserve is the maintainer's call.

**Not fixed — C7's deviation correction does not engage.**  The reference it
compares with (`_backend_soc_trajectory[slot]`) is replaced by every re-plan,
and a moving SOC is what triggers the re-plan: 0 of 1440 polls with 6 kW
unplanned for 4 h.  A reference kept across re-plans was built and NOT shipped:
it engaged on replays with no unplanned load at all (a sunny day whose
forecast curve differs from the sky: 38 times; a throttled charge; an
EMS-scheduled car: 112-116), and no existing test would have caught the extra
buying.  "SOC behind a plan" is not a usable trigger; it needs a measure of
consumption itself (house-load power against the profile, in self-use), i.e.
a per-model load-power accessor — a design decision.

**Scheduler** (`ems.py`, `milp.py`; `tests/test_ems.py` from
`TestMakeRoomFlagKeepsTheReshopCeiling` on, and seven new simulator
scenarios — every scenario that existed before gives byte-identical output):

1. **`discharge_to_make_room_for_negative_price` removed greedy's re-shop
   price ceiling.**  The flag keeps `_schedule_from_grid` going when nothing
   was selected for today (for its discharges); `_fill_charge_to_deficit`
   then ran with no ceiling (`max` of an empty selection) and bought today's
   dear slots — 14:00–17:00 at 0.45 on a day the selector had left to a cheap
   tomorrow.  No selection → no re-shop.  The flag changes nothing on a day
   without negative prices.  Scenario `make_room_flag_no_dear_reshop`.
2. **Reserve above Max SOC** (e.g. reserve 90 %, Max SOC 80 %): charging
   stops at Max SOC, so the deficit could never close — greedy booked the
   current slot as "charge" on every re-plan (the battery did nothing, a
   smart flexible load switched on with it).  `_charge_target_kwh` caps the
   reserve AS FAR AS THE DEFICIT USES IT (from_grid, both, tomorrow's side,
   available-info).  The reported `reserve_target_pct`, the sell floor and
   the discharge floor stay what the user set.
3. **MILP extraction kept one charge window on a two-cycle day.**  The
   discrete extraction caps today's charge at ONE battery of room, cheapest
   first.  On a small battery with a cheap night AND a cheaper midday and a
   dear morning between them, that kept the midday and dropped the night —
   at every re-plan, since a battery at its floor has the same room each
   time (replayed day: 7.88 against greedy's 7.37).  When the LP's charge for
   today exceeds one battery of room, today is now cut where the LP's own SOC
   is down at Min SOC and each stretch gets the old rule with the room at its
   start; a day that fits one battery is extracted exactly as before.
   Replayed: 5.52.  **Residual:** the final plan on that case is night slot
   2 + midday 12-14, not 2-3 + 12-13 — the spill pass moves slot 3 (it
   simulates the battery down to 0 kWh, not Min SOC).  In execution the
   running slot never moves, so both night slots do charge.
4. **`_reduce_charge_spill` was ~cubic** (every candidate move re-simulated
   the whole day: 32,257 day simulations and 1.1 s per plan on a flat tariff
   with 33 charge slots, on every re-plan).  Rewritten on partial
   simulations: 0.033 s.  ⚠️ **One rule was ADDED, so it is not purely "same
   results"**: a move must still save money once the grid the house draws at
   an empty battery is counted.  Without it the pass undid (3): it moved a
   0.05 night charge to a 0.04 midday slot ("a cent cheaper") and left the
   0.40 morning on the grid.  The old function is kept verbatim in
   `tests/old_reduce_charge_spill.py`; the rewrite equals "old + the rule" on
   2,588 fuzzed calls (0 differ) and differs from the shipped old one on 48
   of them — the rule's effect.  An early exit on "no PV spill in the
   baseline" was NOT taken: the MILP relies on this pass to move a dear slot
   into a cheap window without PV
   (`test_below_the_floor_it_charges_in_the_cheap_slots_later_today`).
5. **MILP charged in `to_grid`** with `charge_to_full_on_negative_price` on
   (the post-solve forcing ignored `allow_charge`).  Now only in modes that
   may charge, as greedy.  ⚠️ **Default taken: sell-only never charges.**
6. **One passing `OSError` switched MILP off until restart.**  Only a solver
   program that is missing or cannot be executed (`FileNotFoundError`,
   `PermissionError`, ENOENT / EACCES / ENOEXEC) marks a solver broken; any
   other OSError (out of memory, a full temp directory) is one failed solve —
   greedy for that run, `milp_status` "degraded".
7. **The free `spill` variable.**  It could discard GRID energy, which pays at
   a negative price: a full battery came out as "charge".  It is now bounded
   by the slot's PV surplus beyond the house's use.  A battery ABOVE Max SOC
   (the sun charges past the grid ceiling) keeps its energy: the SOC ceiling
   starts at the real SOC and falls with the house's own use, and nothing is
   bought until it is at Max SOC (constants, no extra binaries).  Max SOC set
   below Min SOC (the entities allow 30 % / 70 %): Min SOC wins — that model
   was genuinely infeasible.  **Bundled CBC 2.10.3 calls a feasible model
   "Infeasible" on about 1 input in 1,000** (its preprocessing; it did so
   before this change too): a CBC "Infeasible" is solved once more with
   `preprocess off`.  Fuzz: 0 fallbacks.  HiGHS was not available to check
   here; the retry is CBC-only.  Residual: a full battery can still show a
   charge slot where the charge only covers the house's draw in that slot.
8. **Trajectory below Min SOC**: a battery below Min SOC was drawn jumping to
   Min SOC in the first slot with nothing charging (today, and at the start
   of tomorrow).  It now stays at its real level until a planned charge
   raises it — the display matching "no forced charge at Min SOC".
9. **Bad input no longer raises**: a `None` in tomorrow's prices with a
   flexible load enabled (TypeError in the overlay's sort); efficiency ≤ 0
   (a damaged option — no plan, and the reason says so); a malformed slot
   override in `merge_slot_overrides`.

**Not done:** the Tomorrow tab's preview still re-decides tomorrow's slots
(`_compute_tomorrow_schedule`) instead of showing the selector's — passing
the selector's slots in changed a pinned expectation and the preview's own
overflow validation dropped them again.  Also seen, untouched: greedy plans
one fill per day on the two-window day (its deficit model); "Solar fills
battery to N %" appears as the reason with no PV at all; string-keyed
`pv_hourly_kwh` raises in `_calculate_pv_confidence`.

**Entities and cards:**

- **Time/date entities**: a register holding no valid time/date (24:00,
  0xFFFF, month 0) made `native_value` return the raw int; HA calls
  `.isoformat()` on it, which raised on every poll inside the coordinator's
  listener loop, so every entity registered after it stopped updating (shown
  on real HA 2025.6).  Now None, and a value picked in HA is always written —
  that is how the register is repaired (the old code refused that write).
  `tests/test_time_date_entities.py`.
- **Voltage range** (`number.py`): `voltage_level` / `discharge_min_voltage`
  switch range by battery class (≥ 300 V = high-voltage) and clamp the STORED
  option.  One poll of 3276.7 V turned 58/50 into 300/300 and the next normal
  poll into 60/60 — a 60 V discharge floor from then on.  The class changes
  only after `VOLTAGE_CLASS_CONFIRM_POLLS` (3) polls in a row agree; readings
  ≤ 0 or > 1000 V are not counted (the plausibility guard does not cover
  volts).  `tests/test_number_voltage_range.py`.
- **EMS card**: overrides sent to the backend are kept (`_pendingOverrides`)
  until the backend attribute equals them, 60 s pass or the call fails — a
  second range marked before the next poll used to be sent without the first.
  The Grid Mode dropdown clears its preview override after 3 s like the other
  controls (it pinned the card to the client simulation until reload).
- **Energy-flow card**: on an equal-length match the `sensor.` entity wins
  (`number.<title>_battery_capacity`, the kWh setting, ties with the SOC
  sensor on EVERY model — registry order decided what the SOC tile showed);
  an entity without a number shows "—" instead of "NaN W"; the advanced-mode
  section selector is removed (its three other sections were never rendered
  and blanked the card, the write path behind it was unreachable).
  `test_card_contract.py` now builds each model's entity list by running
  every platform's real `async_setup_entry`, so settings, buttons and
  time/date entities are part of the tie check.
- **Lit is vendored**: both cards imported `https://unpkg.com/lit?module` —
  unpinned third-party code inside the HA frontend, and no cards without
  internet.  `frontend/ha_felicity_lit.js` is lit 3.3.3 bundled with esbuild
  (its first line: version, BSD-3-Clause, the rebuild command); both cards
  import `./ha_felicity_lit.js`, which resolves under `/local/community/…`
  and `/hacsfiles/…`, with or without a query string.  ⚠️ **The file must sit
  next to the cards**: `async_install_frontend_resource` copies every `.js`
  of `frontend/`.  Checked in headless Chromium with all non-local requests
  blocked (both elements defined, no console errors, the EMS canvas painted).
  `tests/test_cards_js.py` (14 of its 16 tests need Node and skip without it;
  CI's runner has Node) and `tests/card_harness.mjs`.
- **`monetary` only on prices** (`sensor.py`): the slot counts and kWh
  figures of the price-data sensors carried it, so the frontend formatted
  "kWh" as a currency code.
- **Recorder**: `schedule_status` keeps `slot_schedule`,
  `slot_schedule_tomorrow`, `sim_params`, `soc_history`,
  `flex_load_schedule`, `flex_load_schedule_tomorrow` out of the recorder
  (`_unrecorded_attributes`; 8-13 KB rewritten at every SOC step, and above
  16 KB the recorder stores none), `energy_state` its two lists.  The cards
  read them live; their only history query is `energy_state` with
  `no_attributes` (a test pins that).  ⚠️ If a card ever reads attributes
  from history, revisit the list.  `tests/test_sensor_recorder.py`.

**Setup, services, packaging** (`__init__.py`, `config_flow.py`):

- **`write_register` is an admin service with a schema; `set_slot_overrides`
  has a schema.**  Neither had one, and any HA user could write a raw
  register.  Automations and scripts are unaffected (no user → the admin
  check passes).  **No bounds check on the value, on purpose**: the service
  is the maintainer's raw write path, and for the special-cased keys the
  map's min/max are in other units than the service takes (rule-1 power on
  T-REX-25/50: watts in, kW in the map).  Still true: on T-REX-25/50/IVGM a
  service call with key `operating_mode` or `econ_rule_1_enable` runs the
  EMS's handler (several registers), not a single write.
- **One entry per inverter**: the setup steps abort when an entry with the
  same host + port + slave id (or serial port + slave id) exists — a second
  entry was a second control loop on the same Rule 1.  The abort sits BEFORE
  the step's try (inside it, `AbortFlow` would be caught as "unknown").
- **pyserial**: imported lazily (`config_flow._list_serial_ports`) — the
  module-level import made the TCP setup, the reconfigure step and the
  options flow fail to load without it.  ⚠️ **Never list it in the
  manifest**: it is a dependency of Home Assistant itself, and hassfest
  rejects a custom integration that lists one.  The audit commit did, so the
  Validate check of PR #256 was red and stayed unseen after the merge (merge
  commits on main skip CI); removed for 1.4.1.  HA's developer blog (April 2026) asks integrations to move from
  pyserial to serialx; only pyserial-asyncio is blocked from 2026.7.
- `await client.close()` in the two connection tests (`close()` is
  synchronous in pymodbus 3.x → a TypeError swallowed at debug on every
  test); the dead `async_update_options` is removed.
- CI runs Python 3.13 (HA 2026.x needs ≥ 3.13; it was 3.12); the duplicate
  non-dot `pre-commit-config.yaml` is removed and the hook's ruff pin is the
  CI's (0.16.7).

**Confirmed or traced, deliberately NOT changed — each needs the maintainer
or evidence:**

- **PuLP 4**: `LpVariable(lowBound=…)` and `PULP_CBC_CMD` are gone in 4.x (14
  test_ems failures under 4.4.0, `tools/check_milp.py` too).  The `<4.0` pin
  stays; MILP needs a port before it can be lifted.
- **DST days**: `_current_slot_index` assumes 24 h; what the price list looks
  like on a 23/25-hour day was not verified.  **Process vs HA time zone**:
  `datetime.now()` (19 uses) is the process's zone — traced, not seen wrong.
- **T-REX-25/50 number entities** have no whole-number step while the write
  truncates, and the T-REX-50's ECO power is capped at 25 kW; **duplicate
  display names** and a kVA unit on those maps.  Frozen / unmeasured maps.
- No translations (`strings.json`); pymodbus has no upper bound (HA pins its
  own pymodbus in the same interpreter, so a bound here can only break
  loading).

### 8w. The battery stayed at 1 kW beside a charging car — FIXED (1 Jan 2027)

Maintainer's install: car and battery charging together, the charger down at
6 A, the battery at 1 kW, L2 at 10 A — and it stayed there.  Since 8n the limit
only ever returned to the FULL Power Level (10 + 7 × 1.45 A > 16.2), nothing in
between.  Now, when the Power Level does not fit, `_check_safe_power` raises to
the highest whole kW that keeps the busiest phase ≤ 90 %.  Three things keep
the see-saw of 8n away:
- the raise is sized on the HIGHEST current of `SAFE_POWER_ROOM_WINDOW_S`
  (120 s; `_highest_recent_current`), so a cycling load is not followed;
- that series restarts after a cut, a raise and a load step-down / shed
  (+30 s), whose first readings are still the old, high ones;
- `_grid_draw_still_rising`: for 30 s after the battery limit or a load went
  up, nothing else may take the room (battery, EV current raise, shed load's
  return) — the reading does not show the raise yet.  A cut is still immediate.
The return to the full Power Level stays immediate when it fits (23 Oct rule).

The way DOWN is 8x.  Pinned by
`test_the_battery_takes_the_room_left_beside_the_car`,
`test_the_raised_battery_does_not_follow_a_cycling_load` (replay, mutation-
checked; the harness gained `switched_lag_s`).

### 8x. The car gives way before the battery (1 Jan 2027, maintainer decision)

With the battery first (Oct 2026 - Jan 2027) a 16 A car beside an 8 kW charge
on 18 A ended at 13 A for the car and **1 kW** for the battery.  Maintainer:
"car steps down first … well it depends" — asked what on: an **EV Boost** (the
battery gives way first), and at 6 A the **battery is cut, the car stays on**.
- `_current_after_ev_gives_way`: on the cut (> 100 %), while charging and no
  boost, `_step_ev_down` lowers the car in one step to what its phase needs;
  the battery is cut in the SAME poll for what is still expected to be over,
  so protection is not slower than before.  The other phases count as they
  are.  The same case now: 6 A and 5 kW.
- **30 s wait after a step** (`_ev_stepped_down_ts`), for the battery cut and for
  shedding: it used to step every poll on a reading from before the last step —
  16 → 6 A in 20 s, and a charger slower than ~25 s was switched off.
- **A second step within `EV_STEP_AGAIN_S` (120 s) goes to the lowest**: the
  first reading of a charge is too low (the battery ramps), and a car that
  does not follow must not cost 30 s over the limit per small step.
- **Back up: battery first** — `_battery_waiting_for_room` keeps the EV's
  per-slot raise waiting while the battery has room to take; the raise is
  looked at again each poll until then.
- Shedding only touches loads on a phase that is over (`flexible_load_1_phase`;
  unknown = the busiest): switching off a car on L2 does nothing for L1.
Chargers without current steps and loads 2-3 cannot slow down: battery first
for those, unchanged.  The EV raise is still all-or-nothing (its planned
current or none).  Pinned by the replays next to
`test_the_car_steps_down_before_the_battery_is_cut` (mutation-checked).

### 9. `working_mode` (4353) is a STATUS register, not a settable mode — FIXED
TREX-5/10 register 4353 ("Working Mode": Power On / Standby / Bypass /
Off-grid / Fault / Line / PV Charge) is the inverter's **running-status
report** — note "Fault" in the enum, and it sits in the 4xxx telemetry block
(every settable config register is 8xxx).  It was wrongly exposed as a
writable `select`: the user picked a mode, the integration wrote the option
index to 4353, the firmware ignored it, and the next 10 s poll snapped the
entity back to the actual state — customer report: "whatever I choose, it
switches back to *Line*" (Line = running grid-tied, the normal state).  Now
`"type": "status"` → a read-only **ENUM sensor** (`HA_FelicitySensor` maps the
value to the option label; unknown values render unavailable rather than an
invalid enum state).  The *settable* mode remains **Operating Mode @ 8451**
(General / Backup / Economic) — and note that while the EMS is active, the
Economic-mode self-heal deliberately re-asserts Economic there, so manual
changes to 8451 revert BY DESIGN until the EMS is turned off.  After updating,
the old `select.*_working_mode` entity shows as orphaned ("no longer
provided") and can be removed; the new `sensor.*_working_mode` replaces it.

### 10. Flexible loads are invisible to the battery plan — MOSTLY FIXED (Oct 2026)

**Status (Oct 2026, issue #218):** problems 1-3 below are fixed — the surplus
test is per load (covers its minimum power), uses the hourly profile and the
confidence-scaled PV, and a stepped charger is set to the step the surplus
covers.  Problem 4 is resolved the other way round: a cheap slot only runs a
load where the battery is charging (until Dec 2026 also where it was planned at
its floor — 8u) — with no charge slot there is still no cheap threshold, on purpose, because in
self-use the battery would serve the load.  The scenario now asserts < 0.5 kWh
of the load's draw uncovered by sun (it schedules nothing at 16:00).  **Still
open**: the battery plan does not include the load (it no longer drains the
battery in solar or cheap runs, so the gap is mostly gone), and there is no
LIVE guard that switches a solar-only charger off when the battery or grid
feeds it — that needs a battery-power accessor whose sign and scale are
measured per model, not guessed.  The text below is the original finding.

Customer card: sunny day, 72 kWh pack at **83%**, reserve met, `0 charge /
0.0 kWh planned / "Battery reserve is met — no charging needed"` — yet a 3.7 kW
EV charger was running at **16:00 on the evening ramp (0.295 €/kWh)**, and the
owner asked why the EMS buys grid power only once the cheap window has passed.

Reproduced as `self_suff_ev_sunny_reserve_met`.  **Not yet fixed** — the
scenario and the chart were added first so any fix can be seen.  Four distinct
problems, all in the flex-load overlay:

1. **The PV-surplus test ignores the load's own power.**  `ems.py` (~2459):
   `if pv_hr > cons_per_hour: pv_surplus_set.add(slot)`.  It asks only whether
   the forecast hour beats the household average — never whether it beats the
   3.7 kW about to be switched on.  On the customer's hour 16: PV 2.08 kWh/h,
   house 2.13 kWh/h → **zero** real surplus, and the charger was switched on
   anyway.  The scenario prints the gap: *3.7 kWh of its draw NOT covered by sun
   (~1.09 at those prices)*.
2. **It compares against the FLAT daily average**, `config.consumption_est_kwh /
   24.0`, even when `consumption_hourly_kwh` exists — which the reserve and the
   trajectory both use.  So on a daytime-heavy house it sees surplus during the
   exact hours the house is busiest.
3. **It uses the RAW forecast**, not the confidence-scaled PV that
   `calculate_net_pv_surplus` uses, so a cloudy day overstates the surplus too.
4. **When the battery buys nothing, the load goes price-blind.**
   `flex_buy_threshold = max(charge_prices) if charge_prices else None`
   (ems.py ~2468) and `is_cheap = price_threshold is not None and …` (~1319).
   With zero charge slots the threshold is `None`, so `is_cheap` is False for
   **every** slot and the entire "cheap slot" half of the `smart` strategy is
   dead — the load can only ever run on the (broken) PV-surplus test.  Verified
   the converse: on a dark day where the battery *does* buy, the charger
   correctly follows it into the 0.05 €/kWh trough.  This only bites on a sunny
   day with a comfortable battery.

**And the plan doesn't know the load exists.**  The overlay is additive by
design ("loads don't affect the battery schedule"), so `soc_trajectory` is
byte-identical with and without a 3.7 kW charger.  The "reserve is met" verdict
— and the SOC line on the card — therefore omit the house's largest load.  Each
hour the charger runs costs ~3.3 kWh more than the plan assumed (4.6 pp of a
72 kWh pack); after four hours the battery lands ~18 pp below the plotted line.
The consumption-deviation correction (C7) then notices after 30 min and books
the shortfall from *the cheapest slots still available* — which after 16:00 are
the evening peak.  That is the customer's complaint, end to end.

⚠️ `test_load_scheduled_during_pv_surplus` passes throughout, because it uses a
**rectangular** 5.0 kWh/h PV plateau against a 2.0 kW boiler — surplus 4.6 kW vs
a 2 kW load, so the load always fits.  It pins *that* surplus scheduling happens,
never whether the load fits inside the surplus.  Use a real `pv_bell` shoulder
when testing this.

### 11. `price_threshold` goes stale when a plan buys nothing — OPEN (Sept 2026)

Found while diagnosing the report above; **not yet fixed**.

`result.price_threshold` is only assigned when slots are actually selected
(`ems.py` ~2060 / ~2764 / ~3215: `max(charge_prices)` or `min(sell_prices)`).
When a plan buys and sells nothing it stays `None` — and the coordinator only
overwrites on a non-`None`:

```python
# coordinator.py ~1175
if result.price_threshold is not None:
    self.price_threshold = result.price_threshold
# coordinator.py ~2569 — auto mode only seeds it ONCE
elif self.price_threshold is None:
    self.price_threshold = manual_threshold
```

So once any plan has bought, a later plan that buys nothing can neither update
nor clear the value: **the threshold sticks at the last buying plan's max charge
price until HA restarts.**  Reproduced — the same customer inputs at a lower SOC
give `charge slots=[16, 23], price_threshold=0.295`, which is exactly the
0.295 the card displayed hours later next to a schedule that bought nothing.

Consequences: the card's THRESHOLD figure and its yellow threshold line are
historical, not live; `available_slots_at_threshold` / `cheap_slots_remaining` /
`charge_likelihood` are computed against it; and in `both` mode the card's
manual slot-override intent uses it to decide charge-vs-sell.  Harmless in
`price_mode = manual`, which recomputes it every tick.

Fixing it means deciding what the threshold *means* on a day with no purchase —
probably "the cheapest remaining price", or explicitly `None` so the card can
hide the line rather than draw a stale one.

---

## Algorithm Assessment and Improvement Recommendations

### Current Strengths
1. **Solar-first design** — Grid is a last resort, not default behavior
2. **Two-day optimization** — Unified slot selection across today+tomorrow is elegant
3. **Multiple safety layers** — SOC validation, headroom cap, profitability filter, anti-conflict guard
4. **PV confidence scaling** — Handles forecast uncertainty reasonably well
5. **Reserve target concept** — Charges only what's needed, not maximum

### Stability Improvements (High Priority)

#### A. Eliminate Code Duplication
**IMPLEMENTED**: coordinator.py now delegates entirely to `ems.calculate_schedule()` via `EMSConfig` + `EMSState` dataclasses. ~340 lines of duplicated scheduling logic removed.

#### B. PV Confidence Recovery — IMPLEMENTED
Sliding window approach: `_calculate_pv_confidence()` returns `max(cumulative, recent_3h_window)` so confidence recovers when weather improves mid-day.

**EMA smoothing**: now also takes `previous_confidence` and applies an
exponential moving average (alpha=0.3) to dampen single-hour weather
oscillations.  Coordinator passes `_last_pv_confidence` on every tick.

**Forecast.solar fallback**: when the forecast service is unavailable,
`pv_fallback_today_kwh` is supplied by the coordinator (rough daylight-
extrapolation from today's actual production) so the algorithm doesn't
default to PV=0 and over-aggressively grid-charge.

#### C. Consumption Profile Awareness — IMPLEMENTED
Hourly consumption profiles from 7-day HA recorder history. `EMSState.consumption_hourly_kwh` provides per-hour averages used in `_project_soc_trajectory()`, `_validate_schedule_soc()`, and (July 2026) the overnight reserve. Coordinator records hourly breakdown at midnight. Frontend card also uses profiles.

**Data path** (`coordinator`):
1. `_resolve_consumption_entity` — picks the source: the user's
   `consumption_override_entity` if set, else an inverter load-energy sensor
   (`homeload_day_cost_energy` / `load_day_cost_energy` / …) resolved via the
   **entity registry** by the exact `unique_id` (`{entry_id}_{key}`).
2. `_query_hourly_from_history(entity, day)` — HA recorder
   `statistics_during_period` ("change" per hour, `units={"energy": "kWh"}`)
   for one LOCAL day → `_hourly_from_statistics` bins rows by local hour.
   ⚠️ **`start` is a float UTC timestamp** in the recorder API; until Oct 2026
   the code called `.hour` on it, the broad except swallowed the error, and
   EVERY install's profile was flat (issue #218 — see 8j).
3. `_record_daily_consumption` (first tick after midnight) records
   **yesterday** — from the recorder when it has ≥ `MIN_HOURS_FOR_HISTORY_DAY`
   (20) hours, else the day register spread flat — via
   `_store_consumption_day`, which keeps 7 days of `_hourly_consumption_history`
   (each entry carries `source`: `history` / `flat`) and the daily history.
   `_backfill_consumption_history` rebuilds the last 7 days from the recorder
   once after startup (retried every 5 min until the entity resolves).
   `_calculate_hourly_profile` averages only `history` days when any exist.
4. Exposed as `consumption_hourly_profile` in `sim_params`, and its source as
   `input_sources.consumption_profile` (`history` / `partial` / `flat` /
   `none`) — the card shows an amber chip for flat/partial.

**Registry-lookup fix (July 2026)**: `_resolve_consumption_entity` previously
GUESSED the entity_id as `sensor.{title}_{key}`.  HA derives the entity_id
from the slugified friendly NAME (e.g. "Homeload Day Cost Energy （0.1KWh）" →
`..._homeload_day_cost_energy_0_1kwh`), so the guess never matched → the hourly
profile silently fell back to FLAT → the profile-aware overnight reserve had no
effect (daytime-heavy / EV loads looked flat overnight again).  Now resolved
via `entity_registry.async_get_entity_id("sensor", DOMAIN, unique_id)` — exact
and rename-proof.  Best accuracy still comes from setting a
`consumption_override_entity` (a real P1/energy meter).

#### C2. SOC History Display — IMPLEMENTED
Coordinator records battery SOC at each slot boundary in `_soc_history`. Frontend draws solid line for actual past SOC, dotted line for projected future.

#### C3. Charge Execution — Trust the Schedule (deferral REMOVED June 2026)
`_determine_energy_state` executes **every** scheduled charge slot when the
current slot is flagged `charge` (and SOC < charge_max).  There is no longer
any per-slot "defer for a cheaper later slot" logic.

**Why the old deferral was removed (it could only ever harm):** the optimizer
(`select_unified_charge_slots`) is cheapest-first AND power-aware — it picks
the cheapest N slots needed to cover the deficit, where N already accounts
for the per-slot charge-rate cap (`min(safe_power, inverter_max − pv) ×
slot_h × eff`).  Two cases:

- If a cheaper LATER slot could cover the deficit, the optimizer simply
  **doesn't schedule the current slot** → `_determine_energy_state` returns
  idle naturally.  No deferral needed.
- The current slot is scheduled **only** when it is one of the cheapest-N
  slots *required*.  Then every scheduled charge slot — including the cheaper
  later ones — is needed, and the rate cap means a skipped slot **cannot be
  made up later**.

So the deferral never saved money (the optimizer already avoids expensive
slots) and only ever fired in the case where skipping was harmful.  Real
customer report: 23% SOC, 9–20 slots scheduled, price 0.042 ≪ threshold
0.161, yet the battery sat **IDLE** draining toward discharge_min because the
deferral kept "waiting for a cheaper slot" (a negative-price slot later) that
was itself already committed to the plan.  The cheapest-slot optimisation now
lives entirely in `ems.py` (the single source of truth); the coordinator just
executes the plan.

History: the deferral previously had escalating guards (SOC-floor, 1¢ gap,
proximity margin) trying to plug the stall, but the stall was structural —
the feature fought the power-aware optimiser.  Removing it is the clean fix.

#### C4. Schedule-Status Attribute Caching — IMPLEMENTED
`HA_FelicityScheduleStatusSensor` caches `extra_state_attributes` and
rebuilds only in `_handle_coordinator_update`. Avoids rebuilding the
attribute dict (with 96-slot arrays, hourly PV/consumption maps, SOC
history) on every HA state read — fixes a `helpers/entity.py:1214` slow-
update warning.

#### C7. Consumption Deviation Correction — IMPLEMENTED, BUT DOES NOT ENGAGE (Dec 2026 audit, 8v)

⚠️ **The mechanism below is in the code and its ems-side tests pass, but in the
running system it never fires**: the trajectory it compares with is replaced
by every re-plan, and a moving SOC is what triggers the re-plan.  See 8v for
what was tried and why it was not shipped.  Do not rely on it.

When an unexpected load (car charger, oven, EV) drains the battery faster
than the 7-day consumption profile predicted, the algorithm now detects the
deviation and adds compensating charge slots.  Compares the previous
schedule's predicted SOC at the current slot with the actual SOC.  If actual
is significantly below predicted (>1 kWh floor, 0.5× damped), the deviation
feeds into the deficit calculation so the next recalc plans extra charging.

**Mechanism**: `_consumption_deviation_kwh()` helper, called in both
`_schedule_from_grid` and `_schedule_both`.  For MILP, the deviation
lowers `current_kwh` so the solver sees a less-full battery.
Coordinator feeds `predicted_soc_pct` from `_backend_soc_trajectory[current_slot]`
into `EMSState`.

**Guards** (ems side): >1 kWh noise floor; 0.5× damping to avoid
over-reaction.

**Sustained-only gate + fires below reserve** (fixed July 2026): the
correction used to be gated on `current_kwh > reserve_target` on the
assumption that "below reserve, urgent recovery charges."  But urgent
recovery only fires below `discharge_min`, leaving the entire
`reserve → discharge_min` band uncovered — exactly where a sustained
unexpected load (air-conditioning, EV) drains the battery toward the
overnight floor.  A real customer at ~62% SOC (below an 80% reserve) with
high AC load saw no extra recovery.  Now:
- The `current_kwh > reserve_target` gate is **removed** — the correction
  fires across the whole band (and above reserve).
- **Persistence gate moved to the coordinator**: it sets
  `predicted_soc_pct` (which enables the correction) ONLY when the actual
  SOC has stayed significantly below the predicted trajectory for
  `DEVIATION_MIN_DURATION_S` (30 min).  "Significant" = `max(1.5 kWh,
  3% of capacity)`.  This filters transients (kettle, oven preheat, an AC
  compressor cycling on for two minutes) — only a real sustained load (AC,
  EV) triggers extra charging.
- **Stops on normalisation**: the coordinator tracks `_deviation_since_ts`
  and resets it the moment consumption returns to trend, so it stops
  handing the prediction to the algorithm and the extra charge ends on the
  next recalc.  Energy already stored stays — it never force-discharges.
- **Cost stays minimal**: the deviation only sizes the extra deficit; the
  normal cheapest-slot selection covers it, so it buys from the cheapest
  available slots, not at peak.

**Real-world scenario**: car charger at 3.7 kW drains ~7 kWh in 2 hours.
Weekly avg consumption is 6.3 kWh/d.  Without this fix, the algorithm saw
"reserve met" and did nothing.  With the fix, after the load has run long
enough to register as sustained, the deviation-induced deficit triggers
compensating charge from the cheapest available slot.

### Correctness Improvements (Medium Priority)

#### D. SOC Trajectory in Frontend — IMPLEMENTED
Backend now computes `soc_trajectory` (list of SOC% per slot) in
`ScheduleResult` via `_compute_scheduled_soc_trajectory()`. Passed to
frontend via `sim_params.backend_soc_trajectory`. The card uses this
authoritative trajectory for the today-view line chart when no overrides
are active, falling back to client-side simulation only during live slider
preview. `reserve_target_pct` and `arbitrage_price_delta` are also mirrored
in both `_simulateSchedule` and `_simulateScheduleTomorrow`.

#### D2. Negative-Price PV Headroom Protection — IMPLEMENTED
`_validate_schedule_soc` no longer fully exempts negative-price charge
slots from overflow pruning. When PV production combined with grid charging
would push SOC above capacity, negative-price slots are dropped (least
negative first, after non-negative slots). This prevents the inverter
from being forced to export PV surplus to grid at penalty rates because
it cannot disconnect PV panels. The headroom cap in
`select_unified_charge_slots` still allows all negative-price slots through;
the downstream SOC validation handles the pruning.

#### D3. Available Slots Counter Clarification — IMPLEMENTED
`available_slots_at_threshold` now counts only today's remaining slots
(not tomorrow's). Tomorrow's slots are still included in the energy
capacity calculation for charge likelihood. In `both` mode,
`cheap_slots_remaining` now counts only charge slots (not charge +
discharge combined).

#### E. Arbitrage in Both Mode — Charge Slot Selection
**Problem**: When arbitrage_price_delta triggers full charging, the algorithm uses the same "cheapest slots" logic. But for arbitrage, you specifically want cheap-buy + expensive-sell pairs.
**Fix**: When arbitrage is active, only select charge slots that are cheaper than the cheapest available sell slot minus round-trip losses. This ensures every charged kWh has a profitable destination.

#### F. Cross-Validate SOC Between Coordinator and Inverter
**Problem**: The coordinator tracks SOC from the inverter register but doesn't validate it against expected changes. If a register read fails or returns stale data, the algorithm could make wrong decisions.
**Fix**: After a charge/discharge cycle, compare expected SOC change with actual. Log a warning if they diverge by >5%. This helps catch communication issues early.

### Feature Improvements (Lower Priority)

#### G. Dynamic Overnight Reserve by Season
**Problem**: The overnight reserve calculation uses current sunset/sunrise. On equinox transitions, the reserve changes rapidly.
**Fix**: Smooth the overnight hours estimate over a 7-day average to avoid sudden jumps.

#### H. Multi-Day Optimization
**Problem**: Only looks 1 day ahead. Can't optimize for weekend patterns or weather fronts.
**Fix**: When 2-3 day forecasts are available, extend the unified slot pool. Complexity increases significantly though.

#### I. Grid Export Limit Awareness
**Problem**: Some grid connections have export limits (e.g., 5 kW max feed-in). The algorithm doesn't account for this when scheduling discharge.
**Fix**: Add a `grid_export_limit_kw` config. When discharging, cap the power to this limit and adjust slot count accordingly.

#### J. Time-of-Use Tariff Support
**Problem**: Algorithm assumes dynamic (hourly) pricing. Fixed time-of-use tariffs (peak/off-peak) aren't directly supported.
**Fix**: Allow a virtual price schedule when no Nordpool entity is configured. Map time-of-use periods to synthetic price slots.

### Priority Order
1. **A (Eliminate duplication)** — Prevents future bugs, reduces maintenance
2. **B (PV confidence recovery)** — Directly fixes over-charging on variable days
3. **C (Consumption profiles)** — Improves prediction accuracy
4. **D (Frontend alignment)** — User trust in the preview
5. **E-J** — Feature enhancements as needed

---

### Multi-Objective + Lifecycle Fixes (Implemented)

A second wave of fixes addressing pitfalls flagged in a professional EMS
review.  These extend the algorithm beyond pure cost minimisation and add
runtime safeguards.

| ID | Fix | Where |
|---|---|---|
| #1 | Cheap-slot deferral REMOVED (fought power-aware optimiser; see C3) | coordinator |
| #3 | EMA smoothing on PV confidence (alpha=0.3) | ems |
| #4 | Forecast.solar fallback (`pv_fallback_today_kwh`) | ems + coordinator |
| #5 | `block_export_on_negative_price` config | ems |
| #6 | Modbus stale-data guard (refuse to plan on stale data) | coordinator |
| #8 | Skip recalc when input hash + slot unchanged | coordinator |
| #9 | Re-validate SOC after slot-override merge | coordinator |
| #10 | Reset `yesterday_deficit` on grid_mode change | coordinator |
| #12 | `optimization_priority` (cost / longevity / self_consumption) | ems |
| #13 | SOH tracking from cycle throughput (persisted) | coordinator |
| #14 | `battery_cycle_cost_eur_kwh` in profitability filter | ems |

**Cycle counting + SOH (#13)**: coordinator's `_track_cycle_throughput`
accumulates positive/negative SOC deltas (kWh, jitter floor 0.5%).
Equivalent full cycles = min(charged, discharged) / capacity.
SOH curve: `max(0.80, 1.0 - cycles × 5e-5)` — conservative LFP.
Persisted in the consumption store so it survives restarts.  The
SOH factor multiplies nominal `battery_capacity_kwh` before the
`EMSConfig` is constructed; ems.py treats it as already-effective.

**`optimization_priority`**:
- `cost` (default): legacy behaviour, minimise grid spend.
- `longevity`: enforces a 0.05 €/kWh cycle-cost floor (regardless of
  the explicit `battery_cycle_cost_eur_kwh` setting).
- `self_consumption`: **tops off the battery from cheap slots, cost-aware.**
  After the normal survival deficit is covered, `select_unified_charge_slots`
  fills today toward max-SOC headroom — but ONLY from slots cheap enough that
  round-trip losses still pay off: charge at price `P` only when
  `P <= efficiency² × mean_remaining_price`.  This tops the battery off using
  the cheapest slots of the day and **never charges at expensive prices** (an
  EMS minimises cost above all).  On a flat or expensive day no slot clears
  the bar, so nothing extra is charged — the battery rides on the reserve the
  survival deficit secured.  PV-aware headroom still skips what solar will
  supply, and the **horizon-need cap** (Sept 2026) stops it buying what the
  battery + tomorrow's forecast already cover — "as full as possible" is
  bounded by "as full as is actually useful before tomorrow's sun refills it"
  (see "Top-Off Horizon Cap").  Also multiplies the *reserve floor* by 1.25×
  (matters in to_grid/both — keeps more stored energy from being sold).

  The MILP achieves the same automatically: its terminal value
  (`mean × efficiency`) makes the solver charge any slot priced below
  `mean × efficiency²` to store energy for later — the same round-trip bar as
  the greedy gate, so the two engines agree.  **No P90/aggressive boost** —
  pushing the terminal value higher would charge at uneconomic prices.

  Reserve floor ≠ charging ceiling: the reserve target is only an
  *overnight-survival floor*.  Daytime/evening consumption is handled by the
  **predictive SOC trajectory** (`_project_soc_trajectory`), which charges (in
  any priority) when consumption would drain SOC below the floor before
  tomorrow's sunrise.  `TestSelfConsumptionFillsBattery` (incl.
  `test_self_consumption_never_charges_expensive`) pins all of this.

**Override SOC validation (#9)** — superseded Oct 2026, see Known Issues 8e/8f:
overrides now go through `ems.merge_slot_overrides`, where they outrank the
EMS's own slots and are never pruned.

**Skip-recalc-when-unchanged (#8)**: hash of (grid_mode, SOC to 0.1%,
today's + tomorrow's prices, today's + **tomorrow's** PV forecast, PV
actual, yesterday deficit, overrides, safe power, EV strategy, engine) —
when unchanged AND we're still in the same slot, the algorithm is not
re-run.  Recomputed on slot boundaries.  Cuts CPU on the 10-second tick.

This is the mechanism that makes the EMS **event-driven rather than
timer-driven**: tomorrow's prices publishing (~13:00), a revised solar
forecast, or SOC moving because an EV started all change the hash and
force a re-plan on the very next 10 s tick.  `pv_forecast_tomorrow` was
added Sept 2026 — it became an input to *today's* plan via the top-off
horizon cap, so a weather change must re-plan today immediately.
Sustained-load detection is deliberately slower (30 min, see C7): the
hash reacts instantly to *data*, the deviation correction waits for a
*trend*.

#### C5. Number Entity Default Values — IMPLEMENTED
`HA_FelicityInternalNumber` now accepts a `default_value` parameter.
When an option key is missing from `entry.options` (new installation
or upgrade that predates the option), `native_value` returns the
default instead of `None`.  HA renders `None` as greyed-out /
unavailable — this caused `max_amperage_per_phase` (and potentially
other entities) to be unusable on fresh installs.
`_get_default_options()` in `config_flow.py` now includes all option
keys (`max_amperage_per_phase`, `safe_power_management`,
`battery_cycle_cost_eur_kwh`, `optimization_priority`,
`block_export_on_negative_price`) so new installations get them
written at setup time.  The migration block `defaults_to_set` in
`__init__.py` (runs on every `async_setup_entry`) mirrors the same
keys so *existing* installs upgrading to a newer version backfill
missing options too.

#### C6. UI Entities for Multi-Objective Knobs — IMPLEMENTED
The three knobs added in the lifecycle overhaul previously had no UI
control — they lived only in `entry.options` defaults and could not be
changed by the user.  They now have entities:
- `battery_cycle_cost_eur_kwh` → number (0-0.50 €/kWh, number.py)
- `optimization_priority` → select (cost/longevity/self_consumption, select.py)
- `block_export_on_negative_price` → select (on/off, select.py)

Because `block_export_on_negative_price` is stored as a string ("on"/"off")
by the select but consumed as a bool by `EMSConfig`, the coordinator
converts it: `str(opts.get(..., "on")).lower() not in ("off","false","0")`.
This also tolerates the legacy bool value from earlier installs.

### Consistency Audit Fixes (June 2026)

A full consistency audit (ems.py vs coordinator.py vs frontend vs config
wiring) found and fixed:

**Algorithm (ems.py)**
- PV confidence was applied **twice** in the inverter-max grid power cap
  (`inverter_max - pv_kwh * pv_confidence` where pv_kwh was already
  scaled) in `_compute_scheduled_soc_trajectory` and
  `_validate_schedule_soc` — cloudy-day trajectories overestimated grid
  charge rate.
- `block_export_on_negative_price=off` was dead — both `_schedule_to_grid`
  and `_schedule_both` re-filtered `p > 0` unconditionally.  Off now
  allows negative-price sells (in both mode negatives are still claimed
  by the charge side first — getting paid to charge beats paying to sell).
- Tomorrow's deficit in `select_unified_charge_slots` ignored
  `reserve_target_pct` and the self_consumption boost — now mirrored via
  new `reserve_target_pct`/`optimization_priority` parameters.
- `_select_discharges_for_pv_headroom` now accepts `scheduled_discharge`
  (the sell set) so both-mode make-room discharges are validated against
  the combined drain (hardware floor).
- Dead "safety swap" branch removed (clamp made it unreachable;
  no-swap is intentional and economically correct — see Two-Day section).
- Sell slot count now divides grid-side sellable by grid-side per-slot
  delivery (`energy_per_slot * efficiency`) — was underselling ~10%.
- Flex loads now get a BUY-side threshold (max charge price, or None);
  previously in to_grid mode they received the min SELL price and
  switched on most of the day.
- `_compute_tomorrow_schedule` uses real `pv_hourly_kwh_tomorrow`
  (new EMSState field, supplied by coordinator) instead of a flat
  6-18h synthetic distribution.
- `calculate_net_pv_surplus` / `calculate_available_info` now receive
  `previous_pv_confidence` so all paths use the same smoothed confidence.
- `AvailableInfo.available_total_with_tomorrow` added.

**Coordinator**
- PV-confidence EMA chain repaired: `_last_pv_confidence` stores the
  *smoothed* value (was raw — degraded the EMA to a weak 2-tap blend).
- Stale-data guard repaired: `_last_modbus_success_ts` only refreshes
  when at least one register group read succeeded AND SOC parsed
  (was unconditional — guard could never trigger).
- Override re-validation parity: uses reserve-target floor (hardware
  floor in make-room mode), passes `keep_all_negative_charges`, and the
  current tick's smoothed confidence.
- `_calculate_available_info` delegates to `ems.calculate_available_info`
  with the SOH-scaled capacity (duplicate ~120 lines removed, fixed
  missing self_consumption boost in charge_likelihood); duplicated
  `_compute_reserve_target` and dead `_select_unified_charge_slots`
  removed.
- `_calculate_yesterday_deficit` uses SOH-scaled capacity.
- EV boost raises current to max once per boost session even when the
  charger was already on; a fresh press re-raises after safe-power
  step-downs.  `_actuate_flex_loads` turns loads off (not early-return)
  when slot context is lost.
- Negative-price flag conversion tolerant of legacy bools.

**Sensor / frontend contract**
- `flex_load_schedule` attribute now keyed by slot
  (`{slot: [load indices]}`) as the card expects — cyan strips rendered
  at wrong slots before.
- `sim_params.battery_capacity_kwh` is the SOH-scaled effective capacity
  (+ new `battery_soh_factor`, `backend_reserve_target_pct`).
- Card gates "backend as source of truth" on backend data *presence*
  (an all-idle backend schedule is authoritative; was falling back to
  client sim and painting phantom bars).
- PV-only synthetic tomorrow slots no longer inflate the today-preview
  deficit; client tomorrow-deficit now subtracts `tomorrow_pv_surplus`
  (mirrors backend).
- Day-view toggle selects the clicked tab (was flip-flopping); NaN-safe
  slider state parsing.

**Config wiring**
- Options-flow entity pickers use `description={"suggested_value": ...}` and
  are merged onto the existing options with `my_options.update(user_input)` —
  **absence is NOT treated as a clear** (fixed).  The old "absent→clear" loop
  wiped every entity assignment the user didn't re-touch on ANY unrelated
  Settings save, because the HA frontend can omit an untouched suggested-value
  optional selector from the submitted form.  Real customer symptom: an update
  during which Settings was opened+saved silently cleared
  `flexible_load_1_current_entity` → `is_ev_charger` went false → the EV Boost
  button disappeared (and Nordpool/forecast assignments could vanish the same
  way).  An EXPLICIT clear still works (the frontend submits a cleared picker
  as `None`/`""`, which `.update()` applies); an untouched one is preserved.
  `__init__.async_setup_entry` also logs the load-1 EV config at startup so
  "button disappeared" reports can be diagnosed from the log directly.
- `_get_default_options` includes the negative-price + rule1 keys.
- `select.py current_option` normalizes legacy bool values.
- `number.py` nested f-string quote fixed (Python <3.12 tooling).

**Known remaining (documented, deliberate)**
- Midnight/bridge projection mixes net_pv with full consumption
  (conservative, partially offsetting errors) — needs careful rework.
- `_validate_schedule_soc` overflow bound is full capacity, not
  `charge_max_pct` (PV may legitimately charge past the grid-charge
  ceiling; modeling both bounds needs a two-limit simulation).
- Coordinator still calls two ems privates (`_validate_schedule_soc`,
  `_calculate_pv_confidence`) — coupling, not drift.

### Deferred Items (Need Separate Iteration)

These were flagged in the same review but require larger changes
or design discussion before implementation:

#### #2 MILP Optimizer — IMPLEMENTED
`milp.py` implements an LP scheduler using PuLP/CBC.  Selected via
`scheduler_engine=milp`.  Silently falls back to greedy on any
failure.  See "Optional MILP Scheduler" section above for the full
model description, settings traceability, and known behavioral
differences vs greedy.  Both engines are actively tested (13 MILP
tests + 5 MILP-vs-Greedy parity tests).

#### #7 Frontend Simulation Drift
The JS card has a simplified `_simulateSchedule` that doesn't fully
match the backend (no SOC trajectory pruning, no PV-overflow
exemption).  Slider previews show *roughly* the expected schedule
but can diverge from what the backend will produce.
**Partial mitigation**: backend is authoritative when no slider
overrides are active.  **Full fix** would either remove client-side
simulation entirely (slider preview becomes a backend round-trip,
~1s lag) or align the simulation logic exactly (significant code
duplication risk, same drift pattern as before refactor #A).
Needs UX discussion before action.

#### #11 EV / Heat Pump / Smart-Appliance Coordination — IMPLEMENTED (v1)
3 configurable flexible load slots with enable toggle, switch entity,
rated power, shed priority.  Load 1 has EV charger extras (current
stepping, phases, voltage).  Overlay scheduling into cheap/negative/
PV-surplus slots.  Safe-power priority chain: EV step-down → load
shed → battery reduction.  See "Flexible Load Control" section above.
**Future iterations**: deadline-aware EV scheduling (departure time +
target SOC), thermal mass modelling for heat pumps, co-optimization
in the solver (loads as decision variables, not just overlays).

---

## Testing

Tests are in `tests/` (**1282 tests**: 1279 pass, 3 skip — the card-contract exemptions for the two monitor-only models; 1,379 of the former total were `test_planner.py`, removed with the exact planner). `test_ems.py` (355) imports `ems.py` directly — bypassing HA dependencies — and tests the pure scheduling functions. `test_coordinator.py` and `test_select.py` load their HA-dependent modules against the stubs in `tests/conftest.py`. Install with `pip install -r requirements-test.txt`; **Home Assistant is deliberately NOT a test dependency**.

```bash
# Run all tests
python -m pytest tests/test_ems.py -v

# Run specific test class
python -m pytest tests/test_ems.py::TestSolarProtection -v
```

**Test coverage areas**:
- All three modes (from_grid, to_grid, both)
- Sunny/cloudy/negative price scenarios
- Cross-day optimization
- SOC validation
- Headroom constraints
- PV confidence
- Reserve target override
- Arbitrage price delta
- Slot granularity (24/48/96 slots)
- Inverter max power cap (per-model)
- Both-mode sell with charge energy (low PV confidence)
- Integration tests: real-world TREX-5/10/25/50 scenarios
- Tomorrow schedule computation and SOC trajectory
- No forced charge below Min SOC (both engines); the gap bought in the cheapest slots
- MILP: the house on the grid at Min SOC at the slot price, never a parked battery
- The week's price memory (greedy + MILP)
- Battery cycle cost in profitability filter
- Optimization priority (longevity, self_consumption)
- Block export on negative price
- PV confidence EMA smoothing
- PV forecast fallback
- Phantom charge prevention (tomorrow schedule, full battery)
- Flexible load scheduling (cheap, negative, PV surplus, disabled, multi-load)
- EV charger current step helpers (power calculation, nearest step)
- EV charge strategy (smart, always_on, solar_only, cheap_only)
- Sell coverage (both mode charges today to cover today's sell slots)
- MILP scheduler: cheapest charge, arbitrage, no-charge-when-full, tomorrow, fallback
- MILP vs Greedy parity: from_grid, both arbitrage, cross-day, cloudy, large battery
- Self-sufficiency reserve by sunrise: before the next sunrise, cheapest first, both engines
- Self-consumption top-off: charges above reserve, cost-gated, never charges expensive
- Schedule reason messages
- Consumption deviation correction (car charger detection, noise filter, below-reserve guard, both mode)
- Top-off horizon cap (sunny tomorrow suppresses the buy, dark tomorrow still tops off,
  survival deficit always covered, no-forecast back-compat, cost mode unaffected)
- MILP solver diagnosis (`milp_status`: active/disabled/degraded/unknown, names the
  solver, records why each probe failed, disabled engine re-probes only once)
- Model coverage (every supported model is in MODEL_REGISTRY, has a max power,
  belongs to exactly ONE control path, its control-path registers exist in its own
  map, W-vs-kW is declared, IVGM never writes undefined registers)
- IVGM register provenance (every address AND name traced to the frozen protocol
  transcript — no address may be borrowed from a TREX map)
- Power scaling per model (T-REX-50 telemetry is /100 not /10; its setpoints stay
  unverified; T-REX-25 frozen as field-proven; IVGM telemetry raw 156 = 1560 W and
  raw 80 = 809 W; IVGM **setpoints stay raw watts** — proven by a factory default
  equal to the nameplate; no cross-map equality and no within-model equality either)
- IVGM secondary scales (temperatures are signed /10, not raw; `bms_total_voltage`
  is 0.01 V while its neighbouring limit registers are 0.1 V; no display name leaks
  the protocol document's annotation)
- Rating-only variants (T-REX-6K shares the 5K map BY REFERENCE, IVGM-15K and -10K the 20K's;
  they differ only in `INVERTER_MAX_POWER_KW`, and share every model group)
- Setpoint power unit declared for every model (a model missing from
  `SETPOINT_POWER_UNIT_BY_MODEL` would silently under-command charge power)
- T-REX-5/6/10 provenance (`test_trex_documented_registers.py`): every mapped
  word in the IVGM5048/10048 document, names match it, rule rows in their rule,
  select lists cover every documented value
- Economic-mode self-heal on every controllable model (replay)
- Monitor-only model (`test_ivam_support.py` + replay): IVAM addresses, names,
  sizes and scales traced to its document; every write refused at the bottom of
  the write path; a whole replayed day with the EMS and safe power ON writes
  nothing
- Card contract (`test_card_contract.py`): every model exposes an entity NAMED
  for each key the energy-flow card resolves, of the right device_class AND unit;
  the shortest-match rule picks the intended entity (not a same-suffixed
  setpoint); combined power sensors report the unit they declare; both cards
  still disambiguate by shortest match; the EMS card reads no register sensors

### Test harness: never hand-type a copy of production code

`coordinator.py` and `select.py` import Home Assistant, so the tests stub HA and
load the module by file path.  That bootstrap lives ONCE in `tests/conftest.py`.

⚠️ **The `const` module is loaded for REAL, never stubbed.** It used to be a
hand-typed replica in each test file:

```python
_const_mod = types.ModuleType("custom_components.ha_felicity.const")
_const_mod.DOMAIN = "ha_felicity"
_const_mod.INVERTER_MODEL_TREX_TEN = "TREX-10"
```

A replica is a duplicate of production maintained by hand, so it drifts the
moment a constant is added — and it did.  `coordinator.py` grew imports for
`CONF_INVERTER_MODEL`, `DEFAULT_INVERTER_MODEL`, `INVERTER_MAX_POWER_KW` and
three more model ids; the two-name stub couldn't satisfy them; `ImportError`
killed collection of the **whole file**.  The failure mode is the dangerous
part: pytest reported a collection error but everything else still said
"passed", so **coordinator coverage silently sat at zero** — and CI ran no tests
at all, so nothing surfaced it.  `const.py` and the four `trex_*.py` register
maps are HA-free, so `conftest.load_component("const")` imports the genuine
article.  It cannot drift from itself.

**`tests/test_harness_integrity.py` guards this**: it asserts `const` is the real
module (not a MagicMock), statically scans every component module for
`from .const import ...` and fails if any name is missing, and checks each HA-free
module still loads for real.  Verified by reintroducing the old stub — all three
tests fail.  The static scan would have caught the original drift on the *first*
commit that added `CONF_INVERTER_MODEL`.

`pymodbus.client` is stubbed alongside `pymodbus`/`pymodbus.exceptions` even
though no test reaches it today — `__init__.py` and `config_flow.py` already
import from it, so any test that loads one of those (or a module later split out
of `coordinator.py`) would otherwise fail on an unstubbed import.

**The control loop is covered by the day-replay harness** (`tests/day_replay.py`,
Known Issues 8f): the real coordinator + real `TypeSpecificHandler` against a
fake inverter, asserting register writes and the resulting SOC across midnight,
restarts, overrides, manual mode and a dropped Economic mode — on T-REX-10 and
T-REX-25 — and (8g) selling, the anti-conflict guard, PV days, forecast vs
reality, negative prices — and (8h) safe power against real per-phase grid
current with a flexible load switched on/off and current-stepped — and (8i)
restarts with a load running or a boost active, and a shed charger on its own
phase — and (8j) a stepped charger following the sun.  **Still not covered**: inverter power limits, the consumption-deviation
correction, EV boost's max-current stepping, and the IVGM/T-REX-5 control paths.  Extend the harness rather than writing another stub-level test.

### Lint & CI

CI (`.github/workflows/ci.yml`) runs, in order: **ruff** (pinned `0.16.7`, rules
in `ruff.toml`), **pytest** (`tests/`), then the **EMS scenario simulator**
(`tools/ems_simulator.py --no-plot`, exit-code gated).  Pytest and the simulator
were added Sept 2026 — CI previously ran lint only, which is why a dead test file
went unnoticed.  The ruff pin is deliberate: it was unpinned, and ruff 0.16
expanded its default rule set from 59 rules to 413, turning a green build into
211 errors with no code change.

**CI is rationed (Nov 2026, maintainer: the same fix as ha_revpi_pro, where
the free Actions minutes ran out).**  Both workflows (`ci.yml`,
`validate-hacs.yml`):
- skip the push run of a **merge commit on main** (`Merge pull request …`) —
  its pull request's run already tested that tree; a direct push still runs;
- **cancel the older run** when a newer push to the same PR / branch arrives
  (`concurrency`, `cancel-in-progress`);
- have a **timeout** on every job (15 min CI, 10 min Validate);
- **`paths-ignore`** documentation: `**/*.md`, `docs/**`, `wiki/**`,
  `pictures/**`, PDFs (CI also `LICENSE.txt`; Validate also `tests/**` and
  `tools/**`).  No test reads a Markdown file today and ruff lints only .py.
  ⚠️ A file a test starts reading must come off CI's list, or a change to it
  merges untested.  `manifest.json` is deliberately NOT ignored
  (`test_milp_solver_install` reads it; hassfest checks it).
CI also caches pip, installs once, runs pytest with **`-n auto`**
(pytest-xdist, in `requirements-test.txt`: same 1279 + 3, ~2.5 min → ~40 s on
four cores), and has no setup-node step (the runner ships Node; there is no
package.json).  A docs-only PR gets no CI run — if branch protection ever
requires these checks, such a PR waits for them.

⚠️ **Run the pinned ruff, not whatever is on `PATH`.**  These containers ship a
`ruff` at `/root/.local/bin/ruff` that shadows the pin — it has been an *older*
build (0.15.8), and it disagrees in both directions: it reports E402 on
`tests/test_model_coverage.py` (deliberate mid-file imports, which 0.16.7
accepts) while missing what 0.16 added.  Either version alone will tell you the
build is broken when it is not, or green when CI will fail.  Use
`python -m ruff check .` after `pip install ruff==0.16.7`, which is what CI runs.

Also note a fresh container may have **no** test dependencies at all —
`python -m pytest` fails with "No module named pytest" until you
`pip install -r requirements-test.txt`.  That is a missing toolchain, not a
broken harness; don't go looking for a code cause.

---

## Quick Reference: Debugging a Scheduling Issue

1. Check `schedule_status` sensor attributes for `sim_params` (battery state, PV, consumption)
2. Look at `self_consumption_reserve` and calculate `reserve_target`
3. Check `pv_actual_today_kwh` vs forecast → confidence factor
4. Compare `net_pv_kwh` with actual remaining PV
5. Look at `yesterday_deficit_kwh` — may be inflating today's target
6. Check `slot_schedule` for what slots were selected and their prices
7. Enable debug logging: `custom_components.ha_felicity.ems` and `custom_components.ha_felicity.coordinator`
