"""Servicios de dominio de pedidos sin dependencias de Flask/rutas.

Reciben la sesión o la factoría de sesiones y los límites/comunicaciones
de forma explícita; `backend.py` conserva wrappers con las firmas
históricas para no romper a los consumidores actuales.
"""

import base64
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from ..logging_config import enmascarar_ref
from ..utilidades import imagen_del_qr, serializar_respuesta_pey
from .carrito import hash_token_carrito
from ..models import (
    CarritoPendiente,
    CuentaCobro,
    Membresia,
    Negocio,
    PagoEnRevision,
    Pedido,
    PedidoEvento,
    PedidoItem,
    Producto,
    Transaccion,
    WebhookEvento,
)

logger = logging.getLogger(__name__)

ESTADO_PENDIENTE = "PENDIENTE"
ESTADO_PAGADO = "PAGADO"
ESTADO_LISTO = "LISTO"
ESTADO_ENTREGADO = "ENTREGADO"
ESTADO_EXPIRADA = "EXPIRADA"
ESTADO_CANCELADA = "CANCELADA"

# Capacidad de las columnas de importe, Numeric(10, 2).
MAX_TOTAL = Decimal("99999999.99")

CARRITO_USADO = "El carrito ya se confirmó o se reemplazó"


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


def armar_lineas_desde_bd(
    db,
    negocio_id: int,
    items: list[dict],
    *,
    max_items: int,
    max_cantidad: int,
):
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

    for item in items[:max_items]:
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
        if producto is None or not (1 <= cantidad <= max_cantidad):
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


def generar_folio_y_ref(db, negocio_id: int) -> tuple[str, str]:
    conteo = (
        db.scalar(
            select(func.count()).select_from(Pedido).where(Pedido.negocio_id == negocio_id)
        )
        or 0
    ) + 1
    folio = f"EP-{negocio_id}-{conteo:04d}"

    # Pey acepta hasta 7 dígitos. Referencia impredecible; la unicidad final
    # la impone la BD y los choques se reintentan al insertar el pedido.
    num_ref = ""
    for _ in range(20):
        num_ref = str(1_000_000 + secrets.randbelow(9_000_000))
        if db.scalar(select(Pedido.id).where(Pedido.num_ref == num_ref)) is None:
            break

    return folio, num_ref


def revisar_expiraciones(session_factory, enviar_texto_fn):
    expirados = []
    ahora = datetime.now(timezone.utc)
    with session_factory() as db:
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
        enviar_texto_fn(telefono, f"⌛ El cobro del pedido {folio} expiró. Si aún lo quieres, envía tu pedido de nuevo.")


def serializar_pedido(db, pedido: Pedido) -> dict:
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
        "tiene_qr": pedido.tiene_qr,
        "creado": pedido.creado_en.isoformat() if pedido.creado_en else None,
        "pagado": pedido.pagado_en.isoformat() if pedido.pagado_en else None,
        "segundos_restantes": restantes,
    }


