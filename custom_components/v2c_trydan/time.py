"""Horas de inicio de las franjas valle/punta (v0.0.6).

Entidades time editables desde la interfaz: al cambiarlas, el programador
de potencia contratada se re-arma con la nueva hora sin reiniciar.

Definicion de contrato:
  - Punta: lunes a viernes, 8:00-24:00 (inicio configurable, default 07:55).
  - Valle: el resto (noches, fines de semana y festivos; default 00:00).
"""
from datetime import time as dt_time

from homeassistant.components.time import TimeEntity
from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.helpers.device_registry import DeviceInfo

import logging

from . import DOMAIN
from .const import (
    DEFAULT_TIME_PUNTA,
    DEFAULT_TIME_VALLE,
    UNIQUE_TIME_PUNTA,
    UNIQUE_TIME_VALLE,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    ip_address = config_entry.data[CONF_IP_ADDRESS]
    _LOGGER.info("Setting up time entities with IP address: %s", ip_address)
    async_add_entities([ValleTime(hass, ip_address)])
    async_add_entities([PuntaTime(hass, ip_address)])


class _TariffTime(TimeEntity):
    """Hora de inicio de una franja (valle o punta)."""

    tariff = ""
    unique = ""
    translation = ""
    default = dt_time(0, 0)

    def __init__(self, hass, ip_address):
        """Initialize the tariff time entity."""
        self._hass = hass
        self._ip_address = ip_address
        self._state = self.default
        self._attr_has_entity_name = True
        self._attr_translation_key = self.translation

    @property
    def unique_id(self):
        return self.unique

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information for this entity."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._ip_address)},
            name=f"V2C Trydan ({self._ip_address})",
            manufacturer="V2C",
            model="Trydan",
            configuration_url=f"http://{self._ip_address}",
        )

    @property
    def icon(self):
        return "mdi:clock-outline"

    @property
    def state(self) -> str | None:
        return self._state.strftime("%H:%M")

    @property
    def should_poll(self) -> bool:
        return False

    async def async_set_time(self, value: dt_time) -> None:
        self._state = value.replace(second=0, microsecond=0)
        self.async_write_ha_state()
        _LOGGER.info(
            "Franja %s a las %s; el programador se re-arma con la nueva hora",
            self.tariff, self.state,
        )


class ValleTime(_TariffTime):
    """Hora de inicio de la franja valle (default 00:00)."""

    tariff = "valle"
    unique = UNIQUE_TIME_VALLE
    translation = "valle_time"
    default = dt_time(*DEFAULT_TIME_VALLE)


class PuntaTime(_TariffTime):
    """Hora de inicio de la franja punta (default 07:55)."""

    tariff = "punta"
    unique = UNIQUE_TIME_PUNTA
    translation = "punta_time"
    default = dt_time(*DEFAULT_TIME_PUNTA)
