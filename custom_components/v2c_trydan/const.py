DOMAIN = "v2c_trydan"
CONF_IP_ADDRESS = "ip_address"
CONF_KWH_PER_100KM = "kwh_per_100km"
CONF_KM_TO_CHARGE = "km_to_charge"
CONF_PRECIO_LUZ = "precio_luz"
CONF_DR134_HOST = "dr134_host"
CONF_DR134_PORT = "dr134_port"
DR134_HOST_DEFAULT = "10.10.1.10"
DR134_PORT_DEFAULT = 502

# Programador de potencia contratada: tarifas valle/punta (v0.0.5)
# Cada tarifa tiene una entidad number editable desde la interfaz; el
# programador lee su valor en cada fuego (sin reinicio) y, si la entidad
# no existe o no esta disponible, usa el default.
UNIQUE_VALLE = "v2c_valle"
UNIQUE_PUNTA = "v2c_punta"
DEFAULT_WATTS_VALLE = 5300
DEFAULT_WATTS_PUNTA = 3300

# Rango de potencia: la red electrica no soporta mas (v0.0.6)
WATTS_MIN = 1100
WATTS_MAX = 5750

# Horas de inicio de franja, editables por entidad time (v0.0.6).
# Contrato: punta = lunes a viernes 8:00-24:00; valle = el resto (noches,
# fines de semana y festivos). Se usa 07:55 en vez de 8:00 por margen.
UNIQUE_TIME_VALLE = "v2c_time_valle"
UNIQUE_TIME_PUNTA = "v2c_time_punta"
DEFAULT_TIME_VALLE = (0, 0)   # 00:00
DEFAULT_TIME_PUNTA = (7, 55)  # 07:55
