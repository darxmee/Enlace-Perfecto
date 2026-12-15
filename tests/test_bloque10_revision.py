import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest import mock

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import backend
from enlace_perfecto import auth
from enlace_perfecto.database import Base
from enlace_perfecto.models import Membresia, Negocio, PagoEnRevision, Pedido, Usuario

AVISO = "Recibimos tu pago y el negocio lo está revisando."


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Configura TEST_DATABASE_URL apuntando a una BD PostgreSQL desechable (*test*)",
)
class TestPagosEnRevision(unittest.TestCase):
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
        for objeto, nombre, valor in (
            (backend, "SessionLocal", self.Session),
            (auth, "SessionLocal", self.Session),
            (auth, "AUTH_TOKEN_SECRET", "secreto-revision"),
            (backend, "enviar_texto", lambda tel, msg: self.textos.append(msg)),
        ):
            parche = mock.patch.object(objeto, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)
        with self.Session() as db:
            negocio = Negocio(nombre="Uno", nombre_normalizado="uno", activo=True)
            db.add(negocio)
            db.commit()
            self.negocio_id = negocio.id

    def _pedido(self, estado="PENDIENTE", *, vencido=False, num_ref="1234567"):
        ahora = datetime.now(timezone.utc)
        with self.Session() as db:
            pedido = Pedido(
                negocio_id=self.negocio_id, folio=f"F{num_ref}", num_ref=num_ref,
                telefono_cliente="5219990000000", importe=Decimal("50.00"),
                estado=estado, creado_en=ahora,
                expira_en=ahora + timedelta(minutes=-1 if vencido else 5),
            )
            db.add(pedido)
            db.commit()
            return pedido.id

    def _pagar(self, monto="50.00", *, tx="tx-1", evento="evt-1", ref="1234567"):
        return backend.marcar_como_pagado(
            ref, monto, transaction_id=tx, evento_webhook_id=evento
        )

    def _estado(self, pedido_id):
        with self.Session() as db:
            return db.get(Pedido, pedido_id).estado

    def _revision(self):
        with self.Session() as db:
            return db.scalars(select(PagoEnRevision)).all()

    def _verificar_en_revision(self, pedido_id, estado):
        self.assertEqual(self._estado(pedido_id), estado)
        pagos = self._revision()
        self.assertEqual(len(pagos), 1)
        self.assertEqual(pagos[0].pedido_id, pedido_id)
        self.assertEqual(pagos[0].negocio_id, self.negocio_id)
        self.assertEqual(self.textos, [AVISO])
        return pagos[0]

    def test_tardio(self):
        pedido_id = self._pedido(vencido=True)
        self.assertFalse(self._pagar()[0])
        pago = self._verificar_en_revision(pedido_id, "EXPIRADA")
        self.assertEqual(pago.monto, Decimal("50.00"))
        self.assertEqual(pago.transaction_id, "tx-1")
        self.assertIn("vigencia", pago.motivo)

    def test_monto_distinto(self):
        pedido_id = self._pedido()
        self.assertFalse(self._pagar("49.99")[0])
        pago = self._verificar_en_revision(pedido_id, "PENDIENTE")
        self.assertEqual(pago.monto, Decimal("49.99"))

    def test_monto_ilegible(self):
        for i, monto in enumerate(("abc", None, "NaN", "Infinity", "1e15")):
            with self.subTest(monto=monto):
                self.textos.clear()
                ref = f"200000{i}"
                self._pedido(num_ref=ref)
                self.assertFalse(
                    self._pagar(monto, tx=f"tx-{i}", evento=f"e-{i}", ref=ref)[0]
                )
                with self.Session() as db:
                    pago = db.scalar(
                        select(PagoEnRevision).where(PagoEnRevision.num_ref == ref)
                    )
                self.assertIsNotNone(pago)
                self.assertIsNone(pago.monto)
                self.assertEqual(self.textos, [AVISO])

    def test_pedido_expirado_o_cancelado(self):
        for i, estado in enumerate(("EXPIRADA", "CANCELADA")):
            with self.subTest(estado):
                ref = f"300000{i}"
                pedido_id = self._pedido(estado, num_ref=ref)
                self.assertFalse(self._pagar(tx=f"t{i}", evento=f"e{i}", ref=ref)[0])
                self.assertEqual(self._estado(pedido_id), estado)
                self.assertEqual(len(self._revision()), i + 1)
                self.assertEqual(len(self.textos), i + 1)

    def test_segundo_pago_con_otra_transaccion(self):
        for i, estado in enumerate(("PAGADO", "LISTO", "ENTREGADO")):
            with self.subTest(estado):
                ref = f"400000{i}"
                pedido_id = self._pedido(estado, num_ref=ref)
                self.assertFalse(self._pagar(tx=f"t{i}", evento=f"e{i}", ref=ref)[0])
                self.assertEqual(self._estado(pedido_id), estado)
                self.assertEqual(len(self._revision()), i + 1)

    def test_misma_transaccion_otro_evento_se_ignora(self):
        self._pedido()
        self.assertTrue(self._pagar()[0])
        self.textos.clear()
        self.assertFalse(self._pagar(evento="evt-2")[0])
        self.assertFalse(self._pagar()[0])
        self.assertEqual(self._revision(), [])
        self.assertEqual(self.textos, [])

    def test_referencia_desconocida(self):
        with self.assertLogs("enlace_perfecto.services.pedidos", "ERROR") as registro:
            self.assertFalse(self._pagar(ref="7654321")[0])
        self.assertIn("pago_sin_pedido", registro.output[0])
        self.assertNotIn("7654321", registro.output[0])
        pago, = self._revision()
        self.assertIsNone(pago.negocio_id)
        self.assertIsNone(pago.pedido_id)
        self.assertEqual(pago.num_ref, "7654321")
        self.assertEqual(self.textos, [])

    def test_avisos_simultaneos_sin_pedido_no_se_duplican(self):
        with ThreadPoolExecutor(8) as hilos:
            for ronda in range(5):
                list(hilos.map(
                    lambda i: self._pagar(ref="7654321", tx=f"tx-{ronda}", evento=f"e-{ronda}-{i}"),
                    range(8),
                ))
        self.assertEqual(len(self._revision()), 5)

    def test_textos_demasiado_largos_se_conservan_recortados(self):
        for _ in range(2):
            self.assertFalse(self._pagar(ref="9" * 300, tx="t" * 300, evento="e" * 300)[0])
        pago, = self._revision()
        self.assertEqual(len(pago.num_ref), 100)

    def test_mismo_aviso_dos_veces(self):
        self._pedido("EXPIRADA")
        self._pagar()
        self._pagar()
        self._pagar(evento="evt-2")
        self.assertEqual(len(self._revision()), 1)
        self.assertEqual(self.textos, [AVISO])

    def test_reintento_correcto_limpia_revision(self):
        pedido_id = self._pedido()
        self.assertFalse(self._pagar("49.00")[0])
        self.assertTrue(self._pagar("50.00")[0])
        self.assertEqual(self._estado(pedido_id), "PAGADO")
        self.assertEqual(self._revision(), [])

    def test_listado_permisos(self):
        with self.Session() as db:
            otro = Negocio(nombre="Dos", nombre_normalizado="dos", activo=True)
            db.add(otro)
            usuarios = [
                Usuario(email=f"{n}@x.mx", password_hash="x", activo=True)
                for n in ("owner", "worker", "ajeno")
            ]
            db.add_all(usuarios)
            db.flush()
            for usuario, negocio_id, rol in zip(
                usuarios, (self.negocio_id, self.negocio_id, otro.id),
                ("OWNER", "WORKER", "OWNER"),
            ):
                db.add(Membresia(
                    usuario_id=usuario.id, negocio_id=negocio_id, rol=rol, activa=True
                ))
            db.commit()
            ids = [u.id for u in usuarios]
        self._pedido()
        self._pagar("49.00")
        self._pagar(tx="tx-x", evento="evt-x", ref="9999999")
        cliente = backend.app.test_client()
        ruta = f"/api/negocios/{self.negocio_id}/pagos-en-revision"
        for usuario_id, codigo in zip(ids, (200, 200, 403)):
            respuesta = cliente.get(
                ruta, headers={"Authorization": f"Bearer {auth.crear_token(usuario_id)}"}
            )
            self.assertEqual(respuesta.status_code, codigo)
            if codigo == 200:
                pago, = respuesta.get_json()
                self.assertEqual(pago["folio"], "F1234567")
                self.assertEqual(pago["monto_esperado"], 50.0)
                self.assertEqual(pago["monto_recibido"], 49.0)
                self.assertIn("monto distinto", pago["motivo"])
                self.assertIsNotNone(datetime.fromisoformat(pago["recibido"]).tzinfo)
        self.assertEqual(cliente.get(ruta).status_code, 401)


if __name__ == "__main__":
    unittest.main()
