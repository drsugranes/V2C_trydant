"""Escribe la potencia contratada (registro 6021) por Modbus RTU sobre TCP.

El conversor RTU/TCP es una tuberia transparente: no traduce la cabecera MBAP
a RTU, asi que dentro del socket TCP se envian tramas RTU (esclavo + funcion
+ datos + CRC16). El cargador atiende en la direccion de esclavo 20, su
valor de fabrica por RS485.

Confirmacion: registro 3029, leido como float big-endian (2 registros).
Documentado: puede devolver -1 en configuraciones donde la API HTTP devuelve
el valor guardado (modo Exclusivo o Timed Power activos); en ese caso la
escritura fue aceptada pero el firmware no la esta aplicando.

Quirk observado en firmware 2.5.1 (2026-12-04):
1. UNIDAD: el registro 6021 ya no esta en vatios. El valor se interpreta en
   unidades de 100 W (0.1 kW): escribir 5200 dejo el cargador en 520000 W
   (visto en la UI del usuario). Evidencia: el JSON interno del firmware usa
   power:46.0 (=4.6 kW) para el timming, y la clave NVS es maxpower.
   Correcto: 5200 W -> 52. (En 2.4.4 el valor era en W.)
2. ECHO: el ACK de la escritura devuelve el valor enmascarado a 8 bits
   (con la unidad vieja: 3200 -> 128, 2950 -> 134, 3300 -> 228).
   El eco NO sirve de confirmacion: solo cuenta el ACK del registro.
3. READBACK 3029: documentado como no fiable en 2.5.x (devuelve 0 o -1
   segun configuracion). -1 sigue avisando en el log (modo FV Exclusivo o
   Timed Power activos); 0 se trata como no confirmable. Si devuelve un
   valor > 0 que no cuadra con lo escrito (ni en W ni en unidades de 100 W),
   es fallo real y se cae a HTTP.

El transporte RTU y las primitivas genericas viven en modbus_io.py; aqui solo
queda la logica especifica de 6021/3029 (unidad de 100 W del fw 2.5.x, eco de
8 bits, reglas de confirmacion).
"""
import logging
import struct

from .modbus_io import (  # noqa: F401  (reexportados por compatibilidad)
    DEFAULT_TIMEOUT,
    DEFAULT_UNIT,
    EXCEPCIONES,
    ModbusRTUError,
    crc16,
    read_floats,
    rtu_request,
)

_LOGGER = logging.getLogger(__name__)

REG_WRITE_CONTRACTED = 0x1785  # 6021 (W) - 0x1785 = 6021 dec (hoja oficial V2C: 6021 | 1785)
REG_READ_CONTRACTED = 0x0BD5   # 3029 (float, 2 registros)
assert REG_WRITE_CONTRACTED == 6021, "el registro de escritura debe ser 6021 (0x1785)"
assert REG_READ_CONTRACTED == 3029, "el registro de lectura debe ser 3029 (0x0BD5)"

# fw 2.5.x: 6021 en unidades de 100 W (0.1 kW). 5200 W -> 52.
# (En 2.4.4 el valor era en W; el cambio de unidad rompio v0.0.8/9.)
POWER_UNIT_W = 100.0

# El cargador redondea la potencia a decenas de W (pedido 2950 -> confirmado
# 2900). La tolerancia se aplica en la escala del readback que se compara.
CONFIRM_TOLERANCE_W = 60.0


async def _write_6021(host: str, port: int, unit: int, watts: int, timeout_s: float) -> tuple:
    """Escribe 6021 con el valor convertido a unidades de 100 W (fw 2.5.x).

    Devuelve (valor_de_registro, eco). Lanza ModbusRTUError solo si el ACK
    llega de otro registro, con excepcion o trama corrupta. El valor
    ecoeado NO se exige igual al enviado: el firmware 2.5.x ecoea 8 bits.
    """
    reg_value = int(round(watts / POWER_UNIT_W))
    body = await rtu_request(
        host, port, unit, 0x06,
        struct.pack(">HH", REG_WRITE_CONTRACTED, reg_value),
        resp_len=4, timeout_s=timeout_s,
    )
    echo_addr, echo_value = struct.unpack(">HH", body)
    if echo_addr != REG_WRITE_CONTRACTED:
        raise ModbusRTUError(
            f"ACK en el registro {echo_addr}, se esperaba {REG_WRITE_CONTRACTED}"
        )
    return reg_value, echo_value


async def _read_3029(host: str, port: int, unit: int, timeout_s: float) -> float:
    """Lee 3029 (float big-endian, 2 registros)."""
    vals = await read_floats(host, port, unit, REG_READ_CONTRACTED, 1, timeout_s)
    return vals[0]


async def set_contracted_power(host: str, port: int, watts: int,
                               unit: int = DEFAULT_UNIT,
                               timeout_s: float = DEFAULT_TIMEOUT) -> dict:
    """Escribe 6021 (unidades de 100 W en fw 2.5.x) y consulta 3029.

    Devuelve {"ok", "reg", "echo", "readback", "error"}.

    - ok=True: el cargador ACKeo el registro 6021 y, si el readback 3029 dio
      un valor > 0, cuadra con lo escrito (en W o en unidades de 100 W).
      Un readback de -1 o 0 se trata como no confirmable (documentado en
      2.5.x); el programador lo distingue en el log.
    - ok=False: el ACK llego de otro registro, hubo excepcion/trama corrupta,
      o el readback contradice el valor escrito en ambas escalas conocidas.
    Nunca lanza: el programador decide como loguear cada caso.
    """
    try:
        reg_value, echo = await _write_6021(host, port, unit, watts, timeout_s)
    except Exception as exc:  # noqa: BLE001 - se devuelve a quien loguea
        return {"ok": False, "reg": None, "echo": None, "readback": None, "error": str(exc)}
    readback = None
    try:
        readback = await _read_3029(host, port, unit, timeout_s)
    except Exception:  # noqa: BLE001 - la escritura si se ACKeo
        readback = None
    if readback is not None and readback > 0:
        # 3029 dio un valor: debe cuadrar con lo escrito, en W o en 100 W.
        tol_w = CONFIRM_TOLERANCE_W
        tol_u = max(CONFIRM_TOLERANCE_W, 1.0) / POWER_UNIT_W
        if (abs(float(readback) - float(watts)) > tol_w
                and abs(float(readback) - float(watts) / POWER_UNIT_W) > tol_u):
            return {
                "ok": False, "reg": reg_value, "echo": echo, "readback": readback,
                "error": (
                    f"escritura ACK (registro {reg_value}, eco {echo}) pero el "
                    f"readback 3029 da {readback}, que no cuadra con {watts} W"
                ),
            }
    return {"ok": True, "reg": reg_value, "echo": echo, "readback": readback, "error": None}
