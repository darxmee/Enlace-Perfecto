import base64
import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

import requests
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

import backend
from enlace_perfecto.clients import whatsapp
from enlace_perfecto.clients.pey import leer_datos_del_pago, pedir_cobro_codi
from enlace_perfecto.database import Base
from enlace_perfecto.models import CuentaCobro, Negocio, Pedido, Producto
from enlace_perfecto.utilidades import imagen_del_qr, parse_id

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"IEND").decode()
TELEFONO = "5219990000000"


class TestContratoPey(unittest.TestCase):
    def test_imagen_del_qr(self):
        self.assertEqual(imagen_del_qr({"qrImage": PNG}), PNG)
        self.assertEqual(imagen_del_qr({"qrImage": "data:image/png;base64," + PNG}), PNG)
        con_saltos = "data:image/png;charset=utf-8;base64," + PNG[:8] + "\r\n" + PNG[8:]
        self.assertEqual(imagen_del_qr({"qrImage": con_saltos}), PNG)
        gif = base64.b64encode(b"GIF89a").decode()
        cortado = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"IHDR").decode()
        for malo in (None, "", "no-base64", "ñ", 5, gif, cortado):
            with self.subTest(malo=malo):
                self.assertIsNone(imagen_del_qr({"qrImage": malo}))

    def test_solicitud_cumple_el_contrato(self):
        pedido = SimpleNamespace(
            importe=Decimal("150.00"), folio="F" * 60, num_ref="1234567"
        )
        with (
            mock.patch.object(backend, "PEY_API_KEY", "llave"),
            mock.patch.object(backend, "MODO_SIMULADO", False),
            mock.patch.object(backend, "VIGENCIA_SEGUNDOS", 600),
            mock.patch("requests.post") as post,
        ):
            post.return_value.json.return_value = {"id": "qr-1"}
            backend.pedir_cobro_codi(pedido, "bank-1")
        enviado = post.call_args.kwargs["json"]
        self.assertIs(enviado["generateImage"], True)
        self.assertLessEqual(len(enviado["concept"]), 40)
        self.assertEqual(enviado["expiration"], 600)
        self.assertEqual(enviado["amount"], 150.0)
        self.assertEqual(enviado["numRef"], "1234567")
        self.assertEqual(enviado["bankAccountId"], "bank-1")

    def test_lee_el_aviso_documentado(self):
        evento = {
            "type": "codi.qr.payment_received", "amount": 150, "numRef": "0034567",
            "codiQrId": "35a13c183a", "transactionId": "01M3QR8H",
        }
        self.assertEqual(
            leer_datos_del_pago(evento, {"webhook-id": "evt-1"}),
            ("0034567", 150, "01M3QR8H", "evt-1", "35a13c183a"),
        )

    def test_identificadores_numericos_se_leen_como_texto(self):
        evento = {"amount": 1, "numRef": 1234567, "codiQrId": 35, "transactionId": 99}
        self.assertEqual(
            leer_datos_del_pago(evento, {"webhook-id": "e"}), ("1234567", 1, "99", "e", "35")
        )

    def test_monto_cero_no_se_pierde(self):
        self.assertEqual(leer_datos_del_pago({"amount": 0}, {})[1], 0)


class TestNumeroDeMexico(unittest.TestCase):
    def test_envia_sin_el_1_que_agrega_whatsapp(self):
        casos = {
            "5215512345678": "525512345678",
            "525512345678": "525512345678",
            "16315551181": "16315551181",
            "521551234567": "521551234567",
        }
        for recibido, esperado in casos.items():
            with self.subTest(recibido=recibido), mock.patch.object(
                whatsapp.requests, "post"
            ) as post:
                post.return_value.status_code = 200
                whatsapp.enviar_texto(
                    recibido, "x", token="t", phone_number_id="1", api_version="v26.0"
                )
                self.assertEqual(post.call_args.kwargs["json"]["to"], esperado)


class TestEnviarLista(unittest.TestCase):
    def test_respeta_los_limites_de_meta(self):
        largo = "Torta de milanesa con todo y aguacate"
        with mock.patch.object(whatsapp.requests, "post") as post:
            post.return_value.status_code = 200
            whatsapp.enviar_lista(
                "521", "Hola", "Ver productos",
                [("producto:1", "Taco", "$25.00"), ("producto:2", largo, "$68.00")],
                token="t", phone_number_id="1", api_version="v26.0",
            )
        interactivo = post.call_args.kwargs["json"]["interactive"]
        self.assertEqual(interactivo["type"], "list")
        corta, cortada = interactivo["action"]["sections"][0]["rows"]
        self.assertEqual(corta, {"id": "producto:1", "title": "Taco", "description": "$25.00"})
        self.assertEqual(cortada["title"], largo[:24])
        self.assertEqual(cortada["description"], f"$68.00 {largo}")


