"""Programa la potencia contratada (ContractedPower) por franjas horarias.

Cada entrada de CONTRACTED_POWER_SCHEDULE resuelve su potencia asi:
1. "watts" explicito (entero o callable sincrono/async) si lo lleva;
2. en su caso, "tariff" ("valle" | "punta"): lee en vivo la entidad number
   correspondente (editable desde la interfaz, sin reiniciar). Si la entidad
   no existe o no esta disponible, usa el default de const.py.

Vias de escritura (por orden):
1. Modbus RTU sobre TCP a traves del conversor (DR134): registro 6021,
   eco 3029. Va por cable, sin tocar la WiFi del cargador.
2. HTTP local del cargador (reserva si Modbus falla o no esta configurado).

Nota: con modo FV Exclusivo o Timed Power activo el firmware acepta 6021
pero no lo aplica, y el eco 3029 devuelve -1; el log lo distingue de un
fallo real de la escritura.

Nota de API: homeassistant.helpers.event.async_track_point_in_time(hass,
action, point_in_time) dispara UNA sola vez, por lo que cada fuego se
rearma para el dia siguiente.
"""
import inspect
import logging
from datetime import datetime, timedelta

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_WATTS_PUNTA,
    DEFAULT_WATTS_VALLE,
    DOMAIN,
    UNIQUE_PUNTA,
    UNIQUE_VALLE,
)
from .coordinator import arreglar_json_invalido
from .contracted_power_modbus import set_contracted_power

_LOGGER = logging.getLogger(__name__)

# Dias de la semana: 0 = lunes ... 6 = domingo
LUNES, MARTES, MIERCOLES, JUEVES, VIERNES, SABADO, DOMINGO = range(7)
DIA_ENTREGA = (LUNES, MARTES, MIERCOLES, JUEVES, VIERNES)
FIN_DE_SEMANA = (SABADO, DOMINGO)

# Tarifas: cada una se resuelve leyendo la entidad number que lleva su
# unique_id (editable desde la interfaz). default = valor si la entidad no
# existe o no esta disponible.
TARIFFS = {
    "valle": {"unique_id": UNIQUE_VALLE, "default_watts": DEFAULT_WATTS_VALLE},
    "punta": {"unique_id": UNIQUE_PUNTA, "default_watts": DEFAULT_WATTS_PUNTA},
}

# Franjas (hora local):
#   00:00, todos los dias    -> valle (noches y fines de semana)
#   07:55, entre semana      -> punta (entre semana durante el dia)
#   07:55, fin de semana     -> valle
# Una entrada puede llevar ademas "watts" explicito, que tiene prioridad.
CONTRACTED_POWER_SCHEDULE = [
    {"hour": 0, "minute": 0, "days": range(7), "tariff": "valle"},
    {"hour": 7, "minute": 55, "days": DIA_ENTREGA, "tariff": "punta"},
    {"hour": 7, "minute": 55, "days": FIN_DE_SEMANA, "tariff": "valle"},
]

_TIMEOUT = aiohttp.ClientTimeout(total=5, connect=2)


def _tariff_entity_watts(hass: HomeAssistant, tariff: str) -> int | None:
    """Lee la entidad number de la tarifa. None si no existe o no es valida."""
    try:
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "number", DOMAIN, TARIFFS[tariff]["unique_id"]
        )
    except Exception:  # noqa: BLE001 - registro no disponible: se usara default
        return None
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in (None, "unknown", "unavailable"):
        return None
    try:
        return int(float(state.state))
    except (TypeError, ValueError):
        return None


async def _resolve_watts(hass: HomeAssistant, entry: dict) -> int:
    """Resuelve el valor de una franja.

    Prioridad:
    1. "watts" explicito (entero o callable) - compatibilidad con v0.0.4.
    2. "tariff" (valle | punta): entidad number en vivo, con default si la
       entidad no existe o no esta disponible.
    """
    if "watts" in entry:
        watts = entry["watts"]
        if callable(watts):
            watts = watts(hass)
            if inspect.isawaitable(watts):
                watts = await watts
        return int(watts)
    tariff = entry.get("tariff")
    if tariff not in TARIFFS:
        raise ValueError(f"Franja sin 'watts' ni 'tariff' valida: {entry!r}")
    watts = _tariff_entity_watts(hass, tariff)
    if watts is None:
        watts = TARIFFS[tariff]["default_watts"]
        _LOGGER.warning(
            "Entidad de la tarifa %s no disponible; uso el valor por defecto %d W",
            tariff, watts,
        )
    return watts


