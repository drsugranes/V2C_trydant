# [En pruebas] V2C Trydan

> **Notice:** This project is for testing only.

## Status: Testing
- **Funcionamiento sin conexión a la nube:** toda la comunicación es con la red local; la telemetría del fabricante (v2c.cloud) no interviene en nada.
- **Vías configurables (v0.0.13):** cada integración tiene una **vía preferida** (`modbus` por el conversor RTU/TCP (RS485/Ethernet), o `wifi` = API HTTP local del cargador) y un **respaldo** opcional: si la preferida falla, la otra hace de reserva. Sin IP de conversor configurada, solo existe la vía wifi. Por defecto: preferida `modbus` si hay conversor, con respaldo wifi.
- **Documentación formal (español):** [documentacion/enrutado-y-configuracion.md](./documentacion/enrutado-y-configuracion.md)

Basado en el trabajo de Rain1971, modificado y apoyado por un agente IA con OpenClaw.


# CAR CHARGER V2C trydan component for HOME ASSISTANT


# Prerequisites

This integration supports network connection to V2C trydan directly, so that take note of the V2C trydan static IP address previously. 

For a later configuration, you need to know the electrical consumption data of your car expressed in Kwh per 100 km

If you want to use the price-based load control feature, you must install the following integrations for lovelace, from HACS:
- [PVPC Hourly Pricing Card](https://github.com/danimart1991/pvpc-hourly-pricing-card) 
- [multiple-entity-row](https://github.com/benct/lovelace-multiple-entity-row)



# Setup:

* Add this repository in HACS ( [https://github.com/drsugranes/V2C_trydant.git](https://github.com/drsugranes/V2C_trydant.git) )

<img src="./images/install1.png" width="300">

<img src="./images/install2.png" width="350">

* Restart Home Assistant
* Go to Configuration -> Integrations -> Add Integration
<img src="./images/install3.png" width="220">
<img src="./images/install4.png" width="350">

* Add integration and put there your device IP

## Programador de potencia contratada (v0.0.4+)

- Franjas por defecto (lunes a viernes): 00:00 y 07:55, editables en `contracted_power_scheduler.py` (CONTRACTED_POWER_SCHEDULE).
- Vías (v0.0.13): la misma preferencia/respaldo configurable que el resto. Registro 6021 (Modbus, por cable, sin tocar la WiFi del cargador) y HTTP local del cargador (vía wifi).
- Opcional en la configuración de la integración: IP y puerto del conversor RTU/TCP (por defecto vacío = solo vía wifi; ej. `192.168.1.20:502`) + `via_preferida` (modbus|wifi) + `permitir_respaldo` (bool). Desde v0.0.15 todo esto (incluidas las IPs del cargador y del conversor) se puede cambiar después en **Opciones** (Configuración → V2C Trydan → Configurar) sin reinstalar y sin reinicio.
- **Unidad del registro 6021 (fw 2.5.x):** el firmware 2.5.1 lo interpreta en unidades de 100 W (0.1 kW), no en vatios. La integración convierte sola (5200 W -> 52). En 2.4.4 el valor era en W; escribir 5200 en un 2.5.x dejo el cargador en 520000 W (incidente de 2026-12-04).
- Ojo: con modo FV Exclusivo o Timed Power activo el cargador acepta 6021 pero no lo aplica y el readback 3029 devuelve -1; el log lo distingue de un fallo real. Un 3029 de 0 se trata como no fiable (documentado en 2.5.x) y cuenta el ACK de la escritura como aplicado; si 3029 devuelve un valor que no cuadra con lo escrito (en W ni en unidades de 100 W) se cae a HTTP.
* Go to the v2C integration. Now, there are 29 entities. Press on settings and set:
   - kWh x 100Km of your car (default: 20.8 kWh/100km)
   - Sensor.pvpc  ->( add this only if you want to control your car charge based on the price of electricity. See PVPC Hourly Pricing Card )
   <img src="./images/install5.png" width="350">
* Press 'Send' and it create a new entity: sensor.v2c_precio_luz. Now there are 30 entities.
* Restart Home Assistant
# Entities:

The following entities are created (column "Via/registro": how each one talks to the charger. **v0.0.13: reads and writes use the configured preferred path (Modbus RTU over TCP via the RS485/Ethernet converter, or the charger's local HTTP API), with the other path as optional fallback** (default: Modbus if a converter IP is set):

| Entity                               | Type    | R/W  | Units        | Description                                    | Via / registro actual |
| :--------------------------------- | :------ | :--- | :----------- | :--------------------------------------------- | :-------------------- |
| v2c_trydan_sensor_chargeenergy     | Sensor | R   | kWh      | Current charging session energy in kWh.        | **Modbus 3012** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_km_to_charge                   | Number | R/W | km       | Charging target in km (completes at 100%).     | Local; no escribe al cargador (sin Modbus) |
| v2c_trydan_sensor_chargepower      | Sensor | R   | W        | Current charging power in Watts.               | **Modbus 3011** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_trydan_sensor_chargestate      | Sensor | R   | text     | Charge state in Spanish (`Manguera no conectada`, `Manguera conectada (NO CARGA)`, `Manguera conectada (CARGANDO)`). | **Modbus 3010** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_trydan_numericalstatus         | Sensor | R   | 0-2      | Numerical status: `0`-Not connected, `1`-Connected (no charge), `2`-Charging. | **Modbus 3010** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_trydan_sensor_chargetime       | Sensor | R   | s        | Current charging session time.                 | **Modbus 3014** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_trydan_sensor_contractedpower  | Sensor | R   | W        | House Contracted Power in Watts.               | **Modbus 3029** (no fiable en fw 2.5.x: devuelve -1/0 -> en esos casos se rellena con la reserva HTTP local `RealTimeData`) |
| vc2_trydan_sensor_dynamic          | Sensor | R   | 0/1      | Dynamic Intensity Modulation: `0`-off, `1`-on. | **Modbus 3022** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| vc2_trydan_sensor_dynamicpowermode | Sensor | R   | 0-5      | Dynamic Mode: 0 Timed Power; 1 disabled; 2 Exclusive; 3 Min Power; 4 Grid+FV; 5 Stop. | **Modbus 3028** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_dynamic_power_mode             | Select | R/W | options  | Dynamic Power Mode selector (6 options).       | **Modbus 6020** (readback **3028**); reserva HTTP local `/write/DynamicPowerMode` |
| vc2_trydan_sensor_fvpower          | Sensor | R   | W        | Photovoltaic power generation in Watts.        | **Modbus 3017** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| vc2_trydan_sensor_housepower       | Sensor | R   | W        | House power consumption in Watts.              | **Modbus 3016** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_trydan_sensor_intensity / v2c_intensity | Sensor / Number | R / W | A | Intensity offered by Charge Point in Amps.     | Read: **Modbus 3021** (bloque 3010-3045). Write: **Modbus 6013** (ACK; en fw 2.5.x el readback cambia de semantica segun modo). Reserva: HTTP local `/write/Intensity` |
| v2c_trydan_sensor_locked           | Sensor | R   | 0/1      | Charge Point disabled: `0`-enabled, `1`-disabled. | **Modbus 3019** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_trydan_sensor_maxintensity / v2c_max_intensity | Sensor / Number | R / W | A | Maximum offered intensity in Amps (default max 32 A). Minimo = MinIntensity del cargador (6 A). | Read: **Modbus 3026** (bloque 3010-3045). Write: **Modbus 6018** (readback **3026**). Reserva: HTTP local `/write/MaxIntensity` |
| v2c_trydan_sensor_minintensity / v2c_min_intensity | Sensor / Number | R / W | A | Minimum offered intensity in Amps (default 6 A: limite minimo del cargador, IEC 61851). | Read: **Modbus 3025** (bloque 3010-3045). Write: **Modbus 6017** (readback **3025**). Reserva: HTTP local `/write/MinIntensity` |
| v2c_trydan_sensor_paused           | Sensor | R   | 0/1      | Pause state: `0`-not paused, `1`-paused.       | **Modbus 3018** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_trydan_sensor_pausedynamic     | Sensor | R   | 0/1      | Dynamic modulation pause: `0`-modulating, `1`-not. | **Modbus 3027** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_trydan_sensor_slaveerror       | Sensor | R   | 0-2      | Slave communication: `0`-OK, `1`-error, `2`-comm error. | **Modbus 3013** (bloque 3010-3045); reserva HTTP local `RealTimeData` |
| v2c_trydan_sensor_timer            | Sensor | R   | 0/1      | Charge Point Timer: `1`-ON, `0`-OFF.           | **Modbus 3020** (bloque 3010-3045); reserva HTTP local `RealTimeData` (6012/3020 solo encienden/apagan el calendario) |
| v2c_precio_luz                     | Sensor | R   | eur/kWh  | PVPC price from api.esios.ree.es with price attributes and `ValidHours`/`ValidHoursNextDay`/`TotalHours` (updated every 30 s while `v2c_MaxPrice` > 0). | Servicio REE (externo); no afecta al cargador |
| vc2_trydan_switch_dynamic          | Switch | R/W | on/off   | Toggle dynamic charge. Default `off`.          | **Modbus 6014** (readback **3022**); reserva HTTP local `/write/Dynamic=0|1` |
| v2c_trydan_switch_paused           | Switch | R/W | on/off   | Toggle charge pause. Default `off`.            | **Modbus 6010** (readback **3018**); reserva HTTP local `/write/Paused=0|1` |
| v2c_trydan_switch_locked           | Switch | R/W | on/off   | Toggle charger lock. Default `off`.            | **Modbus 6011** (readback **3019**); reserva HTTP local `/write/Locked=0|1` |
| v2c_trydan_switch_v2c_carga_pvpc   | Switch | R/W | on/off   | Charge while limiting by PVPC price. Default `off`. | Logica local (compara `v2c_MaxPrice` con `v2c_precio_luz`) |
| v2c_trydan_switch_v2c_smart_charge | Switch | R/W | on/off   | Smart charge: battery %, available power, target 80% in 12 h, cheapest PVPC hours. Default `off`. | Logica local |
| v2c_MaxPrice                       | Number | R/W | eur/kWh  | Maximum PVPC price to charge (0 disables).     | Local; no escribe al cargador |
| **v2c_valle** (Valle power)        | Number | R/W | W        | Contracted power for the **valle** slot (nights/weekends). 1100-5750 W, paso **100 W**. Default `5300` W. | **Modbus 6021** (fw 2.5.x: unidades de 100 W), confirmacion **3029**; reserva HTTP local `/write/ContractedPower` (W) |
| **v2c_punta** (Punta power)        | Number | R/W | W        | Contracted power for the **punta** slot (Mon-Fri day). 1100-5750 W, paso **100 W**. Default `3300` W. | **Modbus 6021** (fw 2.5.x: unidades de 100 W), confirmacion **3029**; reserva HTTP local `/write/ContractedPower` (W) |
| **v2c_time_valle** (Valle start time) | Time | R/W | `HH:MM` | Time the **valle** slot starts. Default `00:00`. | Programador local de la integracion; sin registro (la hoja 2.5.x no tiene registro de horas; 6012/3020 solo encienden/apagan el calendario del cargador) |
| **v2c_time_punta** (Punta start time) | Time | R/W | `HH:MM` | Time the **punta** slot starts. Default `07:55` (contract says 8:00, with margin). | Programador local de la integracion; sin registro |

# Scheduled contracted power:

The integration schedules the charger's **contracted power** (register 6021 via the configured preferred path: Modbus RTU through the RS485/Ethernet converter, or the charger's local HTTP, with the other as optional fallback).

**Contract definition:** punta = Monday to Friday 8:00-24:00; valle = the rest of the hours (nights, weekends and holidays). Holidays are not considered for now. The change to punta fires at **07:55** instead of 8:00 for a small margin.

| Slot    | Days               | Value set         | Time (entity)                |
| :------ | :----------------- | :---------------- | :--------------------------- |
| valle   | Every day          | Valle power       | Valle start time (def. `00:00`) |
| punta   | Monday to Friday   | Punta power       | Punta start time (def. `07:55`) |
| valle (weekend) | Saturday, Sunday | Valle power | Punta start time |

**Everything is editable from the UI, no restart:**

- **Valle power / Punta power** (W, 1100-5750, paso 100 W): the scheduler reads the value at every fire. If you change the value **while its slot is active, it is applied immediately**; outside the slot, at the next fire.
- **Valle start time / Punta start time** (`HH:MM`): changing them re-arms the scheduler with the new time.

If an entity is missing or unavailable, the default is used (valle 5300 W, punta 3300 W, times 00:00 and 07:55) and a warning is logged.

Note: with the charger in **FV Exclusive** or **Timed Power** mode, the firmware accepts the write but does not apply it (the 3029 readback returns `-1`). The log distinguishes this from a real write failure.



# Events:

The following events are created:  

| Event                              | Description                                   |
| :--------------------------------- |:--------------------------------------------- |
| v2c_trydan.charging_complete       | Event triggered when the energy corresponding to the selected kilometers has been charged. 

# Examples:
* You can also use a automation to check when device has changed the Km set:
```
alias: CARGA COCHE COMPLETA
description: CARGA COMPLETA
trigger:
  - platform: event
    event_type: v2c_trydan.charging_complete
action:
  - service: notify.notify
    data:
      message: La carga del vehículo ha alcanzado el límite de kilómetros.
  - service: notify.pushover
    data:
      message: KM del coche CARGADOS
      title: CARGADOR!
      data:
        priority: 1
    enabled: true
mode: single
```

# SCREEN Examples:

* Use [example.yaml](https://raw.githubusercontent.com/drsugranes/V2C_trydant/main/lovelance/example.yaml)
* For pvpc Control [example_pvpc.yaml](https://raw.githubusercontent.com/drsugranes/V2C_trydant/main/lovelance/example_pvpc.yaml)
* For pvpc Control, compacted version [example_pvpc_compact.yaml](https://raw.githubusercontent.com/drsugranes/V2C_trydant/main/lovelance/example_pvpc_compact.yaml)

![Charts](./images/example_pvpc_compact.png)
