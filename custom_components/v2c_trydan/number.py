from homeassistant.components.number import NumberEntity
from homeassistant.components.sensor import SensorStateClass
from homeassistant.const import DEVICE_DEFAULT_NAME, CONF_IP_ADDRESS
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import CoordinatorEntity
import logging
import aiohttp
import asyncio

from . import DOMAIN
from .modbus_io import try_modbus_first
from .const import (
    CONF_DR134_HOST,
    CONF_DR134_PORT,
    DEFAULT_WATTS_PUNTA,
    DEFAULT_WATTS_VALLE,
    DR134_HOST_DEFAULT,
    DR134_PORT_DEFAULT,
    UNIQUE_PUNTA,
    UNIQUE_VALLE,
    WATTS_MAX,
    WATTS_MIN,
)

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass, config_entry, async_add_entities):
    ip_address = config_entry.data[CONF_IP_ADDRESS]
    _LOGGER.info(f"Setting up number entities with IP address: {ip_address}")
    
    # Get the coordinator from hass data
    coordinator = hass.data[DOMAIN][config_entry.entry_id]

    # Mismo conversor Modbus que usa el programador (para aplicarlo al momento)
    modbus_cfg = {
        "host": config_entry.data.get(CONF_DR134_HOST) or DR134_HOST_DEFAULT,
        "port": int(config_entry.data.get(CONF_DR134_PORT) or DR134_PORT_DEFAULT),
    }

    async_add_entities([MaxIntensityNumber(coordinator, modbus_cfg)])
    async_add_entities([MinIntensityNumber(coordinator, modbus_cfg)])
    async_add_entities([KmToChargeNumber(hass, ip_address)])
    async_add_entities([IntensityNumber(coordinator, modbus_cfg)])
    async_add_entities([MaxPrice(hass, ip_address)])
    async_add_entities([ValleWatts(hass, ip_address, modbus_cfg)])
    async_add_entities([PuntaWatts(hass, ip_address, modbus_cfg)])

class MaxIntensityNumber(CoordinatorEntity, NumberEntity):
    """Representation of max intensity number entity."""
    
    def __init__(self, coordinator, modbus_cfg=None):
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._ip_address = coordinator.ip_address
        self._modbus_cfg = modbus_cfg
        self._attr_has_entity_name = True
        self._attr_translation_key = "max_intensity"

    @property
    def unique_id(self):
        return "v2c_max_intensity"

        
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
        return "mdi:car"

    @property
    def native_unit_of_measurement(self):
        return "A"

    @property
    def native_value(self):
        """Return the current value from device data."""
        if self._coordinator.data:
            return self._coordinator.data.get('MaxIntensity', 32)
        return 32

    @property
    def native_max_value(self):
        return 32

    @property
    def native_min_value(self):
        """Return minimum value from device data."""
        if self._coordinator.data:
            return self._coordinator.data.get('MinIntensity', 6)
        return 6

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    async def async_set_native_value(self, value):
        # Convert to integer for the device
        int_value = int(value)
        min_val = self.native_min_value
        max_val = self.native_max_value
        if min_val <= int_value <= max_val:
            await self._set_max_intensity(int_value)
            # Request coordinator update after setting value
            await self._coordinator.async_request_refresh()
        else:
            _LOGGER.error(f"v2c_max_intensity must be between {min_val} and {max_val}")
            
    async def _set_max_intensity(self, max_intensity):
        """Set max intensity: Modbus 6018 primero (readback 3026), HTTP de reserva."""
        if not self._ip_address:
            _LOGGER.error("IP address not available for MaxIntensityNumber")
            return
            
        via, detail = await try_modbus_first(self._modbus_cfg, 6018, max_intensity, 3026)
        if via == "modbus":
            _LOGGER.info("Max intensity %d A: %s", max_intensity, detail)
            return
        _LOGGER.debug("Max intensity %d A: %s; via HTTP local", max_intensity, detail)

        session = async_get_clientsession(self.hass)
        url = f"http://{self._ip_address}/write/MaxIntensity={max_intensity}"
        try:
            timeout = aiohttp.ClientTimeout(total=5, connect=2)
            async with session.get(url, timeout=timeout) as response:
                response.raise_for_status()
                response_text = await response.text()
                
                # Check if device returned an error
                if response_text.strip().upper() == "ERROR":
                    _LOGGER.error(f"Device returned ERROR when setting max intensity to {max_intensity}")
                    raise ValueError(f"Device rejected max intensity value {max_intensity}")
        except asyncio.TimeoutError as err:
            _LOGGER.error(f"Timeout setting max intensity: {err}")
            raise
        except aiohttp.ClientError as err:
            _LOGGER.error(f"HTTP error setting max intensity: {err}")
            raise
        except Exception as err:
            _LOGGER.error(f"Unexpected error setting max intensity: {err}")
            raise

