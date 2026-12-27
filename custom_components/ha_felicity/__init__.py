"""The Felicity integration."""
import json
import logging
import os
import shutil

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service
from pymodbus.client import AsyncModbusSerialClient, AsyncModbusTcpClient

from .const import (
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_CONNECTION_TYPE,
    CONF_HOST,
    CONF_INVERTER_MODEL,
    CONF_PARITY,
    CONF_PORT,
    CONF_REGISTER_SET,
    CONF_SERIAL_PORT,
    CONF_SLAVE_ID,
    CONF_STOPBITS,
    CONNECTION_TYPE_SERIAL,
    DEFAULT_BAUDRATE,
    DEFAULT_BYTESIZE,
    DEFAULT_INVERTER_MODEL,
    DEFAULT_PARITY,
    DEFAULT_REGISTER_SET,
    DEFAULT_STOPBITS,
    DOMAIN,
    MODEL_REGISTRY,
    MONITOR_ONLY_MODELS,
)
from .coordinator import HA_FelicityCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR,Platform.NUMBER,Platform.SELECT, Platform.DATE, Platform.TIME, Platform.TEXT, Platform.BUTTON]

async def async_install_frontend_resource(hass: HomeAssistant):
    """Ensure the frontend JS file is copied to the www/community folder."""
    
    def install():
        # Target path: www/community/ha_felicity/
        target_dir = hass.config.path("www", "community", DOMAIN)

        try:
            if not os.path.exists(target_dir):
                _LOGGER.debug("Creating directory: %s", target_dir)
                os.makedirs(target_dir, exist_ok=True)

            # Every .js file: the two cards and the Lit bundle they import
            # from their own folder (ha_felicity_lit.js) — a card copied
            # without it does not load.
            source_dir = hass.config.path("custom_components", DOMAIN, "frontend")
            js_files = sorted(
                f for f in os.listdir(source_dir) if f.endswith(".js")
            ) if os.path.isdir(source_dir) else []
            for js_file in CARD_FILES:
                if js_file not in js_files:
                    _LOGGER.warning("Frontend source file missing at %s",
                                    os.path.join(source_dir, js_file))
            for js_file in js_files:
                target_path = os.path.join(target_dir, js_file)
                shutil.copy2(os.path.join(source_dir, js_file), target_path)
                _LOGGER.info("Updated frontend resource: %s", target_path)

        except Exception as err:
            _LOGGER.error("Failed to install frontend resource: %s", err)

    # Offload the blocking file operations to the executor thread
    await hass.async_add_executor_job(install)

# async_install_frontend_resource() copies both cards into
# www/community/<domain>/ itself, so /local/community resolves with or without
# HACS / the Marketplace.
CARD_FILES = (f"{DOMAIN}.js", f"{DOMAIN}_ems.js")


def _card_url(js_file: str) -> str:
    return f"/local/community/{DOMAIN}/{js_file}"


def _is_card_resource(url: str, js_file: str) -> bool:
    """Return True if a Lovelace resource URL points at this card file.

    Only the path's end is compared.  HACS served the cards from /hacsfiles/...;
    the HA 2026.11 Marketplace serves them from /local/community/... and
    rewrites existing entries in place, keeping their ID.  Comparing the full
    URL missed the rewritten entry, so a fresh duplicate was added on every
    restart (protocol_wizard issue 82, same construct).
    """
    return url.split("?")[0].endswith(f"/{DOMAIN}/{js_file}")


