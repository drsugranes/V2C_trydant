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
    def __init__(self, hass, ip_address, route_cfg=None):
        self.ip_address = ip_address
        self.error_reportado = False
        self._session = None
        self._consecutive_errors = 0
        self.MAX_CONSECUTIVE_ERRORS = 5
        # Enrutado (v0.0.13): via preferida (modbus o wifi) y, si esta
        # permitido, la otra como reserva. Sin IP de conversor, solo wifi.
        # La API HTTP local sigue haciendo de backfill de los campos sin
        # registro (ID, SSID, ...) y del 3029, no fiable en 2.5.x.
        self._route_cfg = route_cfg
        self._last_via = None
        # Ultimo ContractedPower valido visto (3029 no fiable en fw 2.5.x; el
        # backfill WiFi es opcional y puntualmente fallido). Valor fijado que
        # cambia rara vez: no debe parpadear a 0 por un fallo puntual de WiFi.
        self._last_contracted_power = None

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

    def _on_success(self, via):
        if self._consecutive_errors > 0 or self.error_reportado:
            _LOGGER.info(f"Connection to {self.ip_address} restored")
        self.error_reportado = False
        self._consecutive_errors = 0
        self._announce_source(via)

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
        """Fetch data: via preferida y reserva (v0.0.13), en el orden configurado.

        - modbus: bloque 3010..3045 en una transaccion; si la via wifi esta
          permitida, backfill de una sola vez para los campos sin registro
          (ID, SSID, ...) y el ContractedPower (3029 no fiable en 2.5.x).
        - wifi: API local completa, con reintentos.
        Si ninguna via da datos (o solo estaba permitida una y fallo),
        se lanza UpdateFailed y las entidades quedan no disponibles.
        """
        from .via import via_order
        route = self._route_cfg or {}
        order = via_order(route)
        errors = []
        for via in order:
            if via == "modbus":
                host = str(route.get("host") or "").strip()
                if not host:
                    errors.append("Modbus: sin IP de conversor")
                    continue
                try:
                    from .modbus_io import read_sensor_block
                    modbus_data = await read_sensor_block(
                        host,
                        int(route.get("port", 502)),
                        int(route.get("unit", 20)),
                    )
                except Exception as exc:  # noqa: BLE001 - probamos la siguiente via
                    _LOGGER.debug("Lectura Modbus fallida (%s); siguiente via", exc)
                    errors.append(f"Modbus: {exc}")
                    continue
                via_used = "modbus"
                if "wifi" in order:
                    try:
                        http_data = await self._http_once()
                        merged = {**http_data, **modbus_data}
                        if modbus_data.get("ContractedPower") in (0, -1, None) and "ContractedPower" in http_data:
                            merged["ContractedPower"] = http_data["ContractedPower"]
                        modbus_data = merged
                        via_used = "modbus+http"
                    except Exception:  # noqa: BLE001 - la WiFi no es requisito
                        pass
                # 3029 no fiable en fw 2.5.x: si la lectura (modbus o backfill)
                # da 0/None, mantener el ultimo valor valido. La potencia
                # contratada la fija HA (escribe 6021) y cambia rara vez; un
                # fallo puntual de la WiFi no debe hacerla parpadear a 0.
                cp = modbus_data.get("ContractedPower")
                if isinstance(cp, (int, float)) and cp > 0:
                    self._last_contracted_power = cp
                elif cp in (0, -1, None) and self._last_contracted_power is not None:
                    modbus_data["ContractedPower"] = self._last_contracted_power
                    _LOGGER.debug(
                        "ContractedPower: lectura sin valor (0/None); se mantiene "
                        "el ultimo valido (%d W)", self._last_contracted_power
                    )
                modbus_data["_via"] = via_used
                self._on_success(via_used)
                return modbus_data

            # via == "wifi"
            try:
                if self._session is None:
                    self._session = async_get_clientsession(self.hass)
                data = await self._async_get_json(self._session, f"http://{self.ip_address}/RealTimeData")
            except RetryError as e:
                errors.append(f"HTTP local: {e}")
                continue
            except Exception as e:
                errors.append(f"HTTP local: {e}")
                continue
            data["_via"] = "http"
            self._on_success("http")
            return data

        # Ninguna via dio datos
        self._consecutive_errors += 1
        if self._consecutive_errors >= self.MAX_CONSECUTIVE_ERRORS:
            if not self.error_reportado:
                self.error_reportado = True
                _LOGGER.error(
                    f"Sin datos del cargador tras {self._consecutive_errors} fallos: "
                    "; ".join(errors)
                )
        raise UpdateFailed(
            f"Sin datos por ninguna via configurada: {'; '.join(errors)}"
        )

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
            _LOGGER.error(f"Unexpected error fetching data from {self.ip_address}: {type(e).__name__}: {e}")
            raise