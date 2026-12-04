import logging
from datetime import timedelta
import json
import re
import aiohttp
from aiohttp import ClientError, client_exceptions, ClientSession
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from tenacity import retry, stop_after_attempt, wait_fixed, RetryError

_LOGGER = logging.getLogger(__name__)

def arreglar_json_invalido(json_str: str) -> dict:
    """Fix malformed JSON responses from V2C Trydan devices.
    
    Handles common issues:
    - Duplicated FirmwareVersion fields
    - Missing quotes on version numbers
    - Malformed structure
    - Comas dobles por respuesta corrompida (WiFi): "ChargeMode":0,,"ReadyState"
    """
    # Remove duplicate FirmwareVersion fields (keep the last one)
    firmware_pattern = r'"FirmwareVersion":"[^"]*",'
    matches = list(re.finditer(firmware_pattern, json_str))
    if len(matches) > 1:
        # Remove all but the last occurrence
        for match in matches[:-1]:
            json_str = json_str[:match.start()] + json_str[match.end():]
    
    # Fix version numbers without quotes
    cadena = json_str.replace("1.6.13", "\"1.6.13\"")
    json_str_arreglado = cadena.replace("\"ReadyState\":", ",\"ReadyState\":")
    # Respuestas corrompidas (WiFi) con comas dobles o triples: normalizar a una.
    # (El fix anterior podia generar ",," sobre un JSON ya con coma extra.)
    json_str_arreglado = re.sub(r",\s*,+", ",", json_str_arreglado)
    
    try:
        return json.loads(json_str_arreglado)
    except json.JSONDecodeError as e:
        _LOGGER.error(f"Error al parsear JSON: {str(e)}\nJSON: {json_str_arreglado}")
        raise UpdateFailed(f"Error al parsear los datos JSON: {str(e)}")

