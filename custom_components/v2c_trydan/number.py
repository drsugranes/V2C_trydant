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
from .via import execute_write, route_cfg_from_entry
from .const import (
    CONF_DR134_HOST,
    CONF_DR134_PORT,
    DEFAULT_WATTS_PUNTA,
    DEFAULT_WATTS_VALLE,
    UNIQUE_PUNTA,
    UNIQUE_VALLE,
    WATTS_MAX,
    WATTS_MIN,
)

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass, config_entry, async_add_entities):
    ip_address = route_cfg_from_entry(config_entry)["ip"] or config_entry.data[CONF_IP_ADDRESS]
    _LOGGER.info(f"Setting up number entities with IP address: {ip_address}")
    
    # Get the coordinator from hass data
    coordinator = hass.data[DOMAIN][config_entry.entry_id]

    # Enrutado (v0.0.13): via preferida + respaldo, definido en la
    # instalacion/opciones.
    route_cfg = route_cfg_from_entry(config_entry)

    async_add_entities([MaxIntensityNumber(coordinator, route_cfg)])
    async_add_entities([MinIntensityNumber(coordinator, route_cfg)])
    async_add_entities([KmToChargeNumber(hass, ip_address)])
    async_add_entities([IntensityNumber(coordinator, route_cfg)])
    async_add_entities([MaxPrice(hass, ip_address)])
    async_add_entities([ValleWatts(hass, ip_address, route_cfg)])
    async_add_entities([PuntaWatts(hass, ip_address, route_cfg)])

class MaxIntensityNumber(CoordinatorEntity, NumberEntity):
    """Representation of max intensity number entity."""
    
    def __init__(self, coordinator, route_cfg=None):
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._ip_address = coordinator.ip_address
        self._route_cfg = route_cfg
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
        """Set max intensity: registro 6018 (readback 3026), via preferida + respaldo."""
        if not self._ip_address:
            _LOGGER.error("IP address not available for MaxIntensityNumber")
            return
        ip = self._ip_address

        async def _http():
            session = async_get_clientsession(self.hass)
            url = f"http://{ip}/write/MaxIntensity={max_intensity}"
            timeout = aiohttp.ClientTimeout(total=5, connect=2)
            async with session.get(url, timeout=timeout) as response:
                response.raise_for_status()
                response_text = await response.text()
                if response_text.strip().upper() == "ERROR":
                    raise ValueError(f"Device rejected max intensity value {max_intensity}")

        via, detail = await execute_write(self._route_cfg, 6018, max_intensity, 3026, _http)
        _LOGGER.info("Max intensity %d A: %s", max_intensity, detail)

class MinIntensityNumber(CoordinatorEntity, NumberEntity):
    """Representation of min intensity number entity."""
    
    def __init__(self, coordinator, route_cfg=None):
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._ip_address = coordinator.ip_address
        self._route_cfg = route_cfg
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
        """Set min intensity: registro 6017 (readback 3025), via preferida + respaldo."""
        if not self._ip_address:
            _LOGGER.error("IP address not available for MinIntensityNumber")
            return
        ip = self._ip_address

        async def _http():
            session = async_get_clientsession(self.hass)
            url = f"http://{ip}/write/MinIntensity={min_intensity}"
            timeout = aiohttp.ClientTimeout(total=5, connect=2)
            async with session.get(url, timeout=timeout) as response:
                response.raise_for_status()
                response_text = await response.text()
                if response_text.strip().upper() == "ERROR":
                    raise ValueError(f"Device rejected min intensity value {min_intensity}")

        via, detail = await execute_write(self._route_cfg, 6017, min_intensity, 3025, _http)
        _LOGGER.info("Min intensity %d A: %s", min_intensity, detail)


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
    
    def __init__(self, coordinator, route_cfg=None):
        """Initialize the number entity."""
        super().__init__(coordinator)
        self._coordinator = coordinator
        self._ip_address = coordinator.ip_address
        self._route_cfg = route_cfg
        self._attr_has_entity_name = True
        self._attr_translation_key = "intensity"
        # fw 2.5.x: la REF 3021 (Intensity) ya no es el setpoint del usuario,
        # es la oferta dinamica viva y vale 0 cuando la oferta es 0. Esta
        # entidad es la intensidad SELECCIONADA (lo que se escribe en 6013),
        # asi que refleja el ultimo valor fijado, no la oferta instantanea.
        # Sin fijar por el usuario, se toma del coordinador si es coherente.
        self._selected = None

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
        """Intensidad seleccionada (ultimo valor fijado por el usuario).

        NO lee la REF 3021 del coordinador: en fw 2.5.x esa lectura es la
        oferta dinamica viva (0 cuando la oferta es 0) y haria que la entidad
        se "vuelva a 0" sola aunque el setpoint real (6013) no haya cambiado.
        """
        if self._selected is not None:
            return self._selected
        if self._coordinator.data:
            v = self._coordinator.data.get('Intensity')
            try:
                iv = int(v)
            except (TypeError, ValueError):
                iv = None
            if iv is not None and 1 <= iv <= 32:
                return iv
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
            self._selected = int_value
            self.async_write_ha_state()
            # Request coordinator update after setting value
            await self._coordinator.async_request_refresh()
        else:
            _LOGGER.error("v2c_intensity must be between {} and {}".format(self.native_min_value, self.native_max_value))
            
    async def _set_intensity(self, intensity):
        """Set intensity: registro 6013 (ACK, sin readback en fw 2.5.x), via preferida + respaldo."""
        if not self._ip_address:
            _LOGGER.error("IP address not available for IntensityNumber")
            return
        ip = self._ip_address

        async def _http():
            session = async_get_clientsession(self.hass)
            url = f"http://{ip}/write/Intensity={intensity}"
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                response.raise_for_status()

        via, detail = await execute_write(self._route_cfg, 6013, intensity, None, _http)
        _LOGGER.info("Intensity %d A: %s", intensity, detail)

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

    def __init__(self, hass, ip_address, route_cfg=None):
        """Initialize the tariff watts number entity."""
        self._hass = hass
        self._ip_address = ip_address
        self._route_cfg = route_cfg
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
                    self._route_cfg, self._state,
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