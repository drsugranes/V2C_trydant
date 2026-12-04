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
