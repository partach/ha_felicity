"""The Lovelace cards' contract with the register maps.

WHY THIS FILE EXISTS
--------------------
The cards do not import anything. `ha_felicity.js` finds a sensor by matching
the **end of its entity_id**, and Home Assistant derives that entity_id from the
display NAME. So a register map and a card are coupled through a string that
neither file mentions, and nothing fails when they stop agreeing — the tile just
renders 0 W, or picks a plausible-looking wrong entity, forever.

That is not hypothetical. When the IVGM family was added, its registers took
their names from its own protocol document ("Grid Total Power", "Load APhase
Power", "Bat1 SOC") instead of the T-REX names the cards look for. Every model
passed every existing test. On real hardware the energy-flow card showed:

  * grid, load and generator power  -> nothing resolved, 0 W
  * battery SOC                     -> nothing resolved, no icon
  * battery voltage                 -> **"SmartLoad Open Battery Voltage"**, a
                                       54 V setpoint, because its entity_id also
                                       ends in `_battery_voltage`
  * battery current                 -> **"Grid Charge Battery Current"**, a limit
                                       reading 0.0 A, same reason
  * PV and battery power            -> 1000x low, see the unit test below

The wrong-entity cases are the nasty ones: a card showing 54.0 V for a 48 V pack
looks entirely believable.

These tests encode the contract in the only place both sides can be checked
against each other.
"""

from __future__ import annotations

import asyncio
import functools
import importlib.util as ilu
import pathlib
import re
import sys
import types
from unittest.mock import MagicMock, patch

import pytest

const = sys.modules["custom_components.ha_felicity.const"]

_PKG = pathlib.Path(__file__).parent.parent / "custom_components" / "ha_felicity"
_FRONTEND = _PKG / "frontend"


def _slug(name: str) -> str:
    """Approximate Home Assistant's entity_id slugification of a display name."""
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", str(name).lower())).strip("_")


def _name_slugs(model: str) -> dict[str, str]:
    """{slugified display name: map key} for every entity a model exposes."""
    entry = const.MODEL_REGISTRY[model]
    out: dict[str, str] = {}
    for section in ("registers", "combined"):
        for key, info in (entry.get(section) or {}).items():
            out.setdefault(_slug(info.get("name", key)), key)
    return out


def _entry(model: str, key: str) -> dict | None:
    """The register/combined definition a card key resolves to, or None."""
    entry = const.MODEL_REGISTRY[model]
    for section in ("registers", "combined"):
        for k, info in (entry.get(section) or {}).items():
            if _slug(info.get("name", k)) == key:
                return info
    return None


#: Sensors the energy-flow card needs on every model.
#: The card renders a tile per concept; a key it cannot resolve shows 0 W.
_REQUIRED = [
    "total_pv_power",
    "battery_power",
    "battery_voltage",
    "battery_current",
    "battery_capacity",
    "total_ac_input_power",
    "total_ac_output_active_power",
    "loadpower_lineside",
    "battery_discharge_depth_on_grid_bms",
]

#: Legitimately absent on models without a generator port (T-REX-5/6/10).
_OPTIONAL = ["total_generator_active_power"]

#: Card keys a specific model has NOTHING to measure for — with the reason.
#: Kept per model and per key on purpose: a blanket "optional" would let the
#: next model lose a tile silently, which is the failure this file exists for.
#: An exempt key that the model DOES expose is still checked normally.
_ABSENT_ON = {
    const.INVERTER_MODEL_IVAM_SIX: {
        # No grid-side meter in its protocol: the line-side "Home Load" is
        # unmeasured (all its loads are on the inverter's load output, which
        # the card's backup-load tile shows).
        "loadpower_lineside": "no grid-side (CT) meter in the IVAM protocol",
        # No BMS depth-of-discharge register; the card falls back to 20 %.
        "battery_discharge_depth_on_grid_bms": "no BMS limit registers in the IVAM protocol",
    },
    const.INVERTER_MODEL_IVGM_HUNDRED: {
        # 0x119D/0x119E answer 4502/4503, a count that tracks the address, in
        # both gateway modes (issue #206, 2026-11-27): not implemented, and the
        # Felicity app shows no household load for this model either.
        "loadpower_lineside": "0x119D is not implemented on the IVGM100600 (#206)",
    },
}


def _required(model):
    return [k for k in _REQUIRED if k not in _ABSENT_ON.get(model, {})]

