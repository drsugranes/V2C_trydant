"""Programa la potencia contratada (ContractedPower) por franjas horarias.

Los valores son ASIGNACIONES fijas por ahora. Cada entrada de
CONTRACTED_POWER_SCHEDULE es independiente: "watts" admite un entero o un
callable (sincrono o async) que reciba hass y devuelva el entero. Asi, para
hacer los valores dinamicos (p. ej. segun tarifa PVPC o un sensor), basta
sustituir el entero por esa funcion sin tocar el resto del programa.
"""
import inspect
import logging
from datetime import datetime

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_point_in_time

from .coordinator import arreglar_json_invalido

_LOGGER = logging.getLogger(__name__)

# Dias de la semana: 0 = lunes ... 6 = domingo
LUNES, MARTES, MIERCOLES, JUEVES, VIERNES, SABADO, DOMINGO = range(7)
DIA_ENTREGA = (LUNES, MARTES, MIERCOLES, JUEVES, VIERNES)

# Franjas: a la hora indicada, fijar la potencia contratada (W) esos dias.
# Para valores dinamicos, sustituir "watts" por un callable:
#   "watts": lambda hass: 5300          # sincrono
#   "watts": async def resolver(hass):  # async
#       return int(hass.states.get("sensor.pvpc_pico").state)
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


def async_start(hass: HomeAssistant, ip: str, schedule: list = None) -> callable:
    """Programa las franjas. Devuelve una funcion que cancela todos los timers."""
    if schedule is None:
        schedule = CONTRACTED_POWER_SCHEDULE
    cancellers = []

    for entry in schedule:
        async def _fire(_entry=entry):
            now = datetime.now()
            if now.weekday() not in _entry["days"]:
                return
            label = f"{_entry['hour']:02d}:{_entry['minute']:02d}"
            try:
                watts = await _resolve_watts(hass, _entry)
                actual = await _write_contracted_power(hass, ip, watts)
                if actual is not None and int(float(actual)) != watts:
                    _LOGGER.warning(
                        "ContractedPower pedido %s W, el cargador confirma %s W",
                        watts, actual,
                    )
                else:
                    _LOGGER.info("ContractedPower fijado a %s W (franja %s)", watts, label)
            except Exception as exc:  # noqa: BLE001 - el timer no puede tirar de HA
                _LOGGER.error("No se pudo fijar ContractedPower en la franja %s: %s", label, exc)

        cancellers.append(async_track_point_in_time(entry["hour"], entry["minute"], _fire))

    def _stop() -> None:
        for cancel in cancellers:
            cancel()

    return _stop
