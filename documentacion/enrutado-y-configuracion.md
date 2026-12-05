# V2C Trydan para Home Assistant: enrutado de vías y configuración (v0.0.15)

Documento formal en español de la integración `v2c_trydan`. Describe cómo
habla la integración con el cargador V2C trydan, qué se configura y dónde,
y los comportamientos específicos del firmware 2.5.x que hay que conocer.

## 1. Resumen

La integración controla el cargador V2C trydan **100% en red local**; la
telemetría del fabricante (v2c.cloud) no interviene en ningún momento.

Dispone de dos vías de comunicación:

- **`modbus`**: Modbus RTU sobre TCP a través de un conversor RTU/TCP
  (RS485/Ethernet). Va por cable, sin tocar la WiFi del cargador. Requiere la IP del
  conversor configurada.
- **`wifi`**: API HTTP local del cargador (interfaz WiFi del propio trydan).
  Siempre disponible si el cargador responde en la red.

Desde la v0.0.13 la vía a usar no es fija: cada instalación elige una
**vía preferida** y decide si la otra vía hace de **respaldo**.

## 2. Configuración

### 2.1 Campos de la instalación (Configuración → Integraciones → Añadir)

| Campo            | Tipo  | Descripción                                                                                   |
| :--------------- | :---- | :-------------------------------------------------------------------------------------------- |
| `ip_address`     | str   | IP del cargador (vía wifi). **Obligatorio.**                                                 |
| `dr134_host`     | str   | IP del conversor RTU/TCP (vía modbus). **Vacío = solo vía wifi.**                             |
| `dr134_port`     | int   | Puerto TCP del conversor. Por defecto `502`.                                                 |
| `via_preferida`  | str   | `modbus` o `wifi`. Por defecto `modbus`.                                                     |
| `permitir_respaldo` | bool | Usar la otra vía como reserva si la preferida falla. Por defecto `sí`.                       |

Los dos últimos campos también se pueden cambiar después, sin reinstalar,
desde **Opciones** de la entrada de la integración.

### 2.2 Semántica del enrutado

- **Sin IP de conversor** (`dr134_host` vacío): solo existe la vía `wifi`;
  la preferencia y el respaldo no tienen efecto.
- **Con conversor, preferida `modbus` + respaldo**: se intenta Modbus; si
  falla, se usa la HTTP local del cargador.
- **Con conversor, preferida `wifi` + respaldo**: se intenta la HTTP local;
  si falla, se usa Modbus.
- **Con conversor y respaldo desactivado**: la preferida es la vía única.
  Si falla, la operación se falla (se propaga al usuario) en vez de caer a
  la otra vía.

Se aplica a **todo el tráfico con el cargador**: lectura de sensores,
escritura de intensidades, switches, modo de potencia dinámica, potencia
contratada y el programador de franjas.

### 2.3 Opciones (post-instalación)

En **Configuración → V2C Trydan → Configurar** (flow de opciones) se pueden
cambiar todos los parámetros, sin reinstalar:

| Campo              | Tipo  | Descripción                                                        |
| :----------------- | :---- | :----------------------------------------------------------------- |
| `ip_address`       | str   | IP del cargador (vía wifi). **Obligatorio.**                       |
| `dr134_host`       | str   | IP del conversor RTU/TCP (vía modbus). **Vacío = solo vía wifi.**  |
| `dr134_port`       | int   | Puerto TCP del conversor. Por defecto `502`.                       |
| `kwh_per_100km`    | float | Consumo del vehículo. Por defecto `20.8`.                          |
| `precio_luz`       | str   | Entidad de precio (p. ej. `sensor.pvpc`).                          |
| `via_preferida`    | str   | `modbus` o `wifi`.                                                 |
| `permitir_respaldo`| bool  | Respaldo con la otra vía.                                          |

Las opciones tienen prioridad sobre los datos de instalación. Al guardar, la
integración se recarga sola y los cambios (incluidas las IPs) aplican **sin
reiniciar Home Assistant** (v0.0.15).

## 3. Vías y registros

### 3.1 Vía modbus

- El conversor RTU/TCP es una tubería transparente: dentro del socket TCP van tramas
  RTU (esclavo + función + datos + CRC16), no Modbus TCP.
- Esclavo: dirección RS485 del cargador, `20` por defecto (valor de fábrica).
- Latencia medida: 430-620 ms por transacción (tick de servicio del firmware).
- Un socket y una petición a la vez.

Mapa de registros (hoja oficial V2C 2.5.x):

