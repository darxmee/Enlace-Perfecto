"""Configuración del negocio: productos y conexiones con WhatsApp y Pey."""

import re
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..models import CuentaCobro, Negocio, Producto

PRECIO_RE = re.compile(r"[0-9]{1,5}(\.[0-9]{1,2})?")
CONEXION_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


class DatoInvalido(Exception):
    """El dato recibido no es válido; el mensaje es para el usuario."""


class Conflicto(Exception):
    """El dato choca con uno existente; el mensaje es para el usuario."""


def _texto(valor, campo: str, maximo: int) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str) or len(valor.strip()) > maximo or "\x00" in valor:
        raise DatoInvalido(f"{campo}: escribe un texto de hasta {maximo} caracteres")
    try:
        valor.encode()
    except UnicodeEncodeError as error:
        raise DatoInvalido(f"{campo}: contiene caracteres no válidos") from error
    return valor.strip() or None


def _conexion(datos: dict, campo: str, etiqueta: str) -> str | None:
    if campo not in datos:
        raise DatoInvalido(f"Falta {etiqueta}")
    valor = _texto(datos[campo], etiqueta, 64)
    if valor is not None and not CONEXION_RE.fullmatch(valor):
        raise DatoInvalido(f"{etiqueta}: usa solo letras, números, guion y guion bajo")
    return valor


def _serializar_producto(producto: Producto) -> dict:
    return {
        "id": producto.id,
        "nombre": producto.nombre,
        "sku": producto.sku,
        "precio": f"{producto.precio:.2f}",
        "activo": producto.activo,
    }


def _cuenta(db, negocio_id: int) -> CuentaCobro | None:
    return db.scalar(select(CuentaCobro).where(CuentaCobro.negocio_id == negocio_id))


def leer_configuracion(db, negocio_id: int) -> dict:
    productos = db.scalars(
        select(Producto).where(Producto.negocio_id == negocio_id).order_by(Producto.nombre)
    ).all()
    cuenta = _cuenta(db, negocio_id)
    return {
        "productos": [_serializar_producto(p) for p in productos],
        "whatsapp_phone_number_id": db.get(Negocio, negocio_id).whatsapp_phone_number_id,
        "bank_account_id": cuenta.bank_account_id if cuenta else None,
    }


def guardar_conexiones(session_factory, negocio_id: int, datos: dict) -> dict:
    telefono_id = _conexion(datos, "whatsapp_phone_number_id", "ID del número de WhatsApp")
    bank_account_id = _conexion(datos, "bank_account_id", "ID de la cuenta Pey")
    with session_factory() as db:
        cuenta = _cuenta(db, negocio_id)
        db.get(Negocio, negocio_id).whatsapp_phone_number_id = telefono_id
        if bank_account_id is None:
            if cuenta is not None:
                raise DatoInvalido("La cuenta Pey se puede cambiar, pero no dejar vacía")
        elif cuenta is None:
            db.add(CuentaCobro(
                negocio_id=negocio_id, bank_account_id=bank_account_id, estado="ACTIVE"
            ))
        else:
            cuenta.bank_account_id = bank_account_id
            cuenta.estado = "ACTIVE"
        try:
            db.commit()
        except IntegrityError as error:
            raise Conflicto("Otro negocio ya usa ese número o esa cuenta") from error
        return leer_configuracion(db, negocio_id)


def _validar_producto(datos: dict) -> dict:
    nombre = _texto(datos.get("nombre"), "Nombre", 150)
    if nombre is None:
        raise DatoInvalido("Escribe el nombre del producto")
    precio = datos.get("precio")
    if (
        not isinstance(precio, str)
        or not PRECIO_RE.fullmatch(precio)
        or Decimal(precio) == 0
    ):
        raise DatoInvalido("El precio debe ir de 0.01 a 99999.99, con hasta dos decimales")
    activo = datos.get("activo", True)
    if not isinstance(activo, bool):
        raise DatoInvalido("activo debe ser verdadero o falso")
    return {
        "nombre": nombre,
        "sku": _texto(datos.get("sku"), "SKU", 64),
        "precio": Decimal(precio),
        "activo": activo,
    }


def guardar_producto(
    session_factory, negocio_id: int, datos: dict, producto_id: int | None = None
) -> dict | None:
    """Crea un producto o edita los campos recibidos.

    None si `producto_id` no es de este negocio.
    """
    with session_factory() as db:
        # Bloquear el negocio: dos altas a la vez no deben repetir el nombre.
        db.scalar(select(Negocio.id).where(Negocio.id == negocio_id).with_for_update())
        productos = db.scalars(select(Producto).where(Producto.negocio_id == negocio_id)).all()
        if producto_id is None:
            producto = Producto(negocio_id=negocio_id)
        else:
            producto = next((p for p in productos if p.id == producto_id), None)
            if producto is None:
                return None
            datos = {**_serializar_producto(producto), **datos}
        campos = _validar_producto(datos)

        # Los pedidos buscan el nombre sin distinguir mayúsculas: dos nombres
        # así de parecidos cobrarían el precio equivocado.
        nombre = campos["nombre"].lower()
        if any(p.nombre.strip().lower() == nombre for p in productos if p is not producto):
            raise Conflicto("Ya tienes un producto con ese nombre")
        for campo, valor in campos.items():
            setattr(producto, campo, valor)
        db.add(producto)
        try:
            db.commit()
        except IntegrityError as error:
            raise Conflicto("Ya tienes un producto con ese nombre o SKU") from error
        return _serializar_producto(producto)