#: What each key must actually measure. Resolving to *an* entity is not enough —
#: it has to be the right kind of quantity.
_EXPECTED_KIND = {
    "total_pv_power": ("power", "W"),
    "battery_power": ("power", "W"),
    "total_ac_input_power": ("power", "W"),
    "total_ac_output_active_power": ("power", "W"),
    "total_generator_active_power": ("power", "W"),
    "loadpower_lineside": ("power", "W"),
    "battery_voltage": ("voltage", "V"),
    "battery_current": ("current", "A"),
    "battery_capacity": ("battery", "%"),
    "battery_discharge_depth_on_grid_bms": ("battery", "%"),
}


@pytest.mark.parametrize("model", list(const.SUPPORTED_MODELS))
@pytest.mark.parametrize("key", _REQUIRED)
def test_card_key_resolves_on_every_model(model, key):
    """Every model must expose an entity NAMED for each card key.

    Named, not keyed: the card matches the entity_id, which comes from the
    display name. A map may call the register whatever its document calls it —
    `pv_total_power` on the T-REX-10 is named "Total PV Power" and resolves
    fine — but *something* has to carry the name the card looks for.
    """
    if key in _ABSENT_ON.get(model, {}) and key not in _name_slugs(model):
        pytest.skip(f"{model} has no {key}: {_ABSENT_ON[model][key]}")
    slugs = _name_slugs(model)
    assert key in slugs, (
        f"{model} exposes no entity whose name slugifies to {key!r}, so the "
        f"energy-flow card's tile for it renders 0 W / blank. Add a combined "
        f"sensor with that display name (see ivgm._combined)."
    )


@pytest.mark.parametrize("model", list(const.SUPPORTED_MODELS))
@pytest.mark.parametrize("key", _REQUIRED + _OPTIONAL)
def test_card_key_resolves_to_the_right_kind_of_sensor(model, key):
    """A resolved entity of the wrong kind is worse than none at all."""
    info = _entry(model, key)
    if info is None:
        assert key in _OPTIONAL or key in _ABSENT_ON.get(model, {}), (
            f"{model}: {key} missing (covered by the other test)")
        return
    want_class, want_unit = _EXPECTED_KIND[key]
    assert info.get("device_class") == want_class, (
        f"{model}: {key} resolves to a {info.get('device_class')!r} sensor, "
        f"expected {want_class!r}"
    )
    assert info.get("unit") == want_unit, (
        f"{model}: {key} reports {info.get('unit')!r}, but the card assumes "
        f"{want_unit!r} — _formatPower() only converts W->kW above 1000, so a "
        f"kW-valued sensor renders 1000x low (1.46 kW shows as '1 W')"
    )


@pytest.mark.parametrize("model", list(const.SUPPORTED_MODELS))
def test_shortest_match_wins_for_every_card_key(model):
    """Pins the card's disambiguation rule against the real entity lists.

    Several entities can end with the same suffix. The card takes the SHORTEST
    match, on the reasoning that it has the least extra wording in front and so
    is the entity actually named for the quantity. This test proves that rule
    picks the intended entity on real maps — it is what stops an IVGM showing
    "SmartLoad Open Battery Voltage" as the battery voltage.
    """
    slugs = _name_slugs(model)
    for key in _required(model):
        matches = [s for s in slugs if s == key or s.endswith(f"_{key}")]
        assert matches, f"{model}: {key} unresolvable"
        winner = min(matches, key=len)
        assert winner == key, (
            f"{model}: {key} would resolve to {winner!r} (candidates "
            f"{sorted(matches)}) — the shortest-match rule picks the wrong entity"
        )


# ── every entity of the device, not only the register sensors ───────────────
#
# The card looks through ALL entities of the device: the integration's own
# settings (number / select / text), buttons and the time / date registers sit
# in the same list as the sensors.  The check above knows only the register and
# combined sensors, so it could not see that the setting "Battery Capacity"
# (number, kWh) has exactly the entity_id of the SOC sensor "Battery Capacity"
# but for the domain — the same length, so "shortest" did not decide and HA's
# registry order did.  Below, the entity list is built by running each
# platform's real async_setup_entry.

_PLATFORMS = ("sensor", "number", "select", "text", "button", "time", "date")
_TITLE = "Felicity Inverter"


class _AnyMeta(type):
    def __getattr__(cls, name):            # NumberMode.BOX, EntityCategory.CONFIG …
        if name.startswith("__"):
            raise AttributeError(name)
        return name.lower()


