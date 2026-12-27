"""Config flow for Felicity integration."""

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector
from pymodbus.client import AsyncModbusSerialClient, AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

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
    CONNECTION_TYPE_TCP,
    DEFAULT_BAUDRATE,
    DEFAULT_BYTESIZE,
    DEFAULT_INVERTER_MODEL,
    DEFAULT_PARITY,
    DEFAULT_REGISTER_SET,
    DEFAULT_SLAVE_ID,
    DEFAULT_STOPBITS,
    DEFAULT_TCP_PORT,
    DOMAIN,
    INVERTER_MODEL_IVAM_SIX,
    INVERTER_MODEL_IVGM_EIGHT,
    INVERTER_MODEL_IVGM_FIFTEEN,
    INVERTER_MODEL_IVGM_FIFTY,
    INVERTER_MODEL_IVGM_HUNDRED,
    INVERTER_MODEL_IVGM_TEN,
    INVERTER_MODEL_IVGM_TWENTY,
    INVERTER_MODEL_TREX_FIFTY,
    INVERTER_MODEL_TREX_FIVE,
    INVERTER_MODEL_TREX_SIX,
    INVERTER_MODEL_TREX_TEN,
    INVERTER_MODEL_TREX_TWENTY_FIVE,
    MODEL_REGISTRY,
    REGISTER_SET_BASIC,
    REGISTER_SET_BASIC_PLUS,
    REGISTER_SET_FULL,
)

_LOGGER = logging.getLogger(__name__)


def _list_serial_ports() -> list:
    """The serial ports pyserial can see (blocking; run it in the executor).

    pyserial is imported HERE, not at module level: this module also holds the
    TCP setup, the reconfigure step and the options flow, and a module-level
    `import serial` made all of them fail to load on an installation without
    pyserial.  Without it the list is empty and a serial setup cannot proceed.
    """
    try:
        from serial.tools import list_ports
    except ImportError:
        _LOGGER.warning(
            "pyserial is not installed — no serial ports can be listed; "
            "a TCP connection can still be set up")
        return []
    return list(list_ports.comports())


