"""V2C Trydan: transporte Modbus RTU sobre TCP y primitivas genericas.

El conversor RTU/TCP (RS485 -> Ethernet) es una tuberia transparente: NO traduce
a Modbus TCP (MBAP). Dentro del socket van tramas RTU tal cual:
esclavo + funcion + datos + CRC16, y el esclavo es la direccion RS485 del
cargador (20 por defecto, valor de fabrica).

Mapa de registros: hoja oficial V2C (revisada 2026-05-04 para fw 2.4.4)
contrastada registro a registro en firmware 2.5.1 (referencias/modbus-tcp.md
de projects/v2charge, fuente pablopen/v2c-trydan-poll). Resumen:

- Lectura (funcion 0x03): cada REF 30xx es UN float IEEE-754 big-endian que
  ocupa 2 registros de 16 bits (palabra alta primero). El count de la peticion
  va en palabras: read(3010, 72) devuelve las 36 REFs 3010..3045.
- Escritura (funcion 0x06): registro de 16 bits, un word por direccion. La
  zona 6010-6029 NO es legible (excepcion 2); para verificar una escritura se
  lee la REF 30xx correspondiente.
- Latencia medida: 430-620 ms por transaccion (tick de servicio del firmware).
- Un socket y una peticion a la vez (los transaction ids se descuadran con
  peticiones encadenadas rapidas).

Excepciones no estandar del equipo: 229 = count impar, 230 = mas alla de
3045. Las estandar: 1 funcion ilegal, 2 direccion ilegal, 3 valor ilegal.
"""
import logging
import socket
import struct
from asyncio import get_running_loop, timeout as async_timeout

_LOGGER = logging.getLogger(__name__)

DEFAULT_UNIT = 20
DEFAULT_TIMEOUT = 4.0

# ------------------- Mapa de escritura (0x06, 16-bit) -------------------
REG_WRITE_PAUSE = 6010            # 0 reanudar, 1 pausar
REG_WRITE_LOCK = 6011             # 0 desbloquear, 1 bloquear
REG_WRITE_PROGRAM = 6012          # 0 calendario off, 1 on
REG_WRITE_INTENSITY = 6013        # 6..32 A, techo del usuario
REG_WRITE_DYNAMIC = 6014          # 0 off, 1 on (no a 0 en mitad de sesion)
REG_WRITE_MIN_INTENSITY = 6017    # A, suelo de la oferta
REG_WRITE_MAX_INTENSITY = 6018    # A, techo de la oferta
REG_WRITE_PAUSE_DYNAMIC = 6019    # 0 reanudar modulacion, 1 pausar
REG_WRITE_DYNAMIC_POWER_MODE = 6020  # 0..5 modos
REG_WRITE_CONTRACTED_POWER = 6021   # 100 W por unidad en fw 2.5.x
REG_WRITE_VOLTAGE = 6025          # V, requiere reinicio, nunca 0
REG_WRITE_LOGO_LED = 6026         # 0/1
REG_WRITE_LIGHT_LED = 6027        # 0..100 %

# ------------------- Mapa de lectura (0x03, float32) ---------------------
# REF -> clave que usa la API HTTP local (RealTimeData).
REF_KEY = {
    3010: "ChargeState",
    3011: "ChargePower",
    3012: "ChargeEnergy",
    3013: "SlaveError",
    3014: "ChargeTime",
    3015: "PWMValue",              # solo Modbus (ADC del pilot)
    3016: "HousePower",
    3017: "FVPower",
    3018: "Paused",
    3019: "Locked",
    3020: "Timer",
    3021: "Intensity",
    3022: "Dynamic",
    3023: "Payment",               # solo Modbus
    3024: "OCPP",                  # solo Modbus
    3025: "MinIntensity",
    3026: "MaxIntensity",
    3027: "PauseDynamic",
    3028: "DynamicPowerMode",
    3029: "ContractedPower",
    3030: "VoltageInstallation",
    3031: "LogoLED",
    3032: "LightLED",
    3033: "IntensityMeasure_L1",
    3034: "IntensityMeasure_L2",
    3035: "IntensityMeasure_L3",
    3036: "GridPower",
    3037: "BatteryPower",
    3038: "FirmwareMajor",
    3039: "FirmwareMinor",
    3040: "FirmwarePatch",
    3041: "FirmwareBeta",
    3042: "ChargeMode",
    3043: "VoltageMeasure_L1",
    3044: "VoltageMeasure_L2",
    3045: "VoltageMeasure_L3",
}
REF_BASE = 3010
N_REFS_FW25 = 36    # 3010..3045 (firmware >= 2.5.0)
N_REFS_FW24 = 28    # 3010..3041 (firmware 2.4.x)

