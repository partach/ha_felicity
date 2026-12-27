"""Number entities for the Felicity integration."""
from __future__ import annotations

import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_INVERTER_MODEL,
    DEFAULT_INVERTER_MODEL,
    DOMAIN,
    INVERTER_MAX_POWER_KW,
)
from .coordinator import HA_FelicityCoordinator

_LOGGER = logging.getLogger(__name__)

#: Polls in a row that must agree before the battery's voltage class (48 V or
#: high-voltage) is believed.  One wrong reading (raw 0x7FFF = 3276.7 V) used to
#: switch the range and rewrite the stored voltage settings: 58 / 50 V became
#: 300 / 300 and, one poll later, 60 / 60.
VOLTAGE_CLASS_CONFIRM_POLLS = 3
#: From this voltage up the pack is high-voltage.
HV_BATTERY_MIN_V = 300
#: Above this (or at/below 0) a reading is not a battery voltage at all.
MAX_BATTERY_V = 1000


class _BatteryVoltageClass:
    """The battery's voltage class, changed only by readings that hold."""

    def __init__(self) -> None:
        self.is_high_voltage: bool | None = None  # None until confirmed
        self._candidate: bool | None = None
        self._polls = 0

    def update(self, voltage) -> bool | None:
        """Take one poll's battery voltage; return the confirmed class."""
        if (isinstance(voltage, bool) or not isinstance(voltage, (int, float))
                or not 0 < voltage <= MAX_BATTERY_V):
            return self.is_high_voltage  # impossible reading: not counted
        is_hv = voltage >= HV_BATTERY_MIN_V
        if is_hv == self.is_high_voltage:
            self._candidate, self._polls = None, 0
            return self.is_high_voltage
        if is_hv != self._candidate:
            self._candidate, self._polls = is_hv, 0
        self._polls += 1
        if self._polls >= VOLTAGE_CLASS_CONFIRM_POLLS:
            self.is_high_voltage = is_hv
            self._candidate, self._polls = None, 0
        return self.is_high_voltage


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities
):
    """Set up Felicity number entities based on the coordinator data."""
    coordinator: HA_FelicityCoordinator = hass.data[DOMAIN][entry.entry_id]

    entities = []

    # Common device_info for all entities from this entry
    device_info = DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title or "Felicity Inverter",
        manufacturer="Felicity Solar",
        model=entry.data.get(CONF_INVERTER_MODEL, DEFAULT_INVERTER_MODEL),
        configuration_url=f"homeassistant://config/integrations/integration/{entry.entry_id}",
    )

    # Register-based number entities (from coordinator register_map)
    entities.extend([
        HA_FelicityNumber(coordinator, entry, key, info)
        for key, info in coordinator.register_map.items()
        if info.get("type") == "number"
    ])

    # Internal configuration number entities (stored in entry.options)
    entities.extend([
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="price_threshold_level",
            name="Price Threshold Level",
            min_val=1,
            max_val=10,
            step=1,
            icon="mdi:currency-eur",
            default_value=5,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="power_level",
            name="Power Level",
            min_val=1,
            max_val=INVERTER_MAX_POWER_KW.get(
                entry.data.get(CONF_INVERTER_MODEL, DEFAULT_INVERTER_MODEL), 10
            ),
            step=0.5,
            icon="mdi:battery-plus-variant",
            default_value=5,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="voltage_level",
            name="Voltage Level",
            min_val=50,
            max_val=58,
            step=1,
            icon="mdi:gauge",
            dynamic_range=True,
            default_value=58,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="discharge_min_voltage",
            name="Discharge Min Voltage",
            min_val=48,
            max_val=55,
            step=1,
            icon="mdi:gauge-low",
            dynamic_range=True,
            default_value=50,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="battery_charge_max_level",
            name="Battery Charge Max Level",
            min_val=30,
            max_val=100,
            step=1,
            unit="%",
            icon="mdi:battery-charging-100",
            device_class="battery",
            default_value=100,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="battery_discharge_min_level",
            name="Battery Discharge Min Level",
            min_val=10,
            max_val=70,
            step=1,
            unit="%",
            icon="mdi:battery-charging-20",
            device_class="battery",
            default_value=20,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="max_amperage_per_phase",
            name="Max Amperage Per Phase",
            min_val=10,
            max_val=63,
            step=1,
            unit="A",
            icon="mdi:sine-wave",
            device_class="current",
            default_value=16,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="battery_capacity_kwh",
            name="Battery Capacity",
            min_val=1,
            max_val=200,
            step=1,
            unit="kWh",
            icon="mdi:battery-heart-variant",
            device_class="energy",
            default_value=10,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="efficiency_factor",
            name="Battery Efficiency Factor",
            min_val=0.70,
            max_val=1.0,
            step=0.01,
            icon="mdi:percent-circle-outline",
            default_value=0.90,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="daily_consumption_estimate",
            name="Daily Consumption Estimate",
            min_val=0,
            max_val=120,
            step=0.5,
            unit="kWh",
            icon="mdi:home-lightning-bolt",
            device_class="energy",
            default_value=10,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="reserve_target_pct",
            name="Reserve Target",
            min_val=0,
            max_val=100,
            step=5,
            unit="%",
            icon="mdi:battery-lock",
            default_value=0,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="arbitrage_price_delta",
            name="Arbitrage Price Delta",
            min_val=0,
            max_val=0.50,
            step=0.01,
            unit="€/kWh",
            icon="mdi:cash-multiple",
            default_value=0.0,
        ),
        HA_FelicityInternalNumber(
            coordinator,
            entry,
            option_key="battery_cycle_cost_eur_kwh",
            name="Battery Cycle Cost",
            min_val=0,
            max_val=0.50,
            step=0.01,
            unit="€/kWh",
            icon="mdi:battery-clock",
            default_value=0.0,
        ),
    ])

    # Flexible load number entities. Gated on a switch entity being assigned
    # to the load (assigned via the options flow).
    for i in range(1, 4):
        label = "EV Charger / Load 1" if i == 1 else f"Flexible Load {i}"
        icon = "mdi:ev-station" if i == 1 else "mdi:power-plug-outline"
        switch_key = f"flexible_load_{i}_switch_entity"
        entities.append(
            HA_FelicityInternalNumber(
                coordinator, entry,
                option_key=f"flexible_load_{i}_power_kw",
                name=f"{label} Rated Power",
                min_val=0.5, max_val=25, step=0.1,
                unit="kW", icon=icon,
                default_value=3.7 if i == 1 else 2.0,
                requires_option=switch_key,
            )
        )
        entities.append(
            HA_FelicityInternalNumber(
                coordinator, entry,
                option_key=f"flexible_load_{i}_priority",
                name=f"{label} Shed Priority (1=last 3=first)",
                min_val=1, max_val=3, step=1,
                icon="mdi:sort-numeric-ascending",
                default_value=i,
                requires_option=switch_key,
            )
        )

    # EV charger (load 1) specific settings — gated on the current entity
    # being assigned (current stepping only applies to a dimmable charger).
    entities.extend([
        HA_FelicityInternalNumber(
            coordinator, entry,
            option_key="flexible_load_1_phases",
            name="EV Charger Number of Phases",
            min_val=1, max_val=3, step=1,
            icon="mdi:sine-wave",
            default_value=1,
            requires_option="flexible_load_1_current_entity",
        ),
        HA_FelicityInternalNumber(
            coordinator, entry,
            option_key="flexible_load_1_voltage",
            name="EV Charger Grid Voltage",
            min_val=110, max_val=400, step=10,
            unit="V", icon="mdi:flash",
            default_value=230,
            requires_option="flexible_load_1_current_entity",
        ),
        HA_FelicityInternalNumber(
            coordinator, entry,
            option_key="flexible_load_1_default_current",
            name="EV Charger Startup Current",
            min_val=6, max_val=32, step=1,
            unit="A", icon="mdi:current-ac",
            default_value=16,
            requires_option="flexible_load_1_current_entity",
        ),
    ])

    # Tie all entities to the device
    for entity in entities:
        entity._attr_device_info = device_info

    async_add_entities(entities)