class _Any(metaclass=_AnyMeta):
    """Stands in for any Home Assistant class a platform builds on."""

    def __init__(self, *args, **kwargs):
        if args:
            self.coordinator = args[0]


class _AnyModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        cls = _AnyMeta(name, (_Any,), {})
        setattr(self, name, cls)
        return cls


@functools.cache
def _platform(name: str):
    """A private copy of a platform module, loaded against the stand-ins."""
    stubs = {f"homeassistant.components.{p}": _AnyModule(p) for p in _PLATFORMS}
    for dotted in ("homeassistant.config_entries", "homeassistant.helpers.entity",
                   "homeassistant.helpers.update_coordinator",
                   "custom_components.ha_felicity.coordinator"):
        stubs[dotted] = _AnyModule(dotted)
    core = _AnyModule("homeassistant.core")
    core.callback = lambda fn: fn
    stubs["homeassistant.core"] = core
    with patch.dict(sys.modules, stubs):
        spec = ilu.spec_from_file_location(
            f"custom_components.ha_felicity._contract_{name}", _PKG / f"{name}.py")
        module = ilu.module_from_spec(spec)
        module.__package__ = "custom_components.ha_felicity"
        spec.loader.exec_module(module)
    return module


@functools.cache
def _device_entity_ids(model: str) -> tuple[str, ...]:
    """The entity_ids Home Assistant gives a fresh install of this model."""
    registry = const.MODEL_REGISTRY[model]
    entry = types.SimpleNamespace(entry_id="e1", title=_TITLE, options={},
                                  data={const.CONF_INVERTER_MODEL: model})
    coordinator = MagicMock(register_map=registry["registers"],
                            model_combined=registry.get("combined") or {},
                            inverter_model=model, config_entry=entry, data={})
    hass = types.SimpleNamespace(data={const.DOMAIN: {entry.entry_id: coordinator}})
    ids: list[str] = []
    for platform in _PLATFORMS:
        created: list = []
        asyncio.run(_platform(platform).async_setup_entry(hass, entry, created.extend))
        ids.extend(f"{platform}.{_slug(entity._attr_name)}" for entity in created)
    return tuple(ids)


def _flow_card_prefers_sensors_on_a_tie() -> bool:
    src = (_FRONTEND / "ha_felicity.js").read_text(encoding="utf-8")
    return 'isSensor(eid) !== isSensor(best)' in src


def test_the_entity_list_is_the_real_one():
    """Guards the list builder itself: it must see sensors AND settings."""
    ids = _device_entity_ids(const.INVERTER_MODEL_TREX_TEN)
    prefix = _slug(_TITLE)
    for expected in (f"sensor.{prefix}_battery_capacity", f"number.{prefix}_battery_capacity",
                     f"number.{prefix}_power_level", f"select.{prefix}_grid_mode",
                     f"sensor.{prefix}_schedule_status", f"sensor.{prefix}_total_pv_power",
                     f"time.{prefix}_rule_1_start_time"):
        assert expected in ids, f"{expected} missing from the built entity list"
    assert len(ids) > 300


def _flow_card_keys() -> set[str]:
    """Every key the energy-flow card resolves to an entity."""
    src = (_FRONTEND / "ha_felicity.js").read_text(encoding="utf-8")
    return set(re.findall(
        r"_(?:getValue|getState|getPower|getRawPower|isUnavailable)\(\s*['\"]([a-z0-9_]+)['\"]", src))


def test_the_card_key_scan_finds_the_keys():
    keys = _flow_card_keys()
    assert set(_REQUIRED) <= keys
    assert {"power_level", "max_amperage_per_phase", "current_price"} <= keys   # settings too


