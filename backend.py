import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, g, jsonify, request, send_from_directory
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from standardwebhooks import Webhook
from werkzeug.security import check_password_hash

#CONEXIÓN A BASE DE DATOS
load_dotenv()

import enlace_perfecto.services.carrito as carrito_service
import enlace_perfecto.services.negocio as negocio_service
import enlace_perfecto.services.pedidos as pedidos_service
import enlace_perfecto.services.webhooks as webhook_service
import enlace_perfecto.clients.pey as pey_client
import enlace_perfecto.services.whatsapp as whatsapp_service
import enlace_perfecto.clients.whatsapp as whatsapp_client
from enlace_perfecto.auth import (
    AUTH_TOKEN_SECRET,
    NegocioDuplicadoError,
    RegistroCerradoError,
    crear_primer_usuario,
    crear_token,
    requiere_auth,
)
from enlace_perfecto.configuracion import (
    CART_TTL_SECONDS,
    DEMO_EMAIL,
    DEMO_PASSWORD,
    ES_PRODUCCION,
    LOGIN_RATE_LIMIT,
    LOGIN_RATE_WINDOW_SECONDS,
    MAX_CANTIDAD_POR_ITEM,
    MAX_CONTENT_LENGTH,
    MAX_ITEMS_POR_PEDIDO,
    MODO_SIMULADO,
    ORDER_RATE_LIMIT,
    ORDER_RATE_WINDOW_SECONDS,
    PEY_API_KEY,
    PEY_URL_COBRO,
    PEY_WEBHOOK_SECRET,
    RATE_LIMIT_ENABLED,
    TELEFONO_RE,
    VIGENCIA_SEGUNDOS,
    WHATSAPP_APP_SECRET,
    WHATSAPP_PHONE_NUMBER_ID,
    WHATSAPP_TOKEN,
    WHATSAPP_VERIFY_TOKEN,
    WHATSAPP_VERSION_API,
)
from enlace_perfecto.database import SessionLocal
from enlace_perfecto.logging_config import JsonFormatter as _JsonFormatter
from enlace_perfecto.logging_config import configurar_logging as _configurar_logging
from enlace_perfecto.logging_config import enmascarar_ref as _enmascarar_ref
from enlace_perfecto.rate_limit import decorador_limite_tasa, env_int
from enlace_perfecto.utilidades import firma_whatsapp_valida as _firma_whatsapp_valida
from enlace_perfecto.utilidades import parse_id as _parse_id
from enlace_perfecto.utilidades import serializar_respuesta_pey as _serializar_respuesta_pey
from enlace_perfecto.clients.pey import leer_datos_del_pago
from enlace_perfecto.utilidades import texto_resumen
from enlace_perfecto.models import (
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

app = Flask(
    __name__,
    static_folder=str(Path(__file__).resolve().parent / "frontend"),
    static_url_path="/tutorial-assets",
)
# Los webhooks y la API solo reciben JSON pequeños; limitar el cuerpo
# evita agotar memoria con cargas gigantes.
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
app.config["RATE_LIMIT_ENABLED"] = RATE_LIMIT_ENABLED
# Frontend servido desde este proceso: evitar que el navegador reutilice
# HTML/CSS/JS viejos tras un despliegue.
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0


_configurar_logging()
logger = logging.getLogger(__name__)


def _cuerpo_opcional() -> dict:
    datos = request.get_json(silent=True) or {}
    if not isinstance(datos, dict):
        raise negocio_service.DatoInvalido("Se esperaba un objeto JSON")
    return datos


def _clave_rate_login() -> str:
    datos = _cuerpo_opcional()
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

#AISLAMIENTO POR NEGOCIO
def obtener_negocio_para_whatsapp(db, phone_number_id: str | None) -> Negocio | None:
    return pedidos_service.obtener_negocio_para_whatsapp(db, phone_number_id)


def obtener_cuenta_cobro_negocio(db, negocio_id: int) -> CuentaCobro | None:
    return pedidos_service.obtener_cuenta_cobro_negocio(db, negocio_id)


def armar_lineas_desde_bd(db, negocio_id: int, items: list[dict]):
    return pedidos_service.armar_lineas_desde_bd(
        db,
        negocio_id,
        items,
        max_items=MAX_ITEMS_POR_PEDIDO,
        max_cantidad=MAX_CANTIDAD_POR_ITEM,
    )


def _hash_token_carrito(token: str) -> str:
    return carrito_service.hash_token_carrito(token)


def _guardar_carrito_pendiente(
    negocio_id: int, telefono: str, lineas: list[dict], total: Decimal
) -> str:
    """Persiste el carrito y devuelve el token (en claro) para los botones."""
    return carrito_service.guardar_carrito_pendiente(
        SessionLocal,
        negocio_id,
        telefono,
        lineas,
        total,
        ttl_seconds=CART_TTL_SECONDS,
    )


def _leer_lineas_carrito(lineas_json: str) -> list[dict] | None:
    return carrito_service.leer_lineas_carrito(lineas_json)


def _revalidar_lineas_carrito(db, negocio_id: int, lineas: list[dict]):
    return carrito_service.revalidar_lineas_carrito(
        db, negocio_id, lineas, max_cantidad=MAX_CANTIDAD_POR_ITEM
    )


def _leer_carrito(negocio_id: int, telefono: str, token: str):
    return carrito_service.leer_carrito(
        SessionLocal, negocio_id, telefono, token
    )


def _cancelar_carrito(negocio_id: int, telefono: str, token: str) -> str:
    return carrito_service.cancelar_carrito(
        SessionLocal, negocio_id, telefono, token
    )


def registrar_evento_pedido(
    db,
    pedido: Pedido,
    estado_anterior: str | None,
    estado_nuevo: str,
    usuario_id: int | None = None,
    membresia_id: int | None = None,
    detalle: str | None = None,
):
    return pedidos_service.registrar_evento_pedido(
        db,
        pedido=pedido,
        estado_anterior=estado_anterior,
        estado_nuevo=estado_nuevo,
        usuario_id=usuario_id,
        membresia_id=membresia_id,
        detalle=detalle,
    )


# META CON BD
def _config_whatsapp() -> dict:
    return {
        "token": WHATSAPP_TOKEN,
        "phone_number_id": WHATSAPP_PHONE_NUMBER_ID,
        "api_version": WHATSAPP_VERSION_API,
    }


def enviar_a_whatsapp(cuerpo: dict):
    whatsapp_client.enviar_a_whatsapp(cuerpo, **_config_whatsapp())


def enviar_texto(telefono: str, texto: str):
    whatsapp_client.enviar_texto(telefono, texto, **_config_whatsapp())


def enviar_botones(telefono: str, texto: str, botones: list[tuple[str, str]]):
    whatsapp_client.enviar_botones(telefono, texto, botones, **_config_whatsapp())


def enviar_lista(telefono: str, texto: str, boton: str, filas: list[tuple[str, str, str]]):
    whatsapp_client.enviar_lista(telefono, texto, boton, filas, **_config_whatsapp())


def enviar_imagen(telefono: str, png: bytes, pie_de_foto: str) -> bool:
    return whatsapp_client.enviar_imagen(
        telefono, png, pie_de_foto, **_config_whatsapp()
    )


def firma_whatsapp_valida(cuerpo_crudo: bytes, firma_recibida: str | None) -> bool:
    return _firma_whatsapp_valida(cuerpo_crudo, firma_recibida, WHATSAPP_APP_SECRET)


# COBRO PEY Y CODI
def pedir_cobro_codi(pedido: Pedido, bank_account_id: str | None):
    return pey_client.pedir_cobro_codi(
        pedido,
        bank_account_id,
        simulado=MODO_SIMULADO,
        api_key=PEY_API_KEY,
        url_cobro=PEY_URL_COBRO,
        vigencia_segundos=VIGENCIA_SEGUNDOS,
    )


# PEDIDOS Y PAGOS
def _generar_folio_y_ref(db, negocio_id: int) -> tuple[str, str]:
    return pedidos_service.generar_folio_y_ref(db, negocio_id)


def crear_orden_y_cobrar(
    negocio_id: int,
    telefono: str,
    lineas: list[dict],
    total: Decimal,
    carrito_token: str | None = None,
):
    return pedidos_service.crear_orden_y_cobrar(
        SessionLocal,
        negocio_id,
        telefono,
        lineas,
        total,
        vigencia_segundos=VIGENCIA_SEGUNDOS,
        simulado=MODO_SIMULADO,
        pedir_cobro_fn=lambda pedido, bank: pedir_cobro_codi(pedido, bank),
        generar_folio_fn=lambda db, nid: _generar_folio_y_ref(db, nid),
        carrito_token=carrito_token,
    )


def marcar_como_pagado(
    num_ref: str,
    monto_raw,
    transaction_id: str | None = None,
    evento_webhook_id: str | None = None,
    payload_raw: str | None = None,
    codi_qr_id: str | None = None,
):
    return pedidos_service.marcar_como_pagado(
        SessionLocal,
        num_ref,
        monto_raw,
        transaction_id=transaction_id,
        evento_webhook_id=evento_webhook_id,
        payload_raw=payload_raw,
        codi_qr_id=codi_qr_id,
        enviar_texto_fn=enviar_texto,
    )


def marcar_como_entregado(pedido_id: int, usuario_id: int, negocio_id: int | None = None):
    return pedidos_service.marcar_como_entregado(
        SessionLocal, pedido_id, usuario_id, negocio_id
    )


def marcar_como_listo(pedido_id: int, usuario_id: int, negocio_id: int | None = None):
    return pedidos_service.marcar_como_listo(
        SessionLocal,
        pedido_id,
        usuario_id,
        negocio_id,
        enviar_texto_fn=enviar_texto,
    )


def revisar_expiraciones():
    return pedidos_service.revisar_expiraciones(SessionLocal, enviar_texto)


def _serializar_pedido(db, pedido: Pedido) -> dict:
    return pedidos_service.serializar_pedido(db, pedido)


def avisar_cobro_al_cliente(pedido_dict: dict):
    return pedidos_service.avisar_cobro_al_cliente(
        pedido_dict,
        vigencia_segundos=VIGENCIA_SEGUNDOS,
        simulado=MODO_SIMULADO,
        enviar_texto_fn=enviar_texto,
        enviar_imagen_fn=enviar_imagen,
    )


# RUTAS FLASK
@app.route("/")
def inicio():
    return jsonify(
        app="Enlace-Perfecto",
        estado="funcionando",
    )


@app.route("/tutorial")
@app.route("/app")
def tutorial():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/panel")
def panel():
    return send_from_directory(app.static_folder, "panel.html")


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
    return webhook_service.es_claim_reciente(
        actualizado_en, ahora, WEBHOOK_CLAIM_TIMEOUT_SECONDS
    )


def _reclamar_evento_whatsapp(id_mensaje, tipo) -> bool:
    return webhook_service.reclamar_evento(
        SessionLocal,
        "whatsapp",
        id_mensaje,
        tipo,
        timeout_seconds=WEBHOOK_CLAIM_TIMEOUT_SECONDS,
    )


def _marcar_evento_whatsapp(id_mensaje, estado: str, error: Exception | None = None):
    return webhook_service.marcar_evento(
        SessionLocal, "whatsapp", id_mensaje, estado, error
    )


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


def _avisar_cobro_en_chat(pedido_dict: dict):
    avisar_cobro_al_cliente(pedido_dict)
    if MODO_SIMULADO:
        enviar_botones(
            pedido_dict["telefono"],
            "Toca el botón para simular el pago.",
            [(f"pagar:{pedido_dict['id']}", "Simular pago")],
        )


def _pagar_simulado(negocio_id: int, telefono: str, pedido_id: int) -> bool:
    """Paga un pedido propio sin Pey. Solo en modo simulado, prohibido en producción."""
    if not MODO_SIMULADO:
        return False
    with SessionLocal() as db:
        pedido = db.scalar(
            select(Pedido).where(
                Pedido.id == pedido_id,
                Pedido.negocio_id == negocio_id,
                Pedido.telefono_cliente == telefono,
                Pedido.estado == ESTADO_PENDIENTE,
                Pedido.expira_en > datetime.now(timezone.utc),
            )
        )
    if pedido is None:
        return False
    pagado, _ = marcar_como_pagado(
        pedido.num_ref, pedido.importe, transaction_id=f"demo-{pedido.id}"
    )
    return pagado


def _procesar_mensaje_whatsapp_interno(mensaje: dict, phone_number_id: str | None = None):
    return whatsapp_service.procesar_mensaje_interno(
        mensaje,
        phone_number_id=phone_number_id,
        session_factory=SessionLocal,
        obtener_negocio_fn=lambda db, pid: obtener_negocio_para_whatsapp(db, pid),
        armar_lineas_fn=lambda db, nid, items: armar_lineas_desde_bd(db, nid, items),
        guardar_carrito_fn=lambda nid, tel, lineas, total: _guardar_carrito_pendiente(nid, tel, lineas, total),
        leer_carrito_fn=lambda nid, tel, token: _leer_carrito(nid, tel, token),
        cancelar_carrito_fn=lambda nid, tel, token: _cancelar_carrito(nid, tel, token),
        revalidar_lineas_fn=lambda db, nid, lineas: _revalidar_lineas_carrito(db, nid, lineas),
        crear_orden_fn=lambda **kwargs: crear_orden_y_cobrar(**kwargs),
        avisar_cobro_fn=_avisar_cobro_en_chat,
        enviar_texto_fn=lambda tel, msg: enviar_texto(tel, msg),
        enviar_botones_fn=lambda tel, txt, bots: enviar_botones(tel, txt, bots),
        enviar_lista_fn=lambda tel, txt, boton, filas: enviar_lista(tel, txt, boton, filas),
        productos_menu_fn=lambda nid: carrito_service.productos_para_menu(SessionLocal, nid),
        producto_disponible_fn=lambda nid, pid: carrito_service.producto_disponible(
            SessionLocal, nid, pid
        ),
        sumar_al_carrito_fn=lambda nid, tel, pid, n: carrito_service.sumar_al_carrito(
            SessionLocal, nid, tel, pid, n, max_cantidad=MAX_CANTIDAD_POR_ITEM
        ),
        pagar_simulado_fn=_pagar_simulado,
        texto_resumen_fn=texto_resumen,
        max_items=MAX_ITEMS_POR_PEDIDO,
    )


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

    num_ref, monto, tx_id, evento_id, codi_qr_id = leer_datos_del_pago(evento, cabeceras)
    pagado, motivo = marcar_como_pagado(
        num_ref=num_ref,
        monto_raw=monto,
        transaction_id=tx_id,
        evento_webhook_id=evento_id,
        payload_raw=cuerpo_crudo.decode("utf-8", errors="replace"),
        codi_qr_id=codi_qr_id,
    )
    logger.info(
        "webhook_pey resultado=%s ref=%s",
        "PAGADO" if pagado else "RECHAZADO",
        _enmascarar_ref(num_ref),
    )
    return "OK", 200


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@app.route("/auth/register", methods=["POST"])
@_limite_login
def api_register_primer_usuario():
    """Bootstrap del primer inicio: solo si aún no existe ningún usuario."""
    datos = _cuerpo_opcional()
    email = str(datos.get("email") or "").strip().lower()
    password = datos.get("password")
    nombre_negocio = str(datos.get("negocio_nombre") or "").strip()

    if not EMAIL_RE.fullmatch(email):
        return jsonify(error="Escribe un correo válido"), 400
    if (
        not isinstance(password, str)
        or len(password) < 10
        or not any(c.isalpha() for c in password)
        or not any(c.isdigit() for c in password)
    ):
        return jsonify(
            error="La contraseña debe tener al menos 10 caracteres, con letras y números"
        ), 400
    if not (2 <= len(nombre_negocio) <= 150):
        return jsonify(error="Escribe el nombre de tu negocio"), 400

    try:
        usuario, negocio = crear_primer_usuario(
            SessionLocal,
            email=email,
            password=password,
            nombre_negocio=nombre_negocio,
        )
    except RegistroCerradoError:
        return jsonify(
            error="Ya existe una cuenta. El registro público está deshabilitado; inicia sesión."
        ), 409
    except NegocioDuplicadoError:
        return jsonify(error="Ya existe un negocio con ese nombre"), 409

    token = crear_token(usuario.id)
    if token is None:
        return jsonify(error="Autenticación no configurada"), 500
    return jsonify(
        token=token,
        usuario={"id": usuario.id, "email": usuario.email},
        negocio={"id": negocio.id, "nombre": negocio.nombre, "rol": "OWNER"},
    ), 201


@app.route("/auth/demo", methods=["GET"])
def api_acceso_demo():
    """Acceso de ejemplo para el panel. Nunca sale por un enlace público."""
    local = request.host.rsplit(":", 1)[0] in {"localhost", "127.0.0.1"}
    if not (local and MODO_SIMULADO and not ES_PRODUCCION and DEMO_EMAIL and DEMO_PASSWORD):
        return "", 204
    return jsonify(email=DEMO_EMAIL, password=DEMO_PASSWORD), 200


@app.route("/auth/login", methods=["POST"])
@_limite_login
def api_login():
    datos = _cuerpo_opcional()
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


@app.route("/api/me", methods=["GET"])
@requiere_auth
def api_me():
    with SessionLocal() as db:
        usuario = db.get(Usuario, g.usuario_id)
        if usuario is None:
            return jsonify(error="Sesión inválida"), 401
        negocios = []
        if g.negocio_ids:
            filas = db.scalars(
                select(Negocio)
                .where(Negocio.id.in_(list(g.negocio_ids)))
                .order_by(Negocio.nombre)
            ).all()
            negocios = [
                {"id": n.id, "nombre": n.nombre, "rol": g.negocio_ids.get(n.id)}
                for n in filas
            ]
        return jsonify(
            usuario={"id": usuario.id, "email": usuario.email, "nombre": usuario.nombre},
            negocios=negocios,
        ), 200


@app.route("/api/orders", methods=["POST"])
@requiere_auth
@_limite_ordenes
def api_crear_orden():
    datos = _cuerpo_opcional()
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

    if total > pedidos_service.MAX_TOTAL:
        return jsonify(error="El total del pedido es demasiado grande"), 400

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

    condiciones = [Pedido.negocio_id.in_(negocio_ids)]
    if request.args.get("abiertos") == "1":
        condiciones.append(
            Pedido.estado.in_([ESTADO_PENDIENTE, ESTADO_PAGADO, ESTADO_LISTO])
        )

    with SessionLocal() as db:
        stmt = (
            select(Pedido)
            .where(*condiciones)
            .order_by(Pedido.id.desc())
            .limit(limite)
            .offset(desplazamiento)
        )
        pedidos_bd = db.scalars(stmt).all()
        lista = [_serializar_pedido(db, p) for p in pedidos_bd]

    return jsonify(lista)


@app.route("/api/negocios/<int:negocio_id>/pagos-en-revision", methods=["GET"])
@requiere_auth
def api_pagos_en_revision(negocio_id: int):
    if negocio_id not in g.negocio_ids:
        return jsonify(error="Sin acceso a este negocio"), 403
    with SessionLocal() as db:
        return jsonify(pedidos_service.listar_pagos_en_revision(db, negocio_id)), 200


@app.route("/api/negocios/<int:negocio_id>/resumen", methods=["GET"])
@requiere_auth
def api_resumen(negocio_id: int):
    if negocio_id not in g.negocio_ids:
        return jsonify(error="Sin acceso a este negocio"), 403
    # El navegador manda el inicio de su día: el servidor no conoce su zona horaria.
    try:
        desde, *dias = [
            datetime.fromisoformat(fecha)
            for fecha in (request.args.get("desde", ""), *request.args.getlist("dia"))
        ]
    except ValueError:
        desde, dias = None, []
    if desde is None or any(fecha.tzinfo is None for fecha in (desde, *dias)):
        return jsonify(error="desde y dia deben ser fechas ISO con zona horaria"), 400
    if len(dias) > 7 or dias != sorted(dias):
        return jsonify(error="dia acepta hasta 7 fechas en orden"), 400
    with SessionLocal() as db:
        resumen = pedidos_service.resumen_de_cobros(db, negocio_id, desde, dias)
    return jsonify(**resumen, simulado=MODO_SIMULADO), 200


@app.errorhandler(negocio_service.DatoInvalido)
def _dato_invalido(error):
    return jsonify(error=str(error)), 400


@app.errorhandler(negocio_service.Conflicto)
def _conflicto(error):
    return jsonify(error=str(error)), 409


def _solo_owner(negocio_id: int):
    if g.negocio_ids.get(negocio_id) != "OWNER":
        return jsonify(error="Solo el dueño puede configurar este negocio"), 403
    return None


def _cuerpo_objeto() -> dict:
    datos = request.get_json(silent=True)
    if not isinstance(datos, dict):
        raise negocio_service.DatoInvalido("Se esperaba un objeto JSON")
    return datos


@app.route("/api/negocios/<int:negocio_id>/configuracion", methods=["GET", "PUT"])
@requiere_auth
def api_configuracion(negocio_id: int):
    error = _solo_owner(negocio_id)
    if error is not None:
        return error
    if request.method == "PUT":
        return jsonify(
            negocio_service.guardar_conexiones(SessionLocal, negocio_id, _cuerpo_objeto())
        ), 200
    with SessionLocal() as db:
        return jsonify(negocio_service.leer_configuracion(db, negocio_id)), 200


@app.route("/api/negocios/<int:negocio_id>/productos", methods=["POST"])
@requiere_auth
def api_crear_producto(negocio_id: int):
    error = _solo_owner(negocio_id)
    if error is not None:
        return error
    return jsonify(
        negocio_service.guardar_producto(SessionLocal, negocio_id, _cuerpo_objeto())
    ), 201


@app.route("/api/negocios/<int:negocio_id>/productos/<int(max=2147483647):producto_id>", methods=["PUT"])
@requiere_auth
def api_editar_producto(negocio_id: int, producto_id: int):
    error = _solo_owner(negocio_id)
    if error is not None:
        return error
    producto = negocio_service.guardar_producto(
        SessionLocal, negocio_id, _cuerpo_objeto(), producto_id
    )
    if producto is None:
        return jsonify(error="Producto no encontrado"), 404
    return jsonify(producto), 200


@app.route("/api/pedidos/<int(max=2147483647):pedido_id>", methods=["GET"])
@requiere_auth
def api_detalle_pedido(pedido_id: int):
    with SessionLocal() as db:
        pedido = db.get(Pedido, pedido_id)
        if pedido is None or pedido.negocio_id not in g.negocio_ids:
            return jsonify(error="Pedido no encontrado"), 404
        return jsonify(pedidos_service.detalle_de_pedido(db, pedido)), 200


@app.route("/api/pedidos/<int(max=2147483647):pedido_id>/qr", methods=["GET"])
@requiere_auth
def api_qr_pedido(pedido_id: int):
    with SessionLocal() as db:
        pedido = db.get(Pedido, pedido_id)
        if (
            pedido is None
            or pedido.negocio_id not in g.negocio_ids
            or pedido.qr_imagen is None
        ):
            return jsonify(error="QR no encontrado"), 404
        # Pey permite pagar un QR varias veces: no mostrarlo si ya no toca cobrar.
        vencido = pedido.expira_en and pedido.expira_en <= datetime.now(timezone.utc)
        if pedido.estado != ESTADO_PENDIENTE or vencido:
            return jsonify(error="Este pedido ya no está pendiente de pago"), 409
        return jsonify(imagen=pedido.qr_imagen), 200


def _negocio_id_desde_body(datos: dict):
    """Valida el negocio opcional del cuerpo contra las membresías del token."""
    crudo = datos.get("negocio_id")
    if crudo is None:
        return None, None
    negocio_id = _parse_id(crudo)
    if negocio_id is None:
        return None, (jsonify(error="negocio_id inválido"), 400)
    if negocio_id not in g.negocio_ids:
        return None, (jsonify(error="Sin acceso a este negocio"), 403)
    return negocio_id, None


@app.route("/api/pedidos/<int(max=2147483647):pedido_id>/entregar", methods=["POST"])
@requiere_auth
def api_entregar_pedido(pedido_id: int):
    datos = _cuerpo_opcional()
    # La identidad viene del token; cualquier usuario_id del cuerpo se ignora.
    negocio_id, error = _negocio_id_desde_body(datos)
    if error is not None:
        return error

    ok, motivo, pedido_dict = marcar_como_entregado(
        pedido_id=pedido_id,
        usuario_id=g.usuario_id,
        negocio_id=negocio_id,
    )
    if not ok:
        return jsonify(error=motivo), 400
    return jsonify(pedido=pedido_dict), 200


@app.route("/api/pedidos/<int(max=2147483647):pedido_id>/listo", methods=["POST"])
@requiere_auth
def api_marcar_listo_pedido(pedido_id: int):
    datos = _cuerpo_opcional()
    negocio_id, error = _negocio_id_desde_body(datos)
    if error is not None:
        return error

    ok, motivo, pedido_dict = marcar_como_listo(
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