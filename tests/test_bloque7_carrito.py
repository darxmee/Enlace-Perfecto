import base64
import hashlib
import os
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import backend
from enlace_perfecto.database import Base
from enlace_perfecto.models import (
    CarritoPendiente,
    CuentaCobro,
    Negocio,
    Pedido,
    Producto,
    WebhookEvento,
)

PHONE_NUMBER_ID = "1234567890"
TELEFONO = "5219990000000"


def _ahora():
    return datetime.now(timezone.utc)


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Configura TEST_DATABASE_URL apuntando a una BD PostgreSQL desechable (*test*)",
)
class TestBloque7Carrito(unittest.TestCase):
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
        cls._orig_texto = backend.enviar_texto
        cls._orig_botones = backend.enviar_botones
        cls._orig_imagen = backend.enviar_imagen
        cls._orig_simulado = backend.MODO_SIMULADO

    @classmethod
    def tearDownClass(cls):
        backend.SessionLocal = cls._orig_session
        backend.enviar_texto = cls._orig_texto
        backend.enviar_botones = cls._orig_botones
        backend.enviar_imagen = cls._orig_imagen
        backend.MODO_SIMULADO = cls._orig_simulado
        cls.engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)
        backend.SessionLocal = self.Session
        self.textos = []
        self.botones = []
        backend.enviar_texto = lambda tel, msg: self.textos.append((tel, msg))
        backend.enviar_botones = lambda tel, txt, bots: self.botones.append((tel, txt, bots))
        backend.enviar_imagen = lambda tel, url, pie: self.textos.append((tel, pie))
        backend.MODO_SIMULADO = True
        self.listas = []
        parche = mock.patch.object(
            backend, "enviar_lista",
            lambda tel, txt, boton, filas: self.listas.append(filas), create=True,
        )
        parche.start()
        self.addCleanup(parche.stop)
        with self.Session() as db:
            negocio = Negocio(
                nombre="Negocio WA",
                nombre_normalizado="negocio wa",
                activo=True,
                whatsapp_phone_number_id=PHONE_NUMBER_ID,
            )
            db.add(negocio)
            db.flush()
            self.negocio_id = negocio.id
            db.add(CuentaCobro(
                negocio_id=negocio.id, bank_account_id="bank-1", estado="ACTIVE",
            ))
            producto = Producto(
                negocio_id=negocio.id, sku="SKU1", nombre="Taco",
                precio=Decimal("50.00"), activo=True,
            )
            db.add(producto)
            db.commit()
            self.producto_id = producto.id

    def tearDown(self):
        backend.MODO_SIMULADO = self._orig_simulado

    # --- helpers ------------------------------------------------------------
    def _orden(self, msg_id="wamid-1"):
        backend.procesar_mensaje_whatsapp(
            {
                "id": msg_id,
                "from": TELEFONO,
                "type": "order",
                "order": {"product_items": [
                    {"product_retailer_id": "SKU1", "quantity": "1"}
                ]},
            },
            phone_number_id=PHONE_NUMBER_ID,
        )
        self.assertTrue(self.botones, "no se enviaron botones de confirmación")
        botones = self.botones[-1][2]
        return botones[0][0].split(":", 1)[1]

    def _click(self, accion, token, msg_id):
        backend.procesar_mensaje_whatsapp(
            {
                "id": msg_id,
                "from": TELEFONO,
                "type": "interactive",
                "interactive": {"button_reply": {
                    "id": f"{accion}:{token}", "title": accion.capitalize(),
                }},
            },
            phone_number_id=PHONE_NUMBER_ID,
        )

    def _carrito(self):
        with self.Session() as db:
            return db.scalar(select(CarritoPendiente))

    def _num_pedidos(self):
        with self.Session() as db:
            return db.scalar(select(func.count()).select_from(Pedido))

    def _ultimo_texto(self):
        return self.textos[-1][1] if self.textos else ""

    # --- tests ---------------------------------------------------------------
    def test_order_persiste_carrito_con_token_hasheado(self):
        token = self._orden()
        carrito = self._carrito()
        self.assertIsNotNone(carrito)
        self.assertEqual(
            carrito.token_hash, hashlib.sha256(token.encode()).hexdigest()
        )
        self.assertNotIn(token, carrito.lineas_json)
        self.assertGreater(carrito.expira_en, _ahora())

    def test_confirmar_crea_pedido_y_replay_no_duplica(self):
        token = self._orden()
        self._click("confirmar", token, "click-1")
        self.assertEqual(self._num_pedidos(), 1)
        self.assertIsNone(self._carrito())

        self._click("confirmar", token, "click-2")
        self.assertEqual(self._num_pedidos(), 1)
        self.assertIn("No encuentro", self._ultimo_texto())

    def test_fallo_al_crear_el_pedido_conserva_el_carrito(self):
        token = self._orden()
        with mock.patch.object(
            backend, "_generar_folio_y_ref", side_effect=RuntimeError("BD caída")
        ):
            with self.assertRaises(RuntimeError):
                self._click("confirmar", token, "click-1")
        self.assertIsNotNone(self._carrito())

        # Meta reenvía el mismo mensaje.
        self._click("confirmar", token, "click-1")
        self.assertEqual(self._num_pedidos(), 1)
        self.assertIsNone(self._carrito())

    def test_un_carrito_solo_crea_un_pedido(self):
        token = self._orden()
        lineas = [{"producto_id": self.producto_id, "cantidad": 1,
                   "precio_unitario": Decimal("50.00")}]
        orden = (self.negocio_id, TELEFONO, lineas, Decimal("50.00"))
        primero, _, _ = backend.crear_orden_y_cobrar(*orden, carrito_token=token)
        segundo, _, _ = backend.crear_orden_y_cobrar(*orden, carrito_token=token)
        self.assertIsNotNone(primero)
        self.assertIsNone(segundo)
        self.assertEqual(self._num_pedidos(), 1)

    def test_boton_viejo_no_consumo_carrito_nuevo(self):
        token_viejo = self._orden("wamid-vieja")
        token_nuevo = self._orden("wamid-nueva")

        self._click("confirmar", token_viejo, "click-viejo")
        self.assertEqual(self._num_pedidos(), 0)
        carrito = self._carrito()
        self.assertIsNotNone(carrito)
        self.assertEqual(
            carrito.token_hash,
            hashlib.sha256(token_nuevo.encode()).hexdigest(),
        )

        self._click("confirmar", token_nuevo, "click-nuevo")
        self.assertEqual(self._num_pedidos(), 1)

    def test_cancelar_token_invalido_no_borra_y_valido_si(self):
        token = self._orden()
        self._click("cancelar", "token-falso", "cancel-falso")
        self.assertIsNotNone(self._carrito())

        self._click("cancelar", token, "cancel-ok")
        self.assertIsNone(self._carrito())
        self.assertIn("Pedido cancelado", self._ultimo_texto())

    def test_carrito_expirado_no_confirma(self):
        token = self._orden()
        with self.Session() as db:
            carrito = db.scalar(select(CarritoPendiente))
            carrito.expira_en = _ahora() - timedelta(seconds=1)
            db.commit()

        self._click("confirmar", token, "click-expirado")
        self.assertEqual(self._num_pedidos(), 0)
        self.assertIn("expiró", self._ultimo_texto())

    def test_precio_cambiado_rechaza_confirmacion(self):
        token = self._orden()
        with self.Session() as db:
            db.get(Producto, self.producto_id).precio = Decimal("60.00")
            db.commit()

        self._click("confirmar", token, "click-precio")
        self.assertEqual(self._num_pedidos(), 0)
        self.assertIn("cambiaron", self._ultimo_texto())

    def test_producto_inactivo_rechaza_confirmacion(self):
        token = self._orden()
        with self.Session() as db:
            db.get(Producto, self.producto_id).activo = False
            db.commit()

        self._click("confirmar", token, "click-inactivo")
        self.assertEqual(self._num_pedidos(), 0)
        self.assertIn("cambiaron", self._ultimo_texto())

    # --- pedido sin catálogo y pago simulado ---------------------------------
    def _elegir(self, producto_id, msg_id, cantidad=1):
        self._fila(f"cantidad:{producto_id}:{cantidad}", msg_id)

    def _fila(self, id_fila, msg_id):
        backend.procesar_mensaje_whatsapp(
            {"id": msg_id, "from": TELEFONO, "type": "interactive",
             "interactive": {"type": "list_reply", "list_reply": {
                 "id": id_fila, "title": "x"}}},
            phone_number_id=PHONE_NUMBER_ID,
        )

    def _boton(self, accion):
        return next(
            i.split(":", 1)[1] for i, _ in self.botones[-1][2] if i.startswith(accion + ":")
        )

    def test_texto_ofrece_solo_productos_activos_del_negocio(self):
        with self.Session() as db:
            otro = Negocio(nombre="Otro", nombre_normalizado="otro", activo=True)
            db.add(otro)
            db.flush()
            db.add_all([
                Producto(negocio_id=otro.id, nombre="Ajeno", precio=Decimal("1"), activo=True),
                Producto(negocio_id=self.negocio_id, nombre="Viejo", precio=Decimal("1"), activo=False),
            ])
            db.commit()
        backend.procesar_mensaje_whatsapp(self._mensaje_texto("hola"), phone_number_id=PHONE_NUMBER_ID)
        self.assertEqual(self.listas, [[(f"producto:{self.producto_id}", "Taco", "$50.00")]])

    def test_sin_productos_responde_con_texto(self):
        with self.Session() as db:
            db.get(Producto, self.producto_id).activo = False
            db.commit()
        backend.procesar_mensaje_whatsapp(self._mensaje_texto("hola"), phone_number_id=PHONE_NUMBER_ID)
        self.assertEqual(self.listas, [])
        self.assertIn("no tenemos productos", self._ultimo_texto())

    def test_elegir_producto_pregunta_la_cantidad(self):
        self._fila(f"producto:{self.producto_id}", "p1")
        filas = self.listas[-1]
        self.assertEqual(len(filas), 10)
        self.assertEqual(filas[2], (f"cantidad:{self.producto_id}:3", "3", "$150.00"))
        self.assertIsNone(self._carrito())

        self._elegir(self.producto_id, "c1", 3)
        self.assertIn("3 x Taco", self.botones[-1][1])
        self.assertIn("$150.00", self.botones[-1][1])

    def test_cantidad_o_producto_invalidos_no_tocan_el_carrito(self):
        for i, id_fila in enumerate((
            f"cantidad:{self.producto_id}:0", f"cantidad:{self.producto_id}:11",
            f"cantidad:{self.producto_id}:", f"cantidad:{self.producto_id}:-2",
            "cantidad::3", "cantidad:999999:3", "producto:999999", "producto:",
        )):
            with self.subTest(id_fila):
                self._fila(id_fila, f"malo-{i}")
                self.assertIn("ya no está disponible", self.textos.pop()[1])
        self.assertIsNone(self._carrito())
        self.assertEqual((self.listas, self.botones), ([], []))

    def test_elegir_productos_los_suma_al_carrito(self):
        with self.Session() as db:
            agua = Producto(negocio_id=self.negocio_id, nombre="Agua", precio=Decimal("20"), activo=True)
            ajeno = Negocio(nombre="Otro", nombre_normalizado="otro", activo=True)
            db.add_all([agua, ajeno])
            db.flush()
            de_otro = Producto(negocio_id=ajeno.id, nombre="Ajeno", precio=Decimal("1"), activo=True)
            db.add(de_otro)
            db.commit()
            agua_id, ajeno_id = agua.id, de_otro.id
        self._elegir(self.producto_id, "e1")
        self._elegir(agua_id, "e2")
        self._elegir(self.producto_id, "e3")
        self.assertIn("2 x Taco", self.botones[-1][1])
        self.assertIn("$120.00", self.botones[-1][1])
        enviados = len(self.botones)
        self._elegir(ajeno_id, "e4")
        self.assertEqual(len(self.botones), enviados)

        self._click("agregar", "", "mas")
        self.assertEqual(len(self.listas), 1)
        self._click("confirmar", self._boton("confirmar"), "ok")
        with self.Session() as db:
            self.assertEqual(db.scalar(select(Pedido)).importe, Decimal("120.00"))
        # Un pedido nuevo empieza con el carrito vacío.
        self._elegir(agua_id, "e5")
        self.assertIn("$20.00", self.botones[-1][1])

    def test_carrito_vencido_no_se_suma(self):
        self._elegir(self.producto_id, "e1")
        with self.Session() as db:
            db.scalar(select(CarritoPendiente)).expira_en = _ahora() - timedelta(seconds=1)
            db.commit()
        self._elegir(self.producto_id, "e2")
        self.assertIn("1 x Taco", self.botones[-1][1])

    def test_pago_simulado_desde_el_chat(self):
        self._click("confirmar", self._orden(), "ok")
        pedido_id = self._boton("pagar")
        # Otro teléfono no puede pagar este pedido.
        backend.procesar_mensaje_whatsapp(
            {"id": "ajeno", "from": "5215511111111", "type": "interactive",
             "interactive": {"button_reply": {"id": f"pagar:{pedido_id}"}}},
            phone_number_id=PHONE_NUMBER_ID,
        )
        with self.Session() as db:
            self.assertEqual(db.scalar(select(Pedido)).estado, "PENDIENTE")
        self._click("pagar", pedido_id, "pago-1")
        self.assertIn("Pago recibido", self._ultimo_texto())
        with self.Session() as db:
            self.assertEqual(db.scalar(select(Pedido)).estado, "PAGADO")
        self._click("pagar", pedido_id, "pago-2")
        self.assertIn("ya no está pendiente", self._ultimo_texto())

    def test_sin_modo_simulado_el_boton_no_paga(self):
        self._click("confirmar", self._orden(), "ok")
        pedido_id = self._boton("pagar")
        backend.MODO_SIMULADO = False
        self._click("pagar", pedido_id, "pago-1")
        with self.Session() as db:
            self.assertEqual(db.scalar(select(Pedido)).estado, "PENDIENTE")

    def test_cobro_real_no_ofrece_pago_simulado(self):
        token = self._orden()
        backend.MODO_SIMULADO = False
        png = base64.b64encode(b"\x89PNG\r\n\x1a\nIEND").decode()
        with mock.patch.object(backend, "pedir_cobro_codi", return_value={"id": "q", "qrImage": png}):
            self._click("confirmar", token, "ok")
        self.assertEqual(self._num_pedidos(), 1)
        self.assertEqual(len(self.botones), 1)

    # --- estado de procesamiento del webhook -------------------------------
    def _evento(self, evento_id, estado, *, actualizado_en=None, intentos=1):
        with self.Session() as db:
            db.add(WebhookEvento(
                proveedor="whatsapp",
                evento_id=evento_id,
                tipo_evento="text",
                estado=estado,
                intentos=intentos,
                actualizado_en=actualizado_en or _ahora(),
            ))
            db.commit()

    def _mensaje_texto(self, msg_id):
        return {"id": msg_id, "from": TELEFONO, "type": "text"}

    def _estado_evento(self, evento_id):
        with self.Session() as db:
            evento = db.scalar(
                select(WebhookEvento).where(WebhookEvento.evento_id == evento_id)
            )
            return evento.estado, evento.intentos, evento.procesado_en, evento.error_detalle

    def test_evento_procesado_no_reprocesa(self):
        self._evento("wamid-procesado", "PROCESADO")
        backend.procesar_mensaje_whatsapp(
            self._mensaje_texto("wamid-procesado"), phone_number_id=PHONE_NUMBER_ID
        )
        self.assertEqual(self.textos, [])

    def test_evento_procesando_reciente_no_reprocesa(self):
        self._evento("wamid-reciente", "PROCESANDO")
        backend.procesar_mensaje_whatsapp(
            self._mensaje_texto("wamid-reciente"), phone_number_id=PHONE_NUMBER_ID
        )
        self.assertEqual(self.textos, [])

    def test_evento_error_y_claim_vencido_reprocesan(self):
        self._evento("wamid-error", "ERROR", intentos=1)
        backend.procesar_mensaje_whatsapp(
            self._mensaje_texto("wamid-error"), phone_number_id=PHONE_NUMBER_ID
        )
        estado, intentos, procesado_en, _ = self._estado_evento("wamid-error")
        self.assertEqual(estado, "PROCESADO")
        self.assertEqual(intentos, 2)
        self.assertIsNotNone(procesado_en)

        self._evento(
            "wamid-stale", "PROCESANDO",
            actualizado_en=_ahora() - timedelta(seconds=121),
        )
        backend.procesar_mensaje_whatsapp(
            self._mensaje_texto("wamid-stale"), phone_number_id=PHONE_NUMBER_ID
        )
        self.assertEqual(self._estado_evento("wamid-stale")[0], "PROCESADO")

    def test_excepcion_marca_error_y_permite_reintento(self):
        original = backend.enviar_lista

        def falla(*args):
            raise RuntimeError("boom whatsapp")

        backend.enviar_lista = falla
        try:
            with self.assertRaises(RuntimeError):
                backend.procesar_mensaje_whatsapp(
                    self._mensaje_texto("wamid-falla"),
                    phone_number_id=PHONE_NUMBER_ID,
                )
        finally:
            backend.enviar_lista = original

        estado, _, _, detalle = self._estado_evento("wamid-falla")
        self.assertEqual(estado, "ERROR")
        self.assertIn("boom whatsapp", detalle or "")

        backend.procesar_mensaje_whatsapp(
            self._mensaje_texto("wamid-falla"), phone_number_id=PHONE_NUMBER_ID
        )
        self.assertEqual(self._estado_evento("wamid-falla")[0], "PROCESADO")


if __name__ == "__main__":
    unittest.main()