class HA_FelicityConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Felicity."""

    VERSION = 1

    def __init__(self):
        """Initialize the config flow."""
        self._connection_type = None
        self._user_input = {}


    def _get_default_options(self) -> dict:
        """Return default options, using values from first step if available."""
        return {
            "price_threshold_level": self._user_input.get("price_threshold_level", 5),
            "battery_charge_max_level": self._user_input.get("battery_charge_max_level", 100),
            "battery_discharge_min_level": self._user_input.get("battery_discharge_min_level", 20),
            "grid_mode": self._user_input.get("grid_mode", "off"),
            "power_level": self._user_input.get("power_level", 5),
            "safe_max_power": self._user_input.get("safe_max_power", 0),
            "voltage_level": self._user_input.get("voltage_level", 58),
            "discharge_min_voltage": self._user_input.get("discharge_min_voltage", 50),
            "update_interval": self._user_input.get("update_interval", 10),
            "battery_capacity_kwh": self._user_input.get("battery_capacity_kwh", 10),
            "efficiency_factor": self._user_input.get("efficiency_factor", 0.90),
            "daily_consumption_estimate": self._user_input.get("daily_consumption_estimate", 10),
            "reserve_target_pct": self._user_input.get("reserve_target_pct", 0),
            "arbitrage_price_delta": self._user_input.get("arbitrage_price_delta", 0.0),
            CONF_REGISTER_SET: self._user_input.get(CONF_REGISTER_SET, DEFAULT_REGISTER_SET),
            "nordpool_entity": self._user_input.get("nordpool_entity"),
            "nordpool_override": self._user_input.get("nordpool_override"),
            "forecast_entity": self._user_input.get("forecast_entity"),
            "forecast_entity_tomorrow": self._user_input.get("forecast_entity_tomorrow"),
            "consumption_override_entity": self._user_input.get("consumption_override_entity"),
            "ems_strategy": self._user_input.get("ems_strategy", "custom"),
            "price_mode": self._user_input.get("price_mode", "manual"),
            "max_amperage_per_phase": self._user_input.get("max_amperage_per_phase", 16),
            "safe_power_management": self._user_input.get("safe_power_management", "auto"),
            "battery_cycle_cost_eur_kwh": self._user_input.get("battery_cycle_cost_eur_kwh", 0.0),
            "optimization_priority": self._user_input.get("optimization_priority", "cost"),
            "block_export_on_negative_price": self._user_input.get("block_export_on_negative_price", "on"),
            "charge_to_full_on_negative_price": self._user_input.get("charge_to_full_on_negative_price", "off"),
            "discharge_to_make_room_for_negative_price": self._user_input.get("discharge_to_make_room_for_negative_price", "off"),
            "rule1_time_window": self._user_input.get("rule1_time_window", "manual"),
            "rule1_weekday": self._user_input.get("rule1_weekday", "manual"),
            # Flexible loads (1-3)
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
    
    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry):
        """Get the options flow for this handler."""
        return FelicityOptionsFlowHandler(config_entry)
        
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Handle connection type selection."""
        current_nordpool = None
        # Only access config_entry if reconfiguring (it exists)
        default_model = (
            user_input.get(CONF_INVERTER_MODEL, DEFAULT_INVERTER_MODEL)
            if user_input else DEFAULT_INVERTER_MODEL
        )
        if getattr(self, "config_entry", None):
            current_nordpool = self.config_entry.options.get("nordpool_entity")
        if user_input is not None:
            self._connection_type = user_input[CONF_CONNECTION_TYPE]
            self._user_input = user_input
            # Store initial common options to pass forward if needed, 
            # though usually we just collect them in the final step.
            if self._connection_type == CONNECTION_TYPE_SERIAL:
                return await self.async_step_serial()
            else:
                return await self.async_step_tcp()
        data_schema = vol.Schema(
            {
                vol.Required(CONF_CONNECTION_TYPE, default=CONNECTION_TYPE_SERIAL): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=CONNECTION_TYPE_SERIAL, label="Serial (RS485)"),
                            selector.SelectOptionDict(value=CONNECTION_TYPE_TCP, label="TCP/IP (Modbus TCP)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(CONF_INVERTER_MODEL, default=default_model): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            # Felicity's protocol document for these is titled
                            # IVGM5048 / IVGM10048 (trex_documented_registers.json),
                            # and its machine-code table lists the IVGM6048 too —
                            # same register layout, so the same entries.  Not to
                            # be confused with the IVGM-8K/15K/20K below, which
                            # use the T-REX-25/50 layout.
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_TREX_FIVE,
                                label=f"{INVERTER_MODEL_TREX_FIVE} / IVGM5048"),
                            # Register-identical to the 5K; only the rating differs.
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_TREX_SIX,
                                label=f"{INVERTER_MODEL_TREX_SIX} / IVGM6048"),
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_TREX_TEN,
                                label=f"{INVERTER_MODEL_TREX_TEN} / IVGM10048"),
                            selector.SelectOptionDict(value=INVERTER_MODEL_TREX_TWENTY_FIVE, label=INVERTER_MODEL_TREX_TWENTY_FIVE),
                            selector.SelectOptionDict(value=INVERTER_MODEL_TREX_FIFTY, label=INVERTER_MODEL_TREX_FIFTY),
                            # The T-REX-50 layout with power in 0.01 kW (#237).
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_IVGM_FIFTY,
                                label=f"{INVERTER_MODEL_IVGM_FIFTY} (T-REX-50 layout)"),
                            # IVGM family — PROVISIONAL, built from the 8K RS485
                            # protocol document and not yet hardware-validated.
                            # The label says so, so nobody picks one expecting
                            # the same maturity as a T-REX.
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_IVGM_EIGHT,
                                label=f"{INVERTER_MODEL_IVGM_EIGHT} (1-phase, provisional)"),
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_IVGM_TEN,
                                label=f"{INVERTER_MODEL_IVGM_TEN} (3-phase, provisional)"),
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_IVGM_FIFTEEN,
                                label=f"{INVERTER_MODEL_IVGM_FIFTEEN} (3-phase, provisional)"),
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_IVGM_TWENTY,
                                label=f"{INVERTER_MODEL_IVGM_TWENTY} (3-phase, provisional)"),
                            # 9600 baud per its protocol; read-only — no EMS control
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_IVAM_SIX,
                                label=f"{INVERTER_MODEL_IVAM_SIX} (monitoring only, 9600 baud, provisional)"),
                            # 10 kW 3-phase, HIGH-VOLTAGE battery; reads like a
                            # T-REX-10 but is not register-identical (issue #206).
                            # Monitoring only, at the user's own risk.
                            selector.SelectOptionDict(
                                value=INVERTER_MODEL_IVGM_HUNDRED,
                                label=f"{INVERTER_MODEL_IVGM_HUNDRED} (10 kW HV, monitoring only, provisional — own risk)"),
                            # Future models go here
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional("update_interval", default=10): vol.All(vol.Coerce(int), vol.Range(min=5, max=300)),
                vol.Optional(CONF_REGISTER_SET, default=DEFAULT_REGISTER_SET): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value=REGISTER_SET_BASIC, label="Basic"),
                            selector.SelectOptionDict(value=REGISTER_SET_BASIC_PLUS, label="Basic+"),
                            selector.SelectOptionDict(value=REGISTER_SET_FULL, label="Full"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    "nordpool_entity",
                    description={"suggested_value": current_nordpool},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain="sensor",
                            device_class=SensorDeviceClass.MONETARY,
                            multiple=False,
                        )
                    )
                ),
            }
        )

        return self.async_show_form(step_id="user", data_schema=data_schema)

    async def async_step_serial(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Handle serial connection configuration."""
        errors = {}

        # Discover serial ports
        ports = await self.hass.async_add_executor_job(_list_serial_ports)
        port_options = [
            selector.SelectOptionDict(
                value=port.device,
                label=(
                    f"{port.device} - {port.description or 'Unknown device'}"
                    + (f" ({port.manufacturer})" if port.manufacturer else "")
                ),
            )
            for port in ports if port.device
        ]
        port_options.sort(key=lambda x: x["value"])
        selected_model = self._user_input.get(
            CONF_INVERTER_MODEL, DEFAULT_INVERTER_MODEL
        )
        data_schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default="Felicity Inverter"): str,
                vol.Required(CONF_SERIAL_PORT): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=port_options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_SLAVE_ID, default=DEFAULT_SLAVE_ID): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=247)
                ),
                vol.Required(CONF_BAUDRATE, default=DEFAULT_BAUDRATE): vol.In(
                    [2400, 4800, 9600, 19200, 38400]
                ),
                vol.Required(CONF_PARITY, default=DEFAULT_PARITY): vol.In(
                    ["N", "E", "O"]
                ),
                vol.Required(CONF_STOPBITS, default=DEFAULT_STOPBITS): vol.In(
                    [1, 2]
                ),
                vol.Required(CONF_BYTESIZE, default=DEFAULT_BYTESIZE): vol.In(
                    [7, 8]
                ),
            }
        )

        if user_input is not None:
            # One entry per inverter: a second entry for the same port and
            # slave id would be a second control loop writing the same Rule 1.
            # Before the try — the abort must not be caught as "unknown".
            self._async_abort_entries_match({
                CONF_SERIAL_PORT: user_input[CONF_SERIAL_PORT],
                CONF_SLAVE_ID: user_input[CONF_SLAVE_ID],
            })
            try:
                # Merge data from previous step if we stored it, or just rely on defaults/hidden fields if simpler.
                # Here we reconstruct the full config.
                final_data = {
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_SERIAL,
                    CONF_NAME: user_input[CONF_NAME],
                    CONF_SERIAL_PORT: user_input[CONF_SERIAL_PORT],
                    CONF_SLAVE_ID: user_input[CONF_SLAVE_ID],
                    CONF_BAUDRATE: user_input[CONF_BAUDRATE],
                    CONF_PARITY: user_input[CONF_PARITY],
                    CONF_STOPBITS: user_input[CONF_STOPBITS],
                    CONF_BYTESIZE: user_input[CONF_BYTESIZE],
                    CONF_INVERTER_MODEL: selected_model,
                }
                
                await self._async_test_serial_connection(final_data)

                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data=final_data,
                    options=self._get_default_options(),
                )

            except ConnectionError:
                errors["base"] = "cannot_connect"
            except ModbusException:
                errors["base"] = "read_error"
            except ValueError:
                errors["base"] = "read_error"
            except Exception:
                errors["base"] = "unknown"
                _LOGGER.exception("Unexpected error during Felicity serial setup")

        return self.async_show_form(step_id="serial", data_schema=data_schema, errors=errors)

    async def async_step_tcp(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Handle TCP connection configuration."""
        errors = {}
        selected_model = self._user_input.get(
            CONF_INVERTER_MODEL, DEFAULT_INVERTER_MODEL
        )
        data_schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default="Felicity Inverter"): str,
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_TCP_PORT): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Required(CONF_SLAVE_ID, default=DEFAULT_SLAVE_ID): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=247)
                ),
            }
        )

        if user_input is not None:
            # One entry per inverter (several inverters behind one gateway
            # differ in slave id).  Before the try, as in the serial step.
            self._async_abort_entries_match({
                CONF_HOST: user_input[CONF_HOST],
                CONF_PORT: user_input[CONF_PORT],
                CONF_SLAVE_ID: user_input[CONF_SLAVE_ID],
            })
            try:
                final_data = {
                    CONF_CONNECTION_TYPE: CONNECTION_TYPE_TCP,
                    CONF_NAME: user_input[CONF_NAME],
                    CONF_HOST: user_input[CONF_HOST],
                    CONF_PORT: user_input[CONF_PORT],
                    CONF_SLAVE_ID: user_input[CONF_SLAVE_ID],
                    CONF_INVERTER_MODEL: selected_model,
                }

                await self._async_test_tcp_connection(final_data)

                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data=final_data,
                    options=self._get_default_options(),
                )

            except ConnectionError:
                errors["base"] = "cannot_connect"
            except ModbusException:
                errors["base"] = "read_error"
            except ValueError:
                errors["base"] = "read_error"
            except Exception:
                errors["base"] = "unknown"
                _LOGGER.exception("Unexpected error during Felicity TCP setup")

        return self.async_show_form(step_id="tcp", data_schema=data_schema, errors=errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Change how Home Assistant reaches the inverter, in place.

        Settings → Devices & services → Felicity → ⋮ → Reconfigure.  A router
        that hands the Modbus gateway a new address used to mean deleting the
        integration and adding it again — losing its options, its EMS tuning
        and its statistics' continuity.  Only the LINK changes here: host, port
        and slave id for TCP; port, slave id and line settings for serial.  The
        connection type, the inverter model and the name stay (a different
        model is a different register map, i.e. different entities).

        The new settings are tested the way setup tests them, and stored only
        when the inverter answers; the entry then reloads on its own (the
        options update listener reloads only for option changes, and this
        changes ``data``).
        """
        entry = self._get_reconfigure_entry()
        data = dict(entry.data)
        serial_link = data.get(CONF_CONNECTION_TYPE) == CONNECTION_TYPE_SERIAL
        errors: dict[str, str] = {}

        if user_input is not None:
            candidate = {**data, **user_input}
            # Entries from before the model field default to it at setup too.
            candidate.setdefault(CONF_INVERTER_MODEL, DEFAULT_INVERTER_MODEL)
            try:
                if serial_link:
                    await self._async_test_serial_connection(candidate)
                else:
                    await self._async_test_tcp_connection(candidate)
            except ConnectionError:
                errors["base"] = "cannot_connect"
            except (ModbusException, ValueError):
                errors["base"] = "read_error"
            except Exception:
                errors["base"] = "unknown"
                _LOGGER.exception("Unexpected error while testing the new Felicity connection")
            else:
                _LOGGER.info(
                    "Felicity '%s': connection changed to %s", entry.title,
                    self._describe_link(candidate))
                return self.async_update_reload_and_abort(entry, data_updates=user_input)

        shown = {**data, **(user_input or {})}
        if serial_link:
            schema = await self._serial_link_schema(shown)
        else:
            schema = self._tcp_link_schema(shown)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "name": entry.title, "current": self._describe_link(data)},
        )

    @staticmethod
    def _describe_link(data: dict[str, Any]) -> str:
        if data.get(CONF_CONNECTION_TYPE) == CONNECTION_TYPE_SERIAL:
            return (f"{data.get(CONF_SERIAL_PORT)} @ {data.get(CONF_BAUDRATE, DEFAULT_BAUDRATE)}, "
                    f"slave {data.get(CONF_SLAVE_ID, DEFAULT_SLAVE_ID)}")
        return (f"{data.get(CONF_HOST)}:{data.get(CONF_PORT, DEFAULT_TCP_PORT)}, "
                f"slave {data.get(CONF_SLAVE_ID, DEFAULT_SLAVE_ID)}")

    @staticmethod
    def _tcp_link_schema(current: dict[str, Any]) -> vol.Schema:
        """The TCP link fields, filled in with what the entry uses now."""
        return vol.Schema(
            {
                vol.Required(CONF_HOST, default=current.get(CONF_HOST, "")): str,
                vol.Required(CONF_PORT, default=current.get(CONF_PORT, DEFAULT_TCP_PORT)): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Required(CONF_SLAVE_ID, default=current.get(CONF_SLAVE_ID, DEFAULT_SLAVE_ID)): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=247)
                ),
            }
        )

    async def _serial_link_schema(self, current: dict[str, Any]) -> vol.Schema:
        """The serial link fields, filled in with what the entry uses now.

        The current port is offered even when the scan does not list it (a
        by-id path, or an adapter unplugged right now), and a path can be
        typed, so the form never forces a different port.
        """
        ports = await self.hass.async_add_executor_job(_list_serial_ports)
        port_options = [
            selector.SelectOptionDict(
                value=port.device,
                label=(
                    f"{port.device} - {port.description or 'Unknown device'}"
                    + (f" ({port.manufacturer})" if port.manufacturer else "")
                ),
            )
            for port in ports if port.device
        ]
        now = current.get(CONF_SERIAL_PORT)
        if now and all(opt["value"] != now for opt in port_options):
            port_options.append(selector.SelectOptionDict(value=now, label=f"{now} (current)"))
        port_options.sort(key=lambda x: x["value"])
        return vol.Schema(
            {
                vol.Required(CONF_SERIAL_PORT, default=now or vol.UNDEFINED): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=port_options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                        custom_value=True,
                    )
                ),
                vol.Required(CONF_SLAVE_ID, default=current.get(CONF_SLAVE_ID, DEFAULT_SLAVE_ID)): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=247)
                ),
                vol.Required(CONF_BAUDRATE, default=current.get(CONF_BAUDRATE, DEFAULT_BAUDRATE)): vol.In(
                    [2400, 4800, 9600, 19200, 38400]
                ),
                vol.Required(CONF_PARITY, default=current.get(CONF_PARITY, DEFAULT_PARITY)): vol.In(
                    ["N", "E", "O"]
                ),
                vol.Required(CONF_STOPBITS, default=current.get(CONF_STOPBITS, DEFAULT_STOPBITS)): vol.In(
                    [1, 2]
                ),
                vol.Required(CONF_BYTESIZE, default=current.get(CONF_BYTESIZE, DEFAULT_BYTESIZE)): vol.In(
                    [7, 8]
                ),
            }
        )

    async def _async_test_serial_connection(self, data: dict[str, Any]) -> None:
        """Test serial connection to the Felicity meter."""
        client = None
        try:
            inverter_model = data[CONF_INVERTER_MODEL]
            model_config = MODEL_REGISTRY.get(inverter_model, MODEL_REGISTRY[DEFAULT_INVERTER_MODEL])
            first_reg = model_config["default_first_reg"]
            slave_id = data.get(CONF_SLAVE_ID, 1)            
            client = AsyncModbusSerialClient(
                port=data[CONF_SERIAL_PORT],
                baudrate=data[CONF_BAUDRATE],
                parity=data.get(CONF_PARITY, DEFAULT_PARITY),
                stopbits=data.get(CONF_STOPBITS, DEFAULT_STOPBITS),
                bytesize=data.get(CONF_BYTESIZE, DEFAULT_BYTESIZE),
                timeout=5,
            )
            
            await client.connect()
            if not client.connected:
                raise ConnectionError("Failed to open serial port")
    
            result = await client.read_holding_registers(
                address=first_reg, count=1, device_id=int(slave_id)
            )
            
            if result.isError():
                raise ModbusException(f"Modbus read error: {result}")
                
            if len(result.registers) != 1:
                raise ValueError("Invalid response: expected 1 register")
    
        finally:
            if client is not None:
                try:
                    client.close()  # synchronous in pymodbus 3.x
                except Exception as err:
                    _LOGGER.debug("Error closing Modbus Serial client: %s", err)

    async def _async_test_tcp_connection(self, data: dict[str, Any]) -> None:
        """Test TCP connection to the Felicity meter."""
        client = None
        try:
            inverter_model = data[CONF_INVERTER_MODEL]
            model_config = MODEL_REGISTRY.get(inverter_model, MODEL_REGISTRY[DEFAULT_INVERTER_MODEL])
            first_reg = model_config["default_first_reg"]
            slave_id = data.get(CONF_SLAVE_ID, 1)        
            client = AsyncModbusTcpClient(
                host=data[CONF_HOST],
                port=data[CONF_PORT],
                timeout=5,
            )
    
            await client.connect()
            if not client.connected:
                raise ConnectionError(f"Failed to connect to {data[CONF_HOST]}:{data[CONF_PORT]}")
    
            result = await client.read_holding_registers(
                address=first_reg, count=1, device_id=int(slave_id)
            )
    
            if result.isError():
                raise ModbusException(f"Modbus read error: {result}")
    
            if len(result.registers) != 1:
                # Note: Testing 1 register here for consistency with serial test
                raise ValueError("Invalid response: expected 1 register")
    
        finally:
            if client is not None:
                try:
                    client.close()  # synchronous in pymodbus 3.x
                except Exception as err:
                    _LOGGER.debug("Error closing Modbus TCP client: %s", err)


class FelicityOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options flow for the integration."""

    def __init__(self, config_entry: ConfigEntry):
        """Initialize options flow."""
        # self.config_entry = config_entry  # read only!! HA config fails if this is not removed!

    # Optional entity pickers.  (Kept for reference; NO LONGER force-cleared on
    # absence — see async_step_init.)
    _OPTIONAL_ENTITY_KEYS = (
        "nordpool_entity",
        "nordpool_override",
        "forecast_entity",
        "forecast_entity_tomorrow",
        "consumption_override_entity",
        "flexible_load_1_switch_entity",
        "flexible_load_1_current_entity",
        "flexible_load_2_switch_entity",
        "flexible_load_3_switch_entity",
    )

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Manage the options."""
        try:
            my_options = dict(self.config_entry.options)
            if user_input is not None:
                # Merge the submitted form onto the EXISTING options.  We do NOT
                # force-clear optional entity pickers that are absent from
                # user_input: the HA frontend can omit an UNTOUCHED
                # suggested-value optional entity selector, so force-clearing on
                # absence wiped every entity assignment the user didn't re-touch
                # on any unrelated Save.  Real customer symptom: opening Settings
                # to change one thing silently cleared
                # `flexible_load_1_current_entity`, which flipped the EV charger
                # off (is_ev_charger=False) and made the EV Boost button vanish;
                # likewise it could drop the Nordpool / forecast entities.  An
                # EXPLICIT clear still works — the frontend submits a cleared
                # picker as None/"" (present in user_input), so `.update()`
                # applies it — but an untouched assignment is now preserved.
                my_options.update(user_input)
                return self.async_create_entry(title="", data=my_options)
            # Get current values from options (with defaults)
            current_register_set = my_options.get(CONF_REGISTER_SET, DEFAULT_REGISTER_SET)
            current_interval = my_options.get("update_interval", 10)
            current_nordpool = my_options.get("nordpool_entity")
            nordpool_override = my_options.get("nordpool_override")
            current_forecast = my_options.get("forecast_entity")
            current_forecast_tomorrow = my_options.get("forecast_entity_tomorrow")
            current_consumption_override = my_options.get("consumption_override_entity")
            current_fl1_switch = my_options.get("flexible_load_1_switch_entity")
            current_fl1_current = my_options.get("flexible_load_1_current_entity")
            current_fl2_switch = my_options.get("flexible_load_2_switch_entity")
            current_fl3_switch = my_options.get("flexible_load_3_switch_entity")
        except Exception:
            _LOGGER.exception("Error with options")

        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_REGISTER_SET,
                    default=current_register_set,
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(
                                value=REGISTER_SET_BASIC,
                                label="Basic (Essential sensors, fastest, low overhead)",
                            ),
                            selector.SelectOptionDict(
                                value=REGISTER_SET_BASIC_PLUS,
                                label="Basic+ (adds VA, PF, neutral, if you need it)",
                            ),
                            selector.SelectOptionDict(
                                value=REGISTER_SET_FULL,
                                label="Full (All registers, slowest, heavy)",
                            ),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    "update_interval",
                    default=current_interval,
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=5, max=300),  # 5 seconds to 5 minutes
                ),
                vol.Optional(
                    "nordpool_entity",
                    description={"suggested_value": current_nordpool},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain="sensor",
                            device_class=SensorDeviceClass.MONETARY,
                            multiple=False,
                        )
                    )
                ),
                vol.Optional(
                    "nordpool_override",
                    description={"suggested_value": nordpool_override},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain="sensor",
                            multiple=False,
                        )
                    )
                ),
                vol.Optional(
                    "forecast_entity",
                    description={"suggested_value": current_forecast},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain="sensor",
                            multiple=False,
                        )
                    )
                ),
                vol.Optional(
                    "forecast_entity_tomorrow",
                    description={"suggested_value": current_forecast_tomorrow},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain="sensor",
                            multiple=False,
                        )
                    )
                ),
                vol.Optional(
                    "consumption_override_entity",
                    description={"suggested_value": current_consumption_override},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain="sensor",
                            multiple=False,
                        )
                    )
                ),
                # Flexible load entity assignments. Assigning a switch entity
                # enables the load's other configuration entities on the device.
                vol.Optional(
                    "flexible_load_1_switch_entity",
                    description={"suggested_value": current_fl1_switch},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain=["switch", "input_boolean", "light"],
                            multiple=False,
                        )
                    )
                ),
                vol.Optional(
                    "flexible_load_1_current_entity",
                    description={"suggested_value": current_fl1_current},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain=["number", "select", "input_number", "input_select"],
                            multiple=False,
                        )
                    )
                ),
                vol.Optional(
                    "flexible_load_2_switch_entity",
                    description={"suggested_value": current_fl2_switch},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain=["switch", "input_boolean", "light"],
                            multiple=False,
                        )
                    )
                ),
                vol.Optional(
                    "flexible_load_3_switch_entity",
                    description={"suggested_value": current_fl3_switch},
                ): vol.Maybe(
                    selector.EntitySelector(
                        selector.EntitySelectorConfig(
                            domain=["switch", "input_boolean", "light"],
                            multiple=False,
                        )
                    )
                ),
            }
        )

        return self.async_show_form(step_id="init", data_schema=data_schema)