| Función                       | Escritura (0x06) | Confirmación (0x03) |
| :---------------------------- | :--------------- | :------------------ |
| Pausa                         | 6010            | 3018               |
| Bloqueo                       | 6011            | 3019               |
| Intensidad (techo usuario)    | 6013            | 3021               |
| Carga dinámica on/off         | 6014            | 3022               |
| Intensidad mínima             | 6017            | 3025               |
| Intensidad máxima             | 6018            | 3026               |
| Modo de potencia dinámica     | 6020            | 3028               |
| Potencia contratada           | 6021            | 3029               |

Lectura de sensores: bloque `3010..3045` (36 REFs, float IEEE-754
big-endian) en **una sola transacción**, mapeado a las claves de la API HTTP
local (`ChargePower`, `Intensity`, `ContractedPower`, ...).

### 3.2 Vía wifi (HTTP local)

- `GET http://<ip>/RealTimeData` → JSON con todos los campos.
- `GET http://<ip>/write/<Campo>=<valor>` → escritura.
- El JSON del firmware es a veces corrupto (comas dobles, campos duplicados);
  la integración lo repara antes de parsear.

## 4. Comportamientos específicos del firmware 2.5.x

Documentados tras pruebas en firmware 2.5.1 (2026-12):

1. **Registro 6021 en unidades de 100 W.** El fw 2.5.x interpreta la
   potencia contratada en unidades de 100 W (0,1 kW), no en vatios. La
   integración convierte sola: 5200 W → se escribe 52. (En 2.4.4 el valor
   era en W; escribirlo sin convertir dejó un cargador en 520.000 W el
   2026-12-04, incidente real.)

2. **Eco de 8 bits en el ACK.** El ACK de la escritura a 6021 devuelve el
   valor enmascarado a 8 bits (3200 → 128, 2950 → 134, 3300 → 228) aunque
   la ACKea. El eco **no** sirve de confirmación; solo cuenta el ACK del
   registro y el readback.

3. **Readback 3029 no fiable.** Puede devolver `0` o `-1` según
   configuración. `-1` sigue avisando en el log (modo FV Exclusivo o Timed
   Power activos: la escritura se aceptó pero el firmware no la aplica).
   `0` se trata como no confirmable. Si devuelve un valor > 0 que no cuadra
   con lo escrito (ni en W ni en unidades de 100 W), es fallo real y se cae
   a la vía de reserva.

4. **REF 3021 (Intensity) es la oferta dinámica viva, no el setpoint.**
   Cuando no hay carga o la oferta es 0, la 3021 lee 0. La entidad de
   intensidad **muestra el último valor fijado por el usuario** (lo que se
   escribió por 6013) y no el valor instantáneo de la 3021; el sensor de
   intensidad ofrece la lectura en vivo. Este cambio corrige el bug en que
   la intensidad seleccionada "se volvía a 0" por un feedback que empujaba
   la 3021 hacia la entidad de escritura.

## 5. Programador de potencia contratada

- Franjas por defecto (lunes a viernes): **00:00** (valle) y **07:55**
  (punta, con margen sobre las 8:00 del contrato). Ambas horas son entidades
  `time` editables desde la interfaz; al cambiarlas el programador se
  re-arma sin reinicio.
- El valor de cada franja se lee en vivo de las entidades `number`
  (`v2c_valle`, `v2c_punta`). Si se cambia el valor **dentro de su franja
  activa, se aplica al momento**; fuera de su franja, en el próximo fuego.
- Rango 1100-5750 W, paso **100 W**.
- Vías: las mismas preferencia/respaldo configuradas (vía modbus = registro
  6021 + confirmación 3029; vía wifi = HTTP local con confirmación por
  lectura).
- Si una entidad no existe o no está disponible, se usa el valor por
  defecto (valle 5300 W, punta 3300 W) y el log deja aviso.

## 6. Migración a v0.0.13

Desde la v0.0.12 (Modbus primero, HTTP siempre de reserva) a la v0.0.13
(vías configurables):

- Si tenías el conversor configurado y querías seguir igual, no hay nada que
  hacer: los valores por defecto (preferida `modbus`, respaldo `sí`)
  reproducen el comportamiento anterior.
- Si queréis priorizar la WiFi del cargador y usar Modbus solo de reserva,
  cambiad `via_preferida` a `wifi` en **Opciones** (se aplica al guardar).
- Las IPs (cargador y conversor) también se pueden cambiar en **Opciones**,
  sin reinstalar (v0.0.15).
- Si el conversor deja de estar disponible y no hay respaldo, la operación
  fallará (en vez de caer a WiFi): revisad el log.

## 7. Seguridad y privacidad

- Toda la comunicación es local. No se envía nada a v2c.cloud ni a ningún
  otro servicio externo.
- La dirección IP del conversor es una IP privada de la red del
  usuario; **no debe** aparecer como valor por defecto en el código (en la
  v0.0.13 el defecto es vacío) ni en el repositorio.
