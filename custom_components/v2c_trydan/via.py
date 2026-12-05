"""Enrutado de las vias de lectura/escritura: preferencia y respaldo.

Dos vias disponibles:
- "modbus": Modbus RTU sobre TCP a traves de un conversor RTU/TCP (RS485 ->
  Ethernet). Requiere IP del conversor configurada.
- "wifi": API HTTP local del cargador (interfaz WiFi). Siempre disponible.

Reglas (v0.0.13):
- Sin IP de conversor configurada, solo existe la via wifi.
- Con conversor, la via preferida (via_preferida) se intenta primero. Si
  permitir_respaldo esta activo, la otra via hace de reserva y solo se usa
  si la preferida falla. Con permitir_respaldo inactivo, la preferida es la
  via unica y su fallo se propaga al llamador.
"""
import logging

from homeassistant.const import CONF_IP_ADDRESS

from .const import (
    CONF_DR134_HOST,
    CONF_DR134_PORT,
    CONF_PERMITIR_RESPALDO,
    CONF_VIA_PREFERIDA,
    DR134_PORT_DEFAULT,
    PERMITIR_RESPALDO_DEFAULT,
    VIA_MODBUS,
    VIA_PREFERIDA_DEFAULT,
    VIA_WIFI,
)
from .modbus_io import DEFAULT_UNIT, modbus_set

_LOGGER = logging.getLogger(__name__)


def route_cfg_from_entry(entry) -> dict:
    """Config de enrutado a partir de una config entry.

    Las opciones (entry.options) tienen prioridad sobre la instalacion
    (entry.data). Devuelve un dict con: ip, host, port, unit, via_preferida
    y permitir_respaldo.
    """
    data = getattr(entry, "data", None) or {}
    opts = getattr(entry, "options", None) or {}

    def pick(key, default=None):
        v = opts.get(key)
        if v is None:
            v = data.get(key)
        return default if v is None else v

    try:
        port = int(pick(CONF_DR134_PORT, DR134_PORT_DEFAULT))
    except (TypeError, ValueError):
        port = DR134_PORT_DEFAULT
    preferred = pick(CONF_VIA_PREFERIDA, VIA_PREFERIDA_DEFAULT)
    if preferred not in (VIA_MODBUS, VIA_WIFI):
        preferred = VIA_PREFERIDA_DEFAULT
    return {
        "ip": str(pick(CONF_IP_ADDRESS, "") or "").strip(),
        "host": str(pick(CONF_DR134_HOST, "") or "").strip(),
        "port": port,
        "unit": DEFAULT_UNIT,
        "via_preferida": preferred,
        "permitir_respaldo": bool(
            pick(CONF_PERMITIR_RESPALDO, PERMITIR_RESPALDO_DEFAULT)
        ),
    }


def via_order(route_cfg: dict | None) -> list:
    """Vias a intentar, en orden; solo las disponibles.

    - sin IP de conversor: ["wifi"]
    - modbus preferida + respaldo: ["modbus", "wifi"]
    - wifi preferida + respaldo: ["wifi", "modbus"]
    - modbus preferida sin respaldo: ["modbus"]
    """
    cfg = route_cfg or {}
    preferred = cfg.get("via_preferida") or VIA_PREFERIDA_DEFAULT
    if preferred not in (VIA_MODBUS, VIA_WIFI):
        preferred = VIA_PREFERIDA_DEFAULT
    allow_fb = bool(cfg.get("permitir_respaldo", PERMITIR_RESPALDO_DEFAULT))
    if not str(cfg.get("host") or "").strip():
        return [VIA_WIFI]
    if preferred == VIA_MODBUS:
        pref, fb = VIA_MODBUS, VIA_WIFI
    else:
        pref, fb = VIA_WIFI, VIA_MODBUS
    return [pref, fb] if allow_fb else [pref]


async def execute_write(route_cfg: dict | None, write_ref: int, value: int,
                        read_ref: int | None, http_writer) -> tuple:
    """Escribe por las vias en orden; se detiene en la primera que funcione.

    http_writer: async callable() sin argumentos que realiza la escritura
    por HTTP local (via wifi).
    Devuelve (via, detail). Lanza RuntimeError si ninguna via lo consigue.
    """
    cfg = route_cfg or {}
    order = via_order(cfg)
    errors = []
    for via in order:
        if via == VIA_MODBUS:
            host = str(cfg.get("host") or "").strip()
            if not host:
                errors.append("Modbus: sin IP de conversor")
                continue
            res = await modbus_set(
                host,
                int(cfg.get("port", 502)),
                int(cfg.get("unit", DEFAULT_UNIT)),
                write_ref, int(value), read_ref,
            )
            if res["ok"]:
                rb = "" if res["readback"] is None else f", readback {res['readback']}"
                return via, f"registro {write_ref} escrito (eco {res['echo']}{rb})"
            errors.append(f"Modbus {write_ref}: {res['error']}")
        else:  # VIA_WIFI
            try:
                await http_writer()
            except Exception as exc:  # noqa: BLE001 - si queda via, se intenta
                errors.append(f"HTTP local: {exc}")
            else:
                return via, "escritura HTTP local"
    raise RuntimeError("No se pudo completar la escritura: " + "; ".join(errors))


async def execute_read(route_cfg: dict | None, modbus_reader, http_reader) -> tuple:
    """Lee un valor por las vias en orden; se detiene en la primera que funcione.

    modbus_reader: async callable() sin argumentos que devuelve el valor leido
    por Modbus (vía conversor RTU/TCP).
    http_reader: async callable() sin argumentos que devuelve el valor leido
    por HTTP local (vía wifi).
    Devuelve (via, value). Lanza RuntimeError si ninguna via lo consigue.
    """
    cfg = route_cfg or {}
    order = via_order(cfg)
    errors = []
    for via in order:
        if via == VIA_MODBUS:
            host = str(cfg.get("host") or "").strip()
            if not host:
                errors.append("Modbus: sin IP de conversor")
                continue
            try:
                value = await modbus_reader()
            except Exception as exc:  # noqa: BLE001 - si queda via, se intenta
                errors.append(f"Modbus: {exc}")
            else:
                return via, value
        else:  # VIA_WIFI
            try:
                value = await http_reader()
            except Exception as exc:  # noqa: BLE001 - si queda via, se intenta
                errors.append(f"HTTP local: {exc}")
            else:
                return via, value
    raise RuntimeError("No se pudo completar la lectura: " + "; ".join(errors))
