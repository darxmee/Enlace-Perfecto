import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import requests
from dotenv import load_dotenv
from flask import Flask, g, jsonify, request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from standardwebhooks import Webhook
from werkzeug.security import check_password_hash

#CONEXIÓN A BASE DE DATOS
load_dotenv()

from auth import AUTH_TOKEN_SECRET, crear_token, requiere_auth
from database import SessionLocal
from rate_limit import decorador_limite_tasa, env_int
from models import (
    CarritoPendiente,
    CuentaCobro,
    Membresia,
    Negocio,
    Pedido,
    PedidoEvento,
    PedidoItem,
    Producto,
    Transaccion,
    Usuario,
    WebhookEvento,
)

app = Flask(__name__)
# Los webhooks y la API solo reciben JSON pequeños; limitar el cuerpo
# evita agotar memoria con cargas gigantes.
app.config["MAX_CONTENT_LENGTH"] = 1_000_000
app.config["RATE_LIMIT_ENABLED"] = os.getenv(
    "RATE_LIMIT_ENABLED", "true"
).lower() in {"1", "true", "yes", "on"}


class _JsonFormatter(logging.Formatter):
    """Logs JSON de una línea: fáciles de enviar a un agregador y de filtrar."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["error"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def _configurar_logging() -> None:
    nivel = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)
    if not isinstance(nivel, int):
        nivel = logging.INFO
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(nivel)


_configurar_logging()
logger = logging.getLogger(__name__)


def _enmascarar_ref(ref) -> str:
    texto = str(ref or "")
    return f"***{texto[-4:]}" if len(texto) >= 4 else "***"

TELEFONO_RE = re.compile(r"^\+?[1-9]\d{6,14}$")
MAX_ITEMS_POR_PEDIDO = 100
MAX_CANTIDAD_POR_ITEM = 1000

#TRAE DEL ENV DATOS DE PEY
PEY_API_KEY = os.getenv("PEY_API_KEY", "").strip()
#FALTA EN EL ENV necesita el URL
PEY_WEBHOOK_SECRET = os.getenv("PEY_WEBHOOK_SECRET", "").strip()
PEY_URL_COBRO = os.getenv("PEY_URL_COBRO", "https://api.pey.mx/codi/qr").strip()

#TRAE DEL ENV DATOS DE META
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
if ES_PRODUCCION and not AUTH_TOKEN_SECRET:
    raise RuntimeError("AUTH_TOKEN_SECRET o SECRET_KEY es requerido en producción")


VIGENCIA_SEGUNDOS = int(os.getenv("VIGENCIA_SEGUNDOS", "600"))
# Tiempo para que el cliente confirme el carrito mostrado por WhatsApp.
CART_TTL_SECONDS = int(os.getenv("CART_TTL_SECONDS", str(VIGENCIA_SEGUNDOS)))

LOGIN_RATE_LIMIT = env_int("LOGIN_RATE_LIMIT", 5)
LOGIN_RATE_WINDOW_SECONDS = env_int("LOGIN_RATE_WINDOW_SECONDS", 60)
ORDER_RATE_LIMIT = env_int("ORDER_RATE_LIMIT", 60)
ORDER_RATE_WINDOW_SECONDS = env_int("ORDER_RATE_WINDOW_SECONDS", 3600)


def _clave_rate_login() -> str:
    datos = request.get_json(silent=True) or {}
    email = str(datos.get("email") or "").strip().lower()
    return f"{request.remote_addr or 'sin-ip'}:{email}"


def _limite_login(vista):
    return decorador_limite_tasa(
        session_factory_getter=lambda: SessionLocal,
        nombre="login",
        limite_getter=lambda: LOGIN_RATE_LIMIT,
        ventana_getter=lambda: LOGIN_RATE_WINDOW_SECONDS,
        clave_fn=_clave_rate_login,
    )(vista)


def _limite_ordenes(vista):
    return decorador_limite_tasa(
        session_factory_getter=lambda: SessionLocal,
        nombre="orders",
        limite_getter=lambda: ORDER_RATE_LIMIT,
        ventana_getter=lambda: ORDER_RATE_WINDOW_SECONDS,
        clave_fn=lambda: str(g.usuario_id),
    )(vista)

#LO QUE APARECE EN BD

# ESTADOS
ESTADO_PENDIENTE = "PENDIENTE"
ESTADO_PAGADO = "PAGADO"
ESTADO_LISTO = "LISTO"
ESTADO_ENTREGADO = "ENTREGADO"
ESTADO_EXPIRADA = "EXPIRADA"
ESTADO_CANCELADA = "CANCELADA"

def _parse_id(valor) -> int | None:
    """Acepta solo enteros (o strings de dígitos) como IDs."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str) and valor.strip().isdigit():
        return int(valor.strip())
    return None


#AISLAMIENTO POR NEGOCIO
def obtener_negocio_para_whatsapp(db, phone_number_id: str | None) -> Negocio | None:
    """Identifica el negocio asociado al `phone_number_id` de Meta.

    Sin un phone_number_id explícito no se asigna ningún negocio: elegir el
    primero activo mezclaría mensajes, pedidos y cobros entre clientes.
    """
    if not phone_number_id:
        return None
    return db.scalar(
        select(Negocio).where(
            Negocio.whatsapp_phone_number_id == phone_number_id,
            Negocio.activo.is_(True),
        )
    )


def obtener_cuenta_cobro_negocio(db, negocio_id: int) -> CuentaCobro | None:
    """Obtiene únicamente la cuenta de cobro activa del negocio."""
    return db.scalar(
        select(CuentaCobro).where(
            CuentaCobro.negocio_id == negocio_id,
            CuentaCobro.estado == "ACTIVE",
        )
    )


