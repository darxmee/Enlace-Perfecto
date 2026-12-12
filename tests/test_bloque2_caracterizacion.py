import base64
import hashlib
import hmac
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import requests

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import backend
from enlace_perfecto.database import Base
from enlace_perfecto.models import (
    CuentaCobro,
    Membresia,
    Negocio,
    Pedido,
    PedidoEvento,
    Producto,
    Transaccion,
    Usuario,
)


def _ahora():
    return datetime.now(timezone.utc)


class TestFirmaWhatsapp(unittest.TestCase):
    def setUp(self):
        self.original = backend.WHATSAPP_APP_SECRET
        backend.WHATSAPP_APP_SECRET = "secreto-prueba"

    def tearDown(self):
        backend.WHATSAPP_APP_SECRET = self.original

    def test_firma_valida_e_invalida(self):
        cuerpo = b'{"entry":[]}'
        firma = "sha256=" + hmac.new(
            b"secreto-prueba", cuerpo, hashlib.sha256
        ).hexdigest()
        self.assertTrue(backend.firma_whatsapp_valida(cuerpo, firma))
        self.assertFalse(backend.firma_whatsapp_valida(cuerpo, "sha256=00"))
        self.assertFalse(backend.firma_whatsapp_valida(cuerpo, None))

    def test_webhook_whatsapp_rechaza_firma_invalida(self):
        cliente = backend.app.test_client()
        respuesta = cliente.post(
            "/webhooks/whatsapp",
            data=b'{"entry":[]}',
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 401)

    def test_webhook_whatsapp_acepta_firma_valida(self):
        cuerpo = b'{"entry":[]}'
        firma = "sha256=" + hmac.new(
            b"secreto-prueba", cuerpo, hashlib.sha256
        ).hexdigest()
        cliente = backend.app.test_client()
        respuesta = cliente.post(
            "/webhooks/whatsapp",
            data=cuerpo,
            headers={"X-Hub-Signature-256": firma},
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 200)


class TestSacarUrlQr(unittest.TestCase):
    def test_solo_acepta_https(self):
        self.assertEqual(
            backend.sacar_url_del_qr({"qr_url": "https://pey.example/qr.png"}),
            "https://pey.example/qr.png",
        )
        self.assertIsNone(
            backend.sacar_url_del_qr({"qr_url": "http://pey.example/qr.png"})
        )
        self.assertIsNone(backend.sacar_url_del_qr({"qr": 12345}))


