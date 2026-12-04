"""The v2c_trydan component."""
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.const import CONF_IP_ADDRESS, Platform
from homeassistant.helpers import device_registry as dr, config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import logging
import aiohttp

from .coordinator import V2CtrydanDataUpdateCoordinator
from .contracted_power_scheduler import async_start as start_contracted_power_scheduler
from .modbus_io import try_modbus_first

from .const import DOMAIN, CONF_DR134_HOST, CONF_DR134_PORT, DR134_HOST_DEFAULT, DR134_PORT_DEFAULT

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.SWITCH, Platform.NUMBER, Platform.SELECT, Platform.TIME]

# Configuration schema - this integration is config entry only
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

async def async_setup(hass: HomeAssistant, config: dict):
    hass.data.setdefault(DOMAIN, {})

    if DOMAIN not in config:
        return True

    for entry_config in config[DOMAIN]:
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data=entry_config
            )
        )

    return True

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up V2C Trydan from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    
    ip_address = entry.data[CONF_IP_ADDRESS]
    
    # Conversor Modbus (DR134, RS485 -> TCP transparente). Via principal de
    # todas las escrituras y de la lectura de sensores; la API HTTP local del
    # cargador queda como reserva (si el Modbus falla, o para los campos que
    # no tienen registro).
    modbus_cfg = {
        "host": entry.data.get(CONF_DR134_HOST) or DR134_HOST_DEFAULT,
        "port": int(entry.data.get(CONF_DR134_PORT) or DR134_PORT_DEFAULT),
    }

    # Create the coordinator
    coordinator = V2CtrydanDataUpdateCoordinator(hass, ip_address, modbus_cfg)
    
    # Fetch initial data
    await coordinator.async_config_entry_first_refresh()
    
    # Store the coordinator
    hass.data[DOMAIN][entry.entry_id] = coordinator
    
    # Register device
    device_registry = dr.async_get(hass)
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, coordinator.ip_address)},
        manufacturer="V2C",
        model="Trydan",
        name=f"V2C Trydan ({coordinator.ip_address})",
        configuration_url=f"http://{coordinator.ip_address}",
    )
    
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Programador de la potencia contratada por franjas (lun-vie 00:00 y 07:55)
    # Vias: Modbus RTU/TCP por el conversor (cable) y, de reserva, HTTP del cargador.
    hass.data[DOMAIN].setdefault("_scheduler_stops", {})
    hass.data[DOMAIN]["_scheduler_stops"][entry.entry_id] = start_contracted_power_scheduler(
        hass, ip_address, modbus=modbus_cfg
    )

    async def set_min_intensity(call: ServiceCall):
        #_LOGGER.debug("min_intensity service called")
        min_intensity = call.data.get("min_intensity")
        try:
            min_intensity = int(min_intensity)
            if 6 <= min_intensity <= 32:
                #_LOGGER.debug(f"Valid min_intensity: {min_intensity}")
                await async_set_min_intensity(hass, coordinator.ip_address, min_intensity, modbus_cfg=modbus_cfg)
        except ValueError:
            _LOGGER.error(f"Invalid min_intensity: {min_intensity}. Must be an integer.")

    async def async_set_dynamic_power_mode(call: ServiceCall):
        dynamic_power_mode = call.data.get("DynamicPowerMode")
        try:
            dynamic_power_mode = int(dynamic_power_mode)
            if 0 <= dynamic_power_mode <= 7:
                #_LOGGER.debug(f"Valid dynamic_power_mode: {dynamic_power_mode}")
                await async_set_dynamic_power_mode(hass, coordinator.ip_address, dynamic_power_mode, modbus_cfg=modbus_cfg)
        except ValueError:
            _LOGGER.error(f"Invalid dynamic_power_mode: {dynamic_power_mode}. Must be an integer.")

    async def set_max_intensity(call):
        max_intensity = call.data["max_intensity"]
        try:
            max_intensity = int(max_intensity)
            if 6 <= max_intensity <= 32:
                #_LOGGER.debug(f"Valid max_intensity: {max_intensity}")
                await async_set_max_intensity(hass, coordinator.ip_address, max_intensity, modbus_cfg=modbus_cfg)
        except ValueError:
            _LOGGER.error(f"Invalid max_intensity: {max_intensity}. Must be an integer.")

    async def set_intensity(call):
        intensity = call.data["intensity"]
        try:
            intensity = int(intensity)
            if 6 <= intensity <= 32:
                #_LOGGER.debug(f"Valid intensity: {intensity}")
                await async_set_intensity(hass, coordinator.ip_address, intensity, modbus_cfg=modbus_cfg)
        except ValueError:
            _LOGGER.error(f"Invalid intensity: {intensity}. Must be an integer.")

    async def set_min_intensity_slider(call):
        min_intensity = call.data.get("v2c_min_intensity")
        #_LOGGER.debug(f"Received call to set_min_intensity_slider with {min_intensity}")
        if min_intensity is not None:
            try:
                min_intensity = int(min_intensity)
                if 6 <= min_intensity <= 32:
                    if entry:
                        ip_address = coordinator.ip_address
                        #_LOGGER.debug(f"Calling async_set_min_intensity with IP: {ip_address} and min_intensity: {min_intensity}")
                        await async_set_min_intensity(hass, ip_address, min_intensity, modbus_cfg=modbus_cfg)
                else:
                    _LOGGER.error("v2c_min_intensity must be between 6 y 32")
            except ValueError:
                _LOGGER.error(f"Invalid v2c_min_intensity: {min_intensity}. Must be an integer.")
        else:
            _LOGGER.error("v2c_min_intensity not provided")

    async def set_dynamic_power_mode_slider(call):
        dynamic_power_mode = call.data.get("v2c_dynamic_power_mode")
        #_LOGGER.debug(f"Received call to set_dynamic_power_mode_slider with {dynamic_power_mode}")
        if dynamic_power_mode is not None:
            try:
                dynamic_power_mode = int(dynamic_power_mode)
                if 0 <= dynamic_power_mode <= 7:
                    if entry:
                        ip_address = coordinator.ip_address
                        #_LOGGER.debug(f"Calling async_set_dynamic_power_mode with IP: {ip_address} and dynamic_power_mode: {dynamic_power_mode}")
                        await async_set_dynamic_power_mode(hass, coordinator.ip_address, dynamic_power_mode, modbus_cfg=modbus_cfg)
                else:
                    _LOGGER.error("v2c_dynamic_power_mode must be between 0 y 7")
            except ValueError:
                _LOGGER.error(f"Invalid v2c_dynamic_power_mode: {dynamic_power_mode}. Must be an integer.")
        else:
            _LOGGER.error("v2c_dynamic_power_mode not provided")

    async def set_max_intensity_slider(call):
        max_intensity = call.data.get("v2c_max_intensity")
        #_LOGGER.debug(f"Received call to set_max_intensity_slider with {max_intensity}")
        if max_intensity is not None:
            try:
                max_intensity = int(max_intensity)
                if 6 <= max_intensity <= 32:
                    if entry:
                        ip_address = coordinator.ip_address
                        #_LOGGER.debug(f"Calling async_set_max_intensity with IP: {ip_address} and max_intensity: {max_intensity}")
                        await async_set_max_intensity(hass, coordinator.ip_address, max_intensity, modbus_cfg=modbus_cfg)
                else:
                    _LOGGER.error("v2c_max_intensity must be between 6 y 32")
            except ValueError:
                _LOGGER.error(f"Invalid v2c_max_intensity: {max_intensity}. Must be an integer.")
        else:
            _LOGGER.error("v2c_max_intensity not provided")

    hass.services.async_register(DOMAIN, "set_min_intensity", set_min_intensity)
    hass.services.async_register(DOMAIN, "set_max_intensity", set_max_intensity)
    hass.services.async_register(DOMAIN, "set_dynamic_power_mode", async_set_dynamic_power_mode)
    hass.services.async_register(DOMAIN, "set_intensity", set_intensity)
    hass.services.async_register(DOMAIN, "set_min_intensity_slider", set_min_intensity_slider)
    hass.services.async_register(DOMAIN, "set_max_intensity_slider", set_max_intensity_slider)
    hass.services.async_register(DOMAIN, "set_dynamic_power_mode_slider", set_dynamic_power_mode_slider)

    return True

