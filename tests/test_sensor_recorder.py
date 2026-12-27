"""What the EMS sensors give Home Assistant's recorder, and their device class.

Two findings of the Dec 2026 audit, both in sensor.py:

1. `schedule_status` carries the whole plan as attributes — two 96-slot
   schedules, two SOC trajectories, the hourly PV and consumption maps: 8-13 KB,
   and `battery_soc_pct` in it changes with every SOC step.  The recorder
   stores the attribute set again whenever it changes, and stores NOTHING once
   it passes 16,384 bytes.  The big, fast-changing keys are now listed in
   `_unrecorded_attributes` (HA's own mechanism).  The card is unaffected: it
   reads them from the live state, and its only history query asks for
   `energy_state` with `no_attributes`.

2. Every price-data sensor was `device_class = monetary`, including the two
   slot counts and the two kWh figures; for those the frontend formats the unit
   as a currency code ("KWH 12.30").
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import re
import types

from tests.test_sensor_startup import S

_FRONTEND = (pathlib.Path(__file__).parent.parent / "custom_components" /
             "ha_felicity" / "frontend")
#: The recorder stores no attributes at all above this (recorder.db_schema).
_RECORDER_LIMIT = 16384


def _plan_coordinator(slots: int = 96) -> types.SimpleNamespace:
    """A coordinator holding a full two-day quarter-hour plan."""
    prices = [round(0.05 + 0.4 * ((i * 37) % 97) / 97, 4) for i in range(slots)]
    charge = {i: "charge" for i in range(8, 20)}
    c = types.SimpleNamespace()
    c.config_entry = types.SimpleNamespace(options={"battery_capacity_kwh": 60},
                                           title="Felicity Inverter", entry_id="e1")
    c.data = {}
    c.slot_prices_today = prices
    c.slot_prices_tomorrow = list(reversed(prices))
    c.scheduled_slots = dict(charge)
    c._tomorrow_scheduled_slots = dict(charge)
    c._flex_load_scheduled = {0: dict.fromkeys(range(8, 20), True)}
    c._flex_load_scheduled_tomorrow = {0: dict.fromkeys(range(8, 20), True)}
    c._flex_load_states = {0: True}
    c._flex_load_current_step = None
    c._build_flex_load_configs = list
    c._battery_soh_factor = 0.987
    c.schedule_status = "active"
    c.schedule_reason = "Charging to cover a 4.2 kWh shortfall"
    c.scheduler_active = "milp"
    c.milp_status = {"state": "active", "reason": None, "solver": "HiGHS",
                     "tried": ["PULP_CBC_CMD(broken: FileNotFoundError)", "HiGHS"]}
    c.cheap_slots_remaining = 12
    c.grid_energy_planned = 22.4
    c.tomorrow_precharge = 0.0
    c.tomorrow_planned_slots = 12
    c.tomorrow_planned_kwh = 21.6
    c.pv_actual_today_kwh = 12.34
    c.pv_forecast_today = 22.51
    c.pv_forecast_remaining = 9.42
    c.pv_forecast_tomorrow = 47.11
    c._yesterday_deficit = 0.0
    c.self_consumption_reserve = 19.25
    c._reserve_target_pct = 67.2
    c.battery_soc = 55.3
    c._last_net_pv = 3.21
    c._last_pv_confidence = 0.8731
    c._get_consumption_estimate = lambda: 38.5
    c.pv_hourly_kwh = {h: round(0.4 * h, 3) for h in range(6, 20)}
    c.pv_hourly_kwh_tomorrow = dict(c.pv_hourly_kwh)
    c._hourly_consumption_profile = {h: round(0.5 + 0.1 * h, 3) for h in range(24)}
    c._backend_soc_trajectory = [round(20 + 80 * i / slots, 2) for i in range(slots + 1)]
    c._backend_soc_trajectory_tomorrow = list(c._backend_soc_trajectory)
    c._inverter_max_power_kw = 10
    c.sunrise_hour = 8.71
    c.sunset_hour = 16.52
    c._soc_history = {i: round(20 + 0.5 * i, 1) for i in range(slots)}
    c.slot_overrides = {}
    c.rule1_window_warning = None
    c.ev_boost_active = False
    c.ev_boost_remaining_min = 0
    c.integration_version = "1.4.1"
    return c


def _size(attributes: dict) -> int:
    return len(json.dumps(attributes, separators=(",", ":")).encode())


def _recorded(sensor_class, attributes: dict) -> dict:
    """What the recorder keeps: the top-level keys not listed as unrecorded."""
    return {k: v for k, v in attributes.items()
            if k not in sensor_class._unrecorded_attributes}


def _schedule_status_attributes() -> dict:
    sensor = S.HA_FelicityScheduleStatusSensor(_plan_coordinator(),
                                               types.SimpleNamespace(title="Felicity Inverter",
                                                                     entry_id="e1"))
    return sensor._build_attributes()


def test_the_full_plan_is_too_big_to_store_on_every_change():
    """The premise: without the exclusion a two-day plan is most of the limit."""
    assert _size(_schedule_status_attributes()) > _RECORDER_LIMIT // 2


def test_the_recorder_gets_a_small_schedule_status():
    attributes = _schedule_status_attributes()
    recorded = _recorded(S.HA_FelicityScheduleStatusSensor, attributes)
    assert _size(recorded) < 2500, sorted(recorded)
    # No per-slot list or map is left in what is stored.
    assert not [k for k, v in recorded.items() if isinstance(v, (list, dict)) and len(v) > 24]
    # The plan's summary stays in the history.
    for kept in ("schedule_reason", "scheduler_active", "scheduled_charge_slots",
                 "grid_energy_planned_kwh", "pv_actual_today_kwh", "slot_overrides",
                 "rule1_window_warning", "milp_status", "input_sources"):
        assert kept in recorded


def test_every_unrecorded_key_is_a_real_attribute():
    """A renamed attribute would silently be recorded again (the names are
    matched as strings), and only top-level keys can be excluded."""
    attributes = _schedule_status_attributes()
    missing = S.HA_FelicityScheduleStatusSensor._unrecorded_attributes - set(attributes)
    assert not missing, f"listed as unrecorded but not an attribute: {sorted(missing)}"


def test_the_live_state_still_carries_everything_the_card_reads():
    """Unrecorded is not removed: the attributes the card draws from are all
    still on the entity."""
    attributes = _schedule_status_attributes()
    for key in ("slot_schedule", "slot_schedule_tomorrow", "sim_params", "soc_history",
                "flex_load_schedule", "flex_load_schedule_tomorrow"):
        assert attributes[key]


def test_energy_state_keeps_its_state_and_scalars_in_the_history():
    """The EMS card colours past slots from energy_state's recorded STATE, so
    nothing may switch its recording off wholesale (MATCH_ALL = "*")."""
    unrecorded = S.HA_FelicityEnergyStateSensor._unrecorded_attributes
    assert unrecorded == {"soc_history", "consumption_hourly_profile"}
    assert "*" not in unrecorded


def test_the_cards_only_history_query_needs_no_attributes():
    """If a card starts reading attributes from history, the lists above must
    be revisited — so pin what the cards ask the recorder for today."""
    queries = []
    for card in ("ha_felicity.js", "ha_felicity_ems.js"):
        src = (_FRONTEND / card).read_text(encoding="utf-8")
        queries += re.findall(r"`(history/[^`]*)`", src)
        assert "recorder/" not in src and "history/history_during_period" not in src
    assert len(queries) == 1 and "no_attributes" in queries[0], queries
    assert "filter_entity_id=${entityId}" in queries[0]


# ── device class of the price-data sensors ──────────────────────────────────

def _price_sensors() -> dict:
    """The sensors the real async_setup_entry creates, by key."""
    entry = types.SimpleNamespace(entry_id="e1", title="Felicity Inverter", data={}, options={})
    coordinator = _plan_coordinator()
    coordinator.config_entry = entry
    coordinator.register_map = {}
    coordinator.model_combined = {}
    hass = types.SimpleNamespace(data={S.DOMAIN: {entry.entry_id: coordinator}})
    created: list = []
    asyncio.run(S.async_setup_entry(hass, entry, created.extend))
    return {e._key: e for e in created if isinstance(e, S.HA_FelicityNordpoolSensor)}


def test_only_prices_are_monetary():
    sensors = _price_sensors()
    assert len(sensors) == 9
    for key in ("current_price", "min_price", "max_price", "avg_price", "price_threshold"):
        assert sensors[key]._attr_device_class == "monetary", key
        assert sensors[key]._attr_native_unit_of_measurement == "€/kWh"
    for key, unit in (("cheap_slots_remaining", "slots"), ("available_slots_at_threshold", "slots"),
                      ("grid_energy_planned", "kWh"), ("available_energy_capacity", "kWh")):
        assert sensors[key]._attr_device_class is None, key
        assert sensors[key]._attr_native_unit_of_measurement == unit      # unit unchanged


def test_names_ids_and_state_class_of_the_price_sensors_are_unchanged():
    sensors = _price_sensors()
    assert {k: (s._attr_name, s._attr_unique_id, s._attr_state_class) for k, s in sensors.items()} == {
        "current_price": ("Felicity Inverter Current Price", "e1_current_price", None),
        "min_price": ("Felicity Inverter Today Min Price", "e1_min_price", None),
        "max_price": ("Felicity Inverter Today Max Price", "e1_max_price", None),
        "avg_price": ("Felicity Inverter Today Avg Price", "e1_avg_price", None),
        "price_threshold": ("Felicity Inverter Price Threshold", "e1_price_threshold", None),
        "cheap_slots_remaining": ("Felicity Inverter Cheap Slots Remaining",
                                  "e1_cheap_slots_remaining", None),
        "grid_energy_planned": ("Felicity Inverter Grid Energy Planned",
                                "e1_grid_energy_planned", None),
        "available_slots_at_threshold": ("Felicity Inverter Available Slots",
                                         "e1_available_slots_at_threshold", None),
        "available_energy_capacity": ("Felicity Inverter Available Energy Capacity",
                                      "e1_available_energy_capacity", None),
    }