def armar_lineas_desde_bd(db, negocio_id: int, items: list[dict]):
    """Lee productos activos EXCLUSIVAMENTE de `negocio_id` y calcula importes con Decimal."""
    if not isinstance(items, list):
        return [], Decimal("0.00"), ["items inválidos"]

    productos_bd = db.scalars(
        select(Producto).where(
            Producto.negocio_id == negocio_id,
            Producto.activo.is_(True),
        )
    ).all()

    por_sku = {p.sku: p for p in productos_bd if p.sku}
    por_nombre = {p.nombre.strip().lower(): p for p in productos_bd}

    lineas = []
    desconocidos = []
    total = Decimal("0.00")

    for item in items[:MAX_ITEMS_POR_PEDIDO]:
        if not isinstance(item, dict):
            desconocidos.append("item inválido")
            continue
        raw_ref = str(item.get("sku") or item.get("nombre") or "").strip()
        cantidad_raw = item.get("cantidad", 0)
        if isinstance(cantidad_raw, bool):
            cantidad = 0
        else:
            try:
                cantidad = int(cantidad_raw)
            except (TypeError, ValueError):
                cantidad = 0

        producto = por_sku.get(raw_ref) or por_nombre.get(raw_ref.lower())
        if producto is None or not (1 <= cantidad <= MAX_CANTIDAD_POR_ITEM):
            desconocidos.append(raw_ref)
            continue

        precio_unit = Decimal(str(producto.precio))
        subtotal = (precio_unit * cantidad).quantize(Decimal("0.01"))
        lineas.append({
            "producto_id": producto.id,
            "sku": producto.sku,
            "nombre": producto.nombre,
            "cantidad": cantidad,
            "precio_unitario": precio_unit,
            "subtotal": subtotal,
        })
        total += subtotal

    return lineas, total.quantize(Decimal("0.01")), desconocidos


def texto_resumen(lineas: list[dict], total: Decimal) -> str:
    renglones = [
        f"• {l['cantidad']} x {l['nombre']} — ${l['subtotal']:.2f}"
        for l in lineas
    ]
    return "\n".join(renglones) + f"\n\n*Total: ${total:.2f} MXN*"


