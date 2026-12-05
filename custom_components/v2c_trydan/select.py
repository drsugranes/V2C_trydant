from homeassistant.components.select import SelectEntity
from homeassistant.const import CONF_IP_ADDRESS
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import logging
import aiohttp
import json
import re

from . import DOMAIN
from .via import execute_read, execute_write, route_cfg_from_entry
from .const import (
    CONF_DR134_HOST,
    CONF_DR134_PORT,
)

_LOGGER = logging.getLogger(__name__)

def _parse_response_json(text: str, content_type: str = '') -> dict:
    """Parse JSON response, handling V2C firmware issues.
    
    Handles:
    - Incorrect Content-Type (text instead of application/json)
    - Duplicate FirmwareVersion fields
    """
    # Log content-type issues for debugging
    if content_type and 'application/json' not in content_type.lower():
        _LOGGER.debug(f"Device returned non-JSON content-type: {content_type}, parsing as JSON anyway")
    
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        _LOGGER.debug("JSON parsing failed, attempting to fix malformed response")
        
        # Remove duplicate FirmwareVersion fields (keep the last one)
        firmware_pattern = r'"FirmwareVersion":"[^"]*",'
        matches = list(re.finditer(firmware_pattern, text))
        if len(matches) > 1:
            # Remove all but the last occurrence
            for match in matches[:-1]:
                text = text[:match.start()] + text[match.end():]
        
        # Try to parse again
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            _LOGGER.error(f"Failed to parse malformed JSON: {e}")
            raise

# Dynamic Power Mode options with translation keys
DYNAMIC_POWER_MODE_OPTIONS = [
    "enable_timed_power",                    # 0
    "disable_timed_power",                   # 1
    "disable_timed_power_exclusive",         # 2
    "disable_timed_power_min",               # 3
    "disable_timed_power_grid_fv",           # 4
    "disable_timed_power_stop",              # 5
]

async def async_setup_entry(hass, config_entry, async_add_entities):
    ip_address = route_cfg_from_entry(config_entry)["ip"] or config_entry.data[CONF_IP_ADDRESS]
    
    # Enrutado (v0.0.13): via preferida + respaldo, definido en la
    # instalacion/opciones.
    route_cfg = route_cfg_from_entry(config_entry)
    
    async_add_entities([DynamicPowerModeSelect(hass, ip_address, route_cfg)])

class DynamicPowerModeSelect(SelectEntity):
    """Representation of Dynamic Power Mode selector entity."""
    
    def __init__(self, hass, ip_address, route_cfg=None):
        """Initialize the select entity."""
        self._hass = hass
        self._ip_address = ip_address
        self._route_cfg = route_cfg
        self._current_option = None
        self._attr_has_entity_name = True
        self._attr_options = DYNAMIC_POWER_MODE_OPTIONS
        self._attr_translation_key = "dynamic_power_mode"

    @property
    def unique_id(self):
        return "v2c_dynamic_power_mode_select"

        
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
        return "mdi:cog"

    @property
    def current_option(self):
        return self._current_option

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        if option not in self._attr_options:
            _LOGGER.error(f"Invalid option: {option}")
            return
            
        # Get the numeric value for this option
        mode_value = self._attr_options.index(option)
        
        await self._set_dynamic_power_mode(mode_value)
        self._current_option = option
        self.async_write_ha_state()

    async def _set_dynamic_power_mode(self, mode_value: int):
        """Set dynamic power mode: registro 6020 (readback 3028), via preferida + respaldo."""
        if not self._ip_address:
            _LOGGER.error("IP address not available for DynamicPowerModeSelect")
            return
        ip = self._ip_address

        async def _http():
            session = async_get_clientsession(self._hass)
            url = f"http://{ip}/write/DynamicPowerMode={mode_value}"
            timeout = aiohttp.ClientTimeout(total=5, connect=2)
            async with session.get(url, timeout=timeout) as response:
                response.raise_for_status()
                response_text = await response.text()
                if response_text.strip().upper() == "ERROR":
                    raise ValueError(f"Device rejected dynamic power mode value {mode_value}")

        via, detail = await execute_write(self._route_cfg, 6020, mode_value, 3028, _http)
        _LOGGER.info("Dynamic power mode %d: %s", mode_value, detail)

    async def async_update(self):
        """Fetch the current state from the device (via preferida + respaldo).

        Modbus: registro 3028 (eco de 6020, DynamicPowerMode). WiFi: HTTP
        local /RealTimeData, campo DynamicPowerMode.
        """
        if not self._ip_address:
            return
        ip = self._ip_address
        cfg = self._route_cfg or {}

        async def _modbus():
            host = str(cfg.get("host") or "").strip()
            if not host:
                raise ValueError("sin IP de conversor")
            from .modbus_io import DEFAULT_UNIT, read_floats
            return (await read_floats(
                host,
                int(cfg.get("port", 502)),
                int(cfg.get("unit", DEFAULT_UNIT)),
                3028, 1,
            ))[0]

        async def _http():
            session = async_get_clientsession(self._hass)
            url = f"http://{ip}/RealTimeData"
            timeout = aiohttp.ClientTimeout(total=5, connect=2)
            async with session.get(url, timeout=timeout) as response:
                response.raise_for_status()
                text = await response.text()
                content_type = response.headers.get('content-type', '')
            data = _parse_response_json(text, content_type)
            value = data.get("DynamicPowerMode")
            if value is None:
                raise ValueError("sin DynamicPowerMode en la respuesta")
            return value

        try:
            via, mode = await execute_read(self._route_cfg, _modbus, _http)
        except RuntimeError as err:
            _LOGGER.error(f"Error leyendo el modo de potencia dinamica: {err}")
            return
        except Exception as err:  # noqa: BLE001 - log y sin estado viejo
            _LOGGER.error(
                f"Error inesperado leyendo el modo de potencia dinamica: "
                f"{type(err).__name__}: {err}"
            )
            return
        try:
            mode_int = int(mode)
        except (TypeError, ValueError):
            _LOGGER.warning(f"Valor invalido de DynamicPowerMode: {mode!r} ({via})")
            return
        if 0 <= mode_int <= 5:
            self._current_option = self._attr_options[mode_int]
        else:
            _LOGGER.warning(f"Valor invalido de DynamicPowerMode: {mode} ({via})")