async def _write_contracted_power(hass: HomeAssistant, ip: str, watts: int) -> object:
    """Escribe ContractedPower y lo confirma leyendo RealTimeData."""
    session = async_get_clientsession(hass)
    url = f"http://{ip}/write/ContractedPower={watts}"
    async with session.get(url, timeout=_TIMEOUT) as response:
        response.raise_for_status()
        if (await response.text()).strip().upper() == "ERROR":
            raise RuntimeError("el cargador devolvio ERROR")

    async with session.get(f"http://{ip}/RealTimeData", timeout=_TIMEOUT) as response:
        response.raise_for_status()
        data = arreglar_json_invalido(await response.text())
    return data.get("ContractedPower")


async def _apply_contracted_power(hass: HomeAssistant, ip: str, modbus: dict | None,
                                  label: str, watts: int) -> None:
    """Aplica la potencia contratada: Modbus primero, HTTP de reserva."""
    result = None
    if modbus is not None:
        try:
            result = await set_contracted_power(
                modbus["host"], modbus["port"], watts,
                unit=modbus.get("unit", 20),
            )
        except Exception as exc:  # noqa: BLE001 - no hay que matar al timer
            result = {"ok": False, "readback": None, "error": str(exc)}

    if result is not None and result["ok"]:
        _report_modbus(label, watts, result)
        return

    via = "HTTP"
    if result is not None:
        _LOGGER.warning("Modbus no pudo fijar ContractedPower: %s", result["error"])
        via = f"HTTP, tras fallo de Modbus: {result['error']}"
    try:
        actual = await _write_contracted_power(hass, ip, watts)
    except Exception as exc:  # noqa: BLE001
        if result is not None:
            _LOGGER.error(
                "No se pudo fijar ContractedPower en la franja %s: Modbus (%s) y HTTP (%s)",
                label, result["error"], exc,
            )
        else:
            _LOGGER.error(
                "No se pudo fijar ContractedPower en la franja %s: %s", label, exc
            )
        return
    if actual is not None and int(float(actual)) != watts:
        _LOGGER.warning(
            "ContractedPower pedido %s W, el cargador confirma %s W (%s)",
            watts, actual, via,
        )
    else:
        _LOGGER.info("ContractedPower fijado a %s W (franja %s, %s)", watts, label, via)


def _report_modbus(label: str, watts: int, result: dict) -> None:
    """Loguea el resultado del write por Modbus con el eco 3029."""
    readback = result["readback"]
    if readback is None:
        _LOGGER.info(
            "ContractedPower fijado a %s W (franja %s, Modbus; eco 3029 sin leer)",
            watts, label,
        )
    elif float(readback) < 0:
        _LOGGER.warning(
            "ContractedPower escrito a %s W (franja %s, Modbus), pero el eco 3029 "
            "devuelve %s: el firmware no lo esta aplicando (modo FV Exclusivo o "
            "Timed Power activo, o eco no fiable por Modbus)",
            watts, label, readback,
        )
    elif abs(float(readback) - watts) < 0.5:
        _LOGGER.info(
            "ContractedPower fijado a %s W (franja %s, Modbus; eco 3029: %s)",
            watts, label, int(readback),
        )
    else:
        _LOGGER.warning(
            "ContractedPower pedido %s W, el eco 3029 por Modbus indica %s (franja %s)",
            watts, readback, label,
        )


def async_start(hass: HomeAssistant, ip: str, schedule: list = None,
                modbus: dict = None) -> callable:
    """Programa las franjas. Devuelve una funcion que cancela todos los timers.

    modbus: {"host": ..., "port": ...[, "unit": 20]} del conversor RTU/TCP;
    None para usar solo HTTP.
    """
    if schedule is None:
        schedule = CONTRACTED_POWER_SCHEDULE
    state = {"stopped": False}
    cancellers = []

    def _arm(_entry: dict) -> None:
        if state["stopped"]:
            return
        now = dt_util.now()
        target = now.replace(
            hour=_entry["hour"], minute=_entry["minute"], second=0, microsecond=0
        )
        if target <= now:
            target += timedelta(days=1)

        async def _fire(fired_local: datetime) -> None:
            label = f"{_entry['hour']:02d}:{_entry['minute']:02d}"
            try:
                if fired_local.weekday() not in _entry["days"]:
                    _LOGGER.debug("Franja %s: no corresponde a hoy, se omite", label)
                else:
                    watts = await _resolve_watts(hass, _entry)
                    await _apply_contracted_power(hass, ip, modbus, label, watts)
            except Exception as exc:  # noqa: BLE001 - el timer no puede tirar de HA
                _LOGGER.error(
                    "No se pudo fijar ContractedPower en la franja %s: %s", label, exc
                )
            finally:
                _arm(_entry)

        cancellers.append(async_track_point_in_time(hass, _fire, target))

    for entry in schedule:
        _arm(entry)

    def _stop() -> None:
        state["stopped"] = True
        for cancel in list(cancellers):
            cancel()
        cancellers.clear()

    return _stop
