import base64
import hashlib
import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

import backend
from enlace_perfecto.database import Base
from enlace_perfecto.models import CuentaCobro, Negocio, PagoEnRevision, Pedido, Producto, WebhookEvento


PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"IEND").decode()


def _ahora():
    return datetime.now(timezone.utc)


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Configura TEST_DATABASE_URL apuntando a una BD PostgreSQL desechable (*test*)",
)
class TestBloque6Esquema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(os.environ["TEST_DATABASE_URL"])
        db_name = (cls.engine.url.database or "").lower()
        if "test" not in db_name:
            raise unittest.SkipTest(
                f"TEST_DATABASE_URL debe apuntar a una BD de pruebas; recibida: {db_name!r}"
            )
        cls.Session = sessionmaker(bind=cls.engine, expire_on_commit=False)
        cls._orig_session = backend.SessionLocal
        cls._orig_enviar = backend.enviar_texto

    @classmethod
    def tearDownClass(cls):
        backend.SessionLocal = cls._orig_session
        backend.enviar_texto = cls._orig_enviar
        cls.engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)
        backend.SessionLocal = self.Session
        backend.enviar_texto = lambda tel, msg: None
        self._seq = 0

    def _negocio(self):
        self._seq += 1
        with self.Session() as db:
            negocio = Negocio(
                nombre=f"Negocio {self._seq}",
                nombre_normalizado=f"negocio {self._seq}",
                activo=True,
            )
            db.add(negocio)
            db.commit()
            db.refresh(negocio)
            return negocio.id

    def _cuenta(self, negocio_id, bank_id):
        with self.Session() as db:
            cuenta = CuentaCobro(
                negocio_id=negocio_id, bank_account_id=bank_id, estado="ACTIVE",
            )
            db.add(cuenta)
            db.commit()
            db.refresh(cuenta)
            return cuenta.id

    def _producto(self, negocio_id, *, sku, nombre):
        with self.Session() as db:
            producto = Producto(
                negocio_id=negocio_id, sku=sku, nombre=nombre,
                precio=Decimal("10.00"), activo=True,
            )
            db.add(producto)
            db.commit()
            db.refresh(producto)
            return producto.id

    def _pedido(self, negocio_id, *, folio, num_ref, cuenta_cobro_id=None):
        ahora = _ahora()
        with self.Session() as db:
            pedido = Pedido(
                negocio_id=negocio_id,
                cuenta_cobro_id=cuenta_cobro_id,
                folio=folio,
                num_ref=num_ref,
                telefono_cliente="5219990000000",
                importe=Decimal("10.00"),
                estado="PENDIENTE",
                creado_en=ahora,
                expira_en=ahora + timedelta(minutes=5),
            )
            db.add(pedido)
            db.commit()
            db.refresh(pedido)
            return pedido.id

    # --- constraints -------------------------------------------------------
    def test_folio_unico_por_negocio(self):
        neg_a = self._negocio()
        neg_b = self._negocio()
        self._pedido(neg_a, folio="EP-X", num_ref="REF-A1")

        with self.Session() as db:
            db.add(Pedido(
                negocio_id=neg_a, folio="EP-X", num_ref="REF-A2",
                telefono_cliente="521", importe=Decimal("1.00"), estado="PENDIENTE",
            ))
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()

        # El mismo folio en otro negocio sí es válido.
        self._pedido(neg_b, folio="EP-X", num_ref="REF-B1")

    def test_sku_unico_por_negocio_pero_nullable_repetible(self):
        neg_a = self._negocio()
        neg_b = self._negocio()
        self._producto(neg_a, sku="SKU1", nombre="Uno")

        with self.Session() as db:
            db.add(Producto(
                negocio_id=neg_a, sku="SKU1", nombre="Duplicado",
                precio=Decimal("1.00"),
            ))
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()

        self._producto(neg_b, sku="SKU1", nombre="Otro negocio")
        self._producto(neg_a, sku=None, nombre="Sin SKU 1")
        self._producto(neg_a, sku=None, nombre="Sin SKU 2")

    def test_fk_compuesta_cuenta_del_mismo_negocio(self):
        neg_a = self._negocio()
        neg_b = self._negocio()
        cuenta_b = self._cuenta(neg_b, "bank-b")

        with self.Session() as db:
            db.add(Pedido(
                negocio_id=neg_a, cuenta_cobro_id=cuenta_b, folio="EP-CRUZ",
                num_ref="REF-CRUZ", telefono_cliente="521",
                importe=Decimal("1.00"), estado="PENDIENTE",
            ))
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()

    def test_pago_en_revision_evento_unico_y_datos_opcionales(self):
        with self.Session() as db:
            db.add(PagoEnRevision(num_ref="", motivo="referencia desconocida", evento_id="evt-1"))
            db.commit()
            db.add(PagoEnRevision(num_ref="1", motivo="otro", evento_id="evt-1"))
            with self.assertRaises(IntegrityError):
                db.commit()

    # --- folio/ref ---------------------------------------------------------
    def test_folio_y_ref_impredecible(self):
        neg = self._negocio()
        with self.Session() as db:
            folio1, ref1 = backend._generar_folio_y_ref(db, neg)
            db.add(Pedido(
                negocio_id=neg, folio=folio1, num_ref=ref1,
                telefono_cliente="521", importe=Decimal("1.00"), estado="PENDIENTE",
            ))
            db.commit()
            folio2, ref2 = backend._generar_folio_y_ref(db, neg)

        self.assertNotEqual(folio1, folio2)
        self.assertEqual(len(ref1), 7)
        self.assertTrue(ref1.isdigit())
        self.assertNotEqual(ref1, ref2)

    def test_crear_orden_reintenta_folio_y_persiste_qr(self):
        neg = self._negocio()
        cuenta_id = self._cuenta(neg, "bank-1")
        producto_id = self._producto(neg, sku="SKU1", nombre="Taco")
        folio_dup = f"EP-{neg}-0001"
        self._pedido(neg, folio=folio_dup, num_ref="REF-EXIST", cuenta_cobro_id=cuenta_id)

        originales = (backend._generar_folio_y_ref, backend.pedir_cobro_codi, backend.MODO_SIMULADO)
        respuestas_generador = iter([
            (folio_dup, "123456789012"),
            (f"EP-{neg}-0002", "210000000000"),
        ])
        backend._generar_folio_y_ref = lambda db, nid: next(respuestas_generador)
        backend.pedir_cobro_codi = lambda pedido, bank: {
            "qrImage": PNG, "id": "pey-123",
        }
        backend.MODO_SIMULADO = False
        try:
            pedido_dict, respuesta, motivo = backend.crear_orden_y_cobrar(
                neg, "5219990000000",
                [{"producto_id": producto_id, "cantidad": 1,
                  "precio_unitario": Decimal("10.00")}],
                Decimal("10.00"),
            )
        finally:
            (backend._generar_folio_y_ref, backend.pedir_cobro_codi,
             backend.MODO_SIMULADO) = originales

        self.assertEqual(respuesta.get("id"), "pey-123", motivo)
        self.assertEqual(pedido_dict["folio"], f"EP-{neg}-0002")
        self.assertIs(pedido_dict["tiene_qr"], True)
        with self.Session() as db:
            pedido = db.scalar(select(Pedido).where(Pedido.folio == f"EP-{neg}-0002"))
            self.assertEqual(pedido.qr_imagen, PNG)
            self.assertIn("pey-123", pedido.pey_respuesta_json)

    # --- payload -----------------------------------------------------------
    def test_webhook_guarda_hash_no_payload(self):
        neg = self._negocio()
        self._pedido(neg, folio="EP-HASH", num_ref="REF-HASH")

        ok, motivo = backend.marcar_como_pagado(
            "REF-HASH", "10.00", transaction_id="tx-hash",
            evento_webhook_id="evt-hash", payload_raw="cuerpo-sensible",
        )
        self.assertTrue(ok, motivo)
        with self.Session() as db:
            evento = db.scalar(select(WebhookEvento))
            self.assertEqual(
                evento.payload_hash,
                hashlib.sha256(b"cuerpo-sensible").hexdigest(),
            )
            self.assertFalse(hasattr(evento, "payload_raw"))


if __name__ == "__main__":
    unittest.main()