async def async_register_card(hass: HomeAssistant, entry: ConfigEntry):
    """Register each card as a Lovelace resource, exactly once."""
    lovelace_data = hass.data.get("lovelace")
    if not lovelace_data:
        _LOGGER.debug("Unable to get lovelace data (new api 2026.2)")
        return  # YAML mode or Lovelace not loaded

    resources = lovelace_data.resources
    if not resources:
        _LOGGER.debug("Unable to get resources (new api 2026.2)")
        return  # YAML mode or not loaded

    if not getattr(resources, "loaded", True):
        await resources.async_load()

    for js_file in CARD_FILES:
        card_url = _card_url(js_file)
        existing = [
            item for item in resources.async_items()
            if _is_card_resource(item.get("url", ""), js_file)
        ]

        # In YAML mode the resource collection is read-only.
        if not hasattr(resources, "async_create_item"):
            if not existing:
                _LOGGER.warning(
                    "Lovelace is in YAML mode — add %s to your resources manually",
                    card_url,
                )
            continue

        if existing:
            # Remove duplicates left by earlier versions, keeping the first.
            for duplicate in existing[1:]:
                item_id = duplicate.get("id")
                if not item_id:
                    continue
                try:
                    await resources.async_delete_item(item_id)
                except Exception as err:  # best effort; never block setup
                    _LOGGER.debug(
                        "Could not remove duplicate card resource %s: %s",
                        duplicate.get("url"), err,
                    )
                else:
                    _LOGGER.info(
                        "Removed duplicate card resource: %s", duplicate.get("url")
                    )
            _LOGGER.debug("Card already registered: %s", existing[0].get("url"))
            continue

        try:
            await resources.async_create_item({
                "res_type": "module",
                "url": card_url,
            })
        except Exception as err:  # best effort; never block setup
            _LOGGER.warning("Could not register card resource %s: %s", card_url, err)
            continue
        _LOGGER.debug("Card registered: %s", card_url)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Felicity from a config entry."""
    config = entry.data
    options = entry.options

    # ── 1. Determine inverter model ────────────────────────────────────────
    inverter_model = config.get(CONF_INVERTER_MODEL, DEFAULT_INVERTER_MODEL)
    if inverter_model == "T-REX-10KLP3G01": # the older first installation type indication.
        inverter_model = DEFAULT_INVERTER_MODEL # set to how we now deal with it.

    try:
        model_config = MODEL_REGISTRY[inverter_model]
    except KeyError: # we do it silently, not with an error because we changed the original type indication. We just fall back on the only supported at that time
        _LOGGER.debug(
            "Unsupported inverter model '%s' – falling back to default '%s'",
            inverter_model, DEFAULT_INVERTER_MODEL
        )
        model_config = MODEL_REGISTRY[DEFAULT_INVERTER_MODEL]

    registers = model_config["registers"]
    register_groups = model_config["register_groups"]  # consistent naming

    # ── 2. Apply user-selected register set (if any) ───────────────────────
    register_set_key = options.get(CONF_REGISTER_SET, DEFAULT_REGISTER_SET)
    selected_registers = registers  # fallback: full set

    if register_set_key in model_config.get("register_sets", {}):
        selected_set = model_config["register_sets"][register_set_key]
        selected_registers = {k: registers[k] for k in selected_set if k in registers}
        _LOGGER.info("Using register set '%s' → %d registers", register_set_key, len(selected_registers))
    elif register_set_key != DEFAULT_REGISTER_SET:
        _LOGGER.warning("Requested register set '%s' not found – using full set", register_set_key)

    # ── 3. Safety net: auto-include missing registers referenced by groups ─
    all_group_keys = set()
    for group in register_groups:
        all_group_keys.update(group["keys"])

    missing_keys = all_group_keys - set(selected_registers.keys())

    if missing_keys:
        _LOGGER.debug(
            "Safety net: Auto-adding %d missing registers referenced by groups: %s",
            len(missing_keys),
            ", ".join(sorted(missing_keys))
        )
        for key in missing_keys:
            if key in registers:
                selected_registers[key] = registers[key]
            else:
                _LOGGER.warning(
                    "Safety net: Register '%s' referenced in groups but missing from model registers!",
                    key
                )

    # ── 3b. Safety net: EMS control registers are ALWAYS polled ────────────
    # The Economic-mode self-heal watchdog
    # (`coordinator._ensure_economic_mode_when_active`) reads the operating-mode
    # register every cycle and re-applies Rule 1 when the inverter has silently
    # dropped back to General mode — in which case it ignores Rule 1 and the
    # battery sits inert.  That watchdog is a NO-OP when the register isn't in
    # the selected register set: it reads `None` and returns early, so the
    # protection is silently absent.  Audit of the shipped sets:
    #   TREX-5/10  `operating_mode`: basic ✓, basic_plus ✗, full ✓
    #   TREX-25/50 `eco_timeofuse` : basic ✗, basic_plus ✗, full ✓
    # i.e. TREX-25/50 on the DEFAULT ("basic") set had no self-heal at all —
    # and those are exactly the models the inert "enable=charge, mode=General"
    # bug was first reported on.  `econ_rule_1_enable` is included too so the
    # heal can report whether Rule 1 was actually still armed.
    # Force-include them regardless of the chosen set: a handful of registers,
    # negligible poll cost, and it can't drift out of sync with a future set.
    ems_control_keys = ("operating_mode", "eco_timeofuse", "econ_rule_1_enable")
    forced_keys = [
        key for key in ems_control_keys
        if key in registers and key not in selected_registers
    ]
    for key in forced_keys:
        selected_registers[key] = registers[key]
    if forced_keys:
        _LOGGER.debug(
            "Safety net: force-included EMS control register(s) %s in set '%s' "
            "(required by the Economic-mode self-heal watchdog)",
            ", ".join(forced_keys), register_set_key,
        )

    # ── 4. Nordpool & options migration/defaults ───────────────────────────
    updated_options = dict(options)
    defaults_to_set = {
        "price_threshold_level": 5,
        "battery_charge_max_level": 100,
        "battery_discharge_min_level": 20,
        "grid_mode": "off",
        "power_level": 5,
        "safe_max_power": 0,
        "voltage_level": 58,
        "discharge_min_voltage": 50,
        "battery_capacity_kwh": 10,
        "efficiency_factor": 0.90,
        "daily_consumption_estimate": 10,
        "ems_strategy": "custom",
        "price_mode": "manual",
        "safe_power_management": "auto",
        "reserve_target_pct": 0,
        "arbitrage_price_delta": 0.0,
        "max_amperage_per_phase": 16,
        "battery_cycle_cost_eur_kwh": 0.0,
        "optimization_priority": "cost",
        "block_export_on_negative_price": "on",
        "charge_to_full_on_negative_price": "off",
        "discharge_to_make_room_for_negative_price": "off",
        "rule1_time_window": "manual",
        "rule1_weekday": "manual",
        CONF_REGISTER_SET: DEFAULT_REGISTER_SET,
        "update_interval": 10,
        # Flexible loads
        "flexible_load_1_enabled": "off",
        "flexible_load_1_name": "",
        "flexible_load_1_switch_entity": "",
        "flexible_load_1_power_kw": 3.7,
        "flexible_load_1_priority": 1,
        "flexible_load_1_current_entity": "",
        "flexible_load_1_current_steps": "",
        "flexible_load_1_phases": 1,
        "flexible_load_1_phase": "unknown",
        "flexible_load_1_voltage": 230,
        "flexible_load_1_default_current": 16,
        "ev_charge_strategy": "smart",
        "scheduler_engine": "greedy",
        "flexible_load_2_enabled": "off",
        "flexible_load_2_name": "",
        "flexible_load_2_switch_entity": "",
        "flexible_load_2_power_kw": 2.0,
        "flexible_load_2_priority": 2,
        "flexible_load_3_enabled": "off",
        "flexible_load_3_name": "",
        "flexible_load_3_switch_entity": "",
        "flexible_load_3_power_kw": 2.0,
        "flexible_load_3_priority": 3,
    }

    for key, default in defaults_to_set.items():
        if key not in updated_options:
            updated_options[key] = default

    # Engine default = GREEDY (reverted).  Greedy has a multi-month track
    # record and no solver dependency; MILP is opt-in until the day-simulator
    # harness validates it for determinism across all knobs.  Undo the earlier
    # auto-bump for installs that were AUTO-switched to MILP (marker set) —
    # surgical and once, so a user who DELIBERATELY selected MILP (no marker)
    # is never touched.
    if (updated_options.get("_scheduler_default_milp_done")
            and not updated_options.get("_scheduler_milp_reverted")):
        if updated_options.get("scheduler_engine") == "milp":
            updated_options["scheduler_engine"] = "greedy"
        updated_options["_scheduler_milp_reverted"] = True

    # The exact planner ("optimal", 19-31 Oct 2026) was REMOVED at the
    # maintainer's request (31 Oct 2026): two engines, greedy (default) and
    # MILP.  Anyone on "optimal" — or with an unknown value — goes to greedy.
    if updated_options.get("scheduler_engine") not in ("greedy", "milp"):
        updated_options["scheduler_engine"] = "greedy"
    updated_options.pop("_scheduler_optimal_migrated", None)

    # A monitoring-only model (no documented control registers) cannot be
    # driven by the EMS: keep it off, whatever an option or a strategy preset
    # stored, so the card never shows a plan the inverter cannot carry out.
    if inverter_model in MONITOR_ONLY_MODELS and updated_options.get("grid_mode") != "off":
        _LOGGER.warning(
            "%s is monitoring-only (its protocol defines no control registers) — "
            "EMS grid mode set to off", inverter_model)
        updated_options["grid_mode"] = "off"

    if updated_options != options:
        hass.config_entries.async_update_entry(entry, options=updated_options)

    # Diagnostic: surface the load-1 EV config.  An EV charger is recognised
    # from its current-control ENTITY (the EV Boost button + ev_charge_strategy
    # follow that); current_steps is OPTIONAL and only enables variable-amp
    # current stepping.  If a user reports "the EV Boost button disappeared",
    # this line tells us immediately what the persisted config actually has.
    _ev_current_entity = updated_options.get("flexible_load_1_current_entity", "")
    _ev_current_steps = updated_options.get("flexible_load_1_current_steps", "")
    _LOGGER.info(
        "Flex load 1 EV config: switch=%s current_entity=%s current_steps=%r "
        "→ EV charger %s, EV Boost button %s, current-stepping %s",
        updated_options.get("flexible_load_1_switch_entity", "") or "(unset)",
        _ev_current_entity or "(unset)",
        _ev_current_steps or "",
        "RECOGNISED" if _ev_current_entity else "NOT recognised",
        "shown" if _ev_current_entity else "hidden",
        "on" if _ev_current_steps else "OFF (add current steps for amp control)",
    )

    nordpool_entity = updated_options.get("nordpool_entity")
    nordpool_override = updated_options.get("nordpool_override")
    forecast_entity = updated_options.get("forecast_entity")
    consumption_override_entity = updated_options.get("consumption_override_entity")
    update_interval = updated_options["update_interval"]

    # ── 5. Hub management ──────────────────────────────────────────────────
    hubs = hass.data.setdefault(DOMAIN, {}).setdefault("hubs", {})

    if config[CONF_CONNECTION_TYPE] == CONNECTION_TYPE_SERIAL:
        port = config[CONF_SERIAL_PORT]
        baud = config.get(CONF_BAUDRATE, DEFAULT_BAUDRATE)
        parity = config.get(CONF_PARITY, DEFAULT_PARITY)
        stopbits = config.get(CONF_STOPBITS, DEFAULT_STOPBITS)
        bytesize = config.get(CONF_BYTESIZE, DEFAULT_BYTESIZE)
        hub_key = f"serial_{port}_{baud}_{parity}_{stopbits}_{bytesize}"

        if hub_key not in hubs:
            hubs[hub_key] = FelicitySerialHub(hass, port, baud, parity, stopbits, bytesize)
    else:  # TCP
        host = config[CONF_HOST]
        port = config[CONF_PORT]
        hub_key = f"tcp_{host}_{port}"

        if hub_key not in hubs:
            hubs[hub_key] = FelicityTcpHub(hass, host, port)

    hub = hubs[hub_key]

    # ── 6. Create & configure coordinator ──────────────────────────────────

    coordinator = HA_FelicityCoordinator(
        hass=hass,
        client=hub.client,
        slave_id=config[CONF_SLAVE_ID],
        register_map=selected_registers,          # ← now filtered!
        groups=register_groups,
        model_combined=model_config["combined"],
        inverter_model = inverter_model,
        config_entry=entry,
        nordpool_entity=nordpool_entity,
        nordpool_override=nordpool_override,
        forecast_entity=forecast_entity,
        consumption_override_entity=consumption_override_entity,
        update_interval=update_interval,
    )

    coordinator.config = config
    coordinator.hub_key = hub_key
    coordinator._last_register_set = register_set_key
    coordinator._last_options = dict(entry.options)  # snapshot for update_listener comparison

    # Expose the integration's manifest version (for the EMS card footer).
    # async_get_integration uses HA's cached manifest — no blocking file I/O.
    try:
        from homeassistant.loader import async_get_integration
        integration = await async_get_integration(hass, DOMAIN)
        coordinator.integration_version = str(integration.version)
    except Exception as err:
        _LOGGER.debug("Could not resolve integration version: %s", err)

    # MILP needs an LP solver that runs here; make sure HiGHS is there before
    # the first plan (pulp looks for it once, when it is first imported).
    if updated_options.get("scheduler_engine") == "milp":
        await async_ensure_lp_solver(hass)

    # First refresh
    await coordinator.async_config_entry_first_refresh()

    # Store coordinator for platforms
    hass.data[DOMAIN][entry.entry_id] = coordinator

    # Forward platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Auto-reload when options change (so new sensors appear without manual reboot)
    entry.async_on_unload(entry.add_update_listener(update_listener))

    # Services & frontend (once per domain)
    if "services_setup" not in hass.data[DOMAIN]:
        await async_setup_services(hass)
        hass.data[DOMAIN]["services_setup"] = True

    await async_install_frontend_resource(hass)
    await async_register_card(hass, entry)

    return True

# Service schemas.  Both services were registered without one, so a call with
# a missing or mistyped field failed inside the handler (KeyError / ValueError)
# instead of being refused with a message.  ALLOW_EXTRA: Home Assistant merges
# the call's target (entity_id, device_id, area_id ...) into the data.
WRITE_REGISTER_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): vol.Any(str, [str]),
        vol.Required("key"): vol.All(str, vol.Length(min=1)),
        vol.Required("value"): vol.Coerce(float),
    },
    extra=vol.ALLOW_EXTRA,
)
SET_SLOT_OVERRIDES_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): vol.Any(str, [str]),
        vol.Required("overrides"): vol.Any(str, dict),
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup_services(hass: HomeAssistant) -> None:
    async def handle_write_register(call: ServiceCall):
        entity_ids = call.data.get("entity_id")
        if not entity_ids:
            _LOGGER.error("write_register: entity_id required")
            return
    
        # Handle single string or list
        if isinstance(entity_ids, str):
            entity_ids = [entity_ids]
    
        key = call.data.get("key")
        if not isinstance(key, str) or not key:
            _LOGGER.error("write_register: key required")
            return
        # Whole numbers, like the register entities (HA_FelicityNumber writes
        # int(value) — maintainer decision): the value is in the register's
        # engineering units and the write path applies its scaling.
        try:
            value = int(call.data["value"])
        except (KeyError, TypeError, ValueError, OverflowError):
            _LOGGER.error("write_register: value must be a number, got %r",
                          call.data.get("value"))
            return
    
        for entity_id in entity_ids:
            entity_registry = er.async_get(hass)
            ent = entity_registry.async_get(entity_id)
            if not ent or ent.config_entry_id not in hass.data[DOMAIN]:
                _LOGGER.error("No Felicity config entry for entity %s", entity_id)
                continue
    
            coordinator = hass.data[DOMAIN][ent.config_entry_id]
            # Through the same path as the register entities: per-model
            # handling (TREX-5/10 vs ECO layout, IVGM's undefined registers,
            # the monitor-only refusal) lives in write_type_specific_register.
            # This called coordinator.async_write_register, which the
            # coordinator lost when the write logic moved to TypeSpecificHandler
            # (853c446, Jan 2026) — the service raised AttributeError in every
            # release that shipped it.
            success = await coordinator.TypeSpecificHandler.write_type_specific_register(key, value)
            if success:
                _LOGGER.info("Wrote %s = %s to %s", key, value, entity_id)
                await coordinator.async_request_refresh()
            else:
                _LOGGER.error("Failed to write %s = %s to %s", key, value, entity_id)
    
    # Administrators only: this writes a raw inverter register, with none of
    # the limits the register's own entity has.  Automations and scripts are
    # unaffected (a call without a user passes the check).  set_slot_overrides
    # stays open to every user — it is what a click on the EMS card calls.
    async_register_admin_service(
        hass, DOMAIN, "write_register", handle_write_register,
        schema=WRITE_REGISTER_SCHEMA,
    )

    async def handle_set_slot_overrides(call: ServiceCall):
        """Handle set_slot_overrides service — persists manual slot overrides from the card."""
        entity_ids = call.data.get("entity_id")
        if not entity_ids:
            _LOGGER.error("set_slot_overrides: entity_id required")
            return
        if isinstance(entity_ids, str):
            entity_ids = [entity_ids]

        overrides_raw = call.data.get("overrides", "{}")
        try:
            overrides = json.loads(overrides_raw) if isinstance(overrides_raw, str) else overrides_raw
        except (json.JSONDecodeError, TypeError):
            _LOGGER.error("set_slot_overrides: invalid overrides JSON")
            return
        # {"today": {...}, "tomorrow": {...}} — anything else (a list, a
        # number, a bare string) is refused here; the coordinator checks the
        # slot keys and actions themselves.
        if not isinstance(overrides, dict):
            _LOGGER.error(
                "set_slot_overrides: overrides must be an object with 'today' "
                "and/or 'tomorrow', got %s", type(overrides).__name__)
            return

        for entity_id in entity_ids:
            entity_registry = er.async_get(hass)
            ent = entity_registry.async_get(entity_id)
            if not ent or ent.config_entry_id not in hass.data[DOMAIN]:
                _LOGGER.error("No Felicity config entry for entity %s", entity_id)
                continue
            coordinator = hass.data[DOMAIN][ent.config_entry_id]
            # Stamps the date and persists to entry.options (survives restarts).
            coordinator.set_slot_overrides(overrides)
            _LOGGER.info("Set slot overrides for %s: %s", entity_id, overrides)

            await coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN, "set_slot_overrides", handle_set_slot_overrides,
        schema=SET_SLOT_OVERRIDES_SCHEMA,
    )

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False

    if coordinator:
        hub_key = coordinator.hub_key
        # Close hub only if no other entries use it
        remaining_entries = [
            e for e in hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != entry.entry_id
        ]
        if not any(
            hass.data[DOMAIN].get(e.entry_id).hub_key == hub_key
            for e in remaining_entries
            if hass.data[DOMAIN].get(e.entry_id)
        ):
            hub = hass.data[DOMAIN]["hubs"].pop(hub_key, None)
            if hub:
                await hub.close()

    return True


# The LP solver the MILP engine installs for itself.  pulp's bundled CBC is a
# glibc binary that cannot start in Home Assistant OS's Alpine (musl)
# container, and `pulp[cbc]` (cbcbox) ships glibc builds only; HiGHS has musl
# wheels and runs in-process.  It is NOT a manifest requirement: a failed
# install there would stop the whole integration loading on a platform
# without a wheel, for a solver only the opt-in MILP engine uses.
HIGHS_REQUIREMENT = "highspy>=1.7.0"


async def async_ensure_lp_solver(hass: HomeAssistant) -> bool:
    """Install HiGHS for the MILP engine when it is missing, through Home
    Assistant's own requirement installer (an HA update replaces the
    container, so a hand-installed package does not last; this puts it back on
    the next start).  Never raises: without it greedy runs."""
    import importlib
    import importlib.util

    if await hass.async_add_executor_job(importlib.util.find_spec, "highspy") is not None:
        return True
    try:
        from homeassistant.requirements import async_process_requirements

        await async_process_requirements(hass, f"{DOMAIN} MILP solver", [HIGHS_REQUIREMENT])
        await hass.async_add_executor_job(importlib.invalidate_caches)
    except Exception as err:
        _LOGGER.warning(
            "Could not install the HiGHS solver (%s) for the MILP engine: %s — "
            "greedy runs instead", HIGHS_REQUIREMENT, err)
        return False
    _LOGGER.info("Installed the HiGHS solver (%s) for the MILP engine", HIGHS_REQUIREMENT)
    return True


async def update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update — only reload when structural options change.

    Structural options (entity references, register set, interval) require a
    reload to create/remove entities. Runtime options (price level, power level,
    grid_mode, etc.) are picked up by the coordinator on the next poll cycle.
    """
    STRUCTURAL_KEYS = {
        CONF_REGISTER_SET,
        "update_interval",
        "nordpool_entity",
        "nordpool_override",
        "forecast_entity",
        "forecast_entity_tomorrow",
        "consumption_override_entity",
    }

    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is None:
        await hass.config_entries.async_reload(entry.entry_id)
        return

    old_opts = coordinator._last_options if hasattr(coordinator, "_last_options") else {}
    new_opts = dict(entry.options)

    structural_changed = any(
        old_opts.get(k) != new_opts.get(k) for k in STRUCTURAL_KEYS
    )

    # Save current options for next comparison
    coordinator._last_options = new_opts

    if new_opts.get("scheduler_engine") == "milp" and old_opts.get("scheduler_engine") != "milp":
        # Switched to MILP while running: install its solver now; pulp only
        # sees a newly installed HiGHS after a restart.
        if await async_ensure_lp_solver(hass):
            _LOGGER.info("MILP selected — restart Home Assistant once if the engine "
                         "chip still shows a fallback")

    if structural_changed:
        _LOGGER.info("Structural option changed — reloading integration")
        await hass.config_entries.async_reload(entry.entry_id)
    else:
        _LOGGER.debug("Runtime option changed — will take effect on next poll cycle")


