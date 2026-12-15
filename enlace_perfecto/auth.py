"""Autenticación de la API interna.

Login con email/password (hash Werkzeug) y token Bearer firmado con
itsdangerous. El token solo lleva el id de usuario; la autorización se
resuelve en cada petición contra Membresia, para que desactivar un
usuario o una membresía tenga efecto inmediato.
"""

import os
from functools import wraps

from flask import abort, g, request
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

from .database import SessionLocal
from .models import Membresia, Negocio, Usuario

AUTH_TOKEN_SECRET = (
    os.getenv("AUTH_TOKEN_SECRET") or os.getenv("SECRET_KEY", "")
).strip()
NAMESPACE = "enlace-access-v1"
TOKEN_MAX_AGE_SECONDS = 12 * 60 * 60


def _serializer() -> URLSafeTimedSerializer | None:
    if not AUTH_TOKEN_SECRET:
        return None
    return URLSafeTimedSerializer(AUTH_TOKEN_SECRET, salt=NAMESPACE)


class RegistroCerradoError(Exception):
    """Ya existe al menos un usuario: el bootstrap solo permite el primero."""


class NegocioDuplicadoError(Exception):
    """Ya existe un negocio con ese nombre."""


def _normalizar_nombre_negocio(nombre: str) -> str:
    return " ".join(nombre.strip().lower().split())


def crear_primer_usuario(session_factory, *, email: str, password: str, nombre_negocio: str):
    """Crea usuario + negocio + membresía OWNER solo si no hay usuarios.

    Un advisory lock transaccional (PostgreSQL) evita que dos primeros
    registros concurrentes creen dos cuentas dueñas.
    """
    password_hash = generate_password_hash(password)
    with session_factory() as db:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:clave)"), {"clave": 987654321})

        if db.scalar(select(Usuario.id).limit(1)) is not None:
            raise RegistroCerradoError

        usuario = Usuario(email=email, password_hash=password_hash, activo=True)
        db.add(usuario)
        db.flush()

        negocio = Negocio(
            nombre=nombre_negocio.strip(),
            nombre_normalizado=_normalizar_nombre_negocio(nombre_negocio),
            activo=True,
        )
        db.add(negocio)
        try:
            db.flush()
        except IntegrityError as error:
            db.rollback()
            raise NegocioDuplicadoError from error

        db.add(Membresia(
            usuario_id=usuario.id,
            negocio_id=negocio.id,
            rol="OWNER",
            activa=True,
        ))
        db.commit()
        db.refresh(usuario)
        db.refresh(negocio)
        return usuario, negocio


def crear_token(usuario_id: int) -> str | None:
    serializer = _serializer()
    if serializer is None:
        return None
    return serializer.dumps({"uid": usuario_id})


def leer_token_usuario_id(token: str | None) -> int | None:
    serializer = _serializer()
    if serializer is None or not token:
        return None
    try:
        datos = serializer.loads(token, max_age=TOKEN_MAX_AGE_SECONDS)
    except BadSignature:
        return None
    uid = datos.get("uid") if isinstance(datos, dict) else None
    return uid if isinstance(uid, int) else None


def _cargar_contexto_autenticado():
    cabecera = request.headers.get("Authorization", "")
    esquema, _, token = cabecera.partition(" ")
    if esquema.lower() != "bearer" or not token:
        abort(401)

    usuario_id = leer_token_usuario_id(token)
    if usuario_id is None:
        abort(401)

    with SessionLocal() as db:
        usuario = db.get(Usuario, usuario_id)
        if usuario is None or not usuario.activo:
            abort(401)
        membresias = db.scalars(
            select(Membresia).where(
                Membresia.usuario_id == usuario.id,
                Membresia.activa.is_(True),
            )
        ).all()
        # Copiar a tipos simples antes de cerrar la sesión (objetos detached).
        g.usuario_id = usuario.id
        g.negocio_ids = {m.negocio_id: m.rol for m in membresias}


def requiere_auth(vista):
    @wraps(vista)
    def envoltura(*args, **kwargs):
        _cargar_contexto_autenticado()
        return vista(*args, **kwargs)

    return envoltura
