"""Sensor entities for the Felicity integration."""
from __future__ import annotations

import logging
from datetime import date

from homeassistant.components.date import DateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_INVERTER_MODEL, DEFAULT_INVERTER_MODEL, DOMAIN
from .coordinator import HA_FelicityCoordinator

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities):
    """Set up Felicity entities based on the coordinator data."""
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

    entities.extend([
        HA_FelicityDate(coordinator, entry, key, info)
        for key, info in coordinator.register_map.items()
        if info.get("type") == "date8bit"
    ])
    # let's make sure we tie all the sensors to the device:
    for entity in entities:
        entity._attr_device_info = device_info
    async_add_entities(entities)

class HA_FelicityDate(CoordinatorEntity, DateEntity):
    """Representation of a writable date (month/day) register."""

    def __init__(self, coordinator, entry, key, info):
        super().__init__(coordinator)
        self._key = key
        self._info = info
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name = f"{entry.title} {info['name']}"

    @property
    def native_value(self):
        raw = self.coordinator.data.get(self._key)
        if raw is None:
            return None
        # currently only date8bit exist so we assume that setup
        # A register that is not a date in this year (0, month 13, 29 Feb in a
        # non-leap year) reads as "no value".  Returning the raw int made HA
        # call .isoformat() on it, which raised on every poll and stopped the
        # entities updated after this one.
        try:
            return date(year=date.today().year, month=raw >> 8, day=raw & 0xFF)
        except (TypeError, ValueError) as err:
            _LOGGER.debug("Register %s holds no valid date (raw %s): %s", self._key, raw, err)
            return None

    async def async_set_value(self, value) -> None:
        # value is datetime.date from HA's own picker, so it is always valid:
        # written whatever the register holds now, which is how an undecodable
        # register is repaired from HA.
        try:
            packed = (value.month << 8) | value.day
            await self.coordinator.TypeSpecificHandler.write_type_specific_register(self._key, packed)
            await self.coordinator.async_request_refresh()
        except Exception as err:
            _LOGGER.error("Failed to set date for %s: %s", self._key, err)
