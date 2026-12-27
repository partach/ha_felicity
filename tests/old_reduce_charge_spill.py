"""The charge-spill search as ems.py shipped it until December 2026.

Not a test (pytest does not collect it).  `ems._reduce_charge_spill` was
rewritten then, because this version re-simulated the whole day for every
candidate move (32,000 day simulations, over a second, on a flat tariff with
33 charge slots).  tests/test_ems.py::TestSpillReductionRewrite holds the
rewrite to this one, input for input.

The body is the old function, unchanged, except for the lines marked ADDED:
with ``count_house_grid=True`` a move must also lower the cost once the grid
the house draws with the battery empty is counted - the one rule the rewrite
added.  Without the flag it is the old algorithm exactly.
"""

from __future__ import annotations


def reduce_charge_spill(
    config,
    state,
    scheduled: dict[int, str],
    remaining: list[tuple[int, float]],
    current_kwh: float,
    current_slot: int,
    minutes_per_slot: float,
    pv_confidence: float,
    num_slots: int,
    count_house_grid: bool = False,
) -> dict[int, str]:
    """The search as it was before December 2026 (see the module docstring)."""
    if config.grid_mode not in ("from_grid", "both"):
        return scheduled
    if not any(a == "charge" for a in scheduled.values()):
        return scheduled

    slot_h = minutes_per_slot / 60.0
    cap = config.battery_capacity_kwh
    eff = config.efficiency if config.efficiency > 0 else 1.0
    energy_per_slot = config.safe_power_kw * slot_h
    flat_cons = config.consumption_est_kwh / num_slots if num_slots else 0.0
    price_of = {i: p for i, p in remaining}

    def measure(sched: dict[int, str]) -> tuple[float, float, float, float]:
        """Simulate: returns (grid_cost, end_soc, min_soc, house_grid_cost)."""
        soc = current_kwh
        cost = 0.0
        grid = 0.0      # ADDED: what the house draws with the battery empty
        low = soc
        for idx, price in remaining:
            hour = int((idx * minutes_per_slot) / 60)
            pv_kw = (state.pv_hourly_kwh or {}).get(hour, 0.0) * pv_confidence
            if state.consumption_hourly_kwh and hour in state.consumption_hourly_kwh:
                cons = state.consumption_hourly_kwh[hour] * slot_h
            else:
                cons = flat_cons
            soc += pv_kw * slot_h - cons
            action = sched.get(idx)
            if action == "charge":
                if config.inverter_max_power_kw > 0:
                    grid_kw = min(config.safe_power_kw,
                                  max(0.0, config.inverter_max_power_kw - pv_kw))
                else:
                    grid_kw = config.safe_power_kw
                stored = min(grid_kw * slot_h * eff, max(0.0, cap - soc))
                cost += (stored / eff) * (price or 0.0)
                soc += stored
            elif action == "discharge":
                soc -= energy_per_slot
            if soc < 0.0:                               # ADDED
                grid += -soc * (price or 0.0)           # ADDED
            soc = max(0.0, min(cap, soc))
            low = min(low, soc)
        return cost, soc, low, grid

    base_cost, base_end, base_low, base_grid = measure(scheduled)
    for _ in range(16):  # each accepted move strictly lowers cost — converges
        best = None  # (cost, end, low, src, dst)
        for src in sorted((i for i, a in scheduled.items() if a == "charge"),
                          reverse=True):
            p_src = price_of.get(src)
            if p_src is None or p_src < 0 or src <= current_slot:
                continue
            for dst, p_dst in remaining:
                if dst in scheduled or p_dst is None or p_dst < 0:
                    continue
                if p_dst > p_src + 1e-9:
                    continue
                trial = dict(scheduled)
                del trial[src]
                trial[dst] = "charge"
                c, e, lo, g = measure(trial)
                if count_house_grid and not c + g < base_cost + base_grid - 0.005:
                    continue                            # ADDED: the one new rule
                if (c < base_cost - 0.005
                        and e >= base_end - 0.01
                        and lo >= base_low - 0.01
                        and (best is None or c < best[0] - 1e-9)):
                    best = (c, e, lo, src, dst, g)
        if best is None:
            break
        base_cost, base_end, base_low, base_grid = best[0], best[1], best[2], best[5]
        del scheduled[best[3]]
        scheduled[best[4]] = "charge"
    return scheduled