async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        stops = hass.data[DOMAIN].get("_scheduler_stops", {})
        if entry.entry_id in stops:
            stops[entry.entry_id]()
            stops.pop(entry.entry_id)

    return unload_ok

# Mapa de escritura por Modbus: (registro de escritura, REF de readback o None)
# 6013 (Intensity) no lleva readback: en fw 2.5.x su semantica cambia con el
# modo dinamico (oferta viva vs techo), asi que el ACK basta de confirmacion.
WRITE_MAP = {
    "MinIntensity": (6017, 3025),
    "MaxIntensity": (6018, 3026),
    "DynamicPowerMode": (6020, 3028),
    "Intensity": (6013, None),
}


async def _write_by_name(hass, ip_address, name, value, modbus_cfg=None):
    """Escribe por Modbus primero; si no hay conversor o falla, via HTTP local."""
    write_ref, read_ref = WRITE_MAP[name]
    via, detail = await try_modbus_first(modbus_cfg, write_ref, value, read_ref)
    if via == "modbus":
        _LOGGER.info("%s = %d: %s", name, value, detail)
        return
    _LOGGER.debug("%s = %d: %s; via HTTP local", name, value, detail)
    url = f"http://{ip_address}/write/{name}={value}"
    session = async_get_clientsession(hass)
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
        response.raise_for_status()


async def async_set_min_intensity(hass: HomeAssistant, ip_address: str, min_intensity: int, modbus_cfg: dict | None = None):
    """Set minimum charging intensity (Modbus 6017 primero, HTTP de reserva)."""
    try:
        await _write_by_name(hass, ip_address, "MinIntensity", min_intensity, modbus_cfg)
    except aiohttp.ClientError as err:
        _LOGGER.error(f"Error setting min intensity: {err}")


async def async_set_max_intensity(hass: HomeAssistant, ip_address: str, max_intensity: int, modbus_cfg: dict | None = None):
    """Set maximum charging intensity (Modbus 6018 primero, HTTP de reserva)."""
    try:
        await _write_by_name(hass, ip_address, "MaxIntensity", max_intensity, modbus_cfg)
    except aiohttp.ClientError as err:
        _LOGGER.error(f"Error setting max intensity: {err}")


async def async_set_dynamic_power_mode(hass: HomeAssistant, ip_address: str, dynamic_power_mode: int, modbus_cfg: dict | None = None):
    """Set dynamic power mode (Modbus 6020 primero, HTTP de reserva)."""
    try:
        await _write_by_name(hass, ip_address, "DynamicPowerMode", dynamic_power_mode, modbus_cfg)
    except aiohttp.ClientError as err:
        _LOGGER.error(f"Error setting dynamic power mode: {err}")


async def async_set_intensity(hass: HomeAssistant, ip_address: str, intensity: int, modbus_cfg: dict | None = None):
    """Set charging intensity (Modbus 6013 primero, HTTP de reserva)."""
    try:
        await _write_by_name(hass, ip_address, "Intensity", intensity, modbus_cfg)
    except aiohttp.ClientError as err:
        _LOGGER.error(f"Error setting intensity: {err}")
