"""The EMS voltage settings follow the battery's voltage class (Dec 2026).

`voltage_level` / `discharge_min_voltage` switch their range between a 48 V
pack (48-60 V) and a high-voltage one (300-448 V) from the measured battery
voltage, and clamp the STORED setting into the new range.  One wrong reading
did that: a single poll of 3276.7 V (raw 0x7FFF) turned the stored 58 / 50 V
into 300 / 300, and the next normal poll into 60 / 60 — a 60 V discharge floor
written to Rule 1 from then on, with two log lines as the only trace.  The
plausibility guard covers energy and power, not volts.

Now the class changes only after VOLTAGE_CLASS_CONFIRM_POLLS polls agree, and a
reading that is no battery voltage at all (<= 0, > 1000 V) is not counted.

number.py imports Home Assistant; loaded here against small stand-ins.
"""

from __future__ import annotations

import importlib.util as ilu
import pathlib
import sys
import types
from unittest.mock import patch

import pytest

_PKG = pathlib.Path(__file__).parent.parent / "custom_components" / "ha_felicity"


class _NumberEntity:
    @property
    def native_min_value(self):
        return self._attr_native_min_value

    @property
    def native_max_value(self):
        return self._attr_native_max_value

    def async_write_ha_state(self):
        pass


class _CoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    def _handle_coordinator_update(self):
        pass


def _load_number_module():
    number_mod = types.ModuleType("homeassistant.components.number")
    number_mod.NumberEntity = _NumberEntity
    number_mod.NumberMode = types.SimpleNamespace(BOX="box", SLIDER="slider")
    uc_mod = types.ModuleType("homeassistant.helpers.update_coordinator")
    uc_mod.CoordinatorEntity = _CoordinatorEntity
    core_mod = types.ModuleType("homeassistant.core")
    core_mod.callback = lambda fn: fn
    core_mod.HomeAssistant = object
    coord_mod = types.ModuleType("custom_components.ha_felicity.coordinator")
    coord_mod.HA_FelicityCoordinator = object
    stubs = {
        "homeassistant.components.number": number_mod,
        "homeassistant.helpers.update_coordinator": uc_mod,
        "homeassistant.core": core_mod,
        "custom_components.ha_felicity.coordinator": coord_mod,
    }
    with patch.dict(sys.modules, stubs):
        spec = ilu.spec_from_file_location("custom_components.ha_felicity._number_voltage",
                                           _PKG / "number.py")
        module = ilu.module_from_spec(spec)
        module.__package__ = "custom_components.ha_felicity"
        spec.loader.exec_module(module)
    return module


N = _load_number_module()


class _Entry:
    entry_id = "e1"
    title = "Felicity Inverter"

    def __init__(self, options):
        self.options = dict(options)


class _Install:
    """The two EMS voltage settings of one install, polled together."""

    def __init__(self, voltage_level=58, discharge_min_voltage=50):
        self.entry = _Entry({"voltage_level": voltage_level,
                             "discharge_min_voltage": discharge_min_voltage})
        self.coordinator = types.SimpleNamespace(data={})
        self.stored = []                    # every write to the stored options

        def update_entry(entry, options):
            self.stored.append(dict(options))
            entry.options = dict(options)

        hass = types.SimpleNamespace(
            config_entries=types.SimpleNamespace(async_update_entry=update_entry))
        self.entities = []
        for key, lo, hi, default in (("voltage_level", 50, 58, 58),
                                     ("discharge_min_voltage", 48, 55, 50)):
            entity = N.HA_FelicityInternalNumber(
                self.coordinator, self.entry, option_key=key, name=key,
                min_val=lo, max_val=hi, step=1, dynamic_range=True, default_value=default)
            entity.hass = hass
            self.entities.append(entity)

    def poll(self, *voltages):
        for voltage in voltages:
            self.coordinator.data = {"battery_nominal_voltage": voltage}
            for entity in self.entities:
                entity._handle_coordinator_update()

    @property
    def settings(self):
        return (self.entry.options["voltage_level"], self.entry.options["discharge_min_voltage"])

    @property
    def ranges(self):
        return [(e.native_min_value, e.native_max_value) for e in self.entities]


