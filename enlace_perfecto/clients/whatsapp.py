"""Cliente HTTP de la API de WhatsApp Business Platform.

Las funciones reciben la configuración de forma explícita; `backend.py`
conserva wrappers con la misma firma histórica que leen sus globales.
"""

import logging

import requests

logger = logging.getLogger(__name__)


def enviar_a_whatsapp(
    cuerpo: dict, *, token: str, phone_number_id: str, api_version: str
):
    cuerpo = {**cuerpo, "messaging_product": "whatsapp"}

    if not token or not phone_number_id:
        logger.warning(
            "whatsapp_no_configurado token=%s phone_number_id=%s",
            bool(token),
            bool(phone_number_id),
        )
        return

    url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
    cabeceras = {"Authorization": f"Bearer {token}"}
    try:
        respuesta = requests.post(url, headers=cabeceras, json=cuerpo, timeout=10)
        if respuesta.status_code >= 400:
            # No registrar respuesta.text: puede traer datos del mensaje/teléfono.
            logger.error("whatsapp_error status=%s", respuesta.status_code)
    except requests.RequestException as error:
        logger.error("whatsapp_error_conexion error_tipo=%s", type(error).__name__)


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


def enviar_imagen(telefono: str, url_imagen: str, pie_de_foto: str, **config):
    enviar_a_whatsapp(
        {
            "to": telefono,
            "type": "image",
            "image": {"link": url_imagen, "caption": pie_de_foto},
        },
        **config,
    )
