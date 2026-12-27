"""Control-loop defects found by the December 2026 audit, replayed.

Every test here runs the real coordinator and the real TypeSpecificHandler
against the fake inverter of tests/day_replay.py, and fails on the code before
the fix it names.  They are about what reaches the inverter when something
around the plan goes wrong: the price disappears, a read is missed, a write
fails, the stored overrides are malformed.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import pytest

from tests.day_replay import DayReplay, _Response, const, day, slot, type_specific
from tests.day_replay import coordinator as coordinator_mod

TREX_10 = const.INVERTER_MODEL_TREX_TEN
TREX_25 = const.INVERTER_MODEL_TREX_TWENTY_FIVE
IVGM_20 = const.INVERTER_MODEL_IVGM_TWENTY
D = date(2026, 10, 8)                       # a Thursday
NEXT = D + timedelta(days=1)
AUTO = {"grid_mode": "from_grid", "price_mode": "auto"}
EV = "switch.phoenix_charger"
EV_OPTIONS = {"flexible_load_1_enabled": "on", "flexible_load_1_name": "Phoenix charger",
              "flexible_load_1_switch_entity": EV, "flexible_load_1_power_kw": 3.7,
              "power_level": 8, "max_amperage_per_phase": 18}


# A house that needs next to nothing: the EMS's own plan buys nothing, so
# every charge in these replays is the override's.
FRUGAL = {"daily_consumption_estimate": 2.0}


def FLAT(d):
    return [round(0.30 - 0.01 * (d - D).days, 2)] * 96


def DUCK(d):
    def price(h):
        if 18 <= h < 21:
            return 0.40
        if 7 <= h < 9:
            return 0.28
        if 10 <= h < 16:
            return 0.08
        return 0.20
    return [price(i // 4) for i in range(96)]


def _replay(model=TREX_10, *, options=AUTO, soc=40.0, start=None, **kw):
    return DayReplay(model=model, start=start or day(D, 22), options=dict(options),
                     prices_for=kw.pop("prices_for", FLAT),
                     capacity_kwh=kw.pop("capacity_kwh", 20.0), soc_pct=soc, **kw)


def _charge_override(r, hour, minutes=(0, 15)):
    r.coordinator.set_slot_overrides(
        {"today": {slot(hour, m): "charge" for m in minutes}, "tomorrow": {}})


def _price_goes(r, state):
    real = r.hass._get_state

    def get(entity_id):
        if entity_id == r.hass.PRICE_ENTITY:
            return type("S", (), {"state": state, "attributes": {}})()
        return real(entity_id)
    r.hass.states.get.side_effect = get
    return lambda: setattr(r.hass.states.get, "side_effect", real)


def _warnings(caplog, text):
    return [rec for rec in caplog.records
            if rec.levelno >= logging.WARNING and text in rec.getMessage()]


# ---------------------------------------------------------------------------
# 1. The price disappears while the battery charges
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("model", [TREX_10, TREX_25])
async def test_a_charge_does_not_run_on_for_hours_when_the_price_disappears(model, caplog):
    """A 30-minute charge override; the price entity goes unavailable ten
    minutes in.  Nothing ended the charge: it ran until the battery was full
    (30 % → 62 % by 06:00 in the audit's replay) without one register write."""
    r = _replay(model, start=day(D, 1, 55), soc=30.0, capacity_kwh=60.0)
    _charge_override(r, 2)
    await r.run_until(day(D, 2, 10))
    assert r.coordinator._current_energy_state == "charging"

    _price_goes(r, "unavailable")
    with caplog.at_level(logging.WARNING):
        await r.run_until(day(D, 6))

    assert r.coordinator._current_energy_state == "idle"
    assert r.soc_at(day(D, 5, 59)) < 40.0
    grace = timedelta(seconds=coordinator_mod.PRICE_OUTAGE_GRACE_S)
    assert "charge" not in r.inverter_actions(day(D, 2, 11) + grace, day(D, 6)), r.timeline(30)
    assert len(_warnings(caplog, "No usable electricity price")) == 1      # once per outage
    assert r.coordinator.schedule_status == "no_price"


@pytest.mark.asyncio
async def test_a_short_price_outage_does_not_end_the_charge():
    """The price integration reloading: unavailable for two minutes."""
    r = _replay(start=day(D, 1, 55), soc=30.0, capacity_kwh=60.0)
    _charge_override(r, 2, minutes=(0, 15, 30, 45))
    await r.run_until(day(D, 2, 10))
    back = _price_goes(r, "unavailable")
    await r.run_until(day(D, 2, 12))
    back()
    await r.run_until(day(D, 2, 40))
    assert r.rule_driven(day(D, 2, 1), day(D, 2, 40)), r.timeline(5)
    assert r.coordinator._price_unavailable_since is None


@pytest.mark.asyncio
async def test_the_charge_returns_when_the_price_does():
    r = _replay(start=day(D, 1, 55), soc=30.0, capacity_kwh=60.0)
    _charge_override(r, 2, minutes=(0, 15, 30, 45))
    await r.run_until(day(D, 2, 5))
    back = _price_goes(r, "unknown")
    await r.run_until(day(D, 2, 20))
    assert r.coordinator._current_energy_state == "idle"
    assert r.coordinator.schedule_status == "no_price"
    back()
    await r.run_until(day(D, 2, 25))
    assert r.coordinator._current_energy_state == "charging"
    assert r.coordinator.schedule_status == "active"          # not left at "no price"


# ---------------------------------------------------------------------------
# 2. Malformed overrides and a failing planner
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("price_mode", ["manual", "auto"])
async def test_a_malformed_override_cannot_freeze_the_inverter(price_mode, caplog):
    """An override key like "02:15" (a hand-made service call) raised
    ValueError in the plan step on every poll; a try that spanned the whole
    control block swallowed it without a log line, and the charge that was
    running never ended."""
    r = _replay(options={"grid_mode": "from_grid", "price_mode": price_mode, **FRUGAL},
                start=day(D, 1, 55), soc=60.0, capacity_kwh=60.0, load_kw=lambda _t: 0.08)
    _charge_override(r, 2)
    await r.run_until(day(D, 2, 10))
    assert r.coordinator._current_energy_state == "charging"

    with caplog.at_level(logging.WARNING):
        r.coordinator.set_slot_overrides(
            {"today": {"02:15": "charge", slot(2, 15): "charge"}, "tomorrow": {}})
    assert len(_warnings(caplog, "Slot overrides: ignored")) == 1
    assert r.coordinator.slot_overrides["today"] == {slot(2, 15): "charge"}

    await r.run_until(day(D, 5))
    assert r.coordinator._current_energy_state == "idle"
    assert "charge" not in r.inverter_actions(day(D, 2, 31), day(D, 5)), r.timeline(30)


@pytest.mark.parametrize(("raw", "kept"), [
    ({"today": {"5": "charge", "6": "discharge"}, "tomorrow": {}}, {"5": "charge", "6": "discharge"}),
    ({"today": {" 7 ": "charge", 8: "charge"}}, {"7": "charge", "8": "charge"}),
    ({"today": {"12.5": "charge", "abc": "charge", "-3": "charge", "02:15": "charge"}}, {}),
    ({"today": {"5": ["charge"], "6": "sell", "7": None, "8": "Charge"}}, {}),
    ({"today": ["5", "6"]}, {}),
    ("{'today': {}}", {}),
    ([1, 2], {}),
    (None, {}),
])
def test_only_slot_numbers_with_charge_or_discharge_are_kept(raw, kept):
    clean, _dropped = coordinator_mod.sanitize_slot_overrides(raw)
    assert clean.get("today", {}) == kept
    for slots in (clean.get("today", {}), clean.get("tomorrow", {})):
        assert all(isinstance(k, str) and str(int(k)) == k for k in slots)


@pytest.mark.asyncio
async def test_stored_overrides_are_cleaned_when_the_integration_starts(caplog):
    """What an older version (or anything else) left in entry.options."""
    with caplog.at_level(logging.WARNING):
        r = _replay(options={**AUTO, "slot_overrides": {
            "today": {"02:15": "charge", "9": "charge"}, "tomorrow": "nonsense",
            "date": D.isoformat()}}, start=day(D, 1))
    assert r.coordinator.slot_overrides == {
        "today": {"9": "charge"}, "tomorrow": {}, "date": D.isoformat()}
    assert _warnings(caplog, "Slot overrides: ignored")
    await r.run_until(day(D, 1, 5))                    # and the loop runs
    assert r.coordinator.schedule_status != "error"


@pytest.mark.asyncio
@pytest.mark.parametrize("price_mode", ["auto", "manual"])
async def test_a_planner_failure_is_reported_and_the_inverter_goes_idle(price_mode, caplog):
    """Any exception in the plan step: logged with its traceback (not every
    poll), the plan cleared, the status says so, the inverter idle — and the
    rest of the poll still runs."""
    r = _replay(options={"grid_mode": "from_grid", "price_mode": price_mode, **EV_OPTIONS,
                         "max_amperage_per_phase": 63},
                start=day(D, 1, 55), soc=30.0, capacity_kwh=60.0, switched_loads={EV: 3.7})
    _charge_override(r, 2, minutes=(0, 15, 30, 45))
    await r.run_until(day(D, 2, 10))
    c = r.coordinator
    assert c._current_energy_state == "charging"

    def boom(*_a, **_k):
        raise ValueError("invalid literal for int() with base 10: 'x'")
    target = "_calculate_schedule" if price_mode == "auto" else "_build_manual_schedule"
    real = getattr(c, target)
    setattr(c, target, boom)
    with caplog.at_level(logging.ERROR):
        await r.run_until(day(D, 2, 20), step_s=10)

    assert c._current_energy_state == "idle"
    assert "charge" not in r.inverter_actions(day(D, 2, 11), day(D, 2, 20)), r.timeline(2)
    assert c.schedule_status == "error"
    assert c.schedule_reason == "Planner error: ValueError — inverter idle; see the log"
    assert c.scheduled_slots == {} and c._flex_load_scheduled == {}
    logged = [rec for rec in caplog.records if "EMS planner failed" in rec.getMessage()]
    assert len(logged) == 1 and logged[0].exc_info      # one traceback in 60 polls

    setattr(c, target, real)                            # the planner works again
    await r.run_until(day(D, 2, 25), step_s=10)
    assert c._current_energy_state == "charging"
    assert c.schedule_status != "error"


# ---------------------------------------------------------------------------
# 3. One missed read
# ---------------------------------------------------------------------------

def _miss_reads_of(r, key):
    """Reads covering `key` get no reply until the returned function is called."""
    missed = r.inverter.register_map[key]["address"]
    real = r.inverter.read_holding_registers

    async def read(address, count, device_id=1):
        if address <= missed < address + count:
            raise OSError("No response received after 3 retries")
        return await real(address, count, device_id)
    r.inverter.read_holding_registers = read
    return lambda: setattr(r.inverter, "read_holding_registers", real)


def _throttled_charge(model):
    r = _replay(model, options={**AUTO, "power_level": 8, "max_amperage_per_phase": 18},
                soc=40.0, start=day(D, 11, 55), prices_for=DUCK, load_kw=lambda _t: 2.0,
                l1_load_kw=lambda _t: 3.0, capacity_kwh=60.0)
    _charge_override(r, 12, minutes=(0, 15, 30, 45))
    return r


@pytest.mark.asyncio
@pytest.mark.parametrize(("model", "current_key"), [
    (TREX_10, "ac_input_current"), (TREX_25, "phase_a_ct_current")])
async def test_a_missed_read_of_the_grid_current_changes_nothing(model, current_key):
    """Safe power has cut the charge to keep a phase under 18 A.  One poll
    misses the read holding the grid currents; they read as 0.0 A, the cut
    was "no longer needed" and the full 8 kW went back on (27.5 A).  On the
    T-REX-10 the same read holds the SOC: unknown, so the charge was switched
    off as well."""
    r = _throttled_charge(model)
    await r.run_until(day(D, 12, 10), step_s=10)
    c = r.coordinator
    assert c._current_energy_state == "charging"
    throttled = c.safe_max_power
    assert throttled < 8
    amps_before = c._last_max_grid_current

    writes = len(r.inverter.writes)
    restore = _miss_reads_of(r, current_key)
    await r.tick()
    restore()

    assert [(w.key, w.values) for w in r.inverter.writes[writes:]] == []
    assert c.safe_max_power == throttled
    assert c._current_energy_state == "charging"
    assert c._last_max_grid_current == amps_before       # not 0.0
    await r.run_until(day(D, 12, 20), step_s=10)
    assert max(t.max_amps for t in r.ticks if t.at >= day(D, 12, 10)) <= 18.5


@pytest.mark.asyncio
async def test_a_soc_that_stays_unread_becomes_unknown_and_idle():
    """The last SOC is used only while it is fresh."""
    r = _throttled_charge(TREX_10)
    await r.run_until(day(D, 12, 10), step_s=10)
    c = r.coordinator
    restore = _miss_reads_of(r, "battery_capacity")
    hold = max(getattr(coordinator_mod, "SOC_HOLD_MIN_S", 60),
               3 * c.update_interval.total_seconds())
    await r.run_until(day(D, 12, 10) + timedelta(seconds=hold - 15), step_s=10)
    assert c._current_energy_state == "charging"
    await r.run_until(day(D, 12, 10) + timedelta(seconds=hold + 30), step_s=10)
    assert c._current_energy_state == "idle"
    restore()
    await r.run_until(day(D, 12, 14), step_s=10)
    assert c._current_energy_state == "charging"


@pytest.mark.parametrize("model", sorted(const.MODEL_REGISTRY))
def test_no_grid_current_read_is_none_not_zero(model):
    handler = type_specific.TypeSpecificHandler(
        client=None, slave_id=1, inverter_model=model,
        register_map=const.MODEL_REGISTRY[model]["registers"])
    assert handler.determine_max_amperage({}) is None
    assert handler.determine_phase_currents({}) is None
    keys = handler._phase_current_keys()
    assert handler.determine_max_amperage({keys[0]: -4.0}) == 4.0
    assert handler.determine_phase_currents({keys[0]: -4.0})[0] == 4.0


# ---------------------------------------------------------------------------
# 4. The Operating Mode entity writes what was chosen
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("chosen", [0, 1, 2, 3])
async def test_the_operating_mode_entity_writes_the_mode_that_was_chosen(chosen):
    """General / Backup / Economic / Oil engine = 0 / 1 / 2 / 3.  The write
    went through the EMS's idle/charge/discharge translation: "Backup mode"
    (1) was written as Economic (2)."""
    r = _replay(options={"grid_mode": "off"})
    handler = r.coordinator.TypeSpecificHandler
    assert await handler.write_type_specific_register("operating_mode", chosen) is True
    assert r.inverter.get("operating_mode") == chosen
    assert [w.key for w in r.inverter.writes] == ["operating_mode"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("state", "mode"), [("charging", 2), ("discharging", 2), ("idle", 0)])
async def test_the_transition_still_writes_what_it_wrote(state, mode):
    r = _replay(options=dict(AUTO))
    c = r.coordinator
    c._current_energy_state = "charging" if state == "idle" else "idle"
    assert await c._transition_to_state(state) is True
    assert r.inverter.get("operating_mode") == mode
    assert r.inverter.get("econ_rule_1_enable") == {"idle": 0, "charging": 1, "discharging": 2}[state]


# ---------------------------------------------------------------------------
# 6. The weekday mask on T-REX-25/50 and the IVGM
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("model", [TREX_25, IVGM_20])
async def test_weekday_auto_never_writes_the_shared_mask(model, caplog):
    """`eco_effectiveweek` is one mask for all six rules and the EMS has never
    written it.  "auto" tried to write a key these maps do not have: an ERROR
    on every poll.  Now: nothing written, said once."""
    r = _replay(model, options={**AUTO, "rule1_weekday": "auto"}, start=day(D, 12))
    r.inverter.set("eco_effectiveweek", 0x01)
    with caplog.at_level(logging.WARNING):
        await r.run_until(day(D, 12, 5), step_s=10)
    assert not [rec for rec in caplog.records if "unknown register key" in rec.getMessage()]
    assert len(_warnings(caplog, "Rule 1 weekday 'auto' does nothing")) == 1
    assert r.inverter.get("eco_effectiveweek") == 0x01
    assert not [w for w in r.inverter.writes if "week" in str(w.key)]


@pytest.mark.asyncio
async def test_weekday_auto_still_writes_the_rule_1_mask_where_there_is_one():
    r = _replay(TREX_10, options={**AUTO, "rule1_weekday": "auto"}, start=day(D, 12))
    r.inverter.set("econ_rule_1_effective_week", 0x01)
    await r.run_until(day(D, 12, 2), step_s=10)
    assert r.inverter.get("econ_rule_1_effective_week") == 0x7F


async def _window_warning(model, *, mask=None, window=None):
    r = _replay(model, start=day(D, 1), soc=90.0)
    if window:
        r.inverter.set("econ_rule_1_start_time", window[0] << 8)
        r.inverter.set("econ_rule_1_stop_time", window[1] << 8)
    if mask is not None:
        key = "econ_rule_1_effective_week"
        if key not in r.inverter.register_map:
            key = "eco_effectiveweek"                   # T-REX-25/50, IVGM
        r.inverter.set(key, mask)
    _charge_override(r, 2, minutes=(0, 15, 30, 45))
    await r.run_until(day(D, 2, 30))
    return r.coordinator.rule1_window_warning


@pytest.mark.asyncio
@pytest.mark.parametrize("model", [TREX_10, TREX_25, IVGM_20])
async def test_a_restrictive_rule_1_window_is_reported_on_every_model(model):
    """The check read the T-REX-5/10 key for the mask; on the others it was
    None and the whole check — the time window too — never ran."""
    assert await _window_warning(model) is None                       # all day, all days
    warning = await _window_warning(model, window=(10, 11))
    assert warning and warning["time_violation"] and not warning["weekday_violation"]
    assert warning["rule1_start_time"] == "10:00"


@pytest.mark.asyncio
@pytest.mark.parametrize("model", [TREX_10, TREX_25])
async def test_the_weekday_mask_names_its_days_where_the_map_defines_them(model):
    thursday = 1 << 4                                   # bit 0 = Sunday
    assert await _window_warning(model, mask=thursday) is None        # D is a Thursday
    warning = await _window_warning(model, mask=0x01)
    assert warning["weekday_violation"] and warning["rule1_effective_days"] == ["Sunday"]


@pytest.mark.asyncio
async def test_an_unknown_bit_order_says_restricted_and_names_no_day():
    """IVGM: only 127 = every day has been seen, so the bit order is unknown."""
    warning = await _window_warning(IVGM_20, mask=1 << 4)
    assert warning["weekday_violation"] and not warning["weekday_bit_order_known"]
    assert not any(d in " ".join(warning["rule1_effective_days"])
                   for d in ("Sunday", "Monday", "Thursday", "Saturday"))
    assert "restricted" in warning["rule1_effective_days"][0]


# ---------------------------------------------------------------------------
# 7. Flexible loads and a plan that is no longer made
# ---------------------------------------------------------------------------

def _record_switching(r):
    calls = []
    real = r.hass._service_call

    async def record(domain, service, data=None, **kw):
        calls.append((r.clock.now, service, (data or {}).get("entity_id")))
        await real(domain, service, data, **kw)
    r.hass.services.async_call = record
    return calls


@pytest.mark.asyncio
async def test_manual_mode_does_not_run_loads_on_the_last_auto_plan():
    """Auto planned the charger into the cheap midday.  After a switch to
    manual price mode (where loads are not scheduled) that plan stayed, and
    the charger was switched on at its slot numbers every following day."""
    opts = {**AUTO, **EV_OPTIONS, "max_amperage_per_phase": 63, "price_threshold_level": 1}
    r = _replay(options=opts, soc=30.0, start=day(D, 9), prices_for=DUCK, capacity_kwh=60.0,
                switched_loads={EV: 3.7})
    await r.run_until(day(D, 9, 30))
    assert r.coordinator._flex_load_scheduled.get(0)          # auto did plan it

    r.set_option("price_mode", "manual")
    r.set_option("grid_mode", "to_grid")
    calls = _record_switching(r)
    await r.run_until(day(NEXT, 23))
    assert [t for t, service, entity in calls if service == "turn_on" and entity == EV] == []
    assert r.coordinator._flex_load_scheduled == {}


@pytest.mark.asyncio
async def test_a_load_schedule_is_not_replayed_on_the_next_day():
    """No plan is made (the price is gone) — yesterday's slot numbers must
    not switch the charger on today."""
    opts = {**AUTO, **EV_OPTIONS, "max_amperage_per_phase": 63}
    r = _replay(options=opts, soc=30.0, start=day(D, 20), prices_for=DUCK, capacity_kwh=60.0,
                switched_loads={EV: 3.7})
    await r.run_until(day(D, 20, 10))
    c = r.coordinator
    c._flex_load_scheduled = {0: {slot_idx: 3.7 for slot_idx in range(40, 60)}}   # 10:00-15:00
    c._flex_load_schedule_day = D
    _price_goes(r, "unavailable")
    calls = _record_switching(r)
    await r.run_until(day(NEXT, 16))
    assert [t for t, service, entity in calls if service == "turn_on" and entity == EV] == []


@pytest.mark.asyncio
async def test_ev_boost_still_works_in_manual_mode():
    opts = {"grid_mode": "from_grid", "price_mode": "manual", **EV_OPTIONS,
            "max_amperage_per_phase": 63, "price_threshold_level": 1,
            "flexible_load_1_current_entity": "number.phoenix_current"}
    r = _replay(options=opts, soc=60.0, start=day(D, 17), prices_for=DUCK, capacity_kwh=60.0,
                switched_loads={EV: 3.7}, current_entities={"number.phoenix_current": (EV, 1, 230)})
    await r.run_until(day(D, 17, 5))
    calls = _record_switching(r)
    r.coordinator.ev_boost_add_hour()
    await r.run_until(day(D, 17, 30))
    assert [s for _t, s, entity in calls if entity == EV] == ["turn_on"]
    assert r.coordinator._flex_load_states.get(0) is True


# ---------------------------------------------------------------------------
# 9. A power cut whose write failed
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("model", [TREX_10, TREX_25])
async def test_a_failed_power_cut_is_retried_on_the_next_poll(model, caplog):
    """A failed write returns False, it does not raise — and the rule-power
    handler returned True whatever happened.  The cut was recorded as applied
    and the 30 s settle wait began with the phase still over its limit
    (4 polls over 18 A instead of 2)."""
    r = _throttled_charge(model)
    power = r.inverter.register_map["econ_rule_1_power"]["address"]
    real = r.inverter.write_registers
    full, failed, raw = [], [], []

    async def fail_first_cut(address, values, device_id=1):
        if address == power and r.clock.now >= day(D, 12):
            raw.append(values[0])
            if not full:
                full.append(values[0])                  # the transition's 8 kW
            elif values[0] < full[0] and not failed:
                failed.append(r.clock.now)
                return _Response(error=True)
        return await real(address, values, device_id)
    r.inverter.write_registers = fail_first_cut
    with caplog.at_level(logging.WARNING):
        await r.run_until(day(D, 12, 3), step_s=10)

    assert len(failed) == 1
    over = [t for t in r.ticks if t.at >= day(D, 12) and t.max_amps > 18]
    assert len(over) <= 2, [(t.at.strftime("%H:%M:%S"), t.max_amps) for t in over]
    assert r.coordinator.safe_max_power < 8
    # Never the unconverted value after a failure (watts into a kW register).
    assert max(raw) == full[0]
    assert _warnings(caplog, "writing the")


# ---------------------------------------------------------------------------
# 10. A link that drops in the middle of a poll
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("model", [TREX_10, TREX_25])
async def test_a_link_that_drops_mid_poll_does_not_split_the_read_groups(model):
    """A dozen short outages (a gateway rebooting), each beginning part-way
    through a poll.  Every group in the silent tail was split on that single
    miss, for good: 37 → 44 groups on a T-REX-10, each extra request costing
    poll time at 2400 baud."""
    r = _replay(model, options={"grid_mode": "off"}, start=day(D, 12))
    c = r.coordinator
    await r.run_until(day(D, 12, 1), step_s=10)
    before = [(g["start"], g["count"]) for g in c._address_groups]
    real = r.inverter.read_holding_registers
    link = {"reads": 0, "dies_after": None}

    async def read(address, count, device_id=1):
        link["reads"] += 1
        if link["dies_after"] is not None and link["reads"] > link["dies_after"]:
            raise OSError("No response received after 3 retries")
        return await real(address, count, device_id)
    r.inverter.read_holding_registers = read

    for outage in range(12):
        link["reads"], link["dies_after"] = 0, 1 + outage % (len(before) - 3)
        await r.tick()
        link["dies_after"] = None
        for _ in range(3):
            r.clock.now += timedelta(seconds=10)
            link["reads"] = 0
            await r.tick()
        r.clock.now += timedelta(seconds=10)

    assert [(g["start"], g["count"]) for g in c._address_groups] == before
    assert c.dead_register_keys == set()


# ---------------------------------------------------------------------------
# 11. An override that is held back says so
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_sell_override_held_at_the_reserve_says_so():
    """The battery is at the reserve, so the sell override does not run —
    and the card said "Manual override: discharge this slot" over an idle
    inverter."""
    r = _replay(options={"grid_mode": "both", "price_mode": "auto",
                         "daily_consumption_estimate": 30},
                soc=50.0, start=day(D, 17, 55), prices_for=DUCK, load_kw=lambda _t: 0.3)
    r.coordinator.set_slot_overrides(
        {"today": {slot(18, m): "discharge" for m in (0, 15, 30, 45)}, "tomorrow": {}})
    await r.run_until(day(D, 18, 30))
    c = r.coordinator
    assert c._reserve_target_pct > 50.0                       # the premise
    assert "discharge" not in r.inverter_actions(day(D, 18, 1), day(D, 18, 30))
    assert c.schedule_reason.startswith("Manual override: discharge held — battery at the reserve (")


@pytest.mark.asyncio
async def test_an_override_that_runs_keeps_its_reason():
    r = _replay(options={"grid_mode": "both", "price_mode": "auto"}, soc=95.0,
                start=day(D, 17, 55), prices_for=DUCK, load_kw=lambda _t: 0.3)
    r.coordinator.set_slot_overrides(
        {"today": {slot(18, m): "discharge" for m in (0, 15, 30, 45)}, "tomorrow": {}})
    await r.run_until(day(D, 18, 20))
    assert "discharge" in r.inverter_actions(day(D, 18, 1), day(D, 18, 20))
    assert r.coordinator.schedule_reason == "Manual override: discharge this slot"


@pytest.mark.asyncio
async def test_a_charge_override_on_a_full_battery_says_so():
    r = _replay(options={"grid_mode": "from_grid", "price_mode": "manual",
                         "price_threshold_level": 1},
                soc=100.0, start=day(D, 17, 55), prices_for=DUCK, load_kw=lambda _t: 0.0)
    _charge_override(r, 18)
    await r.run_until(day(D, 18, 5))
    assert r.coordinator._current_energy_state == "idle"
    assert r.coordinator.schedule_reason == "Manual override: charge held — battery at max SOC (100 %)"


@pytest.mark.asyncio
async def test_a_rule_1_window_conflict_is_logged_once_not_every_poll(caplog):
    """The check runs every poll and logged its WARNING every poll — thousands
    of lines a day for as long as the window stayed restrictive.  The card
    keeps the banner; the log says it once a day per window."""
    with caplog.at_level(logging.WARNING):
        warning = await _window_warning(TREX_10, window=(10, 11))
    assert warning
    lines = [r for r in caplog.records if "Rule 1 window mismatch" in r.getMessage()]
    assert len(lines) == 1, len(lines)