class FelicitySerialHub:
    """Manages a single serial connection shared across meters."""

    def __init__(
        self,
        hass: HomeAssistant,
        port: str,
        baudrate: int,
        parity: str,
        stopbits: int,
        bytesize: int,
    ):
        """Initialize the serial hub."""
        self.hass = hass
        self.port = port
        self.baudrate = baudrate
        self.parity = parity
        self.stopbits = stopbits
        self.bytesize = bytesize
        self.client = AsyncModbusSerialClient(
            port=port,
            baudrate=baudrate,
            parity=parity,
            stopbits=stopbits,
            bytesize=bytesize,
            timeout=5,
        )

    async def close(self):
        """Close the connection safely."""
        if self.client is not None:
            if self.client.connected:
                try:
                    self.client.close()
                except Exception:
                    _LOGGER.exception("Unexpected error closing Felicity connection for serial")
            self.client = None

class FelicityTcpHub:
    """Manages a single TCP connection shared across meters."""

    def __init__(self, hass: HomeAssistant, host: str, port: int):
        """Initialize the TCP hub."""
        self.hass = hass
        self.host = host
        self.port = port
        self.client = AsyncModbusTcpClient(
            host=host,
            port=port,
            timeout=5,
        )

    async def close(self):
        """Close the connection safely."""
        if self.client is not None:
            if self.client.connected:
                try:
                    self.client.close()
                except Exception:
                    _LOGGER.exception("Unexpected error closing Felicity connection for tcp")
            self.client = None