EXCEPCIONES = {
    1: "funcion no soportada",
    2: "direccion invalida",
    3: "valor invalido",
    4: "fallo del esclavo",
    6: "esclavo ocupado",
    11: "gateway sin respuesta",
    229: "count de palabras impar (no estandar del equipo)",
    230: "lectura mas alla del final de la zona (no estandar del equipo)",
}


class ModbusRTUError(Exception):
    """Error de la trama RTU: excepcion, CRC o respuesta mal formada."""


def crc16(data: bytes) -> int:
    """CRC16/Modbus."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


async def _recv_n(sock: socket.socket, loop, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = await loop.sock_recv(sock, n - len(buf))
        if not chunk:
            raise ModbusRTUError("el otro extremo cerro la conexion")
        buf += chunk
    return buf


async def rtu_request(host: str, port: int, unit: int, func: int, payload: bytes,
                      resp_len: int, timeout_s: float) -> bytes:
    """Envia una trama RTU por TCP y devuelve el cuerpo de respuesta normal.

    Lanza ModbusRTUError en excepcion del esclavo, CRC invalido o respuesta
    mal formada.
    """
    loop = get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setblocking(False)
    try:
        async with async_timeout(timeout_s):
            await loop.sock_connect(sock, (host, port))
            pdu = bytes([unit, func]) + payload
            await loop.sock_sendall(sock, pdu + struct.pack("<H", crc16(pdu)))
            head = await _recv_n(sock, loop, 3)
            if head[0] != unit:
                raise ModbusRTUError(
                    f"respuesta del esclavo {head[0]}, se esperaban tramas de la {unit}"
                )
            if head[1] & 0x80:
                code = head[2]
                await _recv_n(sock, loop, 2)  # el CRC de la excepcion
                raise ModbusRTUError(
                    f"excepcion {code}: {EXCEPCIONES.get(code, 'codigo desconocido')}"
                )
            if head[1] != func:
                raise ModbusRTUError(
                    f"funcion de respuesta 0x{head[1]:02X}, se esperaba 0x{func:02X}"
                )
            rest = await _recv_n(sock, loop, resp_len + 1)
            raw = head + rest
            if crc16(raw[:-2]) != struct.unpack("<H", raw[-2:])[0]:
                raise ModbusRTUError(
                    "CRC invalido: el conversor devolvio algo que no es Modbus limpio"
                )
    finally:
        sock.close()
    return raw[2:2 + resp_len]


def _round_floats(vals: list) -> list:
    """Los enteros exactos los devuelve como int (como la API HTTP), el resto float."""
    out = []
    for v in vals:
        if v == int(v) and abs(v) < 2**31:
            out.append(int(v))
        else:
            out.append(v)
    return out


async def read_floats(host: str, port: int, unit: int, ref: int, n_refs: int,
                      timeout_s: float = DEFAULT_TIMEOUT) -> list:
    """Lee n_refs REFs consecutivas (float32 big-endian, 2 registros c/u).

    Devuelve la lista de valores. Lanza ModbusRTUError en fallo de transporte,
    excepcion o respuesta incoherente.
    """
    n_words = 2 * n_refs
    body = await rtu_request(
        host, port, unit, 0x03,
        struct.pack(">HH", ref, n_words),
        resp_len=1 + 4 * n_refs, timeout_s=timeout_s,
    )
    count = body[0]
    if count != 4 * n_refs:
        raise ModbusRTUError(f"se esperaban {4 * n_refs} bytes de datos, llegaron {count}")
    vals = [struct.unpack(">f", body[1 + 4 * i:5 + 4 * i])[0] for i in range(n_refs)]
    return _round_floats(vals)


async def read_sensor_block(host: str, port: int, unit: int,
                            timeout_s: float = DEFAULT_TIMEOUT + 1.0) -> dict:
    """Lee el bloque completo 3010..3045 en una transaccion y devuelve un dict
    con las claves de la API HTTP local (ChargePower, Intensity, ...).

    En firmware 2.4.x (que no expone 3042-3045) reintenta con el rango corto
    3010..3041. Lanza ModbusRTUError si ninguna de las dos lecturas funciona.
    """
    try:
        vals = await read_floats(host, port, unit, REF_BASE, N_REFS_FW25, timeout_s)
    except ModbusRTUError as exc:
        if "230" in str(exc) or "229" in str(exc):
            _LOGGER.debug("bloque 3010..3045 no disponible (%s); pruebo 3010..3041", exc)
            vals = await read_floats(host, port, unit, REF_BASE, N_REFS_FW24, timeout_s)
        else:
            raise
    return {REF_KEY[REF_BASE + i]: vals[i] for i in range(len(vals)) if REF_BASE + i in REF_KEY}


async def write_register(host: str, port: int, unit: int, ref: int, value: int,
                         timeout_s: float = DEFAULT_TIMEOUT) -> tuple:
    """Escribe un registro de 16 bits (funcion 0x06).

    Devuelve (registro_ack, valor_ecoeado). Lanza ModbusRTUError si el ACK no
    viene del registro pedido o hay fallo de transporte/excepcion.
    """
    body = await rtu_request(
        host, port, unit, 0x06,
        struct.pack(">HH", ref, int(value) & 0xFFFF),
        resp_len=4, timeout_s=timeout_s,
    )
    echo_ref, echo_value = struct.unpack(">HH", body)
    if echo_ref != ref:
        raise ModbusRTUError(f"ACK en el registro {echo_ref}, se esperaba {ref}")
    return echo_ref, echo_value


async def modbus_set(host: str, port: int, unit: int, write_ref: int, value: int,
                     read_ref: int | None = None,
                     timeout_s: float = DEFAULT_TIMEOUT) -> dict:
    """Escribe write_ref y (si se da read_ref) confirma leyendo esa REF.

    Devuelve {"ok", "echo", "readback", "error"} y NUNCA lanza:
    - ok=True: el cargador ACKeo el registro y, si hay readback, cuadra con el
      valor escrito (tolerancia 0.5, valores enteros pequenos).
    - ok=False: fallo de transporte/excepcion, ACK de otro registro, o el
      readback contradice el valor. El mensaje "error" indica cual.
    """
    try:
        _, echo = await write_register(host, port, unit, write_ref, value, timeout_s)
    except Exception as exc:  # noqa: BLE001 - quien llama decide el fallback
        return {"ok": False, "echo": None, "readback": None, "error": str(exc)}
    readback = None
    if read_ref is not None:
        try:
            readback = (await read_floats(host, port, unit, read_ref, 1, timeout_s))[0]
        except Exception:  # noqa: BLE001 - la escritura si se ACKeo
            readback = None
    if readback is not None and abs(float(readback) - float(value)) > 0.5:
        return {
            "ok": False, "echo": echo, "readback": readback,
            "error": (
                f"escritura ACK en {write_ref} ({echo}) pero el readback {read_ref} "
                f"da {readback}, se esperaba {value}"
            ),
        }
    return {"ok": True, "echo": echo, "readback": readback, "error": None}


async def try_modbus_first(cfg: dict | None, write_ref: int, value: int,
                           read_ref: int | None = None,
                           timeout_s: float = DEFAULT_TIMEOUT) -> tuple:
    """Escribe por Modbus si hay conversor configurado.

    Devuelve (via, detail):
    - via="modbus": escrito y confirmado; detail = "registro <ref>, readback <v>".
    - via=None: sin config de Modbus o fallo -> el llamador usa su via HTTP.
      detail = motivo (para loguear).
    """
    if not cfg or not cfg.get("host"):
        return None, "sin conversor Modbus configurado"
    res = await modbus_set(
        cfg["host"], int(cfg.get("port", 502)),
        int(cfg.get("unit", DEFAULT_UNIT)),
        write_ref, value, read_ref, timeout_s,
    )
    if res["ok"]:
        rb = "" if res["readback"] is None else f", readback {res['readback']}"
        return "modbus", f"registro {write_ref} escrito (eco {res['echo']}{rb})"
    return None, f"Modbus {write_ref}: {res['error']}"
