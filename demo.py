"""Pedidos y pagos de demostración, solo para uso local.

    python demo.py pedido             crea un pedido con los productos activos
    python demo.py pago               simula el aviso de Pey para el último pendiente
    python demo.py pago --monto 1     simula un pago que no cuadra
    python demo.py reiniciar          borra los pedidos y deja ventas de ejemplo

El pago simulado se firma y pasa por el mismo webhook que los avisos de Pey.
"""

import argparse
import json
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone

import requests
from sqlalchemy import delete, func, or_, select
from standardwebhooks import Webhook
from standardwebhooks.webhooks import EmptyWebhookSecretError

import backend
from enlace_perfecto.models import (
    CarritoPendiente,
    Negocio,
    PagoEnRevision,
    Pedido,
    PedidoEvento,
    PedidoItem,
    Producto,
    Transaccion,
)

# No es un número válido: evita escribirle a una persona real por accidente.
TELEFONO_DEMO = "5210000000000"

# Ventas de ejemplo por día, de hace 6 días a hoy. Cada una: piezas por producto.
VENTAS_EJEMPLO = (
    ((3, 1), (2, 2)),
    ((4, 2), (1, 1, 1), (2, 1)),
    ((2, 2), (3, 0, 1)),
    ((5, 3), (2, 0, 2), (3, 1), (1, 1)),
    ((6, 4, 1), (4, 2), (2, 2, 1), (3, 3)),
    ((3, 2), (2, 1, 1), (1, 1)),
    ((2, 1), (3, 2), (1, 1, 1)),
)


class ErrorDemo(Exception):
    """Problema que la persona que corre la demo puede corregir."""


def _elegir_negocio(db, negocio_id: int | None) -> Negocio:
    consulta = select(Negocio).where(Negocio.activo.is_(True))
    if negocio_id is not None:
        consulta = consulta.where(Negocio.id == negocio_id)
    negocios = db.scalars(consulta.limit(2)).all()
    if not negocios:
        raise ErrorDemo("No encontré un negocio activo. Créalo primero en /panel.")
    if len(negocios) > 1:
        raise ErrorDemo("Hay varios negocios: indica cuál con --negocio ID.")
    return negocios[0]


def crear_pedido(args) -> None:
    telefono = args.telefono or TELEFONO_DEMO
    if not backend.TELEFONO_RE.fullmatch(telefono):
        raise ErrorDemo("El teléfono no es válido.")
    with backend.SessionLocal() as db:
        negocio = _elegir_negocio(db, args.negocio)
        productos = db.scalars(
            select(Producto)
            .where(Producto.negocio_id == negocio.id, Producto.activo.is_(True))
            .order_by(Producto.id)
            .limit(3)
        ).all()
        lineas, total, _ = backend.armar_lineas_desde_bd(
            db, negocio.id,
            [{"sku": p.sku, "nombre": p.nombre, "cantidad": 1} for p in productos],
        )
    if not lineas:
        raise ErrorDemo("El negocio no tiene productos activos. Agrégalos en /panel.")

    if not backend.MODO_SIMULADO:
        print(f"Atención: se creará un cobro REAL en Pey por ${total} MXN.")
    pedido, respuesta, motivo = backend.crear_orden_y_cobrar(
        negocio.id, telefono, lineas, total
    )
    if respuesta is None or respuesta.get("error_transitorio"):
        raise ErrorDemo(motivo)
    if args.telefono:
        backend.avisar_cobro_al_cliente(pedido)
    print(f"Pedido {pedido['folio']} creado por ${total} MXN. Míralo en /panel.")


def aviso_firmado(pedido: Pedido, *, monto=None, ref=None) -> tuple[bytes, dict]:
    """Cuerpo y cabeceras iguales a los de un aviso de pago de Pey."""
    aviso = {
        "type": "codi.qr.payment_received",
        "amount": float(pedido.importe if monto is None else monto),
        "numRef": ref or pedido.num_ref,
        "transactionId": f"demo-{secrets.token_hex(8)}",
    }
    if pedido.codi_qr_id and not ref:
        aviso["codiQrId"] = pedido.codi_qr_id
    cuerpo = json.dumps(aviso)
    evento_id = f"demo-{secrets.token_hex(8)}"
    ahora = datetime.now(timezone.utc)
    try:
        firma = Webhook(backend.PEY_WEBHOOK_SECRET).sign(evento_id, ahora, cuerpo)
    except (EmptyWebhookSecretError, ValueError) as error:
        raise ErrorDemo(
            "PEY_WEBHOOK_SECRET falta o no es válido: debe ser whsec_ seguido de base64."
        ) from error
    return cuerpo.encode(), {
        "Content-Type": "application/json",
        "webhook-id": evento_id,
        "webhook-timestamp": str(int(ahora.timestamp())),
        "webhook-signature": firma,
    }


def simular_pago(args) -> None:
    if not backend.MODO_SIMULADO:
        raise ErrorDemo("Para simular pagos, arranca con MODO_SIMULADO=true.")
    with backend.SessionLocal() as db:
        negocio = _elegir_negocio(db, args.negocio)
        pedido = db.scalar(
            select(Pedido)
            .where(
                Pedido.negocio_id == negocio.id,
                Pedido.estado == backend.ESTADO_PENDIENTE,
                Pedido.expira_en > datetime.now(timezone.utc),
            )
            .order_by(Pedido.id.desc())
            .limit(1)
        )
    if pedido is None:
        raise ErrorDemo("No hay un pedido pendiente. Crea uno con: python demo.py pedido")

    cuerpo, cabeceras = aviso_firmado(pedido, monto=args.monto, ref=args.ref)
    url = f"http://127.0.0.1:{os.getenv('PORT') or 5000}/webhooks/pey"
    try:
        respuesta = requests.post(url, data=cuerpo, headers=cabeceras, timeout=30)
    except requests.RequestException as error:
        raise ErrorDemo(f"No pude conectar con el servidor en {url}.") from error
    if respuesta.status_code != 200:
        raise ErrorDemo(f"El servidor rechazó el aviso (código {respuesta.status_code}).")

    with backend.SessionLocal() as db:
        estado = db.get(Pedido, pedido.id).estado
    if estado == backend.ESTADO_PAGADO:
        print(f"Pago recibido: el pedido {pedido.folio} quedó PAGADO.")
    else:
        print(f"El pago no cuadra y quedó en revisión. El pedido {pedido.folio} sigue {estado}.")


