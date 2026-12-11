# V2C Trydan

Integración de Home Assistant para el cargador V2C Trydan, operando 100% en red local (sin la nube de v2c.cloud): estado del cargador, control de carga, potencia dinámica y programador de potencia contratada por franjas valle/punta.

Vías de comunicación:

- **WiFi** del cargador (API HTTP local).
- **Modbus RTU/TCP** por cable a través de un conversor RS485 (opcional).

## Instalación

- HACS: añade este repositorio como custom repository e instala la integración `V2C Trydan`.
- O clona `custom_components/v2c_trydan` y reinicia Home Assistant.

## Configuración

- **Obligatorio:** IP del cargador.
- **Opcional:** IP del conversor (vía Modbus), consumo del vehículo (kWh/100 km), entidad de precio de luz (modo de carga por precio).
- Vías: `via_preferida` (`modbus`/`wifi`) y `permitir_respaldo` (la otra vía hace de reserva si la preferida falla).

## Créditos

Fork de **Rain1971**; adaptado y extendido por **David (drsugranes)** con la ayuda de **Esparto**.