@pytest.mark.parametrize("model", list(const.SUPPORTED_MODELS))
def test_card_keys_resolve_to_one_entity_among_all_the_devices_entities(model):
    """The card's rule, applied to every entity of the device.

    Shortest match first; among equally short ones the sensor.  Without the
    second half, `battery_capacity` is a tie on EVERY model (the kWh setting
    against the SOC sensor) and whichever HA registered first was shown as the
    state of charge.
    """
    ids = _device_entity_ids(model)
    for key in sorted(_flow_card_keys()):
        matches = [eid for eid in ids if eid.endswith(f"_{key}")]
        if not matches:
            assert key not in _required(model), f"{model}: {key} unresolvable"
            continue
        shortest = sorted(eid for eid in matches if len(eid) == min(map(len, matches)))
        if key in _required(model):
            assert all(eid.split(".", 1)[1] == f"{_slug(_TITLE)}_{key}" for eid in shortest), (
                f"{model}: {key} would resolve among {shortest} — not the entity "
                "named for it")
        if len(shortest) == 1:
            continue            # e.g. a T-REX-10 BMS discharge depth is a number
        # A tie.  The sensor is taken, so that has to be the entity meant:
        # the key must be a measurement, with exactly one sensor in the tie.
        assert key in _EXPECTED_KIND, (
            f"{model}: {key} is not a measurement, yet matches {shortest}, all "
            "equally long — the card's sensor preference would pick the sensor")
        sensors = [eid for eid in shortest if eid.startswith("sensor.")]
        assert len(sensors) == 1, (
            f"{model}: {key} matches {shortest}, all equally long, and not "
            "exactly one of them is a sensor — the card cannot tell them apart")
        assert _flow_card_prefers_sensors_on_a_tie(), (
            f"{model}: {key} matches {shortest}, all equally long, and "
            "ha_felicity.js does not prefer the sensor — HA's registry order "
            "would decide which one the card shows")


@pytest.mark.parametrize("model", list(const.SUPPORTED_MODELS))
def test_combined_power_sensors_report_the_unit_they_declare(model):
    """A combined sensor must convert its sources, not just add them up.

    The IVGM aggregates were a plain sum labelled "W". That was correct while
    its telemetry registers were raw watts, and became silently wrong the moment
    the measured 0.01 kW scale was applied — reporting 1.46 where the truth was
    1460, still labelled W. The T-REX maps had always done the x1000 inside
    their own `calc`, so nothing compared the two.

    Feed each aggregate a value meaning exactly 1000 W, expressed in its
    source's own unit, and require the declared unit back.
    """
    entry = const.MODEL_REGISTRY[model]
    registers = entry["registers"]
    wrong = []
    for key, c in (entry.get("combined") or {}).items():
        if c.get("device_class") != "power" or not c.get("unit") or not c.get("sources"):
            continue
        # Put the whole 1000 W on the first source; the rest read zero.
        values = []
        for n, src in enumerate(c["sources"]):
            unit = registers.get(src, {}).get("unit")
            values.append((1000.0 if unit == "W" else 1.0) if n == 0 else 0.0)
        got = c["calc"](*values)
        want = 1000.0 if c["unit"] == "W" else 1.0
        if abs(got - want) > 0.01:
            wrong.append(f"{key}: 1000 W in -> {got} {c['unit']} (want {want})")
    assert not wrong, f"{model}: combined power sensors mis-scale:\n  " + "\n  ".join(wrong)


def test_cards_disambiguate_by_shortest_match():
    """Both cards must implement the rule the tests above assume.

    Guards against someone simplifying the resolver back to `.find()`, which
    returns whichever entity Home Assistant happened to list first.
    """
    for name in ("ha_felicity.js", "ha_felicity_ems.js"):
        src = (_FRONTEND / name).read_text()
        assert "eid.length < best.length" in src, (
            f"{name} no longer prefers the shortest suffix match — entity "
            "resolution is back to depending on HA's listing order"
        )


def test_ems_card_uses_no_raw_register_sensors():
    """The EMS card must stay model-agnostic.

    It reads EMS-computed entities only (schedule_status, energy_state, prices,
    the config numbers/selects), all of which the integration creates identically
    for every model. That is why adding a new inverter family cannot break it —
    a property worth keeping, so this fails if a raw register key creeps in.
    """
    src = (_FRONTEND / "ha_felicity_ems.js").read_text()
    keys = set()
    for pat in (r"_getValue\(\s*['\"]([a-z0-9_]+)['\"]",
                r"_getState\(\s*['\"]([a-z0-9_]+)['\"]",
                r"_getEntityId\(\s*['\"]([a-z0-9_]+)['\"]",
                r"_getAttr\(\s*['\"]([a-z0-9_]+)['\"]"):
        keys |= set(re.findall(pat, src))

    # Anything a model's own map also publishes under that name is a register
    # sensor, and would make the card model-dependent.
    offenders = {}
    for model in const.SUPPORTED_MODELS:
        slugs = _name_slugs(model)
        hits = sorted(k for k in keys if k in slugs or any(
            s.endswith(f"_{k}") for s in slugs))
        if hits:
            offenders[model] = hits
    assert not offenders, (
        "the EMS card now depends on model-specific register sensors: "
        f"{offenders} — it should read only EMS-computed entities"
    )