class MinIntensityNumber(CoordinatorEntity, NumberEntity):
    """Representation of min intensity number entity."""
    
    def __init__(self, coordinator, modbus_cfg=None):
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._ip_address = coordinator.ip_address
        self._modbus_cfg = modbus_cfg
        self._attr_has_entity_name = True
        self._attr_translation_key = "min_intensity"

    @property
    def unique_id(self):
        return "v2c_min_intensity"

        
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
        return "mdi:car"

    @property
    def native_unit_of_measurement(self):
        return "A"

    @property
    def native_value(self):
        """Return the current value from device data."""
        if self._coordinator.data:
            return self._coordinator.data.get('MinIntensity', 6)
        return 6

    @property
    def native_max_value(self):
        """Return maximum value from device data."""
        if self._coordinator.data:
            return self._coordinator.data.get('MaxIntensity', 32)
        return 32

    @property
    def native_min_value(self):
        return 6

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    async def async_set_native_value(self, value):
        # Convert to integer for the device
        int_value = int(value)
        min_val = self.native_min_value
        max_val = self.native_max_value
        if min_val <= int_value <= max_val:
            await self._set_min_intensity(int_value)
            # Request coordinator update after setting value
            await self._coordinator.async_request_refresh()
        else:
            _LOGGER.error(f"v2c_min_intensity must be between {min_val} and {max_val}")
            
    async def _set_min_intensity(self, min_intensity):
        """Set min intensity: Modbus 6017 primero (readback 3025), HTTP de reserva."""
        if not self._ip_address:
            _LOGGER.error("IP address not available for MinIntensityNumber")
            return
            
        via, detail = await try_modbus_first(self._modbus_cfg, 6017, min_intensity, 3025)
        if via == "modbus":
            _LOGGER.info("Min intensity %d A: %s", min_intensity, detail)
            return
        _LOGGER.debug("Min intensity %d A: %s; via HTTP local", min_intensity, detail)

        session = async_get_clientsession(self.hass)
        url = f"http://{self._ip_address}/write/MinIntensity={min_intensity}"
        try:
            timeout = aiohttp.ClientTimeout(total=5, connect=2)
            async with session.get(url, timeout=timeout) as response:
                response.raise_for_status()
                response_text = await response.text()
                
                # Check if device returned an error
                if response_text.strip().upper() == "ERROR":
                    _LOGGER.error(f"Device returned ERROR when setting min intensity to {min_intensity}")
                    raise ValueError(f"Device rejected min intensity value {min_intensity}")
        except asyncio.TimeoutError as err:
            _LOGGER.error(f"Timeout setting min intensity: {err}")
            raise
        except aiohttp.ClientError as err:
            _LOGGER.error(f"HTTP error setting min intensity: {err}")
            raise
        except Exception as err:
            _LOGGER.error(f"Unexpected error setting min intensity: {err}")
            raise


class KmToChargeNumber(NumberEntity):
    """Representation of km to charge number entity."""
    
    def __init__(self, hass, ip_address):
        """Initialize the number entity."""
        self._hass = hass
        self._ip_address = ip_address
        self._state = 0
        self._attr_has_entity_name = True
        self._attr_translation_key = "km_to_charge"

    @property
    def unique_id(self):
        return "v2c_km_to_charge"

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
        return "mdi:car"

    @property
    def native_unit_of_measurement(self):
        return "km"

    @property
    def native_value(self):
        return self._state

    @property
    def native_max_value(self):
        return 1000

    @property
    def native_min_value(self):
        return 0

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    async def async_set_native_value(self, value):
        if 0 <= value <= 1000:
            self._state = value
            self.async_write_ha_state()
        else:
            _LOGGER.error("v2c_km_to_charge must be between 0 and 1000")

class IntensityNumber(CoordinatorEntity, NumberEntity):
    """Representation of intensity number entity."""
    
    def __init__(self, coordinator, modbus_cfg=None):
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._ip_address = coordinator.ip_address
        self._modbus_cfg = modbus_cfg
        self._attr_has_entity_name = True
        self._attr_translation_key = "intensity"

    @property
    def unique_id(self):
        return "v2c_intensity"

        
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
        return "mdi:car"

    @property
    def native_unit_of_measurement(self):
        return "A"

    @property
    def native_value(self):
        """Return the current value from device data."""
        if self._coordinator.data:
            return self._coordinator.data.get('Intensity', 6)
        return 6

    @property
    def native_max_value(self):
        """Return maximum value from device data."""
        if self._coordinator.data:
            return self._coordinator.data.get('MaxIntensity', 32)
        return 32

    @property
    def native_min_value(self):
        """Return minimum value from device data."""
        if self._coordinator.data:
            return self._coordinator.data.get('MinIntensity', 6)
        return 6

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    async def async_set_native_value(self, value):
        # Convert to integer for the device
        int_value = int(value)
        if self.native_min_value <= int_value <= self.native_max_value:
            await self._set_intensity(int_value)
            # Request coordinator update after setting value
            await self._coordinator.async_request_refresh()
        else:
            _LOGGER.error("v2c_intensity must be between {} and {}".format(self.native_min_value, self.native_max_value))
            
    async def _set_intensity(self, intensity):
        """Set intensity: Modbus 6013 primero (ACK, sin readback en fw 2.5.x), HTTP de reserva."""
        if not self._ip_address:
            _LOGGER.error("IP address not available for IntensityNumber")
            return
            
        via, detail = await try_modbus_first(self._modbus_cfg, 6013, intensity, None)
        if via == "modbus":
            _LOGGER.info("Intensity %d A: %s", intensity, detail)
            return
        _LOGGER.debug("Intensity %d A: %s; via HTTP local", intensity, detail)

        session = async_get_clientsession(self.hass)
        url = f"http://{self._ip_address}/write/Intensity={intensity}"
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                response.raise_for_status()
                _LOGGER.debug(f"Intensity set successfully to {intensity}")
        except aiohttp.ClientError as err:
            _LOGGER.error(f"Error setting intensity: {err}")
            raise

