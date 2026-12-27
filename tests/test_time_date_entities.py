"""Rule time / date entities: a register that is not a time or date (Dec 2026).

`native_value` returned the raw register word when it did not decode — 24:00
(0x1800), 0xFFFF, a date of 0, 29 Feb in a non-leap year.  Home Assistant's
TimeEntity / DateEntity call ``.isoformat()`` on the value, so writing the
state raised AttributeError on every poll; the coordinator calls its listeners
in a plain loop, so every entity updated after the broken one stopped updating.
And the entity refused to write while its register was undecodable, so it
could not be repaired from HA.

time.py / date.py import Home Assistant; they are loaded here against small
stand-ins whose ``state`` does what HA's does (a MagicMock base class would
accept anything and hide exactly this).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import importlib.util as ilu
import pathlib
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

_PKG = pathlib.Path(__file__).parent.parent / "custom_components" / "ha_felicity"


class _ValueEntity:
    """What homeassistant.components.time / date do with native_value."""

    @property
    def state(self):
        if self.native_value is None:
            return None
        return self.native_value.isoformat()


class _CoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator


def _load(name: str):
    def module(dotted, **attrs):
        mod = types.ModuleType(dotted)
        for key, value in attrs.items():
            setattr(mod, key, value)
        return mod

    stubs = {
        "homeassistant.components.time": module("homeassistant.components.time", TimeEntity=_ValueEntity),
        "homeassistant.components.date": module("homeassistant.components.date", DateEntity=_ValueEntity),
        "homeassistant.helpers.update_coordinator": module(
            "homeassistant.helpers.update_coordinator", CoordinatorEntity=_CoordinatorEntity),
        "custom_components.ha_felicity.coordinator": module(
            "custom_components.ha_felicity.coordinator", HA_FelicityCoordinator=object),
    }
    with patch.dict(sys.modules, stubs):
        spec = ilu.spec_from_file_location(f"custom_components.ha_felicity._{name}_entity",
                                           _PKG / f"{name}.py")
        mod = ilu.module_from_spec(spec)
        mod.__package__ = "custom_components.ha_felicity"
        spec.loader.exec_module(mod)
    return mod


T = _load("time")
D = _load("date")
_ENTRY = MagicMock(entry_id="e1", title="Felicity Inverter")


class _Handler:
    def __init__(self):
        self.writes = []

    async def write_type_specific_register(self, key, value):
        self.writes.append((key, value))
        return True


class _Coordinator:
    def __init__(self, data):
        self.data = data
        self.TypeSpecificHandler = _Handler()
        self.refreshes = 0

    async def async_request_refresh(self):
        self.refreshes += 1


def _time(raw):
    coordinator = _Coordinator({"econ_rule_1_stop_time": raw})
    return T.HA_FelicityTime(coordinator, _ENTRY, "econ_rule_1_stop_time",
                             {"name": "Rule 1 Stop Time"}), coordinator


def _date(raw):
    coordinator = _Coordinator({"econ_rule_1_start_day": raw})
    return D.HA_FelicityDate(coordinator, _ENTRY, "econ_rule_1_start_day",
                             {"name": "Rule 1 Start Day"}), coordinator


def test_a_valid_time_and_date_decode_as_before():
    assert _time((19 << 8) | 30)[0].state == "19:30:00"          # T-REX-5 dump, rule 4
    this_year = dt.date.today().year
    assert _date((12 << 8) | 31)[0].state == f"{this_year}-12-31"


@pytest.mark.parametrize("raw", [0x1800, 0xFFFF, (8 << 8) | 60, 3276.7],
                         ids=["24:00", "0xFFFF", "minute 60", "a float"])
def test_a_register_that_is_no_time_reads_as_no_value(raw):
    entity, _ = _time(raw)
    assert entity.native_value is None
    assert entity.state is None            # the old raw int raised AttributeError here


@pytest.mark.parametrize("raw", [0, (13 << 8) | 1, (4 << 8) | 31, 0xFFFF],
                         ids=["0", "month 13", "31 April", "0xFFFF"])
def test_a_register_that_is_no_date_reads_as_no_value(raw):
    entity, _ = _date(raw)
    assert entity.native_value is None
    assert entity.state is None


def test_29_february_reads_as_no_value_only_in_a_non_leap_year():
    entity, _ = _date((2 << 8) | 29)

    def state_in(year):
        class _Date(dt.date):
            @classmethod
            def today(cls):
                return cls(year, 6, 1)
        with patch.object(D, "date", _Date):
            return entity.state

    assert state_in(2027) is None
    assert state_in(2028) == "2028-02-29"


def test_a_missing_register_is_still_no_value():
    assert _time(None)[0].state is None
    assert _date(None)[0].state is None


def test_an_undecodable_time_can_be_repaired_from_home_assistant():
    entity, coordinator = _time(0xFFFF)
    assert entity.state is None            # the entity has looked at its register
    asyncio.run(entity.async_set_value(dt.time(23, 59)))
    assert coordinator.TypeSpecificHandler.writes == [("econ_rule_1_stop_time", (23 << 8) | 59)]
    assert coordinator.refreshes == 1


def test_an_undecodable_date_can_be_repaired_from_home_assistant():
    entity, coordinator = _date(0)
    assert entity.state is None
    asyncio.run(entity.async_set_value(dt.date(2027, 3, 1)))
    assert coordinator.TypeSpecificHandler.writes == [("econ_rule_1_start_day", (3 << 8) | 1)]
    assert coordinator.refreshes == 1


def test_one_broken_register_does_not_stop_the_entities_after_it():
    """The coordinator's listener loop has no try/except (HA's
    DataUpdateCoordinator.async_update_listeners): one raising entity used to
    end it, every poll."""
    broken, _ = _time(0x1800)
    healthy, _ = _time((7 << 8) | 0)
    written = []
    for entity in (broken, healthy):       # the loop HA runs
        written.append(entity.state)
    assert written == [None, "07:00:00"]