class V2CtrydanDataUpdateCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, ip_address, modbus_cfg=None):
        self.ip_address = ip_address
        self.error_reportado = False
        self._session = None
        self._consecutive_errors = 0
        self.MAX_CONSECUTIVE_ERRORS = 5
        # Modbus-first: si hay conversor configurado, el bloque 3010..3045 es
        # la fuente principal y la API HTTP local solo hace de backfill
        # (campos sin registro y el 3029, no fiable por Modbus en 2.5.x).
        self._modbus = modbus_cfg if (modbus_cfg and modbus_cfg.get("host")) else None
        self._last_via = None

        super().__init__(
            hass, 
            _LOGGER, 
            name="v2c_trydan", 
            update_interval=timedelta(seconds=5),
            always_update=False
        )

    def _announce_source(self, via):
        if via != self._last_via:
            if self._last_via is None:
                _LOGGER.info("Fuente de datos: %s", via)
            else:
                _LOGGER.warning("Fuente de datos cambio: %s -> %s", self._last_via, via)
            self._last_via = via

    async def _http_once(self):
        """Una sola peticion HTTP (sin reintentos) para el backfill.

        Se usa cuando Modbus ya dio los datos y solo faltan los campos que
        no tienen registro; si la WiFi esta caida, este fallo no es critico.
        """
        if self._session is None:
            self._session = async_get_clientsession(self.hass)
        url = f"http://{self.ip_address}/RealTimeData"
        async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=3)) as response:
            response.raise_for_status()
            text = await response.text()
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return arreglar_json_invalido(text)

    async def _async_update_data(self):
        """Fetch data: Modbus primero (bloque 3010..3045), HTTP local de reserva."""
        modbus_data = None
        if self._modbus:
            try:
                from .modbus_io import read_sensor_block
                modbus_data = await read_sensor_block(
                    self._modbus["host"],
                    int(self._modbus.get("port", 502)),
                    int(self._modbus.get("unit", 20)),
                )
            except Exception as exc:  # noqa: BLE001 - cae a la via HTTP
                _LOGGER.debug("Lectura Modbus fallida (%s); via HTTP", exc)

        if modbus_data is None:
            # Via HTTP completa, con reintentos (comportamiento anterior).
            try:
                if self._session is None:
                    self._session = async_get_clientsession(self.hass)
                data = await self._async_get_json(self._session, f"http://{self.ip_address}/RealTimeData")

                if self.error_reportado or self._consecutive_errors > 0:
                    self.error_reportado = False
                    self._consecutive_errors = 0
                    _LOGGER.info(f"Connection to {self.ip_address} restored")

                data["_via"] = "http"
                self._announce_source("http")
                return data
            except RetryError as e:
                self._consecutive_errors += 1
                if self._consecutive_errors >= self.MAX_CONSECUTIVE_ERRORS:
                    if not self.error_reportado:
                        self.error_reportado = True
                        _LOGGER.error(
                            f"Persistent connection issues with {self.ip_address} after {self._consecutive_errors} attempts. "
                            "Consider checking device connectivity."
                        )
                raise UpdateFailed(f"Failed to connect to {self.ip_address} after multiple retries: {e}")
            except Exception as e:
                self._consecutive_errors += 1
                if not self.error_reportado:
                    self.error_reportado = True
                    _LOGGER.error(f"Unexpected error communicating with {self.ip_address}: {e}")
                raise UpdateFailed(f"Error fetching data from {self.ip_address}: {e}")

        # Modbus dio los datos: backfill HTTP de una sola vez (sin reintentos)
        # para los campos que no tienen registro (ID, SSID, IP, SignalStatus,
        # FirmwareVersion...) y para el ContractedPower, cuyo 3029 no es
        # fiable por Modbus en fw 2.5.x (-1/0). Si la WiFi esta caida, los
        # datos de Modbus bastan para las entidades.
        via = "modbus"
        try:
            http_data = await self._http_once()
            merged = {**http_data, **modbus_data}
            if modbus_data.get("ContractedPower") in (0, -1, None) and "ContractedPower" in http_data:
                merged["ContractedPower"] = http_data["ContractedPower"]
            modbus_data = merged
            via = "modbus+http"
        except Exception:  # noqa: BLE001 - la WiFi es alternativa, no requisito
            pass
        modbus_data["_via"] = via
        self._announce_source(via)
        return modbus_data

    @retry(stop=stop_after_attempt(3), wait=wait_fixed(2))
    async def _async_get_json(self, session, url):
        """Get JSON data from API with retry logic.
        
        Handles firmware issues:
        - Incorrect Content-Type (text instead of application/json)
        - Malformed JSON with duplicate fields
        """
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                if response.status == 200:
                    text = await response.text()
                    content_type = response.headers.get('content-type', '').lower()
                    
                    # Log content-type issues for debugging
                    if 'application/json' not in content_type:
                        _LOGGER.debug(f"Device returned non-JSON content-type: {content_type}, parsing as JSON anyway")
                    
                    try:
                        return json.loads(text)
                    except json.JSONDecodeError:
                        # Try to fix malformed JSON
                        _LOGGER.debug(f"JSON parsing failed, attempting to fix malformed response")
                        return arreglar_json_invalido(text)
                else:
                    response.raise_for_status()
                    
        except client_exceptions.ClientConnectorError as err:
            _LOGGER.debug(f"Connection error to {self.ip_address}: {err}")
            raise
        except client_exceptions.ServerTimeoutError as err:
            _LOGGER.debug(f"Timeout error to {self.ip_address}: {err}")
            raise
        except ClientError as err:
            _LOGGER.debug(f"HTTP client error to {self.ip_address}: {err}")
            raise
        except json.JSONDecodeError as e:
            _LOGGER.error(f"JSON parsing error from {self.ip_address}: {e}")
            raise
        except Exception as e:
            _LOGGER.error(f"Unexpected error fetching data from {self.ip_address}: {e}")
            raise