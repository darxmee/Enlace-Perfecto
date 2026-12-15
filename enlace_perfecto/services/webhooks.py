"""Reclamo y marcado de eventos de webhook para procesamiento idempotente."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..models import WebhookEvento


def es_claim_reciente(
    actualizado_en, ahora: datetime, timeout_seconds: int
) -> bool:
    if actualizado_en is None:
        return False
    if actualizado_en.tzinfo is None:
        actualizado_en = actualizado_en.replace(tzinfo=timezone.utc)
    return actualizado_en > ahora - timedelta(seconds=timeout_seconds)


def reclamar_evento(
    session_factory,
    proveedor: str,
    evento_id,
    tipo,
    *,
    timeout_seconds: int,
) -> bool:
    """Reclama un evento para procesarlo una sola vez en paralelo.

    Devuelve False si ya fue procesado o si otro proceso lo reclama hace
    poco. Un evento en ERROR o con reclamo vencido puede reintentarse.
    """
    if not evento_id:
        return True
    ahora = datetime.now(timezone.utc)
    with session_factory() as db:
        existente = db.scalar(
            select(WebhookEvento).where(
                WebhookEvento.proveedor == proveedor,
                WebhookEvento.evento_id == evento_id,
            ).with_for_update()
        )
        if existente is not None:
            if existente.estado == "PROCESADO":
                return False
            if existente.estado == "PROCESANDO" and es_claim_reciente(
                existente.actualizado_en, ahora, timeout_seconds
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
            proveedor=proveedor,
            evento_id=evento_id,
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


def marcar_evento(
    session_factory,
    proveedor: str,
    evento_id,
    estado: str,
    error: Exception | None = None,
):
    if not evento_id:
        return
    ahora = datetime.now(timezone.utc)
    with session_factory() as db:
        evento = db.scalar(
            select(WebhookEvento).where(
                WebhookEvento.proveedor == proveedor,
                WebhookEvento.evento_id == evento_id,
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