def avisar_cobro_al_cliente(
    pedido_dict: dict,
    *,
    vigencia_segundos: int,
    simulado: bool,
    enviar_texto_fn,
    enviar_imagen_fn,
):
    minutos = max(1, vigencia_segundos // 60)
    mensaje = (
        f"Pedido *{pedido_dict['folio']}* creado.\n"
        f"Total: ${pedido_dict['total']:.2f} MXN.\n"
        + (
            f"Es una demostración: este QR no cobra dinero y vence en {minutos} minutos."
            if simulado
            else f"Tienes {minutos} minutos para pagar con CoDi desde tu app bancaria."
        )
    )
    imagen = pedido_dict.get("qr_imagen")
    if imagen and enviar_imagen_fn(
        pedido_dict["telefono"], base64.b64decode(imagen), mensaje
    ):
        return
    enviar_texto_fn(
        pedido_dict["telefono"],
        mensaje + "\nNo pudimos enviarte la imagen del QR. Pide al negocio que te la muestre.",
    )


def marcar_como_entregado(
    session_factory, pedido_id: int, usuario_id: int, negocio_id: int | None = None
):
    """Marca entregado verificando pertenencia al negocio y membresía activa (OWNER o WORKER)."""
    with session_factory() as db:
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
        return True, "ok", serializar_pedido(db, pedido)


def marcar_como_listo(
    session_factory,
    pedido_id: int,
    usuario_id: int,
    negocio_id: int | None = None,
    *,
    enviar_texto_fn=None,
):
    """Pasa PAGADO -> LISTO verificando membresía activa en ese negocio."""
    with session_factory() as db:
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

        if pedido.estado != ESTADO_PAGADO:
            return False, f"Solo un pedido PAGADO puede marcarse listo (está {pedido.estado})", None

        anterior = pedido.estado
        pedido.estado = ESTADO_LISTO
        registrar_evento_pedido(
            db,
            pedido=pedido,
            estado_anterior=anterior,
            estado_nuevo=ESTADO_LISTO,
            usuario_id=usuario_id,
            membresia_id=membresia.id,
            detalle=f"Listo para entrega por usuario #{usuario_id} ({membresia.rol})",
        )
        db.commit()
        db.refresh(pedido)
        pedido_dict = serializar_pedido(db, pedido)
        telefono = pedido.telefono_cliente
        folio = pedido.folio

    if enviar_texto_fn is not None:
        enviar_texto_fn(
            telefono,
            f"✅ Tu pedido {folio} está listo. ¡Gracias por tu compra!",
        )
    return True, "ok", pedido_dict


def _leer_monto(monto_raw) -> Decimal | None:
    try:
        monto = Decimal(str(monto_raw)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return None
    # El límite es la capacidad de la columna pagos_en_revision.monto.
    return monto if monto.is_finite() and abs(monto) < 10**10 else None


def _mismo_aviso(evento_id: str | None, transaction_id: str | None):
    """Condición SQL: el registro en revisión corresponde a este mismo aviso."""
    return or_(
        and_(PagoEnRevision.evento_id.is_not(None), PagoEnRevision.evento_id == evento_id),
        and_(
            PagoEnRevision.transaction_id.is_not(None),
            PagoEnRevision.transaction_id == transaction_id,
        ),
    )


def _guardar_en_revision(
    db, *, pedido: Pedido | None, num_ref, monto, transaction_id, evento_id, motivo
) -> bool:
    """Conserva un pago que no cuadra. False si ese aviso ya estaba guardado."""
    if pedido is None and transaction_id:
        # Sin pedido no hay fila que bloquear: serializar por transacción.
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(transaction_id, 0))))
    if db.scalar(select(PagoEnRevision.id).where(_mismo_aviso(evento_id, transaction_id))):
        return False
    try:
        with db.begin_nested():
            db.add(
                PagoEnRevision(
                    negocio_id=pedido.negocio_id if pedido else None,
                    pedido_id=pedido.id if pedido else None,
                    num_ref=num_ref,
                    monto=monto,
                    transaction_id=transaction_id,
                    evento_id=evento_id,
                    motivo=motivo,
                )
            )
    except IntegrityError:
        return False
    return True


def resumen_de_cobros(
    db, negocio_id: int, desde: datetime, dias: list[datetime] | None = None
) -> dict:
    """Pagos confirmados a partir de `desde` y cobros todavía vigentes.

    `dias` son los inicios de cada día, en orden: cada uno llega hasta el siguiente.
    """
    pagado = Pedido.pagado_en >= desde
    pendiente = and_(
        Pedido.estado == ESTADO_PENDIENTE, Pedido.expira_en > datetime.now(timezone.utc)
    )
    cobrado, pagos, por_cobrar, pendientes = db.execute(
        select(
            func.coalesce(func.sum(Pedido.importe).filter(pagado), 0),
            func.count().filter(pagado),
            func.coalesce(func.sum(Pedido.importe).filter(pendiente), 0),
            func.count().filter(pendiente),
        ).where(Pedido.negocio_id == negocio_id)
    ).one()
    return {
        "cobrado": float(cobrado),
        "pagos": pagos,
        "por_cobrar": float(por_cobrar),
        "pendientes": pendientes,
        "por_dia": _cobrado_por_dia(db, negocio_id, dias) if dias else [],
    }


def _cobrado_por_dia(db, negocio_id: int, dias: list[datetime]) -> list[dict]:
    columnas = []
    for i, inicio in enumerate(dias):
        del_dia = Pedido.pagado_en >= inicio
        if i + 1 < len(dias):
            del_dia = and_(del_dia, Pedido.pagado_en < dias[i + 1])
        columnas += [
            func.coalesce(func.sum(Pedido.importe).filter(del_dia), 0),
            func.count().filter(del_dia),
        ]
    fila = db.execute(
        select(*columnas).where(
            Pedido.negocio_id == negocio_id, Pedido.pagado_en >= dias[0]
        )
    ).one()
    return [
        {"cobrado": float(fila[i]), "pagos": fila[i + 1]} for i in range(0, len(fila), 2)
    ]