class HA_FelicityNumber(CoordinatorEntity, NumberEntity):
    """Representation of a writable number register."""

    def __init__(self, coordinator, entry, key, info):
        super().__init__(coordinator)
        self._key = key
        self._info = info
        self._dynamic_battery = info.get("dynamic_battery", False)
        self._voltage_class = _BatteryVoltageClass()
        self._default_min = info.get("min", 0)
        self._default_max = info.get("max", 100)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name = f"{entry.title} {info.get('name')}"
        self._attr_native_unit_of_measurement = info.get("unit")
        self._attr_device_class = info.get("device_class")
        self._attr_native_min_value = self._default_min
        self._attr_native_max_value = self._default_max
        if self._info.get("unit") in ("V", "A", "W", "kW") or "voltage" in self._key or "current" in self._key:
            self._attr_mode = NumberMode.BOX
            self._attr_native_step = info.get("step", 0.1)
        else:
            self._attr_native_step = info.get("step", 1)
            self._attr_mode = NumberMode.SLIDER

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if self._dynamic_battery:
            self._update_battery_range()
        super()._handle_coordinator_update()

    def _update_battery_range(self):
        """Adjust min/max based on detected battery voltage system."""
        if not self.coordinator.data:
            return
        is_hv = self._voltage_class.update(self.coordinator.data.get("battery_nominal_voltage"))
        if is_hv is None:
            return

        if is_hv:
            new_min, new_max = 300, 448
        else:
            new_min, new_max = self._default_min, self._default_max

        if self._attr_native_min_value != new_min or self._attr_native_max_value != new_max:
            self._attr_native_min_value = new_min
            self._attr_native_max_value = new_max
            self.async_write_ha_state()

    @property
    def native_value(self):
        return self.coordinator.data.get(self._key)

    async def async_set_native_value(self, value: float) -> None:
        """Write the new value to the inverter register."""
        # in the write function we will determine if the register needs special care (index)
        await self.coordinator.TypeSpecificHandler.write_type_specific_register(self._key, int(value))
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()