class MaxPrice(NumberEntity):
    """Representation of max price number entity."""
    
    def __init__(self, hass, ip_address):
        """Initialize the number entity."""
        self._hass = hass
        self._ip_address = ip_address
        self._state = 0
        self._attr_has_entity_name = True
        self._attr_translation_key = "max_price"

    @property
    def unique_id(self):
        return "v2c_MaxPrice"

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
        return "mdi:currency-eur"

    @property
    def native_value(self):
        return self._state

    @property
    def native_step(self) -> float | None:
        return 0.001

    @property
    def native_max_value(self):
        return 1.000

    @property
    def native_min_value(self):
        return 0.000

    @property
    def state_class(self):
        return SensorStateClass.MEASUREMENT

    async def async_set_native_value(self, value):
        if 0 <= value <= 1.0:
            self._state = value
            self.async_write_ha_state()
        else:
            _LOGGER.error("v2c_MaxPrice must be between 0 and 1")

class _TariffWatts(NumberEntity):
    """Potencia contratada por tarifa (valle/punta).

    El programador de potencia contratada lee el estado de estas entidades
    en cada fuego, asi que se pueden cambiar desde la interfaz sin
    reiniciar Home Assistant.
    """

    tariff = ""
    unique = ""
    translation = ""
    default = 0

    def __init__(self, hass, ip_address, modbus_cfg=None):
        """Initialize the tariff watts number entity."""
        self._hass = hass
        self._ip_address = ip_address
        self._modbus_cfg = modbus_cfg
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
        return "mdi:bolt"

    @property
    def native_unit_of_measurement(self):
        return "W"

    @property
    def native_value(self):
        return self._state

    @property
    def native_max_value(self):
        return WATTS_MAX

    @property
    def native_min_value(self):
        return WATTS_MIN

    @property
    def native_step(self):
        # 100 W: el fw 2.5.x resuelve 6021 en unidades de 100 W y el usuario
        # contrata en bloques de 1 kW; paso de 50 W no tenia sentido.
        return 100

    async def async_set_native_value(self, value):
        if not (self.native_min_value <= value <= self.native_max_value):
            _LOGGER.error(
                "La potencia %s debe estar entre %d y %d W",
                self.tariff, self.native_min_value, self.native_max_value,
            )
            return
        self._state = int(value)
        self.async_write_ha_state()
        _LOGGER.info("Potencia %s: %d W", self.tariff, self._state)
        # Si su franja esta activa ahora mismo, se aplica al momento;
        # si no, en el proximo fuego del programador.
        try:
            from .contracted_power_scheduler import active_tariff_now, apply_tariff_now
        except Exception:  # noqa: BLE001
            return
        try:
            if active_tariff_now(self._hass) == self.tariff:
                await apply_tariff_now(
                    self._hass, self.tariff, self._ip_address,
                    self._modbus_cfg, self._state,
                )
            else:
                _LOGGER.info(
                    "Potencia %s fuera de su franja ahora; se aplicara en el proximo fuego",
                    self.tariff,
                )
        except Exception as exc:  # noqa: BLE001 - no tumbar el set por un fallo de red
            _LOGGER.warning(
                "No se pudo aplicar %d W a %s al momento: %s",
                self._state, self.tariff, exc,
            )


class ValleWatts(_TariffWatts):
    """Potencia contratada valle: noches y fines de semana."""

    tariff = "valle"
    unique = UNIQUE_VALLE
    translation = "valle"
    default = DEFAULT_WATTS_VALLE


class PuntaWatts(_TariffWatts):
    """Potencia contratada punta: entre semana durante el dia."""

    tariff = "punta"
    unique = UNIQUE_PUNTA
    translation = "punta"
    default = DEFAULT_WATTS_PUNTA