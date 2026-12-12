"""Servicios de dominio de pedidos sin dependencias de Flask/rutas.

Reciben la sesión o la factoría de sesiones y los límites/comunicaciones
de forma explícita; `backend.py` conserva wrappers con las firmas
históricas para no romper a los consumidores actuales.
"""

import secrets
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select

from models import (
    CuentaCobro,
    Membresia,
    Negocio,
    Pedido,
    PedidoEvento,
    PedidoItem,
    Producto,
)

ESTADO_PENDIENTE = "PENDIENTE"
ESTADO_PAGADO = "PAGADO"
ESTADO_LISTO = "LISTO"
ESTADO_ENTREGADO = "ENTREGADO"
ESTADO_EXPIRADA = "EXPIRADA"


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

    # Referencia numérica pero impredecible (12 dígitos); la unicidad final
    # la impone la BD y los choques se reintentan al insertar el pedido.
    num_ref = ""
    for _ in range(20):
        num_ref = str(100_000_000_000 + secrets.randbelow(900_000_000_000))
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


def serializar_pedido(db, pedido: Pedido, qr_url: str | None = None) -> dict:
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


def avisar_cobro_al_cliente(
    pedido_dict: dict,
    *,
    vigencia_segundos: int,
    enviar_texto_fn,
    enviar_imagen_fn,
):
    minutos = max(1, vigencia_segundos // 60)
    mensaje = (
        f"Pedido *{pedido_dict['folio']}* creado.\n"
        f"Total: ${pedido_dict['total']:.2f} MXN.\n"
        f"Tienes {minutos} minutos para pagar con CoDi desde tu app bancaria."
    )
    if pedido_dict.get("qr_url"):
        enviar_imagen_fn(pedido_dict["telefono"], pedido_dict["qr_url"], mensaje)
    else:
        enviar_texto_fn(pedido_dict["telefono"], mensaje + "\nRevisa la notificación CoDi en tu banca móvil.")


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