class HA_FelicityInternalNumber(CoordinatorEntity, NumberEntity):
    """Generic internal number entity for user-configurable options.

    Renders as an input box (NumberMode.BOX) so users can type precise
    values — sliders are awkward for fractional / fine-grained settings
    like efficiency factor or arbitrage price delta.  Sliders elsewhere
    (Power Level, Price Threshold) keep the slider for quick scrubbing.
    """

    def __init__(
        self,
        coordinator,
        entry: ConfigEntry,
        option_key: str,
        name: str,
        min_val: float,
        max_val: float,
        step: float = 1,
        unit: str | None = None,
        icon: str | None = None,
        device_class: str | None = None,
        dynamic_range: bool = False,
        default_value: float | None = None,
        mode: NumberMode = NumberMode.BOX,
        requires_option: str | None = None,
    ):
        super().__init__(coordinator)
        self._entry = entry
        self._option_key = option_key
        self._requires_option = requires_option
        self._default_value = default_value if default_value is not None else min_val

        self._attr_name = f"{entry.title} {name}"
        self._attr_unique_id = f"{entry.entry_id}_{option_key}"
        self._attr_native_min_value = min_val
        self._attr_native_max_value = max_val
        self._attr_native_step = step
        self._dynamic_range = dynamic_range
        self._voltage_class = _BatteryVoltageClass()

        if unit:
            self._attr_native_unit_of_measurement = unit
        self._attr_mode = mode
        self._attr_entity_category = EntityCategory.CONFIG

        if icon:
            self._attr_icon = icon
        if device_class:
            self._attr_device_class = device_class

    @property
    def available(self) -> bool:
        """Disabled until the load's prerequisite entity is assigned."""
        if self._requires_option and not self._entry.options.get(self._requires_option):
            return False
        return super().available

    @property
    def native_value(self) -> float | None:
        """Return current value from persisted options."""
        val = self._entry.options.get(self._option_key)
        if val is None:
            return self._default_value
        return val
    
    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        if self._dynamic_range:
            self._update_range_from_system()
        super()._handle_coordinator_update()
        
    async def async_set_native_value(self, value: float) -> None:
        """Update the option in config_entry and trigger refresh."""
        # Clamp and round to step
        value = max(self.native_min_value, min(self.native_max_value, value))
        if self.native_step >= 1:
            value = round(value) if self.native_step == 1 else round(value / self.native_step) * self.native_step
        else:
            value = round(value, 2)  # reasonable for sub-1 steps

        _LOGGER.info("Setting %s to %.3f", self._attr_name, value)

        # Update the actual persisted options
        updated_options = dict(self._entry.options)
        updated_options[self._option_key] = value

        self.hass.config_entries.async_update_entry(
            self._entry,
            options=updated_options,
        )

        # Force immediate coordinator refresh so logic uses new value
        await self.coordinator.async_request_refresh()

        # Update entity state in UI
        self.async_write_ha_state()

    def _update_range_from_system(self):
        """Dynamically adjust min/max based on battery voltage system.

        Also clamps the stored option value if it falls outside the new range,
        preventing invalid voltage writes (e.g., 58V on a 400V HV battery system).
        """
        if not self.coordinator.data:
            return
        battery_voltage = self.coordinator.data.get("battery_nominal_voltage")
        # The range, and with it the stored setting, follows the battery's
        # voltage class only once that class has held for several polls.
        is_hv = self._voltage_class.update(battery_voltage)
        if is_hv is None:
            return

        # Example logic: 48V system vs 300-400V high-voltage
        if is_hv:  # High-voltage system (e.g., Felicity HV packs)
            new_min = 300
            new_max = 448
        else:  # Low-voltage (48V typical)
            new_min = 48
            new_max = 60

        # Only update if changed (avoids unnecessary state writes)
        if (self.native_min_value != new_min or self.native_max_value != new_max):
            self._attr_native_min_value = new_min
            self._attr_native_max_value = new_max

            # Clamp stored option value to new range to prevent invalid writes
            current_val = self._entry.options.get(self._option_key)
            if current_val is not None and (current_val < new_min or current_val > new_max):
                clamped = max(new_min, min(new_max, current_val))
                _LOGGER.warning(
                    "Voltage option '%s' value %s is outside new range [%d-%d] (battery system: %s) — clamping to %d",
                    self._option_key, current_val, new_min, new_max,
                    "high-voltage" if is_hv else "48 V", clamped,
                )
                updated_options = dict(self._entry.options)
                updated_options[self._option_key] = clamped
                self.hass.config_entries.async_update_entry(
                    self._entry,
                    options=updated_options,
                )

            # Trigger state update so UI reflects new range
            self.async_write_ha_state()
