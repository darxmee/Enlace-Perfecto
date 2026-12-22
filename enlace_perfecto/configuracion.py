"""Configuración desde variables de entorno.

Única fuente de estos valores; `backend.py` los importa con sus nombres
históricos para preservar compatibilidad con consumidores y pruebas.
"""

import os
import re

from .auth import AUTH_TOKEN_SECRET
from .rate_limit import env_int

# Límites generales de la API.
MAX_CONTENT_LENGTH = 1_000_000
RATE_LIMIT_ENABLED = os.getenv("RATE_LIMIT_ENABLED", "true").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
TELEFONO_RE = re.compile(r"^\+?[1-9]\d{6,14}$")
MAX_ITEMS_POR_PEDIDO = 100
MAX_CANTIDAD_POR_ITEM = 1000

# Pey
PEY_API_KEY = os.getenv("PEY_API_KEY", "").strip()
PEY_WEBHOOK_SECRET = os.getenv("PEY_WEBHOOK_SECRET", "").strip()
PEY_URL_COBRO = os.getenv("PEY_URL_COBRO", "https://api.pey.mx/codi/qr").strip()

# Meta / WhatsApp
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN", "").strip()
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "").strip()
# ACTUALIZAR ANTES DE ENERO 2027
WHATSAPP_VERSION_API = os.getenv("WHATSAPP_VERSION_API", "v26.0").strip()

# MODO_SIMULADO evita llamar a Pey, pero nunca debe activarse en producción:
# permitiría crear pedidos sin un cobro real asociado.
MODO_SIMULADO = os.getenv("MODO_SIMULADO", "false").lower() == "true"
ES_PRODUCCION = os.getenv("FLASK_ENV", "development").lower() in {"production", "prod"}
if MODO_SIMULADO and ES_PRODUCCION:
    raise RuntimeError("MODO_SIMULADO no puede estar activo en producción")
# Acceso que el panel escribe solo en una demo local.
DEMO_EMAIL = os.getenv("DEMO_EMAIL", "").strip()
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "")
if ES_PRODUCCION and not AUTH_TOKEN_SECRET:
    raise RuntimeError("AUTH_TOKEN_SECRET o SECRET_KEY es requerido en producción")

VIGENCIA_SEGUNDOS = int(os.getenv("VIGENCIA_SEGUNDOS", "600"))
if PEY_API_KEY and VIGENCIA_SEGUNDOS < 360:
    raise RuntimeError("VIGENCIA_SEGUNDOS debe ser de al menos 360: es el mínimo que acepta Pey")
# Tiempo para que el cliente confirme el carrito mostrado por WhatsApp.
CART_TTL_SECONDS = int(os.getenv("CART_TTL_SECONDS", str(VIGENCIA_SEGUNDOS)))

LOGIN_RATE_LIMIT = env_int("LOGIN_RATE_LIMIT", 5)
LOGIN_RATE_WINDOW_SECONDS = env_int("LOGIN_RATE_WINDOW_SECONDS", 60)
ORDER_RATE_LIMIT = env_int("ORDER_RATE_LIMIT", 60)
ORDER_RATE_WINDOW_SECONDS = env_int("ORDER_RATE_WINDOW_SECONDS", 3600)
