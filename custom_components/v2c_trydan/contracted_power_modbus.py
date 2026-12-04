"""Escribe la potencia contratada (registro 6021) por Modbus RTU sobre TCP.

El conversor DR134 es una tuberia transparente: no traduce la cabecera MBAP
a RTU, asi que dentro del socket TCP se envian tramas RTU (esclavo + funcion
+ datos + CRC16). El cargador atiende en la direccion de esclavo 20, su
valor de fabrica por RS485.

Confirmacion: registro 3029, leido como float big-endian (2 registros).
Documentado: puede devolver -1 en configuraciones donde la API HTTP devuelve
el valor guardado (modo Exclusivo o Timed Power activos); en ese caso la
escritura fue aceptada pero el firmware no la esta aplicando.

Sin dependencias externas: solo socket y struct.
"""
import logging
import socket
import struct
from asyncio import get_running_loop, timeout as async_timeout

_LOGGER = logging.getLogger(__name__)

REG_WRITE_CONTRACTED = 0x1785  # 6021 (W) - 0x1785 = 6021 dec (hoja oficial V2C: 6021 | 1785)
REG_READ_CONTRACTED = 0x0BD5   # 3029 (float, 2 registros)
assert REG_WRITE_CONTRACTED == 6021, "el registro de escritura debe ser 6021 (0x1785)"
assert REG_READ_CONTRACTED == 3029, "el registro de lectura debe ser 3029 (0x0BD5)"
DEFAULT_UNIT = 20
DEFAULT_TIMEOUT = 4.0

EXCEPCIONES = {
    1: "funcion no soportada",
    2: "direccion invalida",
    3: "valor invalido",
    4: "fallo del esclavo",
    6: "esclavo ocupado",
    11: "gateway sin respuesta",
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


async def _request(host: str, port: int, unit: int, func: int, payload: bytes,
                   resp_len: int, timeout_s: float) -> bytes:
    """Envia una trama RTU y devuelve el cuerpo de la respuesta normal."""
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
                raise ModbusRTUError(f"respuesta del esclavo {head[0]}, se esperaban tramas de la {unit}")
            if head[1] & 0x80:
                code = head[2]
                await _recv_n(sock, loop, 2)  # el CRC de la excepcion
                raise ModbusRTUError(
                    f"excepcion {code}: {EXCEPCIONES.get(code, 'codigo desconocido')}"
                )
            if head[1] != func:
                raise ModbusRTUError(f"funcion de respuesta 0x{head[1]:02X}, se esperaba 0x{func:02X}")
            rest = await _recv_n(sock, loop, resp_len + 1)
            raw = head + rest
            if crc16(raw[:-2]) != struct.unpack("<H", raw[-2:])[0]:
                raise ModbusRTUError("CRC invalido: el conversor devolvio algo que no es Modbus limpio")
    finally:
        sock.close()
    return raw[2:2 + resp_len]


async def _write_6021(host: str, port: int, unit: int, watts: int, timeout_s: float) -> None:
    """Escribe 6021. Lanza ModbusRTUError si el cargador no lo confirma."""
    value = int(watts)
    body = await _request(
        host, port, unit, 0x06,
        struct.pack(">HH", REG_WRITE_CONTRACTED, value),
        resp_len=4, timeout_s=timeout_s,
    )
    echo_addr, echo_value = struct.unpack(">HH", body)
    if (echo_addr, echo_value) != (REG_WRITE_CONTRACTED, value):
        raise ModbusRTUError(
            f"eco de escritura no coincide: {echo_addr}/{echo_value} en vez de {REG_WRITE_CONTRACTED}/{value}"
        )


async def _read_3029(host: str, port: int, unit: int, timeout_s: float) -> float:
    """Lee 3029 (float big-endian, 2 registros)."""
    body = await _request(
        host, port, unit, 0x03,
        struct.pack(">HH", REG_READ_CONTRACTED, 2),
        resp_len=5, timeout_s=timeout_s,
    )
    count = body[0]
    if count != 4:
        raise ModbusRTUError(f"se esperaban 4 bytes de datos, llegaron {count}")
    return struct.unpack(">f", body[1:5])[0]


async def set_contracted_power(host: str, port: int, watts: int,
                               unit: int = DEFAULT_UNIT,
                               timeout_s: float = DEFAULT_TIMEOUT) -> dict:
    """Escribe 6021 y lee 3029 de confirmacion.

    Devuelve {"ok": bool, "readback": float | None, "error": str | None}.
    ok=True significa que el cargador ACKeo la escritura (eco correcto);
    la lectura de 3029 puede fallar (readback=None) o dar -1 segun el modo.
    Nunca lanza: el programador decide como loguear cada caso.
    """
    try:
        await _write_6021(host, port, unit, watts, timeout_s)
    except Exception as exc:  # noqa: BLE001 - se devuelve a quien loguea
        return {"ok": False, "readback": None, "error": str(exc)}
    readback = None
    try:
        readback = await _read_3029(host, port, unit, timeout_s)
    except Exception:  # noqa: BLE001 - la escritura estuvo OK
        readback = None
    return {"ok": True, "readback": readback, "error": None}
