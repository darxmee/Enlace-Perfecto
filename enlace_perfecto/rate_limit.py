"""Rate limiting de ventana fija respaldado por la base de datos.

A diferencia de un limiter en memoria, los buckets se comparten entre
workers/réplicas y sobreviven reinicios. Las claves se guardan hasheadas
para no persistir IP/email/identificadores en claro.
"""

import hashlib
import os
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import abort, current_app
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from .models import RateLimitBucket


# shortcut: supone ventanas de hasta un día, subirla si se configura una mayor.
RETENCION = timedelta(days=1)


def _inicio_ventana(ahora: datetime, ventana_segundos: int) -> datetime:
    inicio_timestamp = int(ahora.timestamp()) // ventana_segundos * ventana_segundos
    return datetime.fromtimestamp(inicio_timestamp, tz=timezone.utc)


def contar_intento(session_factory, clave: str, ventana_segundos: int) -> int:
    """Incrementa el bucket de la ventana actual y devuelve el conteo."""
    ahora = datetime.now(timezone.utc)
    ventana_inicio = _inicio_ventana(ahora, ventana_segundos)
    clave_hash = hashlib.sha256(clave.encode()).hexdigest()

    for _ in range(2):
        try:
            with session_factory() as db:
                bucket = db.scalar(
                    select(RateLimitBucket).where(
                        RateLimitBucket.clave_hash == clave_hash,
                        RateLimitBucket.ventana_inicio == ventana_inicio,
                    ).with_for_update()
                )
                if bucket is None:
                    # Por antigüedad y no por clave: muchas claves nunca vuelven.
                    # SKIP LOCKED evita que dos purgas se bloqueen entre sí.
                    vencidos = (
                        select(RateLimitBucket.id)
                        .where(RateLimitBucket.ventana_inicio < ahora - RETENCION)
                        .limit(1000)
                        .with_for_update(skip_locked=True)
                    )
                    db.execute(
                        delete(RateLimitBucket)
                        .where(RateLimitBucket.id.in_(vencidos))
                        .execution_options(synchronize_session=False)
                    )
                    bucket = RateLimitBucket(
                        clave_hash=clave_hash,
                        ventana_inicio=ventana_inicio,
                        intentos=0,
                    )
                    db.add(bucket)
                bucket.intentos += 1
                db.commit()
                return bucket.intentos
        except IntegrityError:
            # Carrera entre dos procesos creando el mismo bucket.
            continue
    return 1


def decorador_limite_tasa(
    *,
    session_factory_getter,
    nombre: str,
    limite_getter,
    ventana_getter,
    clave_fn,
):
    """Crea un decorador que aborta con 429 al superar el límite."""

    def decorador(vista):
        @wraps(vista)
        def envoltura(*args, **kwargs):
            if current_app.config.get("RATE_LIMIT_ENABLED", True):
                limite = int(limite_getter())
                ventana = int(ventana_getter())
                if limite > 0 and ventana > 0:
                    clave = f"{nombre}:{clave_fn()}"
                    intentos = contar_intento(
                        session_factory_getter(), clave, ventana
                    )
                    if intentos > limite:
                        abort(429)
            return vista(*args, **kwargs)

        return envoltura

    return decorador


def env_int(nombre: str, default: int) -> int:
    try:
        return int(os.getenv(nombre, str(default)))
    except ValueError:
        return default