def _hash_token_carrito(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _guardar_carrito_pendiente(
    negocio_id: int, telefono: str, lineas: list[dict], total: Decimal
) -> str:
    """Persiste el carrito y devuelve el token (en claro) para los botones."""
    token = secrets.token_urlsafe(24)
    lineas_json = json.dumps(
        [
            {
                "producto_id": l["producto_id"],
                "sku": l.get("sku"),
                "nombre": l.get("nombre"),
                "cantidad": l["cantidad"],
                "precio_unitario": str(l["precio_unitario"]),
                "subtotal": str(l.get("subtotal", Decimal("0"))),
            }
            for l in lineas
        ],
        ensure_ascii=False,
    )
    ahora = datetime.now(timezone.utc)
    expira_en = ahora + timedelta(seconds=CART_TTL_SECONDS)
    token_hash = _hash_token_carrito(token)

    with SessionLocal() as db:
        existente = db.scalar(
            select(CarritoPendiente).where(
                CarritoPendiente.negocio_id == negocio_id,
                CarritoPendiente.telefono_cliente == telefono,
            ).with_for_update()
        )
        if existente is not None:
            existente.lineas_json = lineas_json
            existente.total = total
            existente.token_hash = token_hash
            existente.creado_en = ahora
            existente.expira_en = expira_en
        else:
            db.add(CarritoPendiente(
                negocio_id=negocio_id,
                telefono_cliente=telefono,
                lineas_json=lineas_json,
                total=total,
                token_hash=token_hash,
                creado_en=ahora,
                expira_en=expira_en,
            ))
        db.commit()
    return token


def _leer_lineas_carrito(lineas_json: str) -> list[dict] | None:
    try:
        datos = json.loads(lineas_json)
        return [
            {
                "producto_id": int(l["producto_id"]),
                "sku": l.get("sku"),
                "nombre": l.get("nombre"),
                "cantidad": int(l["cantidad"]),
                "precio_unitario": Decimal(str(l["precio_unitario"])),
                "subtotal": Decimal(str(l["subtotal"])),
            }
            for l in datos
        ]
    except (TypeError, ValueError, KeyError, InvalidOperation):
        return None


def _revalidar_lineas_carrito(db, negocio_id: int, lineas: list[dict]):
    """Reexige productos activos del negocio y precios sin cambios.

    Devuelve (lineas, total) o None si algo cambió desde que se mostró el
    resumen al cliente: confirmar un precio distinto al mostrado sería
    incorrecto.
    """
    nuevas = []
    total = Decimal("0.00")
    for linea in lineas:
        producto = db.get(Producto, linea["producto_id"])
        if (
            producto is None
            or producto.negocio_id != negocio_id
            or not producto.activo
            or Decimal(str(producto.precio)) != Decimal(str(linea["precio_unitario"]))
            or not (1 <= int(linea["cantidad"]) <= MAX_CANTIDAD_POR_ITEM)
        ):
            return None
        subtotal = (
            Decimal(str(producto.precio)) * int(linea["cantidad"])
        ).quantize(Decimal("0.01"))
        nuevas.append({
            "producto_id": producto.id,
            "sku": producto.sku,
            "nombre": producto.nombre,
            "cantidad": int(linea["cantidad"]),
            "precio_unitario": Decimal(str(producto.precio)),
            "subtotal": subtotal,
        })
        total += subtotal
    return nuevas, total.quantize(Decimal("0.01"))


def _reclamar_carrito(negocio_id: int, telefono: str, token: str):
    """Consume el carrito si el token coincide. Devuelve (estado, lineas, total)."""
    with SessionLocal() as db:
        carrito = db.scalar(
            select(CarritoPendiente).where(
                CarritoPendiente.negocio_id == negocio_id,
                CarritoPendiente.telefono_cliente == telefono,
            ).with_for_update()
        )
        if carrito is None:
            return "no_encontrado", None, None
        if not token or not hmac.compare_digest(
            _hash_token_carrito(token), carrito.token_hash
        ):
            return "token_invalido", None, None
        if carrito.expira_en <= datetime.now(timezone.utc):
            db.delete(carrito)
            db.commit()
            return "expirado", None, None
        lineas = _leer_lineas_carrito(carrito.lineas_json)
        total = carrito.total
        db.delete(carrito)
        db.commit()
        if lineas is None:
            return "no_encontrado", None, None
        return "ok", lineas, Decimal(str(total))


def _cancelar_carrito(negocio_id: int, telefono: str, token: str) -> str:
    with SessionLocal() as db:
        carrito = db.scalar(
            select(CarritoPendiente).where(
                CarritoPendiente.negocio_id == negocio_id,
                CarritoPendiente.telefono_cliente == telefono,
            ).with_for_update()
        )
        if carrito is None:
            return "no_encontrado"
        if not token or not hmac.compare_digest(
            _hash_token_carrito(token), carrito.token_hash
        ):
            return "token_invalido"
        expirado = carrito.expira_en <= datetime.now(timezone.utc)
        db.delete(carrito)
        db.commit()
        return "expirado" if expirado else "ok"


def registrar_evento_pedido(
    db,
    pedido: Pedido,
    estado_anterior: str | None,
    estado_nuevo: str,
    usuario_id: int | None = None,
    membresia_id: int | None = None,
    detalle: str | None = None,
):
    """Registra con fecha/hora del servidor en `pedido_eventos`."""
    db.add(
        PedidoEvento(
            pedido_id=pedido.id,
            usuario_id=usuario_id,
            membresia_id=membresia_id,
            estado_anterior=estado_anterior,
            estado_nuevo=estado_nuevo,
            detalle=detalle,
        )
    )


# META CON BD
def enviar_a_whatsapp(cuerpo: dict):
    cuerpo["messaging_product"] = "whatsapp"

    if not WHATSAPP_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        logger.warning("whatsapp_no_configurado token=%s phone_number_id=%s", bool(WHATSAPP_TOKEN), bool(WHATSAPP_PHONE_NUMBER_ID))
        return

    url = f"https://graph.facebook.com/{WHATSAPP_VERSION_API}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    cabeceras = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    try:
        respuesta = requests.post(url, headers=cabeceras, json=cuerpo, timeout=10)
        if respuesta.status_code >= 400:
            # No registrar respuesta.text: puede traer datos del mensaje/teléfono.
            logger.error("whatsapp_error status=%s", respuesta.status_code)
    except requests.RequestException as error:
        logger.error("whatsapp_error_conexion error_tipo=%s", type(error).__name__)


def enviar_texto(telefono: str, texto: str):
    enviar_a_whatsapp({
        "to": telefono,
        "type": "text",
        "text": {"body": texto},
    })


def enviar_botones(telefono: str, texto: str, botones: list[tuple[str, str]]):
    enviar_a_whatsapp({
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
    })


def enviar_imagen(telefono: str, url_imagen: str, pie_de_foto: str):
    enviar_a_whatsapp({
        "to": telefono,
        "type": "image",
        "image": {"link": url_imagen, "caption": pie_de_foto},
    })


def firma_whatsapp_valida(cuerpo_crudo: bytes, firma_recibida: str | None) -> bool:
    if not WHATSAPP_APP_SECRET or not firma_recibida:
        return False
    esperada = "sha256=" + hmac.new(
        WHATSAPP_APP_SECRET.encode(), cuerpo_crudo, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(esperada, firma_recibida)


# COBRO PEY Y CODI 
def pedir_cobro_codi(pedido: Pedido, bank_account_id: str | None):
    if MODO_SIMULADO:
        return {"simulado": True}

    if not PEY_API_KEY:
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
        "expiration": VIGENCIA_SEGUNDOS,
    }
    cabeceras = {
        "Authorization": f"Bearer {PEY_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        respuesta = requests.post(PEY_URL_COBRO, headers=cabeceras, json=datos, timeout=15)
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


def sacar_url_del_qr(respuesta_pey: dict) -> str | None:
    # REVISAR CON RESPUESTA REAL DE PEY: Deja solo la llave exacta que devuelva Pey.
    for nombre in ("qr_url", "qrUrl", "qrImageUrl", "qr", "imageUrl", "url"):
        valor = respuesta_pey.get(nombre)
        if isinstance(valor, str) and valor.startswith("https://"):
            return valor
    return None


def _serializar_respuesta_pey(respuesta_pey) -> str | None:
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


# PEDIDOS Y PAGOS
def _generar_folio_y_ref(db, negocio_id: int) -> tuple[str, str]:
    conteo = (
        db.scalar(
            select(func.count()).select_from(Pedido).where(Pedido.negocio_id == negocio_id)
        )
        or 0
    ) + 1
    folio = f"EP-{negocio_id}-{conteo:04d}"

    # Referencia numérica pero impredecible (12 dígitos); la unicidad final
    # la impone la BD y los choques se reintentan al insertar el pedido.
    num_ref = ""
    for _ in range(20):
        num_ref = str(100_000_000_000 + secrets.randbelow(900_000_000_000))
        if db.scalar(select(Pedido.id).where(Pedido.num_ref == num_ref)) is None:
            break

    return folio, num_ref


def crear_orden_y_cobrar(negocio_id: int, telefono: str, lineas: list[dict], total: Decimal):
    ahora = datetime.now(timezone.utc)
    expira = ahora + timedelta(seconds=VIGENCIA_SEGUNDOS)

    with SessionLocal() as db:
        negocio = db.get(Negocio, negocio_id)
        if negocio is None or not negocio.activo:
            return None, None, "Negocio no encontrado o inactivo"

        # Usar únicamente la cuenta activa del propio negocio. Nunca una
        # cuenta global: un cobro al negocio equivocado es pérdida directa.
        cuenta = obtener_cuenta_cobro_negocio(db, negocio.id)
        if cuenta is None and not MODO_SIMULADO:
            return None, None, "Negocio sin cuenta de cobro activa configurada"
        bank_account_id = cuenta.bank_account_id if cuenta else None

        # El folio se deriva de un conteo: dos creaciones concurrentes pueden
        # proponer el mismo. La unicidad la impone la BD; reintentamos con
        # folio/referencia nuevos antes de responder un error.
        pedido = None
        for intento in range(3):
            try:
                folio, num_ref = _generar_folio_y_ref(db, negocio.id)
                pedido = Pedido(
                    negocio_id=negocio.id,
                    cuenta_cobro_id=cuenta.id if cuenta else None,
                    folio=folio,
                    num_ref=num_ref,
                    telefono_cliente=telefono,
                    importe=total,
                    estado=ESTADO_PENDIENTE,
                    creado_en=ahora,
                    expira_en=expira,
                )
                db.add(pedido)
                db.flush()

                for item in lineas:
                    db.add(
                        PedidoItem(
                            pedido_id=pedido.id,
                            producto_id=item["producto_id"],
                            cantidad=item["cantidad"],
                            precio_unitario=item["precio_unitario"],
                        )
                    )

                registrar_evento_pedido(
                    db,
                    pedido=pedido,
                    estado_anterior=None,
                    estado_nuevo=ESTADO_PENDIENTE,
                    detalle="Pedido creado",
                )
                db.commit()
                db.refresh(pedido)
                break
            except IntegrityError:
                db.rollback()
                pedido = None
                if intento == 2:
                    return None, None, "No se pudo asignar un folio único; intenta de nuevo"

        respuesta_pey = pedir_cobro_codi(pedido, bank_account_id)
        qr_url = sacar_url_del_qr(respuesta_pey) if isinstance(respuesta_pey, dict) else None

        if isinstance(respuesta_pey, dict) and respuesta_pey.get("error_transitorio"):
            registrar_evento_pedido(
                db,
                pedido=pedido,
                estado_anterior=pedido.estado,
                estado_nuevo=pedido.estado,
                detalle="Error transitorio al generar cobro en Pey; pedido en revisión",
            )
            db.commit()
            db.refresh(pedido)
            return (
                _serializar_pedido(db, pedido, qr_url=None),
                respuesta_pey,
                "Cobro en revisión: no se pudo confirmar la creación del QR",
            )

        if respuesta_pey is None:
            anterior = pedido.estado
            pedido.estado = ESTADO_CANCELADA
            registrar_evento_pedido(
                db,
                pedido=pedido,
                estado_anterior=anterior,
                estado_nuevo=ESTADO_CANCELADA,
                detalle="Error al generar cobro en Pey",
            )
            db.commit()
            db.refresh(pedido)
            return pedido, None, "No se pudo generar el cobro en Pey"

        pedido.qr_url = qr_url
        pedido.pey_respuesta_json = _serializar_respuesta_pey(respuesta_pey)
        db.commit()
        db.refresh(pedido)
        return _serializar_pedido(db, pedido, qr_url=qr_url), respuesta_pey, "ok"


def marcar_como_pagado(
    num_ref: str,
    monto_raw,
    transaction_id: str | None = None,
    evento_webhook_id: str | None = None,
    payload_raw: str | None = None,
):
    try:
        monto_pagado = Decimal(str(monto_raw)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return False, "el monto del aviso no es válido"

    with SessionLocal() as db:
        if evento_webhook_id:
            ya_existe = db.scalar(
                select(WebhookEvento.id).where(
                    WebhookEvento.proveedor == "pey",
                    WebhookEvento.evento_id == evento_webhook_id,
                )
            )
            if ya_existe is not None:
                return False, "evento de webhook repetido (ignorado)"

            db.add(
                WebhookEvento(
                    proveedor="pey",
                    evento_id=evento_webhook_id,
                    tipo_evento="codi.qr.payment_received",
                    # Solo huella del cuerpo: el payload completo no se persiste.
                    payload_hash=(
                        hashlib.sha256(payload_raw.encode()).hexdigest()
                        if payload_raw
                        else None
                    ),
                )
            )
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                return False, "evento repetido por concurrencia"

        pedido = db.scalar(
            select(Pedido).where(Pedido.num_ref == num_ref).with_for_update()
        )
        if pedido is None:
            # No persistir el evento: si el pedido aparece después, el
            # reintento del webhook debe poder procesarse.
            db.rollback()
            return False, "no existe un pedido con esa referencia"

        if pedido.estado != ESTADO_PENDIENTE:
            db.rollback()
            return False, f"el pedido ya estaba {pedido.estado} (se ignora pago repetido)"

        ahora = datetime.now(timezone.utc)
        if pedido.expira_en and ahora > pedido.expira_en:
            anterior = pedido.estado
            pedido.estado = ESTADO_EXPIRADA
            registrar_evento_pedido(
                db,
                pedido=pedido,
                estado_anterior=anterior,
                estado_nuevo=ESTADO_EXPIRADA,
                detalle="Pago recibido fuera de vigencia",
            )
            db.commit()
            return False, "el pago llegó después de la vigencia"

        if monto_pagado != Decimal(str(pedido.importe)).quantize(Decimal("0.01")):
            db.rollback()
            return False, f"monto distinto (pagó {monto_pagado}, pedido {pedido.importe})"

        tx_id_final = transaction_id or f"ref-{num_ref}-{int(ahora.timestamp())}"
        if db.scalar(select(Transaccion.id).where(Transaccion.transaction_id == tx_id_final)) is not None:
            db.rollback()
            return False, "transacción ya registrada previamente"

        anterior = pedido.estado
        pedido.estado = ESTADO_PAGADO
        pedido.pagado_en = ahora

        db.add(
            Transaccion(
                pedido_id=pedido.id,
                transaction_id=tx_id_final,
                importe=monto_pagado,
                fecha_pago=ahora,
            )
        )
        registrar_evento_pedido(
            db,
            pedido=pedido,
            estado_anterior=anterior,
            estado_nuevo=ESTADO_PAGADO,
            detalle=f"Pago confirmado (tx={tx_id_final})",
        )
        db.commit()

        telefono = pedido.telefono_cliente
        folio = pedido.folio

    enviar_texto(telefono, f"✅ Pago recibido. Tu pedido {folio} ya está confirmado.")
    return True, "ok"


def marcar_como_entregado(pedido_id: int, usuario_id: int, negocio_id: int | None = None):
    """Marca entregado verificando pertenencia al negocio y membresía activa (OWNER o WORKER)."""
    with SessionLocal() as db:
        pedido = db.scalar(
            select(Pedido).where(Pedido.id == pedido_id).with_for_update()
        )
        if pedido is None:
            return False, "Pedido no encontrado", None

        if negocio_id is not None and pedido.negocio_id != negocio_id:
            return False, "El pedido no pertenece al negocio indicado", None

        membresia = db.scalar(
            select(Membresia).where(
                Membresia.usuario_id == usuario_id,
                Membresia.negocio_id == pedido.negocio_id,
                Membresia.activa.is_(True),
            )
        )
        if membresia is None:
            return False, "Usuario sin membresía activa en este negocio", None

        if pedido.estado not in (ESTADO_PAGADO, ESTADO_LISTO):
            return False, f"No se puede entregar un pedido en estado {pedido.estado}", None

        anterior = pedido.estado
        pedido.estado = ESTADO_ENTREGADO
        registrar_evento_pedido(
            db,
            pedido=pedido,
            estado_anterior=anterior,
            estado_nuevo=ESTADO_ENTREGADO,
            usuario_id=usuario_id,
            membresia_id=membresia.id,
            detalle=f"Entregado por usuario #{usuario_id} ({membresia.rol})",
        )
        db.commit()
        db.refresh(pedido)
        return True, "ok", _serializar_pedido(db, pedido)


def revisar_expiraciones():
    expirados = []
    ahora = datetime.now(timezone.utc)
    with SessionLocal() as db:
        # FOR UPDATE: serializa con marcar_como_pagado. Si el pago bloqueó la
        # fila primero, PostgreSQL reevalúa el WHERE al despertar y este
        # pedido ya no aparece como PENDIENTE.
        pendientes = db.scalars(
            select(Pedido)
            .where(
                Pedido.estado == ESTADO_PENDIENTE,
                Pedido.expira_en.is_not(None),
                Pedido.expira_en < ahora,
            )
            .with_for_update()
        ).all()

        for pedido in pendientes:
            if pedido.estado != ESTADO_PENDIENTE:
                continue
            anterior = pedido.estado
            pedido.estado = ESTADO_EXPIRADA
            registrar_evento_pedido(
                db,
                pedido=pedido,
                estado_anterior=anterior,
                estado_nuevo=ESTADO_EXPIRADA,
                detalle="Vigencia expirada",
            )
            expirados.append((pedido.telefono_cliente, pedido.folio))

        if expirados:
            db.commit()

    for telefono, folio in expirados:
        enviar_texto(telefono, f"⌛ El cobro del pedido {folio} expiró. Si aún lo quieres, envía tu pedido de nuevo.")


def _serializar_pedido(db, pedido: Pedido, qr_url: str | None = None) -> dict:
    items = db.scalars(
        select(PedidoItem).where(PedidoItem.pedido_id == pedido.id)
    ).all()
    productos_texto = []
    for it in items:
        prod = db.get(Producto, it.producto_id)
        nombre_prod = prod.nombre if prod else f"Producto #{it.producto_id}"
        productos_texto.append(f"{it.cantidad} x {nombre_prod}")

    ahora = datetime.now(timezone.utc)
    restantes = 0
    if pedido.estado == ESTADO_PENDIENTE and pedido.expira_en:
        restantes = max(0, int((pedido.expira_en - ahora).total_seconds()))

    return {
        "id": pedido.id,
        "negocio_id": pedido.negocio_id,
        "folio": pedido.folio,
        "num_ref": pedido.num_ref,
        "telefono": pedido.telefono_cliente,
        "estado": pedido.estado,
        "total": float(pedido.importe),
        "productos": productos_texto,
        "qr_url": qr_url if qr_url is not None else pedido.qr_url,
        "creado": pedido.creado_en.strftime("%H:%M:%S") if pedido.creado_en else None,
        "pagado": pedido.pagado_en.strftime("%H:%M:%S") if pedido.pagado_en else None,
        "segundos_restantes": restantes,
    }


def avisar_cobro_al_cliente(pedido_dict: dict):
    minutos = max(1, VIGENCIA_SEGUNDOS // 60)
    mensaje = (
        f"Pedido *{pedido_dict['folio']}* creado.\n"
        f"Total: ${pedido_dict['total']:.2f} MXN.\n"
        f"Tienes {minutos} minutos para pagar con CoDi desde tu app bancaria."
    )
    if pedido_dict.get("qr_url"):
        enviar_imagen(pedido_dict["telefono"], pedido_dict["qr_url"], mensaje)
    else:
        enviar_texto(pedido_dict["telefono"], mensaje + "\nRevisa la notificación CoDi en tu banca móvil.")


# RUTAS FLASK
@app.route("/")
def inicio():
    return jsonify(
        app="Enlace Perfecto",
        estado="funcionando",
    )


@app.route("/webhooks/whatsapp", methods=["GET"])
def verificar_whatsapp():
    modo = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    reto = request.args.get("hub.challenge")

    if (
        modo == "subscribe"
        and WHATSAPP_VERIFY_TOKEN
        and token is not None
        and hmac.compare_digest(token.encode(), WHATSAPP_VERIFY_TOKEN.encode())
    ):
        return reto, 200
    return "Token de verificación incorrecto", 403


@app.route("/webhooks/whatsapp", methods=["POST"])
def recibir_whatsapp():
    cuerpo_crudo = request.get_data()

    if not firma_whatsapp_valida(cuerpo_crudo, request.headers.get("X-Hub-Signature-256")):
        return "Firma inválida", 401

    try:
        datos = json.loads(cuerpo_crudo)
    except ValueError:
        return "JSON inválido", 400

    for entrada in datos.get("entry", []):
        for cambio in entrada.get("changes", []):
            valor = cambio.get("value", {})
            phone_number_id = (valor.get("metadata") or {}).get("phone_number_id")
            for mensaje in valor.get("messages", []):
                procesar_mensaje_whatsapp(mensaje, phone_number_id=phone_number_id)

    return "OK", 200


WEBHOOK_CLAIM_TIMEOUT_SECONDS = 120


def _es_claim_reciente(actualizado_en, ahora: datetime) -> bool:
    if actualizado_en is None:
        return False
    if actualizado_en.tzinfo is None:
        actualizado_en = actualizado_en.replace(tzinfo=timezone.utc)
    return actualizado_en > ahora - timedelta(seconds=WEBHOOK_CLAIM_TIMEOUT_SECONDS)


def _reclamar_evento_whatsapp(id_mensaje, tipo) -> bool:
    """Reclama un mensaje para procesarlo una sola vez en paralelo.

    Devuelve False si ya fue procesado o si otro proceso lo reclama hace
    poco. Un evento en ERROR o con reclamo vencido puede reintentarse.
    """
    if not id_mensaje:
        return True
    ahora = datetime.now(timezone.utc)
    with SessionLocal() as db:
        existente = db.scalar(
            select(WebhookEvento).where(
                WebhookEvento.proveedor == "whatsapp",
                WebhookEvento.evento_id == id_mensaje,
            ).with_for_update()
        )
        if existente is not None:
            if existente.estado == "PROCESADO":
                return False
            if existente.estado == "PROCESANDO" and _es_claim_reciente(
                existente.actualizado_en, ahora
            ):
                return False
            existente.estado = "PROCESANDO"
            existente.tipo_evento = tipo or "message"
            existente.intentos = (existente.intentos or 1) + 1
            existente.error_detalle = None
            existente.actualizado_en = ahora
            db.commit()
            return True

        db.add(WebhookEvento(
            proveedor="whatsapp",
            evento_id=id_mensaje,
            tipo_evento=tipo or "message",
            estado="PROCESANDO",
            intentos=1,
            actualizado_en=ahora,
        ))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return False
        return True


def _marcar_evento_whatsapp(id_mensaje, estado: str, error: Exception | None = None):
    if not id_mensaje:
        return
    ahora = datetime.now(timezone.utc)
    with SessionLocal() as db:
        evento = db.scalar(
            select(WebhookEvento).where(
                WebhookEvento.proveedor == "whatsapp",
                WebhookEvento.evento_id == id_mensaje,
            )
        )
        if evento is None:
            return
        evento.estado = estado
        evento.actualizado_en = ahora
        if estado == "PROCESADO":
            evento.procesado_en = ahora
            evento.error_detalle = None
        if error is not None:
            evento.error_detalle = f"{type(error).__name__}: {error}"[:255]
        db.commit()


def procesar_mensaje_whatsapp(mensaje: dict, phone_number_id: str | None = None):
    id_mensaje = mensaje.get("id")
    if not _reclamar_evento_whatsapp(id_mensaje, mensaje.get("type")):
        return
    try:
        _procesar_mensaje_whatsapp_interno(mensaje, phone_number_id=phone_number_id)
    except Exception as error:
        _marcar_evento_whatsapp(id_mensaje, "ERROR", error)
        raise
    _marcar_evento_whatsapp(id_mensaje, "PROCESADO")


def _procesar_mensaje_whatsapp_interno(mensaje: dict, phone_number_id: str | None = None):
    telefono = mensaje.get("from")
    tipo = mensaje.get("type")

    with SessionLocal() as db:
        negocio = obtener_negocio_para_whatsapp(db, phone_number_id)
        negocio_id = negocio.id if negocio is not None else None

    if negocio_id is None:
        if telefono:
            enviar_texto(telefono, "Por el momento no hay un negocio activo configurado.")
        return

    if tipo == "order":
        orden = mensaje.get("order") if isinstance(mensaje.get("order"), dict) else {}
        productos = orden.get("product_items")
        if not isinstance(productos, list):
            productos = []
        if len(productos) > MAX_ITEMS_POR_PEDIDO:
            enviar_texto(telefono, "Tu pedido es demasiado grande. Reduce la cantidad de productos e intenta de nuevo.")
            return
        items = [
            {"sku": p.get("product_retailer_id"), "cantidad": p.get("quantity")}
            for p in productos
            if isinstance(p, dict)
        ]
        with SessionLocal() as db:
            lineas, total, _ = armar_lineas_desde_bd(db, negocio_id, items)

        if not lineas:
            enviar_texto(telefono, "No pude reconocer los productos de tu pedido. Intenta de nuevo desde el catálogo.")
            return
        if not telefono:
            return

        token_carrito = _guardar_carrito_pendiente(negocio_id, telefono, lineas, total)
        texto = "Este es tu pedido:\n\n" + texto_resumen(lineas, total) + "\n\n¿Lo confirmas?"
        enviar_botones(telefono, texto, [
            (f"confirmar:{token_carrito}", "Confirmar"),
            (f"cancelar:{token_carrito}", "Cancelar"),
        ])
        return

    if tipo == "interactive":
        id_boton = mensaje.get("interactive", {}).get("button_reply", {}).get("id")
        accion, _, token_boton = (
            id_boton.partition(":") if isinstance(id_boton, str) else ("", "", "")
        )
        if accion == "cancelar":
            estado_cancelacion = _cancelar_carrito(negocio_id, telefono, token_boton)
            if estado_cancelacion == "ok":
                enviar_texto(telefono, "Pedido cancelado. Cuando quieras, envía uno nuevo desde el catálogo.")
            elif estado_cancelacion == "expirado":
                enviar_texto(telefono, "Tu pedido por confirmar ya expiró. Envía uno nuevo desde el catálogo.")
            else:
                enviar_texto(telefono, "No encuentro un pedido por cancelar. Envíalo desde el catálogo.")

        elif accion == "confirmar":
            estado_carrito, lineas_carrito, total_carrito = _reclamar_carrito(
                negocio_id, telefono, token_boton
            )
            if estado_carrito == "expirado":
                enviar_texto(telefono, "Tu pedido por confirmar ya expiró. Envía uno nuevo desde el catálogo.")
                return
            if estado_carrito != "ok":
                enviar_texto(telefono, "No encuentro un pedido por confirmar. Envíalo desde el catálogo.")
                return

            with SessionLocal() as db:
                validadas = _revalidar_lineas_carrito(db, negocio_id, lineas_carrito)
            if validadas is None:
                enviar_texto(telefono, "Algunos productos o precios cambiaron. Envía tu pedido de nuevo desde el catálogo para revisar el total actualizado.")
                return
            lineas_carrito, total_carrito = validadas

            pedido_dict, respuesta_pey, _ = crear_orden_y_cobrar(
                negocio_id=negocio_id,
                telefono=telefono,
                lineas=lineas_carrito,
                total=total_carrito,
            )
            if isinstance(respuesta_pey, dict) and respuesta_pey.get("error_transitorio"):
                enviar_texto(telefono, "Recibimos tu pedido y estamos verificando tu cobro. No realices ningún pago todavía; te avisaremos en cuanto esté confirmado.")
            elif respuesta_pey is None or pedido_dict is None:
                enviar_texto(telefono, "No pudimos generar tu cobro en este momento. Intenta de nuevo en unos minutos.")
            else:
                avisar_cobro_al_cliente(pedido_dict)
        return

    enviar_texto(telefono, "¡Hola! Para pedir, abre nuestro catálogo, arma tu carrito y envíalo por aquí.")


@app.route("/webhooks/pey", methods=["POST"])
def recibir_webhook_pey():
    cuerpo_crudo = request.get_data()

    if not PEY_WEBHOOK_SECRET:
        return "Falta PEY_WEBHOOK_SECRET en el entorno", 500

    cabeceras = {llave.lower(): valor for llave, valor in request.headers.items()}
    try:
        Webhook(PEY_WEBHOOK_SECRET).verify(cuerpo_crudo, cabeceras)
    except Exception:
        return "Firma inválida", 401

    try:
        evento = json.loads(cuerpo_crudo)
    except ValueError:
        return "JSON inválido", 400

    tipo_evento = evento.get("type") or evento.get("event")
    if tipo_evento != "codi.qr.payment_received":
        return "Evento ignorado", 200

    num_ref, monto, tx_id, evento_id = leer_datos_del_pago(evento, cabeceras)
    pagado, motivo = marcar_como_pagado(
        num_ref=num_ref,
        monto_raw=monto,
        transaction_id=tx_id,
        evento_webhook_id=evento_id,
        payload_raw=cuerpo_crudo.decode("utf-8", errors="replace"),
    )
    logger.info(
        "webhook_pey resultado=%s ref=%s",
        "PAGADO" if pagado else "RECHAZADO",
        _enmascarar_ref(num_ref),
    )
    return "OK", 200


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


@app.route("/auth/login", methods=["POST"])
@_limite_login
def api_login():
    datos = request.get_json(silent=True) or {}
    email = str(datos.get("email") or "").strip().lower()
    password = datos.get("password")
    if not email or not isinstance(password, str) or not password:
        return jsonify(error="Credenciales inválidas"), 401

    with SessionLocal() as db:
        usuario = db.scalar(
            select(Usuario).where(func.lower(Usuario.email) == email)
        )
        if (
            usuario is None
            or not usuario.activo
            or not check_password_hash(usuario.password_hash, password)
        ):
            return jsonify(error="Credenciales inválidas"), 401
        token = crear_token(usuario.id)
        if token is None:
            return jsonify(error="Autenticación no configurada"), 500
        return jsonify(
            token=token,
            usuario={"id": usuario.id, "email": usuario.email},
        ), 200


@app.route("/api/orders", methods=["POST"])
@requiere_auth
@_limite_ordenes
def api_crear_orden():
    datos = request.get_json(silent=True) or {}
    telefono = datos.get("telefono")
    if not isinstance(telefono, str) or not TELEFONO_RE.fullmatch(telefono.strip()):
        return jsonify(error="telefono inválido"), 400
    telefono = telefono.strip()

    items = datos.get("items")
    if (
        not isinstance(items, list)
        or not items
        or len(items) > MAX_ITEMS_POR_PEDIDO
        or any(not isinstance(item, dict) for item in items)
    ):
        return jsonify(error="items inválidos"), 400

    negocio_id = _parse_id(datos.get("negocio_id"))
    if negocio_id is None:
        return jsonify(error="Falta negocio_id o es inválido"), 400
    # El negocio sale de las membresías del usuario autenticado, nunca de
    # una suposición: sin membresía activa no hay acceso (403).
    if negocio_id not in g.negocio_ids:
        return jsonify(error="Sin acceso a este negocio"), 403

    with SessionLocal() as db:
        negocio = db.get(Negocio, negocio_id)
        if negocio is None:
            return jsonify(error="Negocio no encontrado"), 404
        lineas, total, desconocidos = armar_lineas_desde_bd(db, negocio.id, items)
        target_negocio_id = negocio.id

    if not lineas:
        return jsonify(error="Falta telefono o productos válidos", desconocidos=desconocidos), 400

    pedido_dict, respuesta_pey, motivo = crear_orden_y_cobrar(target_negocio_id, telefono, lineas, total)
    if isinstance(respuesta_pey, dict) and respuesta_pey.get("error_transitorio"):
        return jsonify(error=motivo, pedido=pedido_dict), 502
    if respuesta_pey is None or pedido_dict is None:
        return jsonify(error=motivo), 502

    avisar_cobro_al_cliente(pedido_dict)
    return jsonify(pedido_dict), 201


@app.route("/api/pedidos", methods=["GET"])
@requiere_auth
def api_listar_pedidos():
    revisar_expiraciones()
    negocio_id_raw = request.args.get("negocio_id")

    # Aislamiento por tenant: solo pedidos de negocios con membresía activa.
    negocio_ids = list(g.negocio_ids)
    if negocio_id_raw:
        negocio_id = _parse_id(negocio_id_raw)
        if negocio_id is None:
            return jsonify(error="negocio_id inválido"), 400
        if negocio_id not in g.negocio_ids:
            return jsonify(error="Sin acceso a este negocio"), 403
        negocio_ids = [negocio_id]

    try:
        limite = max(1, min(500, int(request.args.get("limit", "100"))))
        desplazamiento = max(0, int(request.args.get("offset", "0")))
    except ValueError:
        return jsonify(error="limit/offset inválidos"), 400

    if not negocio_ids:
        return jsonify([])

    with SessionLocal() as db:
        stmt = (
            select(Pedido)
            .where(Pedido.negocio_id.in_(negocio_ids))
            .order_by(Pedido.id.desc())
            .limit(limite)
            .offset(desplazamiento)
        )
        pedidos_bd = db.scalars(stmt).all()
        lista = [_serializar_pedido(db, p) for p in pedidos_bd]

    return jsonify(lista)


@app.route("/api/pedidos/<int:pedido_id>/entregar", methods=["POST"])
@requiere_auth
def api_entregar_pedido(pedido_id: int):
    datos = request.get_json(silent=True) or {}
    # La identidad viene del token; cualquier usuario_id del cuerpo se ignora.
    negocio_id = datos.get("negocio_id")
    if negocio_id is not None:
        negocio_id = _parse_id(negocio_id)
        if negocio_id is None:
            return jsonify(error="negocio_id inválido"), 400
        if negocio_id not in g.negocio_ids:
            return jsonify(error="Sin acceso a este negocio"), 403

    ok, motivo, pedido_dict = marcar_como_entregado(
        pedido_id=pedido_id,
        usuario_id=g.usuario_id,
        negocio_id=negocio_id,
    )
    if not ok:
        return jsonify(error=motivo), 400
    return jsonify(pedido=pedido_dict), 200


# Las simulaciones se hacen llamando directamente a los servicios en
# pruebas locales; no se exponen endpoints HTTP de simulación porque
# permitirían marcar pagos sin cobrarlos.


if __name__ == "__main__":
    logger.info(
        "arranque modo_simulado=%s pey_api_key=%s pey_webhook_secret=%s whatsapp_token=%s",
        MODO_SIMULADO,
        "configurada" if PEY_API_KEY else "FALTA",
        "configurado" if PEY_WEBHOOK_SECRET else "PENDIENTE",
        "configurado" if WHATSAPP_TOKEN else "FALTA",
    )
    app.run(
        host=os.getenv("HOST", "127.0.0.1"),
        port=env_int("PORT", 5000),
        debug=False,
    )