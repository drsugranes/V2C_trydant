"""Programa la potencia contratada (ContractedPower) por franjas horarias.

Los valores son ASIGNACIONES fijas por ahora. Cada entrada de
CONTRACTED_POWER_SCHEDULE es independiente: "watts" admite un entero o un
callable (sincrono o async) que reciba hass y devuelva el entero. Asi, para
hacer los valores dinamicos (p. ej. segun tarifa PVPC o un sensor), basta
sustituir el entero por esa funcion sin tocar el resto del programa.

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
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.util import dt as dt_util

from .coordinator import arreglar_json_invalido
from .contracted_power_modbus import set_contracted_power

_LOGGER = logging.getLogger(__name__)

# Dias de la semana: 0 = lunes ... 6 = domingo
LUNES, MARTES, MIERCOLES, JUEVES, VIERNES, SABADO, DOMINGO = range(7)
DIA_ENTREGA = (LUNES, MARTES, MIERCOLES, JUEVES, VIERNES)

# Franjas: a la hora indicada (hora local), fijar la potencia contratada (W)
# esos dias. Para valores dinamicos, sustituir "watts" por un callable:
#   "watts": lambda hass: 5300               # sincrono
#   "watts": async def resolver(hass): ...   # async
CONTRACTED_POWER_SCHEDULE = [
    {"hour": 0, "minute": 0, "days": DIA_ENTREGA, "watts": 5300},
    {"hour": 7, "minute": 55, "days": DIA_ENTREGA, "watts": 3300},
]

_TIMEOUT = aiohttp.ClientTimeout(total=5, connect=2)


async def _resolve_watts(hass: HomeAssistant, entry: dict) -> int:
    """Resuelve el valor de una franja: entero fijo o callable dinamico."""
    watts = entry["watts"]
    if callable(watts):
        watts = watts(hass)
        if inspect.isawaitable(watts):
            watts = await watts
    return int(watts)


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
                    _LOGGER.debug("Franja %s: no es dia laborable, se omite", label)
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