def test_one_wrong_reading_changes_nothing():
    install = _Install()
    install.poll(51.2, 51.2, 51.2)
    assert install.ranges == [(48, 60), (48, 60)]
    install.poll(3276.7)                    # raw 0x7FFF
    install.poll(51.2, 51.2)
    assert install.settings == (58, 50)
    assert install.stored == []
    assert install.ranges == [(48, 60), (48, 60)]


@pytest.mark.parametrize("wrong", [327.6, 640.0, 999.0])
def test_one_reading_that_looks_like_a_high_voltage_pack_changes_nothing(wrong):
    """Inside the possible range, so it is counted — but it does not hold."""
    install = _Install()
    install.poll(51.2, 51.2, 51.2, wrong, 51.2, wrong, wrong, 51.2)
    assert install.settings == (58, 50)
    assert install.stored == []
    assert install.ranges == [(48, 60), (48, 60)]


@pytest.mark.parametrize("impossible", [3276.7, 6553.5, 1000.1, 0, -5.0, None, "unavailable", True])
def test_a_reading_that_is_no_battery_voltage_is_never_counted(impossible):
    install = _Install()
    install.poll(51.2, 51.2, 51.2)
    install.poll(*[impossible] * 10)
    assert install.settings == (58, 50)
    assert install.ranges == [(48, 60), (48, 60)]


def test_a_high_voltage_pack_that_holds_still_switches_the_range():
    install = _Install()
    install.poll(402.0, 401.5)
    assert install.ranges == [(50, 58), (48, 55)]      # not yet: two polls
    assert install.settings == (58, 50)
    install.poll(402.3)
    assert install.ranges == [(300, 448), (300, 448)]
    assert install.settings == (300, 300)              # as before, once it is believed


def test_impossible_readings_in_between_do_not_restart_the_count():
    install = _Install()
    install.poll(402.0, 3276.7, 401.5, None, 402.3)
    assert install.ranges == [(300, 448), (300, 448)]


def test_a_first_wrong_reading_after_a_restart_changes_nothing():
    """Nothing is known yet, so the first reading must not be trusted more."""
    install = _Install()
    install.poll(640.0)
    install.poll(51.2, 51.2, 51.2)
    assert install.settings == (58, 50)
    assert install.stored == []
    assert install.ranges == [(48, 60), (48, 60)]


def test_the_confirm_count_is_three_polls():
    assert N.VOLTAGE_CLASS_CONFIRM_POLLS == 3
    tracker = N._BatteryVoltageClass()
    assert [tracker.update(v) for v in (51.2, 51.2, 51.2)] == [None, None, False]
    assert [tracker.update(v) for v in (400, 400, 51.2, 400, 400, 400)] == [
        False, False, False, False, False, True]


def test_a_register_number_with_a_battery_range_waits_for_the_class_too():
    """HA_FelicityNumber (T-REX-5/10 battery voltages) switched its min/max on
    one reading as well; nothing was stored, but the range flipped for a poll."""
    info = {"name": "Battery Charged Voltage", "unit": "V", "min": 40, "max": 60,
            "step": 1, "dynamic_battery": True}
    coordinator = types.SimpleNamespace(data={})
    entity = N.HA_FelicityNumber(coordinator, _Entry({}), "battery_charged_voltage", info)

    def poll(voltage):
        coordinator.data = {"battery_nominal_voltage": voltage}
        entity._handle_coordinator_update()
        return (entity.native_min_value, entity.native_max_value)

    assert [poll(v) for v in (53.2, 53.2, 53.2, 3276.7, 640.0, 53.2)] == [(40, 60)] * 6
    assert [poll(v) for v in (402.0, 402.0, 402.0)] == [(40, 60), (40, 60), (300, 448)]