class TestPedirCobroAmbiguo(unittest.TestCase):
    def setUp(self):
        self._orig_key = backend.PEY_API_KEY
        self._orig_simulado = backend.MODO_SIMULADO
        self._orig_post = requests.post
        backend.PEY_API_KEY = "test-key"
        backend.MODO_SIMULADO = False
        self.pedido = SimpleNamespace(
            importe=Decimal("100.00"), folio="F-1", num_ref="REF-1"
        )

    def tearDown(self):
        backend.PEY_API_KEY = self._orig_key
        backend.MODO_SIMULADO = self._orig_simulado
        requests.post = self._orig_post

    def test_timeout_es_transitorio_no_definitivo(self):
        def post(*a, **kw):
            raise requests.Timeout("timed out")
        requests.post = post
        resultado = backend.pedir_cobro_codi(self.pedido, "bank-1")
        self.assertEqual(resultado, {"error_transitorio": True})

    def test_error_http_es_definitivo(self):
        def post(*a, **kw):
            raise requests.HTTPError("400 Bad Request")
        requests.post = post
        self.assertIsNone(backend.pedir_cobro_codi(self.pedido, "bank-1"))

    def test_json_invalido_es_transitorio(self):
        class RespuestaMala:
            def raise_for_status(self):
                return None

            def json(self):
                raise ValueError("sin JSON")
        requests.post = lambda *a, **kw: RespuestaMala()
        resultado = backend.pedir_cobro_codi(self.pedido, "bank-1")
        self.assertEqual(resultado, {"error_transitorio": True})


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Configura TEST_DATABASE_URL apuntando a una BD PostgreSQL desechable (*test*)",
)
class TestPagosCaracterizacion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = os.environ["TEST_DATABASE_URL"]
        cls.engine = create_engine(url)
        database_name = (cls.engine.url.database or "").lower()
        if "test" not in database_name:
            raise unittest.SkipTest(
                f"TEST_DATABASE_URL debe apuntar a una BD de pruebas; recibida: {database_name!r}"
            )
        cls.Session = sessionmaker(bind=cls.engine, expire_on_commit=False)
        cls._original_session_local = backend.SessionLocal
        cls._original_enviar_texto = backend.enviar_texto
        cls._original_pey_secret = backend.PEY_WEBHOOK_SECRET

    @classmethod
    def tearDownClass(cls):
        backend.SessionLocal = cls._original_session_local
        backend.enviar_texto = cls._original_enviar_texto
        backend.PEY_WEBHOOK_SECRET = cls._original_pey_secret
        cls.engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)
        backend.SessionLocal = self.Session
        self.enviados = []
        backend.enviar_texto = lambda tel, msg: self.enviados.append((tel, msg))

    def tearDown(self):
        backend.enviar_texto = self._original_enviar_texto

    def _crear_negocio_y_pedido(self, *, estado="PENDIENTE", importe="100.00",
                                  expira_en=None, num_ref="REF1"):
        ahora = _ahora()
        with self.Session() as db:
            negocio = Negocio(
                nombre="Negocio Prueba",
                nombre_normalizado="negocio prueba",
                activo=True,
            )
            db.add(negocio)
            db.flush()
            pedido = Pedido(
                negocio_id=negocio.id,
                folio="EP-1-0001",
                num_ref=num_ref,
                telefono_cliente="5219990000000",
                importe=Decimal(importe),
                estado=estado,
                creado_en=ahora,
                expira_en=expira_en if expira_en is not None else ahora + timedelta(minutes=5),
            )
            db.add(pedido)
            db.commit()
            return negocio.id, pedido.id

    def _estado_pedido(self, pedido_id):
        with self.Session() as db:
            return db.get(Pedido, pedido_id).estado

    def test_pago_exacto_marca_pagado_y_notifica(self):
        negocio_id, pedido_id = self._crear_negocio_y_pedido()
        ok, motivo = backend.marcar_como_pagado(
            num_ref="REF1", monto_raw="100.00", transaction_id="tx-1",
            evento_webhook_id="evt-1", payload_raw="{}",
        )
        self.assertTrue(ok, motivo)
        self.assertEqual(self._estado_pedido(pedido_id), "PAGADO")
        self.assertEqual(len(self.enviados), 1)
        with self.Session() as db:
            total_tx = db.scalar(select(func.count()).select_from(Transaccion))
        self.assertEqual(total_tx, 1)

    def test_monto_distinto_no_marca_pagado(self):
        _, pedido_id = self._crear_negocio_y_pedido()
        ok, motivo = backend.marcar_como_pagado(
            num_ref="REF1", monto_raw="99.00", transaction_id="tx-mal",
            evento_webhook_id="evt-mal", payload_raw="{}",
        )
        self.assertFalse(ok)
        self.assertIn("monto distinto", motivo)
        self.assertEqual(self._estado_pedido(pedido_id), "PENDIENTE")

    def test_pago_repetido_no_duplica_transaccion(self):
        _, pedido_id = self._crear_negocio_y_pedido()
        self.assertTrue(backend.marcar_como_pagado(
            "REF1", "100.00", transaction_id="tx-1", evento_webhook_id="evt-1",
        )[0])
        ok, _ = backend.marcar_como_pagado(
            "REF1", "100.00", transaction_id="tx-2", evento_webhook_id="evt-2",
        )
        self.assertFalse(ok)
        with self.Session() as db:
            total_tx = db.scalar(select(func.count()).select_from(Transaccion))
        self.assertEqual(total_tx, 1)
        self.assertEqual(self._estado_pedido(pedido_id), "PAGADO")

    def test_pago_fuera_de_vigencia_expira_el_pedido(self):
        _, pedido_id = self._crear_negocio_y_pedido(expira_en=_ahora() - timedelta(seconds=1))
        ok, motivo = backend.marcar_como_pagado(
            "REF1", "100.00", transaction_id="tx-tarde", evento_webhook_id="evt-tarde",
        )
        self.assertFalse(ok)
        self.assertIn("después de la vigencia", motivo)
        self.assertEqual(self._estado_pedido(pedido_id), "EXPIRADA")

    def test_webhook_pey_firma_invalida_y_valida(self):
        _, pedido_id = self._crear_negocio_y_pedido()
        secreto = "whsec_" + base64.b64encode(b"0123456789abcdef0123456789abcdef").decode()
        backend.PEY_WEBHOOK_SECRET = secreto
        payload = json.dumps({
            "type": "codi.qr.payment_received",
            "data": {
                "numRef": "REF1",
                "amount": "100.00",
                "transactionId": "tx-webhook",
            },
        }).encode()
        ahora = _ahora()
        firma = backend.Webhook(secreto).sign("evt-http-1", ahora, payload.decode())
        cabeceras = {
            "webhook-id": "evt-http-1",
            "webhook-timestamp": str(int(ahora.timestamp())),
            "webhook-signature": firma,
            "Content-Type": "application/json",
        }
        cliente = backend.app.test_client()

        invalida = cliente.post(
            "/webhooks/pey", data=payload,
            headers={**cabeceras, "webhook-signature": "v1,invalid"},
        )
        self.assertEqual(invalida.status_code, 401)
        self.assertEqual(self._estado_pedido(pedido_id), "PENDIENTE")

        valida = cliente.post("/webhooks/pey", data=payload, headers=cabeceras)
        self.assertEqual(valida.status_code, 200)
        self.assertEqual(self._estado_pedido(pedido_id), "PAGADO")

    def test_webhook_pedido_inexistente_no_quema_el_evento(self):
        ok, _ = backend.marcar_como_pagado(
            "REF-NOPE", "100.00", transaction_id="tx-r", evento_webhook_id="evt-retry",
        )
        self.assertFalse(ok)

        negocio_id, _ = self._crear_negocio_y_pedido(num_ref="REF-NOPE")
        ok, motivo = backend.marcar_como_pagado(
            "REF-NOPE", "100.00", transaction_id="tx-r", evento_webhook_id="evt-retry",
        )
        self.assertTrue(ok, motivo)

    def test_monto_distinto_permite_reintento_con_mismo_evento(self):
        self._crear_negocio_y_pedido()
        ok, _ = backend.marcar_como_pagado(
            "REF1", "99.00", transaction_id="tx-m", evento_webhook_id="evt-m",
        )
        self.assertFalse(ok)

        ok, motivo = backend.marcar_como_pagado(
            "REF1", "100.00", transaction_id="tx-m", evento_webhook_id="evt-m",
        )
        self.assertTrue(ok, motivo)

    def _semilla_para_crear_orden(self):
        with self.Session() as db:
            negocio = Negocio(
                nombre="Negocio Cobro", nombre_normalizado="negocio cobro", activo=True,
            )
            db.add(negocio)
            db.flush()
            db.add(CuentaCobro(
                negocio_id=negocio.id, bank_account_id="bank-1", estado="ACTIVE",
            ))
            producto = Producto(
                negocio_id=negocio.id, sku="SKU1", nombre="Taco",
                precio=Decimal("50.00"), activo=True,
            )
            db.add(producto)
            db.commit()
            db.refresh(negocio)
            db.refresh(producto)
            return negocio.id, producto.id

    def test_error_transitorio_deja_pedido_en_revision(self):
        negocio_id, producto_id = self._semilla_para_crear_orden()
        original_pedir = backend.pedir_cobro_codi
        original_simulado = backend.MODO_SIMULADO
        backend.MODO_SIMULADO = False
        backend.pedir_cobro_codi = lambda pedido, bank: {"error_transitorio": True}
        try:
            pedido_dict, respuesta, _ = backend.crear_orden_y_cobrar(
                negocio_id,
                "5219990000000",
                [{"producto_id": producto_id, "cantidad": 1,
                  "precio_unitario": Decimal("50.00")}],
                Decimal("50.00"),
            )
        finally:
            backend.pedir_cobro_codi = original_pedir
            backend.MODO_SIMULADO = original_simulado

        self.assertEqual(respuesta, {"error_transitorio": True})
        self.assertEqual(pedido_dict["estado"], "PENDIENTE")
        with self.Session() as db:
            detalle = db.scalar(
                select(PedidoEvento.detalle).order_by(PedidoEvento.id.desc())
            )
            self.assertIn("en revisión", detalle)

    def test_error_definitivo_cancela_el_pedido(self):
        negocio_id, producto_id = self._semilla_para_crear_orden()
        original_pedir = backend.pedir_cobro_codi
        original_simulado = backend.MODO_SIMULADO
        backend.MODO_SIMULADO = False
        backend.pedir_cobro_codi = lambda pedido, bank: None
        try:
            _, respuesta, _ = backend.crear_orden_y_cobrar(
                negocio_id,
                "5219990000000",
                [{"producto_id": producto_id, "cantidad": 1,
                  "precio_unitario": Decimal("50.00")}],
                Decimal("50.00"),
            )
        finally:
            backend.pedir_cobro_codi = original_pedir
            backend.MODO_SIMULADO = original_simulado

        self.assertIsNone(respuesta)
        with self.Session() as db:
            pedido = db.scalar(select(Pedido))
            self.assertEqual(pedido.estado, "CANCELADA")

    def test_revisar_expiraciones_y_pago_posterior_rechazado(self):
        _, pedido_id = self._crear_negocio_y_pedido(
            expira_en=_ahora() - timedelta(seconds=1)
        )
        backend.revisar_expiraciones()

        self.assertEqual(self._estado_pedido(pedido_id), "EXPIRADA")
        self.assertEqual(len(self.enviados), 1)

        ok, motivo = backend.marcar_como_pagado(
            "REF1", "100.00", transaction_id="tx-despues", evento_webhook_id="evt-despues",
        )
        self.assertFalse(ok)
        self.assertIn("EXPIRADA", motivo)

    def test_entregar_exige_membresia_del_negocio(self):
        negocio_id, pedido_id = self._crear_negocio_y_pedido(estado="PAGADO")
        with self.Session() as db:
            usuario = Usuario(
                email="owner@example.com", password_hash="hash-falso", activo=True,
            )
            db.add(usuario)
            db.flush()
            db.add(Membresia(
                usuario_id=usuario.id, negocio_id=negocio_id, rol="OWNER", activa=True,
            ))
            db.commit()
            usuario_id = usuario.id

        ok_malo, _, _ = backend.marcar_como_entregado(pedido_id, usuario_id=999999)
        self.assertFalse(ok_malo)
        self.assertEqual(self._estado_pedido(pedido_id), "PAGADO")

        ok, motivo, _ = backend.marcar_como_entregado(
            pedido_id, usuario_id=usuario_id, negocio_id=negocio_id,
        )
        self.assertTrue(ok, motivo)
        self.assertEqual(self._estado_pedido(pedido_id), "ENTREGADO")


if __name__ == "__main__":
    unittest.main()