def detalle_de_pedido(db, pedido: Pedido) -> dict:
    """Lo que se pidió y la hora de cada cambio de estado."""
    lineas = db.execute(
        select(Producto.nombre, PedidoItem.cantidad, PedidoItem.precio_unitario)
        .join(Producto, Producto.id == PedidoItem.producto_id)
        .where(PedidoItem.pedido_id == pedido.id)
        .order_by(PedidoItem.id)
    )
    # Un evento sin cambio de estado es una nota interna.
    pasos = db.execute(
        select(PedidoEvento.estado_nuevo, PedidoEvento.creado_en)
        .where(
            PedidoEvento.pedido_id == pedido.id,
            PedidoEvento.estado_anterior.is_distinct_from(PedidoEvento.estado_nuevo),
        )
        .order_by(PedidoEvento.id)
    )
    return {
        "lineas": [
            {"nombre": nombre, "cantidad": cantidad, "subtotal": float(precio * cantidad)}
            for nombre, cantidad, precio in lineas
        ],
        "pasos": [{"estado": estado, "fecha": fecha.isoformat()} for estado, fecha in pasos],
    }


def listar_pagos_en_revision(db, negocio_id: int) -> list[dict]:
    filas = db.execute(
        select(PagoEnRevision, Pedido)
        .join(Pedido, Pedido.id == PagoEnRevision.pedido_id)
        .where(PagoEnRevision.negocio_id == negocio_id)
        .order_by(PagoEnRevision.id.desc())
        .limit(100)
    ).all()
    return [
        {
            "id": pago.id,
            "folio": pedido.folio,
            "monto_esperado": float(pedido.importe),
            "monto_recibido": float(pago.monto) if pago.monto is not None else None,
            "motivo": pago.motivo,
            "recibido": pago.recibido_en.isoformat(),
        }
        for pago, pedido in filas
    ]


