import contextlib
import io
import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import mock

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import backend
import demo
from enlace_perfecto.database import Base
from enlace_perfecto.models import Negocio, PagoEnRevision, Pedido, Producto
from enlace_perfecto.services import pedidos as pedidos_service

SECRETO = "whsec_MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="


def _sin_bd():
    raise AssertionError("no debía tocar la BD")


class TestGuardasDemo(unittest.TestCase):
    def _main(self, argv, **cambios):
        error = io.StringIO()
        with contextlib.ExitStack() as pila:
            for nombre, valor in {"SessionLocal": _sin_bd, **cambios}.items():
                pila.enter_context(mock.patch.object(backend, nombre, valor))
            pila.enter_context(contextlib.redirect_stderr(error))
            return demo.main(argv), error.getvalue()

    def test_se_niega_en_produccion(self):
        for accion in ("pedido", "pago", "reiniciar"):
            codigo, error = self._main([accion], ES_PRODUCCION=True, MODO_SIMULADO=True)
            self.assertNotEqual(codigo, 0)
            self.assertIn("producción", error)

    def test_pago_exige_simulado(self):
        for accion in ("pago", "reiniciar"):
            codigo, error = self._main([accion], ES_PRODUCCION=False, MODO_SIMULADO=False)
            self.assertNotEqual(codigo, 0)
            self.assertIn("MODO_SIMULADO", error)


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Configura TEST_DATABASE_URL apuntando a una BD PostgreSQL desechable (*test*)",
)
class TestDemoBD(unittest.TestCase):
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
        cliente = backend.app.test_client()
        self.urls = []

        def enviar(url, *, data, headers, timeout):
            self.urls.append(url)
            return cliente.post("/webhooks/pey", data=data, headers=headers)

        self.textos = []
        for objeto, nombre, valor in (
            (backend, "SessionLocal", self.Session),
            (backend, "ES_PRODUCCION", False),
            (backend, "MODO_SIMULADO", True),
            (backend, "PEY_WEBHOOK_SECRET", SECRETO),
            (backend, "enviar_texto", lambda tel, msg: self.textos.append(tel)),
            (backend, "enviar_imagen", lambda tel, png, pie: False),
            (demo.requests, "post", enviar),
        ):
            parche = mock.patch.object(objeto, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)

    def _negocio(self, nombre="Uno", productos=4):
        with self.Session() as db:
            negocio = Negocio(nombre=nombre, nombre_normalizado=nombre.lower(), activo=True)
            db.add(negocio)
            db.flush()
            for i in range(productos):
                db.add(Producto(
                    negocio_id=negocio.id, nombre=f"P{i}", precio=Decimal("10.00"),
                    sku=f"S{i}" if i % 2 else None, activo=True,
                ))
            db.commit()
            return negocio.id

    def _main(self, *argv):
        salida, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(error):
            codigo = demo.main(list(argv))
        return codigo, salida.getvalue(), error.getvalue()

    def _pedido(self):
        with self.Session() as db:
            return db.scalar(select(Pedido))

    def test_aviso_firmado_es_aceptado(self):
        self._negocio()
        codigo, _, error = self._main("pedido")
        self.assertEqual(codigo, 0, error)
        self.assertEqual(self._pedido().importe, Decimal("30.00"))
        self.assertEqual(self.textos, [])

        with mock.patch.dict(os.environ, {"PORT": "5055"}):
            codigo, _, error = self._main("pago")
        self.assertEqual(codigo, 0, error)
        self.assertEqual(self.urls, ["http://127.0.0.1:5055/webhooks/pey"])
        self.assertEqual(self._pedido().estado, "PAGADO")

    def test_telefono_explicito_recibe_aviso(self):
        self._negocio()
        self.assertEqual(self._main("pedido", "--telefono", "5215512345678")[0], 0)
        self.assertEqual(self.textos, ["5215512345678"])
        self.assertNotEqual(self._main("pedido", "--telefono", "abc")[0], 0)

    def test_reiniciar_deja_solo_ventas_de_ejemplo(self):
        uno = self._negocio()
        dos = self._negocio("Dos")
        self._main("pedido", "--negocio", str(uno))
        self._main("pago", "--monto", "1", "--negocio", str(uno))
        self._main("pedido", "--negocio", str(dos))
        previo = self._pedido().num_ref

        # Sin confirmar no borra nada.
        codigo, _, error = self._main("reiniciar", "--negocio", str(uno))
        self.assertNotEqual(codigo, 0)
        self.assertIn("--confirmar", error)
        self.assertEqual(self._pedido().num_ref, previo)

        codigo, _, error = self._main("reiniciar", "--negocio", str(uno), "--confirmar")
        self.assertEqual(codigo, 0, error)
        ahora = datetime.now(timezone.utc)
        with self.Session() as db:
            pedidos = db.scalars(
                select(Pedido).where(Pedido.negocio_id == uno).order_by(Pedido.id)
            ).all()
            self.assertNotIn(previo, [p.num_ref for p in pedidos])
            self.assertEqual(pedidos[0].folio, f"EP-{uno}-0001")
            self.assertIsNone(db.scalar(select(PagoEnRevision)))
            self.assertEqual(
                len(db.scalars(select(Pedido).where(Pedido.negocio_id == dos)).all()), 1
            )
            pagados = [p.pagado_en for p in pedidos]
            self.assertEqual(pagados, sorted(pagados))
            self.assertTrue(all(p.creado_en < p.pagado_en < ahora for p in pedidos))
            self.assertEqual({(ahora - fecha).days for fecha in pagados}, set(range(7)))
            detalle = pedidos_service.detalle_de_pedido(db, pedidos[0])
            self.assertEqual(
                [p["estado"] for p in detalle["pasos"]],
                ["PENDIENTE", "PAGADO", "LISTO", "ENTREGADO"],
            )
            self.assertEqual(
                sum(linea["subtotal"] for linea in detalle["lineas"]), float(pedidos[0].importe)
            )
        # Se puede repetir y seguir vendiendo después.
        self.assertEqual(self._main("reiniciar", "--negocio", str(uno), "--confirmar")[0], 0)
        self.assertEqual(self._main("pedido", "--negocio", str(uno))[0], 0)

    def test_reiniciar_no_borra_cobros_reales(self):
        self._negocio()
        for respuesta in (None, '{"id": "qr-real"}'):
            with self.subTest(respuesta):
                self._main("pedido")
                with self.Session() as db:
                    db.scalar(select(Pedido)).pey_respuesta_json = respuesta
                    db.commit()
                codigo, _, error = self._main("reiniciar", "--confirmar")
                self.assertNotEqual(codigo, 0)
                self.assertIn("reales", error)
                self.assertIsNotNone(self._pedido())

    def test_monto_distinto_va_a_revision(self):
        self._negocio()
        self._main("pedido")
        self.assertEqual(self._main("pago", "--monto", "1")[0], 0)
        self.assertEqual(self._pedido().estado, "PENDIENTE")
        with self.Session() as db:
            self.assertEqual(db.scalar(select(PagoEnRevision)).monto, Decimal("1.00"))

    def test_ref_desconocida(self):
        self._negocio()
        self._main("pedido")
        with self.Session() as db:
            db.scalar(select(Pedido)).codi_qr_id = "qr-1"
            db.commit()
        self.assertEqual(self._main("pago", "--ref", "0000001")[0], 0)
        self.assertEqual(self._pedido().estado, "PENDIENTE")
        with self.Session() as db:
            pago = db.scalar(select(PagoEnRevision))
            self.assertIsNone(pago.pedido_id)

    def test_errores_claros(self):
        def falla(texto, *argv):
            codigo, _, error = self._main(*argv)
            self.assertNotEqual(codigo, 0)
            self.assertIn(texto, error)

        falla("negocio", "pedido")
        uno = self._negocio(productos=0)
        falla("productos", "pedido")
        falla("pendiente", "pago")
        self._negocio("Dos")
        falla("--negocio", "pedido")
        falla("productos", "pedido", "--negocio", str(uno))
        falla("negocio", "pedido", "--negocio", "999")

    def test_pedido_vencido_no_cuenta_como_pendiente(self):
        self._negocio()
        self._main("pedido")
        with self.Session() as db:
            db.scalar(select(Pedido)).expira_en = datetime.now(timezone.utc) - timedelta(1)
            db.commit()
        self.assertNotEqual(self._main("pago")[0], 0)

    def test_servidor_apagado_o_firma_rechazada(self):
        self._negocio()
        self._main("pedido")
        with mock.patch.object(
            demo.requests, "post", side_effect=demo.requests.ConnectionError()
        ):
            codigo, _, error = self._main("pago")
        self.assertNotEqual(codigo, 0)
        self.assertIn("servidor", error)
        with mock.patch.object(backend, "PEY_WEBHOOK_SECRET", ""):
            codigo, _, error = self._main("pago")
        self.assertNotEqual(codigo, 0)
        self.assertIn("PEY_WEBHOOK_SECRET", error)


if __name__ == "__main__":
    unittest.main()
