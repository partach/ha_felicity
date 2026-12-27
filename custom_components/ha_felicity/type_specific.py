import logging
from typing import Any

from .const import (
    ECO_TIMEOFUSE_MODELS,
    IVGM_MODELS,
    IVGM_UNSUPPORTED_WRITES,
    MONITOR_ONLY_MODELS,
    OPERATING_MODE_MODELS,
    SETPOINT_WATT_MODELS,
    TREX_TELEMETRY_MODELS,
    WATT_POWER_MODELS,
)

_LOGGER = logging.getLogger(__name__)

class TypeSpecificHandler:
    def __init__(
        self, 
        client: Any, 
        slave_id: int, 
        inverter_model: str,
        register_map: dict,
    ):
        self._inverter_model = inverter_model
        self.client = client
        self.slave_id = slave_id
        self.register_map = register_map
        self.peak_shaving_enabled = False
        self._monitor_only_refusal_logged = False

    @property
    def monitor_only(self) -> bool:
        """True for a model the integration may read but must never write."""
        return self._inverter_model in MONITOR_ONLY_MODELS

    async def _write_if_defined(self, key: str, value: int) -> bool:
        """Write a register, unless this model's protocol doesn't define it.

        The TREX-25/50 control path writes `econ_rule_N_sell_enable` and
        `zero_export_mode_selection`.  The IVGM protocol document defines
        NEITHER — and these are not harmless no-ops: 0x21FF-0x2204 fall inside
        the IVGM's grid UNDER-FREQUENCY protection block, so blindly writing a
        0/1 there could alter a grid-protection threshold on live hardware.

        Returns True when skipped: "this model has no such register" is not a
        failure, and must not abort an otherwise-valid state transition.
        """
        if self._inverter_model in IVGM_MODELS and key in IVGM_UNSUPPORTED_WRITES:
            _LOGGER.debug(
                "Skipping %s on %s — not defined in the IVGM protocol; "
                "that address is a grid-protection parameter on this family",
                key, self._inverter_model,
            )
            return True
        return await self.async_write_register(key, value)

    def determine_battery_voltage(self, data: dict) -> int | float | None:
        """
        Determine the representative battery voltage.
        - For TREX-5/10: uses battery_voltage
        - For TREX-50: prefers bat1_voltage if valid, falls back to bat2_voltage
        - Considers voltage <= 0 or None as invalid/missing
        """
        MIN_VALID_VOLTAGE = 10.0  # Arbitrary but safe threshold (e.g. <10V is unrealistic for a battery pack)
    
        if self._inverter_model in TREX_TELEMETRY_MODELS:
            voltage = data.get("battery_voltage")
            if voltage is not None and voltage > MIN_VALID_VOLTAGE:
                return voltage
            _LOGGER.debug("battery_voltage missing or invalid (≤%.1fV) on 5/10K model", MIN_VALID_VOLTAGE)
            return None
    
        elif self._inverter_model in ECO_TIMEOFUSE_MODELS or self.monitor_only:
            bat1 = data.get("bat1_voltage")
            bat2 = data.get("bat2_voltage")
    
            # Prefer bat1 if valid
            if bat1 is not None and bat1 > MIN_VALID_VOLTAGE:
                return bat1
    
            # Fall back to bat2 if valid
            if bat2 is not None and bat2 > MIN_VALID_VOLTAGE:
                _LOGGER.debug("Using bat2_voltage as fallback (bat1 invalid or missing)")
                return bat2
    
            _LOGGER.debug("No valid battery voltage available (bat1=%s, bat2=%s)", bat1, bat2)
            return None
    
        else:
            _LOGGER.debug("Unknown inverter model %s – cannot determine battery voltage", self._inverter_model)
            return None
    
    def determine_rule_power(self, data: dict) -> int | None:
        power = data.get("econ_rule_1_power")
        if power is not None:
            # SETPOINT unit, not control path and NOT the telemetry unit: the
            # IVGM shares the ECO register layout with TREX-25/50, yet reports
            # this register in W like a TREX-10 — while its *telemetry* power is
            # 0.01 kW.  That is why this asks SETPOINT_WATT_MODELS and
            # determine_grid_power asks WATT_POWER_MODELS.
            if self._inverter_model in SETPOINT_WATT_MODELS:
                return round(power / 1000)   # register is Watts -> report kW
            elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
                return round(power)          # register is already kW
        _LOGGER.debug("econ_rule_1_power not found / is None")
        return None

    def determine_operational_mode(self, data: dict) -> str | None:
        """
          for trex-10   0: General mode (self-generation and self-use, priority to load power supply)
                        1: Backup mode (grid-connected battery does not discharge, PV is charged first)
                        2: Economic mode (time-of-use electricity price/scheduled charging and discharging)
          for trex-50   System Mode (0 Selling Mode, 1 Zero Export To Load, 2 Zero Export To CT)
                        Zero Export To Load Sell Enable (0 Disabled, 1 Enabled)
                        Zero Export To CT Sell Enable (0 Disabled, 1 Enabled)
                        Zero-export mode selection (0 CT, 1 Meter)
        """
        if self.monitor_only:
            return "Monitoring only"
        try:
            if self._inverter_model in OPERATING_MODE_MODELS:
                modes = {
                    0:    "General mode",
                    1:    "Backup mode",
                    2:    "Economic mode",
                    3:    "Oil engine mode",
                }
                mode = data.get("operating_mode", 0)
                return modes[mode] # should be textual as it is a select
            elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
                modes = {
                    0:    "Selling Mode",
                    1:    "Zero Export To Load",
                    2:    "Zero Export To CT",
                }
                CT = {0:"CT", 1: "Meter"}
                mode = data.get("system_mode", 0)
                loadToSell = data.get("zero_export_to_load_sell_enable", 0)
                CTtoSell = data.get("zero_export_to_ct_sell_enable", 0)
                if self._inverter_model in IVGM_MODELS:
                    # The IVGM protocol document has no zero_export_mode_selection
                    # (0x214B is undefined there).  Report what we can actually
                    # read rather than defaulting the field to "CT" and implying
                    # we polled something.
                    return f"{modes[mode]} (LtS:{loadToSell},CTtS:{CTtoSell})"
                modeSelection = data.get("zero_export_mode_selection", 0)
                return f"{modes[mode]} (LtS:{loadToSell},CTtS:{CTtoSell},Sel:{CT[modeSelection]})"
        except Exception as err:
            _LOGGER.debug("Error in determening operational mode: %s", err)
        _LOGGER.debug("Unable to determine operational mode")
        return None

    def _phase_current_keys(self) -> tuple[str, ...] | None:
        """The model's grid-current registers, [L1, L2, L3]."""
        if self._inverter_model in TREX_TELEMETRY_MODELS:
            keys = ("ac_input_current", "ac_input_current_l2", "ac_input_current_l3")
        elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
            keys = ("phase_a_ct_current", "phase_b_ct_current", "phase_c_ct_current")
        elif self.monitor_only:
            keys = ("grid_a_current",)      # one phase, the inverter's grid port
        else:
            return None
        return keys

    def determine_phase_currents(self, data: dict) -> list[float | None] | None:
        """Absolute grid current per phase, [L1, L2, L3], or None.

        A phase this poll did not read is None in the list, and the result is
        None when no phase was read: a missed read is not 0 A.
        """
        keys = self._phase_current_keys()
        if keys is None:
            return None
        values = [data.get(k) for k in keys]
        if all(v is None for v in values):
            return None
        return [None if v is None else abs(v) for v in values]

    def determine_max_amperage(self, data: dict) -> float | None:
        """Return highest absolute grid current across all phases.

        Uses abs() to detect overcurrent in both directions:
        positive (importing from grid) and negative (exporting to grid).

        None when no phase current is in ``data``: the group was not read this
        poll.  It used to read as 0.0 A, and safe power then put a throttled
        battery back to full power on one missed read.
        """
        currents = self.determine_phase_currents(data)
        if currents is None:
            _LOGGER.debug("max current not found / is None")
            return None
        return max(c for c in currents if c is not None)

    def determine_grid_power(self, data: dict) -> float | None:
        """Return total grid power in watts (signed).

        Positive = importing from grid, negative = exporting to grid.
        Returns None if no data available.
        """
        if self._inverter_model in TREX_TELEMETRY_MODELS:
            val = data.get("total_ac_input_power")
            if val is not None:
                return float(val)  # Already in watts, signed (index 3)
        elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
            val = data.get("total_grid_power")
            if val is not None:
                if self._inverter_model in WATT_POWER_MODELS:
                    return float(val)       # IVGM: "Grid Total Power" is already W
                return float(val) * 1000.0  # Convert kW to watts (index 8 = signed/10)
            # Fallback: sum individual CT phases (same unit rule as above)
            powers = [data.get(f"phase_{p}_ct_active_power") for p in ("a", "b", "c")]
            if any(p is not None for p in powers):
                total = sum((p or 0.0) for p in powers)
                return total if self._inverter_model in WATT_POWER_MODELS else total * 1000.0
        elif self.monitor_only:
            # The inverter's grid port (no CT).  Sign undocumented — assumed
            # import-positive like the other models; see IVAM_SUPPORT_GAPS.md.
            val = data.get("grid_a_phase_power")
            if val is not None:
                return float(val) if self._inverter_model in WATT_POWER_MODELS else float(val) * 1000.0
        return None

    def determine_battery_soc(self, data: dict) -> int | float | None:
        """
        Determine the representative battery SOC based on model.
        For 10K: single battery SOC.
        For 50K:
          - Both available → return the minimum (most conservative)
          - Only one available → return that one
          - Neither → return None
        """
        if self._inverter_model in TREX_TELEMETRY_MODELS:
            soc = data.get("battery_capacity")
            if soc is not None:
                return soc
            _LOGGER.debug("battery_capacity missing on 10K model")
            return None
        
        elif self._inverter_model in ECO_TIMEOFUSE_MODELS or self.monitor_only:
            bat1 = data.get("bat1_soc")
            bat2 = data.get("bat2_soc")
        
            # Case 1: Both batteries report a value → return the minimum
            if bat1 is not None and bat2 is not None and bat2 != 0:
                min_soc = min(bat1, bat2)
                _LOGGER.debug("Dual battery SOC: bat1=%.1f%%, bat2=%.1f%% → using minimum %.1f%%",
                             bat1, bat2, min_soc)
                return min_soc
        
            # Case 2: Only one battery has a value → use that one
            if bat1 is not None:
                _LOGGER.debug("Only bat1_soc available: %.1f%% (bat2 missing)", bat1)
                return bat1
        
            if bat2 is not None:
                _LOGGER.debug("Only bat2_soc available: %.1f%% (bat1 missing)", bat2)
                return bat2
        
            # Case 3: Neither has a value
            _LOGGER.debug("Neither bat1_soc nor bat2_soc available on 50K model")
            return None
    
        _LOGGER.warning("Unsupported model for battery SOC: %s", self._inverter_model)
        return None
              
    async def write_type_specific_register(self, register_name: str, value: int) -> bool:
        """
        Model-specific write behavior. Returns True if write succeeded.
        If a handler exists and handles it → done.
        Otherwise → fallback to standard async_write_register.
        """
        handlers = {
            "econ_rule_1_enable":    self._handle_econ_rule_1_enable,
            "econ_rule_1_start_day": self._handle_rule_1_start_day,
            "econ_rule_1_stop_day":  self._handle_rule_1_stop_day,
            "econ_rule_1_power" : self._handle_econ_rule_1_power,
            "econ_rule_1_voltage":  self._handle_econ_rule_1_voltage,
            "operating_mode" :  self._handle_operating_mode,
        }
        if (register_name == "operating_mode"
                and self._inverter_model in OPERATING_MODE_MODELS):
            # The Operating Mode entity (and the write_register service): the
            # register gets the value the user chose.  The EMS's own
            # idle/charge/discharge translation is apply_rule1_mode — routed
            # through it, "Backup mode" (1) was written as Economic (2).
            return await self.async_write_register("operating_mode", value)

        handler = handlers.get(register_name)
        if handler:
            handled = await handler(value)
            if handled:
                _LOGGER.debug("Special handling applied for %s (model %s)", register_name, self._inverter_model)
                return True
            if handled is None:
                # The handler is this model's and its write FAILED.  No
                # standard write after it: that one takes `value` unconverted
                # (watts into a T-REX-25/50 kW register).
                return False

        # Fallback: normal write
        _LOGGER.debug("Using standard write for %s (no special handler or not handled)", register_name)
        return await self.async_write_register(register_name, value)
    
      
    async def apply_rule1_mode(self, enable_value: int) -> bool:
        """Put the inverter in the mode in which it obeys (or ignores) rule 1.

        The coordinator's state transition calls this first, with ITS value —
        0 idle, 1 charging, 2 discharging — which is not a register value: on
        T-REX-5/6/10 both 1 and 2 mean operating_mode = 2 (Economic).  Kept
        apart from write_type_specific_register("operating_mode", v), which an
        entity uses to write the mode the user picked.  False when the write
        that makes the inverter obey the rule failed.
        """
        return await self._handle_operating_mode(enable_value)

    def rule1_weekday_register(self) -> tuple[str, list[str] | None] | None:
        """(key, day names by bit) of the weekday mask rule 1 obeys, or None.

        T-REX-5/6/10 have a mask per rule; T-REX-25/50 and the IVGM have ONE
        mask for all six rules (`eco_effectiveweek`), which the EMS has never
        written.  The names come from the model's own map (bit 0 first); None
        where the map does not define them (IVGM: only "127 = every day" has
        been seen, so the bit order is unknown).
        """
        for key in ("econ_rule_1_effective_week", "eco_effectiveweek"):
            info = self.register_map.get(key)
            if info is not None:
                options = info.get("options")
                names = list(options) if isinstance(options, list) and len(options) == 7 else None
                return key, names
        return None

    async def _handle_rule_1_start_day(self, value: int) -> bool:
        """Handle writing start day register (model-specific)."""
        if self._inverter_model in OPERATING_MODE_MODELS:
            await self.async_write_register("econ_rule_1_start_day", value)
            return True
    
        elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
            # Register not used / not present → silently ignore (no error)
            _LOGGER.debug("Ignoring econ_rule_1_start_day on 50K model (not applicable)")
            return True
    
        return False  # unknown model → fallback
    
    async def _handle_operating_mode(self, value: int) -> bool:
        """
          {"charging": 1, "discharging": 2, "idle": 0}
          Handle writing start operating mode register (model-specific).
          for trex-10   0: General mode (self-generation and self-use, priority to load power supply)
                        1: Backup mode (grid-connected battery does not discharge, PV is charged first)
                        2: Economic mode (time-of-use electricity price/scheduled charging and discharging)
          for trex-50   System Mode (0 Selling Mode, 1 Zero Export To Load, 2 Zero Export To CT)
                        Zero Export To Load Sell Enable (0 Disabled, 1 Enabled)
                        Zero Export To CT Sell Enable (0 Disabled, 1 Enabled)
                        Zero-export mode selection (0 CT, 1 Meter)
        """
        if self._inverter_model in OPERATING_MODE_MODELS:
            if value == 0: # assume idle
                await self.async_write_register("operating_mode", 0)
                return True
            elif value in (1,2): # Economic mode, enabled to_grid or from_grid
                # operating_mode=2 (Economic) is what makes the inverter obey
                # Rule 1.  If this write fails the inverter stays in General
                # mode and silently ignores the rule-1 enable — check it and
                # propagate failure so the caller doesn't leave the inverter
                # in the inert "enable=charge, mode=General" state.
                ok = await self.async_write_register("operating_mode", 2) # skip back-up mode for now
                if not ok:
                    _LOGGER.error(
                        "Failed to write operating_mode=2 (Economic) on %s — "
                        "inverter would stay in General mode and ignore Rule 1",
                        self._inverter_model,
                    )
                return ok
            else:
              _LOGGER.warning("Operating mode unknown for TREX10 series, not changing registers")
              return False
    
        elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
            if value == 0: # assume idle, we dont control but we need to set things back if we did (but defaults no know atm)
    #            await self.async_write_register("econ_rule_1_grid_charge_enable", 0) # already happens in coordinator
                await self.async_write_register("system_mode", 2) # default no sell
 #               await self._write_if_defined("econ_rule_1_sell_enable", 0) # reset sell flag to prevent stale state on next discharge transition
                await self.async_write_register("zero_export_to_ct_sell_enable", 0) # Would it standard be ok to allow this? No the it seems to prefere selling to loading battery (?)
            elif value == 1: # Charge and we want to control
                await self.async_write_register("system_mode", 2) # allows charge
                # eco_timeofuse=1 is the CRITICAL "Economic mode" enable — it's
                # what makes the inverter actually obey Rule 1.  Without it the
                # inverter stays in General mode and silently ignores the
                # rule-1 charge enable (the exact "enable=charge but mode=General"
                # bug).  Check this write and propagate failure so the caller
                # does NOT proceed to set the rule-1 enable on a General-mode
                # inverter (which leaves it inert).
                eco_ok = await self.async_write_register("eco_timeofuse", 1) # enable use of rule set
                if not eco_ok:
                    _LOGGER.error(
                        "Failed to write eco_timeofuse=1 (Economic mode) for charging "
                        "on %s — inverter would stay in General mode and ignore Rule 1",
                        self._inverter_model,
                    )
                    return False
                await self.async_write_register("zero_export_to_ct_sell_enable", 0) # Provide back to grid if needed. (to_grid or from_grid is enabled)
            elif value == 2: # discharge to grid and we want to control
                await self.async_write_register("zero_export_to_ct_sell_enable", 1) # Provide back to grid if needed. (to_grid or from_grid is enabled)
                await self.async_write_register("system_mode", 0)
                eco_ok = await self.async_write_register("eco_timeofuse", 1) # enable use of rule set
                if not eco_ok:
                    _LOGGER.error(
                        "Failed to write eco_timeofuse=1 (Economic mode) for discharging "
                        "on %s — inverter would stay in General mode and ignore Rule 1",
                        self._inverter_model,
                    )
                    return False
            else:
              _LOGGER.warning("Operating mode unknown for TREX50 series, not changing registers")
              return False
            return True

        return False  # unknown model → fallback

    async def _handle_econ_rule_1_enable(self, value: int) -> bool:
        """
           Handle economic rule 1 enable (model-specific mapping).
           0 is off, 1 is charging, 2 is discharging
           Returns True if the critical write succeeded (used by coordinator to verify state transition).
        """

        if self._inverter_model in OPERATING_MODE_MODELS:
            result = await self.async_write_register("econ_rule_1_enable", value)
            if not result:
                _LOGGER.error("Failed to write econ_rule_1_enable=%d on %s", value, self._inverter_model)
            return result

        elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
            if value == 1:   # charging →
                await self.async_write_register("grid_peak_shaving_enable",1) # customer wants this on ... 
                await self._write_if_defined("econ_rule_1_sell_enable", 0) # No selling when charging
                result = await self.async_write_register("econ_rule_1_grid_charge_enable", 1)
                if not result:
                    _LOGGER.error("Failed to write econ_rule_1_grid_charge_enable=1 for charging on %s", self._inverter_model)
                    return False
                self.peak_shaving_enabled = True
            elif value == 2: # discharging →
                self.peak_shaving_enabled = False
                await self.async_write_register("grid_peak_shaving_enable",0) # interferes with sell if on 
                await self._write_if_defined("econ_rule_1_sell_enable", 1) # We want to sell
                result = await self.async_write_register("econ_rule_1_grid_charge_enable", 0)
                if not result:
                    _LOGGER.error("Failed to write econ_rule_1_grid_charge_enable=0 for discharging on %s", self._inverter_model)
                    return False
                await self.async_write_register("grid_peak_shaving_power", 0)  # needs to be switched off when idle or discharging?
            else:            # idle / unknown → disable both
                self.peak_shaving_enabled = False
                await self.async_write_register("grid_peak_shaving_enable",1) # customer wants this on ... 
                await self._write_if_defined("econ_rule_1_sell_enable", 0) # Do we want to sell when in idle? Maybe to offload excessive power?
                await self.async_write_register("econ_rule_1_power", 0) # As stop gap make sure that we limit in idle the rule power so inverter can not override sell/charge
                result = await self.async_write_register("econ_rule_1_grid_charge_enable", 0) # we need to set to off else it will allow from grid?
                if not result:
                    _LOGGER.error("Failed to write econ_rule_1_grid_charge_enable=0 for idle on %s", self._inverter_model)
                    return False
                await self.async_write_register("grid_peak_shaving_power", 0) # needs to be switched off when idle or discharging?

            return True

        return False
    
    
    async def _handle_rule_1_stop_day(self, value: int) -> bool:
        """Handle writing stop day register (model-specific)."""
        if self._inverter_model in OPERATING_MODE_MODELS:
            await self.async_write_register("econ_rule_1_stop_day", value)
            return True
    
        elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
            _LOGGER.debug("Ignoring econ_rule_1_stop_day on 50K model (not applicable)")
            return True
    
        return False
        
    async def _handle_econ_rule_1_power(self, value: int) -> bool | None:
        """
          Handle writing stop power register (model-specific).
          for trex-10: in watts (also used in coordinator)
          for trex-50: in kW and Zero-export Power (assumed rule is leading and this value is independent)
        """
        # Returns True (written), None (this model's write failed — see
        # write_type_specific_register) or False (not handled here).  It used
        # to return True whatever the write did, so safe power recorded a cut
        # the inverter never received.
        if self._inverter_model in OPERATING_MODE_MODELS:
            written = await self.async_write_register("econ_rule_1_power", value)
            return True if written else None

        elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
            # `value` arrives in WATTS from the coordinator.  TREX-25/50 expect
            # kW in this register; the IVGM expects W — its protocol document
            # says so, and a 15K's factory defaults confirm it (Grid Peak Shaving
            # Power reads 15000 = exactly its 15 kW nameplate).  Writing the W
            # number into a kW register would request 1000x the power.
            #
            # SETPOINT_WATT_MODELS, never WATT_POWER_MODELS: the IVGM's telemetry
            # unit is 0.01 kW while this setpoint is watts, so the two lists
            # legitimately disagree about it.  Asking the telemetry list here
            # made a 5 kW command write raw 500 instead of 5000.
            scaled = value if self._inverter_model in SETPOINT_WATT_MODELS else round(value / 1000.0)
            written = await self.async_write_register("econ_rule_1_power", scaled)
            # in testing it seemed that this register also needs to be set to the same amount to enable charging at least. Not sure for selling...
            if self.peak_shaving_enabled: # only when in charging mode
               await self.async_write_register("grid_peak_shaving_power", scaled)
            return True if written else None
      
        return False

    async def _handle_econ_rule_1_voltage(self, value: int) -> bool:
        """
        Handle writing voltage register (model-specific).
        Ensures value is always a clean integer before writing.
        For TREX-25/50: validates voltage against battery system (LV vs HV).
        """
        # Ensure clean integer.  The `value: int` annotation is aspirational:
        # HA options round-trip through JSON, so a voltage set in the UI comes
        # back as a float (58.0) and writing a float to a Modbus register
        # fails.  float() first so this reads as the real conversion it is —
        # writing `int(round(value))` made ruff trust the annotation and
        # "simplify" the whole line away to `value = value`.
        value = round(float(value))

        if self._inverter_model in OPERATING_MODE_MODELS:
            _LOGGER.debug("Writing econ_rule_1_voltage=%dV on %s", value, self._inverter_model)
            result = await self.async_write_register("econ_rule_1_voltage", value)
            if not result:
                _LOGGER.error("Failed to write econ_rule_1_voltage=%dV on %s", value, self._inverter_model)
            return result

        elif self._inverter_model in ECO_TIMEOFUSE_MODELS:
            _LOGGER.debug("Writing econ_rule_1_voltage=%dV on %s", value, self._inverter_model)
            result = await self.async_write_register("econ_rule_1_voltage", value)
            if not result:
                _LOGGER.error("Failed to write econ_rule_1_voltage=%dV on %s", value, self._inverter_model)
            return result

        return False

    async def async_write_register(self, key: str, value: int) -> bool:
        """Write to a register, handling size and endianness."""
        if key not in self.register_map:
            _LOGGER.error("Attempt to write unknown register key: %s with value %s", key, value)
            return False
    
        info = self.register_map[key]
        address = info["address"]
        size = info.get("size", 1)
        endian = info.get("endian", "big")
        index = info.get("index", 0)
    #     type = info.get("type", "") # Not yet use this, later maybe we also make sure we use the type specifics here like time8bit, etc.

        if index in (1, 8):    # /10 fields
            value = round(value * 10.0)   # 12.3 → 123
        elif index in (2, 9):  # /100 fields (including power factor 0.01)
            value = round(value * 100.0)  # 0.95 → 95
        elif index in (4, 10):  # /100 fields
            value = round(value * 1000.0)  # 0.095 → 95
        elif index == 3:       # signed – usually no scaling needed, but cast to int
            value = int(value)
        else:
            value = round(value) # just ensure we deal with whole number 
        
        if size == 1:
            values = [value]
        elif size == 2:
            high = (value >> 16) & 0xFFFF
            low = value & 0xFFFF
            values = [high, low] if endian == "big" else [low, high]
        elif size == 4:
            values = []
            for i in range(3, -1, -1):
                values.append((value >> (i * 16)) & 0xFFFF)
            if endian == "little":
                values.reverse()
        else:
            _LOGGER.error("Unsupported register size %d for key %s", size, key)
            return False
    
        return await self.async_write_registers(address, values)
    
    async def async_write_registers(self, start_address: int, values: list[int]) -> bool:
        """Write multiple registers.

        Every write in the integration ends here, so this is where a
        monitor-only model is protected: its protocol document defines no
        writable register, and an undocumented address can be a protection
        parameter (const.IVGM_UNSUPPORTED_WRITES is the precedent).  Refused,
        logged once, and reported as a failure so no caller believes it worked.
        """
        if self.monitor_only:
            if not self._monitor_only_refusal_logged:
                self._monitor_only_refusal_logged = True
                _LOGGER.warning(
                    "Refused a write to %s on %s: this model is monitoring-only — "
                    "its protocol document defines no writable registers. The EMS "
                    "cannot control it; see docs/IVAM_SUPPORT_GAPS.md",
                    start_address, self._inverter_model,
                )
            return False
        try:
            result = await self.client.write_registers(
                address=start_address, 
                values=values,
                device_id=int(self.slave_id)
            )
            if result.isError():
                _LOGGER.error("Write registers error at %s: %s", start_address, result)
                return False
            _LOGGER.debug("Successfully wrote registers at %s: %s", start_address, values)
            return True
        except Exception as err:
            _LOGGER.error("Exception writing registers at %s: %s", start_address, err)
            return False
