"""Cliente HTTP de la API de WhatsApp Business Platform.

Las funciones reciben la configuración de forma explícita; `backend.py`
conserva wrappers con la misma firma histórica que leen sus globales.
"""

import logging

import requests

logger = logging.getLogger(__name__)


def enviar_a_whatsapp(
    cuerpo: dict, *, token: str, phone_number_id: str, api_version: str
) -> bool:
    """Devuelve True solo si Meta aceptó el mensaje."""
    cuerpo = {**cuerpo, "messaging_product": "whatsapp"}
    # WhatsApp entrega los celulares de México como 521 + 10 dígitos, pero la
    # lista de destinatarios autorizados los guarda como 52 + 10 dígitos.
    telefono = cuerpo.get("to", "")
    if len(telefono) == 13 and telefono.startswith("521"):
        cuerpo["to"] = "52" + telefono[3:]

    if not token or not phone_number_id:
        logger.warning(
            "whatsapp_no_configurado token=%s phone_number_id=%s",
            bool(token),
            bool(phone_number_id),
        )
        return False

    url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
    cabeceras = {"Authorization": f"Bearer {token}"}
    try:
        respuesta = requests.post(url, headers=cabeceras, json=cuerpo, timeout=10)
        if respuesta.status_code >= 400:
            # No registrar respuesta.text: puede traer datos del mensaje/teléfono.
            logger.error("whatsapp_error status=%s", respuesta.status_code)
            return False
        return True
    except requests.RequestException as error:
        logger.error("whatsapp_error_conexion error_tipo=%s", type(error).__name__)
        return False


def subir_imagen(
    png: bytes, *, token: str, phone_number_id: str, api_version: str
) -> str | None:
    """Sube un PNG a Meta y devuelve su identificador, o None si falla."""
    if not token or not phone_number_id:
        return None
    try:
        respuesta = requests.post(
            f"https://graph.facebook.com/{api_version}/{phone_number_id}/media",
            headers={"Authorization": f"Bearer {token}"},
            data={"messaging_product": "whatsapp", "type": "image/png"},
            files={"file": ("qr.png", png, "image/png")},
            timeout=10,
        )
        if respuesta.status_code >= 400:
            logger.error("whatsapp_media_error status=%s", respuesta.status_code)
            return None
        return respuesta.json().get("id")
    except (requests.RequestException, ValueError) as error:
        logger.error("whatsapp_media_error error_tipo=%s", type(error).__name__)
        return None


def enviar_texto(telefono: str, texto: str, **config):
    enviar_a_whatsapp(
        {
            "to": telefono,
            "type": "text",
            "text": {"body": texto},
        },
        **config,
    )


def enviar_botones(telefono: str, texto: str, botones: list[tuple[str, str]], **config):
    enviar_a_whatsapp(
        {
            "to": telefono,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": texto},
                "action": {
                    "buttons": [
                        {"type": "reply", "reply": {"id": id_boton, "title": titulo[:20]}}
                        for id_boton, titulo in botones
                    ]
                },
            },
        },
        **config,
    )


def enviar_lista(
    telefono: str, texto: str, boton: str, filas: list[tuple[str, str, str]], **config
):
    """Lista para elegir una opción. Cada fila es (id, título, descripción)."""
    enviar_a_whatsapp(
        {
            "to": telefono,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "body": {"text": texto},
                "action": {
                    "button": boton[:20],
                    "sections": [{"rows": [
                        {
                            "id": id_fila,
                            "title": titulo[:24],
                            # Un título cortado se lee completo en la descripción.
                            "description": (
                                f"{descripcion} {titulo}" if len(titulo) > 24 else descripcion
                            )[:72],
                        }
                        for id_fila, titulo, descripcion in filas
                    ]}],
                },
            },
        },
        **config,
    )


def enviar_imagen(telefono: str, png: bytes, pie_de_foto: str, **config) -> bool:
    media_id = subir_imagen(png, **config)
    if not media_id:
        return False
    return enviar_a_whatsapp(
        {
            "to": telefono,
            "type": "image",
            "image": {"id": media_id, "caption": pie_de_foto},
        },
        **config,
    )