def marcar_como_pagado(
    session_factory,
    num_ref: str,
    monto_raw,
    transaction_id: str | None = None,
    evento_webhook_id: str | None = None,
    payload_raw: str | None = None,
    codi_qr_id: str | None = None,
    *,
    enviar_texto_fn,
):
    """Aplica un pago con firma ya validada; si no cuadra, lo deja en revisión."""
    monto_pagado = _leer_monto(monto_raw)
    # Límites de las columnas: un texto más largo no debe impedir guardar el pago.
    num_ref = num_ref[:100]
    transaction_id = transaction_id and transaction_id[:120]
    evento_webhook_id = evento_webhook_id and evento_webhook_id[:160]

    with session_factory() as db:
        # Bloquear el pedido antes de buscar duplicados: dos avisos
        # simultáneos del mismo pago se procesan uno después del otro.
        pedido = None
        if codi_qr_id:
            pedido = db.scalar(
                select(Pedido).where(Pedido.codi_qr_id == codi_qr_id).with_for_update()
            )
        if pedido is None:
            pedido = db.scalar(
                select(Pedido).where(Pedido.num_ref == num_ref).with_for_update()
            )

        if evento_webhook_id and db.scalar(
            select(WebhookEvento.id).where(
                WebhookEvento.proveedor == "pey",
                WebhookEvento.evento_id == evento_webhook_id,
            )
        ):
            return False, "evento de webhook repetido (ignorado)"
        if transaction_id and db.scalar(
            select(Transaccion.id).where(Transaccion.transaction_id == transaction_id)
        ):
            return False, "transacción ya registrada previamente"

        ahora = datetime.now(timezone.utc)
        motivo = None
        if pedido is None:
            motivo = "no existe un pedido con esa referencia"
        elif codi_qr_id and pedido.codi_qr_id and pedido.codi_qr_id != codi_qr_id:
            motivo = "el QR pagado no corresponde al pedido"
        elif pedido.estado != ESTADO_PENDIENTE:
            motivo = f"el pedido ya estaba {pedido.estado}"
        elif pedido.expira_en and ahora > pedido.expira_en:
            motivo = "el pago llegó después de la vigencia"
            registrar_evento_pedido(
                db,
                pedido=pedido,
                estado_anterior=pedido.estado,
                estado_nuevo=ESTADO_EXPIRADA,
                detalle="Pago recibido fuera de vigencia",
            )
            pedido.estado = ESTADO_EXPIRADA
        elif monto_pagado is None:
            motivo = "el monto del aviso no es válido"
        elif monto_pagado != pedido.importe:
            motivo = f"monto distinto (pagó {monto_pagado}, pedido {pedido.importe})"

        if motivo is not None:
            es_nuevo = _guardar_en_revision(
                db,
                pedido=pedido,
                num_ref=num_ref,
                monto=monto_pagado,
                transaction_id=transaction_id,
                evento_id=evento_webhook_id,
                motivo=motivo,
            )
            db.commit()
            if es_nuevo and pedido is None:
                logger.error("pago_sin_pedido ref=%s", enmascarar_ref(num_ref))
            elif es_nuevo:
                enviar_texto_fn(
                    pedido.telefono_cliente,
                    "Recibimos tu pago y el negocio lo está revisando.",
                )
            return False, motivo

        if evento_webhook_id:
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

        tx_id_final = transaction_id or f"ref-{num_ref}-{int(ahora.timestamp())}"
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
        # Un intento anterior de este mismo aviso pudo quedar en revisión.
        db.execute(
            delete(PagoEnRevision).where(_mismo_aviso(evento_webhook_id, transaction_id))
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return False, "evento repetido por concurrencia"

        telefono = pedido.telefono_cliente
        folio = pedido.folio

    enviar_texto_fn(telefono, f"✅ Pago recibido. Tu pedido {folio} ya está confirmado.")
    return True, "ok"


def crear_orden_y_cobrar(
    session_factory,
    negocio_id: int,
    telefono: str,
    lineas: list[dict],
    total: Decimal,
    *,
    vigencia_segundos: int,
    simulado: bool,
    pedir_cobro_fn,
    generar_folio_fn=None,
    carrito_token: str | None = None,
):
    ahora = datetime.now(timezone.utc)
    expira = ahora + timedelta(seconds=vigencia_segundos)
    generar_folio_fn = generar_folio_fn or generar_folio_y_ref

    with session_factory() as db:
        negocio = db.get(Negocio, negocio_id)
        if negocio is None or not negocio.activo:
            return None, None, "Negocio no encontrado o inactivo"

        # Usar únicamente la cuenta activa del propio negocio. Nunca una
        # cuenta global: un cobro al negocio equivocado es pérdida directa.
        cuenta = obtener_cuenta_cobro_negocio(db, negocio.id)
        if cuenta is None and not simulado:
            return None, None, "Negocio sin cuenta de cobro activa configurada"
        bank_account_id = cuenta.bank_account_id if cuenta else None

        # El folio se deriva de un conteo: dos creaciones concurrentes pueden
        # proponer el mismo. La unicidad la impone la BD; reintentamos con
        # folio/referencia nuevos antes de responder un error.
        pedido = None
        for intento in range(3):
            try:
                if carrito_token is not None and not db.execute(
                    delete(CarritoPendiente).where(
                        CarritoPendiente.negocio_id == negocio.id,
                        CarritoPendiente.telefono_cliente == telefono,
                        CarritoPendiente.token_hash == hash_token_carrito(carrito_token),
                    )
                ).rowcount:
                    return None, None, CARRITO_USADO
                folio, num_ref = generar_folio_fn(db, negocio.id)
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

        respuesta_pey = pedir_cobro_fn(pedido, bank_account_id)
        imagen = None
        if isinstance(respuesta_pey, dict):
            imagen = imagen_del_qr(respuesta_pey)
            codi_qr_id = str(respuesta_pey.get("id") or "")
            # Si no cabe en la columna, el aviso se liga por num_ref.
            pedido.codi_qr_id = codi_qr_id if 0 < len(codi_qr_id) <= 64 else None
        sin_qr = imagen is None and not (
            isinstance(respuesta_pey, dict)
            and (respuesta_pey.get("simulado") or respuesta_pey.get("error_transitorio"))
        )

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
                serializar_pedido(db, pedido),
                respuesta_pey,
                "Cobro en revisión: no se pudo confirmar la creación del QR",
            )

        # Sin imagen nadie puede ver ni pagar el QR: se cancela igual que un error.
        if sin_qr:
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

        pedido.qr_imagen = imagen
        pedido.pey_respuesta_json = serializar_respuesta_pey(
            {k: v for k, v in respuesta_pey.items() if k != "qrImage"}
        )
        db.commit()
        db.refresh(pedido)
        return {**serializar_pedido(db, pedido), "qr_imagen": imagen}, respuesta_pey, "ok"
