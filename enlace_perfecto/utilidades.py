"""Helpers puros, sin dependencias de Flask ni de configuración global."""

import base64
import hashlib
import hmac
import json
from decimal import Decimal


def parse_id(valor) -> int | None:
    """Acepta solo enteros (o strings de dígitos) como IDs."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str) and valor.strip().isdigit():
        try:
            return int(valor.strip())
        except ValueError:  # "²" o miles de dígitos
            return None
    return None


def texto_resumen(lineas: list[dict], total: Decimal) -> str:
    renglones = [
        f"• {l['cantidad']} x {l['nombre']} — ${l['subtotal']:.2f}"
        for l in lineas
    ]
    return "\n".join(renglones) + f"\n\n*Total: ${total:.2f} MXN*"


def firma_whatsapp_valida(
    cuerpo_crudo: bytes, firma_recibida: str | None, app_secret: str
) -> bool:
    if not app_secret or not firma_recibida:
        return False
    esperada = "sha256=" + hmac.new(
        app_secret.encode(), cuerpo_crudo, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(esperada, firma_recibida)


def imagen_del_qr(respuesta_pey: dict) -> str | None:
    """PNG en base64 (sin prefijo `data:`) del QR creado por Pey, o None."""
    valor = respuesta_pey.get("qrImage")
    if not isinstance(valor, str):
        return None
    if valor.startswith("data:image/png"):
        valor = valor.partition(",")[2]
    valor = "".join(valor.split())
    try:
        png = base64.b64decode(valor, validate=True)
    except ValueError:
        return None
    # IEND es el último bloque de un PNG: sin él, la imagen llegó cortada.
    completo = png.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in png
    return valor if completo else None


def serializar_respuesta_pey(respuesta_pey) -> str | None:
    """Persiste una representación acotada de la respuesta útil para conciliar."""
    if respuesta_pey is None:
        return None
    try:
        texto = json.dumps(respuesta_pey, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    if len(texto) > 20_000:
        return json.dumps({"truncado": True})
    return texto