class TestParseId(unittest.TestCase):
    def test_rechaza_digitos_que_int_no_convierte(self):
        self.assertEqual(parse_id(" 12 "), 12)
        for malo in ("²", "9" * 5000, "-1", "", None, True):
            with self.subTest(malo=str(malo)[:5]):
                self.assertIsNone(parse_id(malo))


class TestEnvioQr(unittest.TestCase):
    PEDIDO = {
        "folio": "EP-1", "total": 50.0, "telefono": TELEFONO, "qr_imagen": PNG,
    }

    def setUp(self):
        for nombre, valor in (
            ("WHATSAPP_TOKEN", "token"), ("WHATSAPP_PHONE_NUMBER_ID", "555"),
        ):
            parche = mock.patch.object(backend, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)

    def _avisar(self, pedido, respuestas):
        with mock.patch("requests.post", side_effect=respuestas) as post:
            backend.avisar_cobro_al_cliente(pedido)
        return post.call_args_list

    @staticmethod
    def _respuesta(status, datos=None):
        return SimpleNamespace(status_code=status, json=lambda: datos or {})

    def test_el_qr_simulado_dice_que_no_cobra(self):
        for simulado, dice, no_dice in (
            (True, "no cobra", "CoDi"), (False, "pagar con CoDi", "no cobra"),
        ):
            with self.subTest(simulado=simulado), mock.patch.object(
                backend, "MODO_SIMULADO", simulado
            ), mock.patch.object(backend, "enviar_imagen", return_value=True) as enviar:
                backend.avisar_cobro_al_cliente(self.PEDIDO)
                pie = enviar.call_args.args[2]
                self.assertIn(dice, pie)
                self.assertNotIn(no_dice, pie)

    def test_enviar_imagen_sube_y_usa_id(self):
        subida, envio = self._avisar(
            self.PEDIDO, [self._respuesta(200, {"id": "media-1"}), self._respuesta(200)]
        )
        self.assertTrue(subida.args[0].endswith("/555/media"))
        self.assertEqual(
            subida.kwargs["data"], {"messaging_product": "whatsapp", "type": "image/png"}
        )
        self.assertEqual(subida.kwargs["files"]["file"][1], base64.b64decode(PNG))
        imagen = envio.kwargs["json"]["image"]
        self.assertEqual(imagen["id"], "media-1")
        self.assertNotIn("link", imagen)

    def test_fallo_al_subir_avisa_por_texto(self):
        ok = self._respuesta(200)
        casos = {
            "rechazo": (self.PEDIDO, [self._respuesta(400), ok]),
            "conexion": (self.PEDIDO, [requests.ConnectionError(), ok]),
            "sin id": (self.PEDIDO, [ok, ok]),
            "falla el envio": (
                self.PEDIDO,
                [self._respuesta(200, {"id": "m"}), self._respuesta(400), ok],
            ),
            "sin imagen": ({**self.PEDIDO, "qr_imagen": None}, [ok]),
        }
        for nombre, (pedido, respuestas) in casos.items():
            with self.subTest(nombre):
                llamadas = self._avisar(pedido, respuestas)
                textos = [
                    c.kwargs["json"]["text"]["body"] for c in llamadas
                    if c.kwargs.get("json", {}).get("type") == "text"
                ]
                self.assertEqual(len(textos), 1)
                self.assertIn(
                    "No pudimos enviarte la imagen del QR. Pide al negocio que te la muestre.",
                    textos[0],
                )


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Configura TEST_DATABASE_URL apuntando a una BD PostgreSQL desechable (*test*)",
)
class TestCobroPeyBD(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(os.environ["TEST_DATABASE_URL"])
        db_name = (cls.engine.url.database or "").lower()
        if "test" not in db_name:
            raise unittest.SkipTest(f"BD no es de pruebas: {db_name!r}")
        cls.Session = sessionmaker(bind=cls.engine, expire_on_commit=False)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)
        self.textos = []
        for nombre, valor in (
            ("SessionLocal", self.Session),
            ("MODO_SIMULADO", False),
            ("enviar_texto", lambda tel, msg: self.textos.append((tel, msg))),
        ):
            parche = mock.patch.object(backend, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)
        with self.Session() as db:
            negocio = Negocio(nombre="Uno", nombre_normalizado="uno", activo=True)
            db.add(negocio)
            db.flush()
            db.add(CuentaCobro(
                negocio_id=negocio.id, bank_account_id="bank-1", estado="ACTIVE"
            ))
            producto = Producto(
                negocio_id=negocio.id, nombre="Taco", precio=Decimal("50.00"), activo=True
            )
            db.add(producto)
            db.commit()
            self.negocio_id, self.producto_id = negocio.id, producto.id

    def _crear(self, respuesta):
        with mock.patch.object(backend, "pedir_cobro_codi", lambda pedido, bank: respuesta):
            return backend.crear_orden_y_cobrar(
                self.negocio_id, TELEFONO,
                [{"producto_id": self.producto_id, "cantidad": 1,
                  "precio_unitario": Decimal("50.00")}],
                Decimal("50.00"),
            )

    def _pedido(self, folio, num_ref, codi_qr_id):
        ahora = datetime.now(timezone.utc)
        with self.Session() as db:
            pedido = Pedido(
                negocio_id=self.negocio_id, folio=folio, num_ref=num_ref,
                codi_qr_id=codi_qr_id, telefono_cliente=TELEFONO,
                importe=Decimal("50.00"), estado="PENDIENTE", creado_en=ahora,
                expira_en=ahora + timedelta(minutes=5),
            )
            db.add(pedido)
            db.commit()
            return pedido.id

    def _estado(self, pedido_id):
        with self.Session() as db:
            return db.get(Pedido, pedido_id).estado

    def test_crear_orden_guarda_qr(self):
        resultado, _, motivo = self._crear(
            {"id": "qr-1", "qrString": "codi", "qrImage": PNG}
        )
        self.assertEqual(motivo, "ok")
        self.assertIs(resultado["tiene_qr"], True)
        self.assertEqual(resultado["qr_imagen"], PNG)
        with self.Session() as db:
            pedido = db.scalar(select(Pedido))
            self.assertEqual(pedido.codi_qr_id, "qr-1")
            self.assertEqual(pedido.qr_imagen, PNG)
            self.assertNotIn(PNG, pedido.pey_respuesta_json)
            self.assertIn("qr-1", pedido.pey_respuesta_json)
            self.assertNotIn("qr_imagen", backend._serializar_pedido(db, pedido))

    def test_respuesta_sin_imagen_cancela(self):
        for respuesta in ({"id": "qr-1", "qrImage": None}, []):
            with self.subTest(respuesta=respuesta):
                _, respuesta_pey, _ = self._crear(respuesta)
                self.assertIsNone(respuesta_pey)
                with self.Session() as db:
                    estado = db.scalar(select(Pedido.estado).order_by(Pedido.id.desc()))
                self.assertEqual(estado, "CANCELADA")

    def test_listar_no_lee_la_imagen(self):
        self._crear({"id": "qr-1", "qrImage": PNG})
        with self.Session() as db:
            pedido = db.scalar(select(Pedido))
            self.assertIs(backend._serializar_pedido(db, pedido)["tiene_qr"], True)
            self.assertIn("qr_imagen", inspect(pedido).unloaded)

    def test_id_de_qr_numerico_o_muy_largo(self):
        for recibido, guardado in ((35, "35"), ("x" * 65, None)):
            with self.subTest(recibido=recibido):
                _, _, motivo = self._crear({"id": recibido, "qrImage": PNG})
                self.assertEqual(motivo, "ok")
                with self.Session() as db:
                    self.assertEqual(
                        db.scalar(select(Pedido.codi_qr_id).order_by(Pedido.id.desc())),
                        guardado,
                    )

    def test_simulado_trae_qr_de_ejemplo(self):
        respuesta = pedir_cobro_codi(
            None, None, simulado=True, api_key="", url_cobro="", vigencia_segundos=600
        )
        resultado, _, _ = self._crear(respuesta)
        self.assertIsNotNone(resultado["qr_imagen"])
        self.assertIs(resultado["tiene_qr"], True)

    def test_simulado_no_exige_imagen(self):
        resultado, _, _ = self._crear({"simulado": True})
        self.assertEqual(resultado["estado"], "PENDIENTE")
        self.assertIs(resultado["tiene_qr"], False)

    def test_busca_primero_por_codi_qr_id(self):
        dueno = self._pedido("A", "1111111", "qr-a")
        otro = self._pedido("B", "2222222", "qr-b")
        ok, motivo = backend.marcar_como_pagado(
            "2222222", "50.00", transaction_id="tx", evento_webhook_id="e",
            codi_qr_id="qr-a",
        )
        self.assertTrue(ok, motivo)
        self.assertEqual(self._estado(dueno), "PAGADO")
        self.assertEqual(self._estado(otro), "PENDIENTE")

    def test_qr_distinto_no_paga(self):
        pedido_id = self._pedido("A", "1111111", "qr-a")
        ok, _ = backend.marcar_como_pagado(
            "1111111", "50.00", transaction_id="tx", evento_webhook_id="e",
            codi_qr_id="qr-desconocido",
        )
        self.assertFalse(ok)
        self.assertEqual(self._estado(pedido_id), "PENDIENTE")


if __name__ == "__main__":
    unittest.main()
