"""Cliente HTTP de Pey/CoDi para generar QR de cobro.

La configuración llega de forma explícita desde `backend.py`, que conserva
un wrapper con la firma histórica.
"""

import logging

import requests

logger = logging.getLogger(__name__)


def pedir_cobro_codi(
    pedido,
    bank_account_id: str | None,
    *,
    simulado: bool,
    api_key: str,
    url_cobro: str,
    vigencia_segundos: int,
):
    if simulado:
        return {"simulado": True}

    if not api_key:
        logger.error("pey_api_key_falta")
        return None

    if not bank_account_id:
        logger.error("pey_cuenta_activa_falta")
        return None

    # REVISAR CON DOCS / PRUEBA REAL DE PEY: Nombres exactos de campos del request
    # (ej. bankAccountId, amount, concept, numRef, expiration) y autenticación.
    datos = {
        "bankAccountId": bank_account_id,
        "amount": float(pedido.importe),
        "concept": f"Pedido {pedido.folio}",
        "numRef": pedido.num_ref,
        "expiration": vigencia_segundos,
    }
    cabeceras = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        respuesta = requests.post(url_cobro, headers=cabeceras, json=datos, timeout=15)
        respuesta.raise_for_status()
        return respuesta.json()
    except (requests.Timeout, requests.ConnectionError, ValueError) as error:
        # Resultado ambiguo: Pey pudo haber creado el QR. No cancelar el
        # pedido (un pago posterior podría llegar); dejarlo en revisión.
        logger.error("pey_cobro_ambiguo error_tipo=%s", type(error).__name__)
        return {"error_transitorio": True}
    except requests.RequestException as error:
        logger.error(
            "pey_cobro_error status=%s error_tipo=%s",
            getattr(getattr(error, "response", None), "status_code", ""),
            type(error).__name__,
        )
        return None


def leer_datos_del_pago(evento: dict, cabeceras: dict):
    # REVISAR CON PAYLOAD REAL DE PEY: Ajusta las llaves si Pey usa otros nombres.
    datos = evento.get("data", evento)
    num_ref = str(datos.get("numRef") or datos.get("num_ref") or "")
    monto = datos.get("amount") or datos.get("monto")
    tx_id = datos.get("transactionId") or datos.get("transaction_id") or datos.get("id")
    evento_id = (
        cabeceras.get("webhook-id")
        or evento.get("id")
        or datos.get("id")
        or tx_id
    )
    return num_ref, monto, tx_id, str(evento_id) if evento_id else None
