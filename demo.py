"""Pedidos y pagos de demostración, solo para uso local.

    python demo.py pedido             crea un pedido con los productos activos
    python demo.py pago               simula el aviso de Pey para el último pendiente
    python demo.py pago --monto 1     simula un pago que no cuadra

El pago simulado se firma y pasa por el mismo webhook que los avisos de Pey.
"""

import argparse
import json
import os
import secrets
import sys
from datetime import datetime, timezone

import requests
from sqlalchemy import select
from standardwebhooks import Webhook
from standardwebhooks.webhooks import EmptyWebhookSecretError

import backend
from enlace_perfecto.models import Negocio, Pedido, Producto

# No es un número válido: evita escribirle a una persona real por accidente.
TELEFONO_DEMO = "5210000000000"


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
    for comando in (pedido, pago):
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
