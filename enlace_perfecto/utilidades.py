"""Helpers puros, sin dependencias de Flask ni de configuración global."""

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
        return int(valor.strip())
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


def sacar_url_del_qr(respuesta_pey: dict) -> str | None:
    # REVISAR CON RESPUESTA REAL DE PEY: Deja solo la llave exacta que devuelva Pey.
    for nombre in ("qr_url", "qrUrl", "qrImageUrl", "qr", "imageUrl", "url"):
        valor = respuesta_pey.get(nombre)
        if isinstance(valor, str) and valor.startswith("https://"):
            return valor
    return None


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
