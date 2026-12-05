"""Programa la potencia contratada (ContractedPower) por franjas horarias.

Definicion de contrato (v0.0.6):
  - Punta: lunes a viernes, 8:00-24:00. El cambio se dispara a las 07:55
    (entidad time "punta", default) para tener margen.
  - Valle: el resto (noches, fines de semana y festivos; de momento no se
    consideran los festivos).

Resolucion del valor de cada franja:
1. "watts" explicito en la entrada (entero o callable) si lo lleva;
2. "tariff"/"apply" ("valle" | "punta"): lee en vivo la entidad number
   correspondiente. Si no existe o no esta disponible, default de const.py.

Las horas de inicio son entidades time editables desde la interfaz; al
cambiarlas el programador se re-arma sin reinicio.
Si el valor cambia mientras su franja esta activa, se aplica al momento
(lo piden las entidades number); fuera de su franja, en el proximo fuego.

Vias de escritura (v0.0.13):
Se intenta la via preferida (modbus o wifi) y, si permitir_respaldo esta
activo, la otra via hace de reserva solo si la preferida falla:
- modbus: Modbus RTU sobre TCP a traves del conversor RTU/TCP, registro 6021,
  eco 3029. Va por cable, sin tocar la WiFi del cargador.
- wifi: HTTP local del cargador (interfaz WiFi). Siempre disponible.
Si la preferida es wifi y Modbus no esta configurado, solo existe wifi.

Nota: con modo FV Exclusivo o Timed Power activo el firmware acepta 6021
pero no lo aplica, y el eco 3029 devuelve -1; el log lo distingue de un
fallo real de la escritura.

Nota v0.0.9: el firmware 2.5.1 ecoea la escritura a 6021 enmascarada a
8 bits (3200 -> 128, 2950 -> 134, 3300 -> 228) aunque la ACKea. La
confirmacion la hace el readback 3029; si este contradice el pedido, se
cuenta como fallo y se pasa a la reserva HTTP.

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
from homeassistant.helpers.event import (
    async_track_point_in_time,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_TIME_PUNTA,
    DEFAULT_TIME_VALLE,
    DEFAULT_WATTS_PUNTA,
    DEFAULT_WATTS_VALLE,
    DOMAIN,
    UNIQUE_PUNTA,
    UNIQUE_TIME_PUNTA,
    UNIQUE_TIME_VALLE,
    UNIQUE_VALLE,
)
from .coordinator import arreglar_json_invalido
from .contracted_power_modbus import set_contracted_power
from .via import via_order
from .const import VIA_MODBUS, VIA_WIFI

_LOGGER = logging.getLogger(__name__)

# Dias de la semana: 0 = lunes ... 6 = domingo
LUNES, MARTES, MIERCOLES, JUEVES, VIERNES, SABADO, DOMINGO = range(7)
DIA_ENTREGA = (LUNES, MARTES, MIERCOLES, JUEVES, VIERNES)
FIN_DE_SEMANA = (SABADO, DOMINGO)

# Tarifas: cada una con entidad number (valor W) y entidad time (hora de
# inicio). unique_id de cada entidad + default si no existe o no esta
# disponible.
TARIFFS = {
    "valle": {
        "watts_unique_id": UNIQUE_VALLE,
        "default_watts": DEFAULT_WATTS_VALLE,
        "time_unique_id": UNIQUE_TIME_VALLE,
        "default_time": DEFAULT_TIME_VALLE,
    },
    "punta": {
        "watts_unique_id": UNIQUE_PUNTA,
        "default_watts": DEFAULT_WATTS_PUNTA,
        "time_unique_id": UNIQUE_TIME_PUNTA,
        "default_time": DEFAULT_TIME_PUNTA,
    },
}

# Franjas. "apply" = tarifa cuyo valor W se fija; "time_key" = entidad time
# que fija la hora de inicio (se resuelve en vivo). Una entrada puede
# llevar ademas "watts" explicito, que tiene prioridad.
CONTRACTED_POWER_SCHEDULE = [
    # Valle: 00:00 de todos los dias (noches y fines de semana)
    {"days": range(7), "apply": "valle", "time_key": "valle"},
    # Punta: 07:55 de lunes a viernes
    {"days": DIA_ENTREGA, "apply": "punta", "time_key": "punta"},
    # Fin de semana: a la hora de inicio de punta se re-afirma el valle
    {"days": FIN_DE_SEMANA, "apply": "valle", "time_key": "punta"},
]

_TIMEOUT = aiohttp.ClientTimeout(total=5, connect=2)


def _parse_time_state(state) -> tuple[int, int] | None:
    """'HH:MM' (o 'H:M', 'HH:MM:SS') -> (hora, minuto); None si no es valida."""
    try:
        parts = str(state).strip().split(":")
        hour, minute = int(parts[0]), int(parts[1])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except (IndexError, ValueError):
        pass
    return None


def _entity_by_unique(hass: HomeAssistant, platform: str, unique_id: str):
    """(entity_id, state) de una entidad por unique_id; (None, None) si no."""
    entity_id = None
    try:
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(platform, DOMAIN, unique_id)
    except Exception:  # noqa: BLE001 - registro no disponible
        return None, None
    if not entity_id:
        return None, None
    return entity_id, hass.states.get(entity_id)


def _resolve_watts(hass: HomeAssistant, tariff: str) -> int:
    """Valor W de una tarifa: entidad number en vivo, con default si no."""
    info = TARIFFS[tariff]
    entity_id, state = _entity_by_unique(hass, "number", info["watts_unique_id"])
    if state is not None and state.state not in (None, "unknown", "unavailable"):
        try:
            return int(float(state.state))
        except (TypeError, ValueError):
            pass
    watts = info["default_watts"]
    _LOGGER.warning(
        "Entidad de la tarifa %s no disponible; uso el valor por defecto %d W",
        tariff, watts,
    )
    return watts


def _resolve_time(hass: HomeAssistant, tariff: str) -> tuple[int, int]:
    """Hora de inicio de una tarifa: entidad time en vivo, con default si no."""
    info = TARIFFS[tariff]
    _, state = _entity_by_unique(hass, "time", info["time_unique_id"])
    if state is not None and state.state not in (None, "unknown", "unavailable"):
        parsed = _parse_time_state(state.state)
        if parsed is not None:
            return parsed
    return info["default_time"]


def active_tariff_now(hass: HomeAssistant) -> str:
    """Tarifa vigente ahora mismo: 'valle' o 'punta'.

    Punta = lunes a viernes desde la hora de inicio de punta hasta 24:00;
    valle = todo lo demas (incluidos fines de semana).
    """
    now = dt_util.now()
    if now.weekday() >= 5:
        return "valle"
    hour, minute = _resolve_time(hass, "punta")
    return "punta" if (now.hour, now.minute) >= (hour, minute) else "valle"


async def apply_tariff_now(hass: HomeAssistant, tariff: str, ip: str,
                           route_cfg: dict | None, watts: int) -> None:
    """Aplica watts al momento (cambio de valor dentro de su franja)."""
    await _apply_contracted_power(hass, ip, route_cfg, f"manual ({tariff})", int(watts))


async def _resolve_watts_entry(hass: HomeAssistant, entry: dict) -> int:
    """Resuelve el valor de una entrada de schedule.

    Prioridad:
    1. "watts" explicito (entero o callable) - compatibilidad con v0.0.4/5.
    2. "apply"/"tariff" (valle | punta): entidad number en vivo con default.
    """
    if "watts" in entry:
        watts = entry["watts"]
        if callable(watts):
            watts = watts(hass)
            if inspect.isawaitable(watts):
                watts = await watts
        return int(watts)
    tariff = entry.get("apply") or entry.get("tariff")
    if tariff not in TARIFFS:
        raise ValueError(f"Franja sin 'watts' ni 'apply' valido: {entry!r}")
    return _resolve_watts(hass, tariff)


async def _write_contracted_power(hass: HomeAssistant, ip: str, watts: int) -> object:
    """Escribe ContractedPower.

    Devuelve el valor confirmado por lectura; None si la escritura fue
    aceptada por el cargador pero la lectura de confirmacion fallo (aviso en
    log). Lanza solo si la propia escritura fallo.
    """
    session = async_get_clientsession(hass)
    url = f"http://{ip}/write/ContractedPower={watts}"
    async with session.get(url, timeout=_TIMEOUT) as response:
        response.raise_for_status()
        if (await response.text()).strip().upper() == "ERROR":
            raise RuntimeError("el cargador devolvio ERROR")

    try:
        async with session.get(f"http://{ip}/RealTimeData", timeout=_TIMEOUT) as response:
            response.raise_for_status()
            data = arreglar_json_invalido(await response.text())
        return data.get("ContractedPower")
    except Exception as exc:  # noqa: BLE001 - la escritura si llego
        _LOGGER.warning(
            "Escritura HTTP de ContractedPower=%d W aceptada, pero no se pudo "
            "confirmar por lectura (%s)", watts, exc,
        )
        return None


async def _apply_contracted_power(hass: HomeAssistant, ip: str, route_cfg: dict | None,
                                  label: str, watts: int) -> None:
    """Aplica la potencia contratada por las vias en orden (preferida + respaldo).

    - via modbus: set_contracted_power (6021 en unidades de 100 W en fw 2.5.x,
      eco 3029). Si ACKea y el readback cuadra (o es no fiable documentado),
      cuenta como aplicado.
    - via wifi: HTTP local del cargador, con confirmacion por lectura.
    Si la via preferida es modbus y falla, la reserva HTTP lleva en el log el
    motivo del fallo de Modbus. Si ninguna via lo consigue, ERROR final.
    """
    cfg = route_cfg or {}
    order = via_order(cfg)
    host = str(cfg.get("host") or "").strip()
    port = int(cfg.get("port", 502))
    unit = int(cfg.get("unit", 20))
    modbus_err = None

    for via in order:
        if via == VIA_MODBUS:
            if not host:
                modbus_err = "sin IP de conversor"
                continue
            try:
                result = await set_contracted_power(host, port, watts, unit=unit)
            except Exception as exc:  # noqa: BLE001 - no hay que matar al timer
                result = {"ok": False, "readback": None, "error": str(exc)}
            if result.get("ok"):
                _report_modbus(label, watts, result)
                return
            modbus_err = result.get("error") or "fallo desconocido"
            _LOGGER.warning(
                "Modbus %s:%s (unit %s) no pudo fijar ContractedPower: %s",
                host, port, unit, modbus_err,
            )
        else:  # VIA_WIFI
            via_label = "HTTP local" if not modbus_err else f"HTTP, tras fallo de Modbus: {modbus_err}"
            try:
                actual = await _write_contracted_power(hass, ip, watts)
            except Exception as exc:  # noqa: BLE001
                if modbus_err:
                    _LOGGER.error(
                        "No se pudo fijar ContractedPower en la franja %s: Modbus (%s) y HTTP (%s)",
                        label, modbus_err, exc,
                    )
                else:
                    _LOGGER.error(
                        "No se pudo fijar ContractedPower en la franja %s: %s", label, exc
                    )
                return
            if actual is None:
                _LOGGER.info(
                    "ContractedPower fijado a %d W (franja %s, %s; escritura "
                    "aceptada, sin confirmacion por lectura)",
                    watts, label, via_label,
                )
            elif int(float(actual)) != watts:
                _LOGGER.warning(
                    "ContractedPower pedido %d W, el cargador confirma %s W (%s)",
                    watts, actual, label,
                )
            else:
                _LOGGER.info(
                    "ContractedPower fijado a %d W (franja %s, %s)",
                    watts, label, via_label,
                )
            return

    # Solo se intento via modbus (sin wifi permitida) y fallo
    if modbus_err:
        _LOGGER.error(
            "No se pudo fijar ContractedPower en la franja %s: %s", label, modbus_err
        )


def _report_modbus(label: str, watts: int, result: dict) -> None:
    """Loguea el resultado de la escritura por Modbus.

    set_contracted_power ya garantiza: readback None (no pudo leerse),
    -1 (firmware no lo aplica), 0 (no fiable en 2.5.x, documentado) o un
    valor consistente con lo escrito (en W o en unidades de 100 W).
    """
    readback = result["readback"]
    reg = result.get("reg")
    echo = result.get("echo")
    base = (f"ContractedPower {watts} W (franja {label}, Modbus; "
            f"registro 6021 <- {reg}, eco {echo}")
    if readback is None:
        _LOGGER.warning(
            base + "; 3029 sin leer; cuenta el ACK de la escritura como aplicado)",
        )
    elif float(readback) < 0:
        _LOGGER.warning(
            base + f"; 3029: {readback} -> el firmware no lo esta aplicando "
            "(modo FV Exclusivo o Timed Power activo, o eco no fiable por Modbus))",
        )
    elif float(readback) == 0:
        _LOGGER.warning(
            base + "; 3029: 0 -> no fiable en fw 2.5.x (documentado); cuenta el "
            "ACK de la escritura como aplicado. Verificar en la UI/app del cargador)",
        )
    else:
        _LOGGER.info(
            base + f"; 3029: {readback} consistente)",
        )


def async_start(hass: HomeAssistant, ip: str, schedule: list = None,
                route_cfg: dict = None) -> callable:
    """Programa las franjas. Devuelve una funcion que cancela todos los timers.

    Las horas de cada franja se resuelven de las entidades time en el momento
    de armar; si una entidad time cambia, el programador se re-arma solo.

    route_cfg: config de enrutado (via preferida + respaldo) de via.py;
    None para usar solo la via wifi (HTTP local).
    """
    if schedule is None:
        schedule = CONTRACTED_POWER_SCHEDULE
    state = {"stopped": False}
    cancellers = []

    def _arm(_entry: dict) -> None:
        if state["stopped"]:
            return
        hour, minute = _resolve_time(hass, _entry.get("time_key", "valle"))
        now = dt_util.now()
        target = now.replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        if target <= now:
            target += timedelta(days=1)

        async def _fire(fired_local: datetime) -> None:
            label = f"{hour:02d}:{minute:02d}"
            try:
                if fired_local.weekday() not in _entry["days"]:
                    _LOGGER.debug("Franja %s: no corresponde a hoy, se omite", label)
                else:
                    watts = await _resolve_watts_entry(hass, _entry)
                    await _apply_contracted_power(hass, ip, route_cfg, label, watts)
            except Exception as exc:  # noqa: BLE001 - el timer no puede tirar de HA
                _LOGGER.error(
                    "No se pudo fijar ContractedPower en la franja %s: %s", label, exc
                )
            finally:
                _arm(_entry)

        cancellers.append(async_track_point_in_time(hass, _fire, target))

    def _rearm() -> None:
        """Cancela todo y vuelve a armar con las horas actuales."""
        for cancel in list(cancellers):
            cancel()
        cancellers.clear()
        if state["stopped"]:
            return
        for _entry in schedule:
            _arm(_entry)
        _register_time_listener()

    for entry in schedule:
        _arm(entry)

    # Re-armado si cambia alguna entidad time (hora de inicio de franja)
    def _register_time_listener() -> None:
        time_entity_ids = []
        try:
            registry = er.async_get(hass)
            for info in TARIFFS.values():
                entity_id = registry.async_get_entity_id(
                    "time", DOMAIN, info["time_unique_id"]
                )
                if entity_id:
                    time_entity_ids.append(entity_id)
        except Exception:  # noqa: BLE001 - sin registro: sin re-armado
            time_entity_ids = []

        if not time_entity_ids:
            return

        def _on_time_change(event) -> None:
            data = getattr(event, "data", None) or {}
            _LOGGER.info(
                "Hora de franja cambiada (%s -> %s); re-arma el programador",
                data.get("entity_id"), data.get("new_state"),
            )
            _rearm()

        cancellers.append(
            async_track_state_change_event(hass, time_entity_ids, _on_time_change)
        )

    _register_time_listener()

    def _stop() -> None:
        state["stopped"] = True
        for cancel in list(cancellers):
            cancel()
        cancellers.clear()

    return _stop
