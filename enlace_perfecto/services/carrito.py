"""Persistencia y revalidación del carrito pendiente de WhatsApp.

Las funciones reciben la factoría de sesiones de forma explícita;
`backend.py` conserva wrappers con las firmas históricas.
"""

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from ..models import CarritoPendiente, Producto

# shortcut: una lista de WhatsApp admite 10 filas, paginar si un negocio vende más.
# También es lo máximo que se elige de una vez; para pedir más se agrega otra vez.
MAX_FILAS_MENU = 10


def hash_token_carrito(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def guardar_carrito_pendiente(
    session_factory,
    negocio_id: int,
    telefono: str,
    lineas: list[dict],
    total: Decimal,
    *,
    ttl_seconds: int,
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
    expira_en = ahora + timedelta(seconds=ttl_seconds)
    token_hash = hash_token_carrito(token)

    with session_factory() as db:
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


def leer_lineas_carrito(lineas_json: str) -> list[dict] | None:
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


def revalidar_lineas_carrito(db, negocio_id: int, lineas: list[dict], *, max_cantidad: int):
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
            or not (1 <= int(linea["cantidad"]) <= max_cantidad)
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


def productos_para_menu(session_factory, negocio_id: int) -> list[tuple[int, str, Decimal]]:
    with session_factory() as db:
        productos = db.scalars(
            select(Producto)
            .where(Producto.negocio_id == negocio_id, Producto.activo.is_(True))
            .order_by(Producto.nombre)
            .limit(MAX_FILAS_MENU)
        ).all()
        return [(p.id, p.nombre, p.precio) for p in productos]


def producto_disponible(session_factory, negocio_id: int, producto_id: int) -> Producto | None:
    with session_factory() as db:
        return db.scalar(
            select(Producto).where(
                Producto.id == producto_id,
                Producto.negocio_id == negocio_id,
                Producto.activo.is_(True),
            )
        )


def sumar_al_carrito(
    session_factory,
    negocio_id: int,
    telefono: str,
    producto_id: int,
    cantidad: int,
    *,
    max_cantidad: int,
):
    """Líneas y total del carrito vigente más `cantidad` del producto, sin guardarlo.

    Usa los precios actuales. Devuelve None si el producto no está disponible.
    """
    cantidades: dict[int, int] = {}
    with session_factory() as db:
        carrito = _obtener_carrito(db, negocio_id, telefono)
        if carrito is not None and carrito.expira_en > datetime.now(timezone.utc):
            for linea in leer_lineas_carrito(carrito.lineas_json) or []:
                cantidades[linea["producto_id"]] = linea["cantidad"]
        cantidades[producto_id] = min(cantidades.get(producto_id, 0) + cantidad, max_cantidad)
        productos = {
            p.id: p
            for p in db.scalars(
                select(Producto).where(
                    Producto.id.in_(cantidades),
                    Producto.negocio_id == negocio_id,
                    Producto.activo.is_(True),
                )
            )
        }
    if producto_id not in productos:
        return None
    lineas = [
        {
            "producto_id": p.id,
            "sku": p.sku,
            "nombre": p.nombre,
            "cantidad": cantidad,
            "precio_unitario": p.precio,
            "subtotal": p.precio * cantidad,
        }
        for id_, cantidad in cantidades.items()
        if (p := productos.get(id_)) is not None
    ]
    return lineas, sum((l["subtotal"] for l in lineas), Decimal("0.00"))


def _obtener_carrito(db, negocio_id: int, telefono: str):
    return db.scalar(
        select(CarritoPendiente).where(
            CarritoPendiente.negocio_id == negocio_id,
            CarritoPendiente.telefono_cliente == telefono,
        ).with_for_update()
    )


def _token_valido(token: str, token_hash: str) -> bool:
    return bool(token) and hmac.compare_digest(
        hash_token_carrito(token), token_hash
    )


def leer_carrito(session_factory, negocio_id: int, telefono: str, token: str):
    """Devuelve (estado, lineas, total) sin consumir el carrito.

    Se borra en la misma transacción que crea el pedido: si algo falla
    antes, el reintento de Meta todavía lo encuentra.
    """
    with session_factory() as db:
        carrito = _obtener_carrito(db, negocio_id, telefono)
        if carrito is None:
            return "no_encontrado", None, None
        if not _token_valido(token, carrito.token_hash):
            return "token_invalido", None, None
        if carrito.expira_en <= datetime.now(timezone.utc):
            db.delete(carrito)
            db.commit()
            return "expirado", None, None
        lineas = leer_lineas_carrito(carrito.lineas_json)
        total = carrito.total
        if lineas is None:
            return "no_encontrado", None, None
        return "ok", lineas, Decimal(str(total))


def cancelar_carrito(session_factory, negocio_id: int, telefono: str, token: str) -> str:
    with session_factory() as db:
        carrito = _obtener_carrito(db, negocio_id, telefono)
        if carrito is None:
            return "no_encontrado"
        if not _token_valido(token, carrito.token_hash):
            return "token_invalido"
        expirado = carrito.expira_en <= datetime.now(timezone.utc)
        db.delete(carrito)
        db.commit()
        return "expirado" if expirado else "ok"