def reiniciar(args) -> None:
    if not backend.MODO_SIMULADO:
        raise ErrorDemo("Para reiniciar la demo, usa MODO_SIMULADO=true.")
    with backend.SessionLocal() as db:
        negocio = _elegir_negocio(db, args.negocio)
        propios = Pedido.negocio_id == negocio.id
        if db.scalar(
            select(Pedido.id)
            .where(
                propios,
                or_(
                    Pedido.pey_respuesta_json.is_(None),
                    Pedido.pey_respuesta_json.not_like('%"simulado": true%'),
                ),
            )
            .limit(1)
        ):
            raise ErrorDemo(f"{negocio.nombre} puede tener cobros reales: no borré nada.")
        productos = db.scalars(
            select(Producto)
            .where(Producto.negocio_id == negocio.id, Producto.activo.is_(True))
            .order_by(Producto.precio)
            .limit(3)
        ).all()
        if not productos:
            raise ErrorDemo("El negocio no tiene productos activos. Agrégalos en /panel.")
        cuantos = db.scalar(select(func.count()).select_from(Pedido).where(propios))
        if not args.confirmar:
            raise ErrorDemo(
                f"Se borrarán {cuantos} pedidos de {negocio.nombre}. "
                "Si estás de acuerdo, repite el comando con --confirmar."
            )

        ids = select(Pedido.id).where(propios)
        db.execute(delete(PagoEnRevision).where(or_(
            PagoEnRevision.negocio_id == negocio.id, PagoEnRevision.pedido_id.in_(ids)
        )))
        db.execute(delete(Transaccion).where(Transaccion.pedido_id.in_(ids)))
        db.execute(delete(CarritoPendiente).where(CarritoPendiente.negocio_id == negocio.id))
        db.execute(delete(Pedido).where(propios))

        ahora = datetime.now(timezone.utc)
        for i, ventas in enumerate(VENTAS_EJEMPLO):
            for j, piezas in enumerate(ventas):
                creado = ahora - timedelta(days=6 - i, minutes=25 * (len(ventas) - j))
                _venta_de_ejemplo(db, negocio.id, productos, piezas, creado)
        db.commit()
    print(f"Listo: {negocio.nombre} quedó solo con ventas de ejemplo de 7 días.")


def _venta_de_ejemplo(db, negocio_id, productos, piezas, creado) -> None:
    folio, num_ref = backend._generar_folio_y_ref(db, negocio_id)
    # Con menos de 3 productos, las piezas sobrantes no se venden.
    lineas = [(p, n) for p, n in zip(productos, piezas) if n]
    pedido = Pedido(
        negocio_id=negocio_id,
        folio=folio,
        num_ref=num_ref,
        telefono_cliente=TELEFONO_DEMO,
        importe=sum(p.precio * n for p, n in lineas),
        estado=backend.ESTADO_ENTREGADO,
        creado_en=creado,
        expira_en=creado + timedelta(seconds=backend.VIGENCIA_SEGUNDOS),
        pagado_en=creado + timedelta(minutes=1),
        pey_respuesta_json=json.dumps({"simulado": True}),
    )
    db.add(pedido)
    db.flush()
    db.add_all(
        PedidoItem(pedido_id=pedido.id, producto_id=p.id, cantidad=n, precio_unitario=p.precio)
        for p, n in lineas
    )
    anterior = None
    for estado, minutos in (
        (backend.ESTADO_PENDIENTE, 0), (backend.ESTADO_PAGADO, 1),
        (backend.ESTADO_LISTO, 12), (backend.ESTADO_ENTREGADO, 18),
    ):
        db.add(PedidoEvento(
            pedido_id=pedido.id, estado_anterior=anterior, estado_nuevo=estado,
            detalle="Venta de ejemplo", creado_en=creado + timedelta(minutes=minutos),
        ))
        db.flush()
        anterior = estado


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pedidos y pagos de demostración.")
    acciones = parser.add_subparsers(required=True)
    pedido = acciones.add_parser("pedido", help="crea un pedido")
    pedido.add_argument("--telefono", help="avisa por WhatsApp a este número")
    pedido.set_defaults(accion=crear_pedido)
    pago = acciones.add_parser("pago", help="simula el aviso de pago de Pey")
    pago.add_argument("--monto", type=float, help="monto distinto al del pedido")
    pago.add_argument("--ref", help="referencia distinta a la del pedido")
    pago.set_defaults(accion=simular_pago)
    limpiar = acciones.add_parser("reiniciar", help="borra los pedidos y deja ventas de ejemplo")
    limpiar.add_argument("--confirmar", action="store_true", help="borra sin preguntar")
    limpiar.set_defaults(accion=reiniciar)
    for comando in (pedido, pago, limpiar):
        comando.add_argument("--negocio", type=int, metavar="ID")
    args = parser.parse_args(argv)
    try:
        if backend.ES_PRODUCCION:
            raise ErrorDemo("demo.py no corre en producción.")
        args.accion(args)
    except ErrorDemo as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
