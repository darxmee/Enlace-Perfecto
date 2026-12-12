import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from werkzeug.security import generate_password_hash

import auth
import backend
from database import Base
from models import Membresia, Negocio, Pedido, Producto, Usuario


def _ahora():
    return datetime.now(timezone.utc)


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Configura TEST_DATABASE_URL apuntando a una BD PostgreSQL desechable (*test*)",
)
class TestBloque3Auth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = os.environ["TEST_DATABASE_URL"]
        cls.engine = create_engine(url)
        db_name = (cls.engine.url.database or "").lower()
        if "test" not in db_name:
            raise unittest.SkipTest(
                f"TEST_DATABASE_URL debe apuntar a una BD de pruebas; recibida: {db_name!r}"
            )
        cls.Session = sessionmaker(bind=cls.engine, expire_on_commit=False)
        cls._orig_backend_session = backend.SessionLocal
        cls._orig_auth_session = auth.SessionLocal
        cls._orig_secret = auth.AUTH_TOKEN_SECRET
        cls._orig_enviar = backend.enviar_texto
        cls._orig_simulado = backend.MODO_SIMULADO
        auth.AUTH_TOKEN_SECRET = "secreto-de-prueba-bloque3"

    @classmethod
    def tearDownClass(cls):
        backend.SessionLocal = cls._orig_backend_session
        auth.SessionLocal = cls._orig_auth_session
        auth.AUTH_TOKEN_SECRET = cls._orig_secret
        backend.enviar_texto = cls._orig_enviar
        backend.MODO_SIMULADO = cls._orig_simulado
        cls.engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)
        backend.SessionLocal = self.Session
        auth.SessionLocal = self.Session
        self.enviados = []
        backend.enviar_texto = lambda tel, msg: self.enviados.append((tel, msg))
        backend.MODO_SIMULADO = True  # no llamar a Pey en pruebas
        self._seq = 0

    def tearDown(self):
        backend.MODO_SIMULADO = self._orig_simulado
        backend.enviar_texto = self._orig_enviar

    # --- helpers de seed -------------------------------------------------
    def _usuario(self, email, *, activo=True, password="secreto123"):
        with self.Session() as db:
            usuario = Usuario(
                email=email,
                password_hash=generate_password_hash(password),
                activo=activo,
            )
            db.add(usuario)
            db.commit()
            db.refresh(usuario)
            return usuario.id

    def _negocio_con_membresia(self, usuario_id, *, rol="OWNER", activa=True):
        self._seq += 1
        with self.Session() as db:
            negocio = Negocio(
                nombre=f"Negocio {self._seq}",
                nombre_normalizado=f"negocio {self._seq}",
                activo=True,
            )
            db.add(negocio)
            db.flush()
            if usuario_id is not None:
                db.add(Membresia(
                    usuario_id=usuario_id, negocio_id=negocio.id,
                    rol=rol, activa=activa,
                ))
            db.commit()
            db.refresh(negocio)
            return negocio.id

    def _pedido(self, negocio_id, *, folio, estado="PAGADO"):
        ahora = _ahora()
        with self.Session() as db:
            pedido = Pedido(
                negocio_id=negocio_id,
                folio=folio,
                num_ref=f"REF-{folio}",
                telefono_cliente="5219990000000",
                importe=Decimal("50.00"),
                estado=estado,
                creado_en=ahora,
                expira_en=ahora + timedelta(minutes=5),
            )
            db.add(pedido)
            db.commit()
            db.refresh(pedido)
            return pedido.id

    def _login(self, email, password="secreto123"):
        return backend.app.test_client().post(
            "/auth/login", json={"email": email, "password": password}
        )

    def _cabecera(self, email):
        respuesta = self._login(email)
        self.assertEqual(respuesta.status_code, 200, respuesta.get_json())
        token = respuesta.get_json()["token"]
        return {"Authorization": f"Bearer {token}"}

    # --- login ------------------------------------------------------------
    def test_login_ok_y_credenciales_invalidas(self):
        self._usuario("Dueno@Example.com")
        self._usuario("inactivo@example.com", activo=False)

        ok = self._login("dueno@example.com")
        self.assertEqual(ok.status_code, 200)
        self.assertIn("token", ok.get_json())

        self.assertEqual(self._login("dueno@example.com", "mal").status_code, 401)
        self.assertEqual(self._login("nadie@example.com").status_code, 401)
        self.assertEqual(self._login("inactivo@example.com").status_code, 401)
        self.assertEqual(
            backend.app.test_client().post("/auth/login", json={}).status_code, 401
        )

    def test_endpoints_sin_token_rechazan(self):
        cliente = backend.app.test_client()
        self.assertEqual(cliente.get("/api/pedidos").status_code, 401)
        self.assertEqual(
            cliente.post("/api/orders", json={"negocio_id": 1}).status_code, 401
        )
        self.assertEqual(cliente.post("/api/pedidos/1/entregar", json={}).status_code, 401)
        self.assertEqual(
            cliente.get("/api/pedidos", headers={"Authorization": "Bearer basura"}).status_code,
            401,
        )

    # --- aislamiento por tenant ------------------------------------------
    def test_listar_pedidos_solo_negocios_propios(self):
        uid_a = self._usuario("a@example.com")
        uid_b = self._usuario("b@example.com")
        neg_a = self._negocio_con_membresia(uid_a)
        neg_b = self._negocio_con_membresia(uid_b)
        self._pedido(neg_a, folio="FOLIO-A")
        self._pedido(neg_b, folio="FOLIO-B")

        cabecera = self._cabecera("a@example.com")
        cliente = backend.app.test_client()

        todos = cliente.get("/api/pedidos", headers=cabecera)
        self.assertEqual(todos.status_code, 200)
        folios = [p["folio"] for p in todos.get_json()]
        self.assertEqual(folios, ["FOLIO-A"])

        self.assertEqual(
            cliente.get(f"/api/pedidos?negocio_id={neg_b}", headers=cabecera).status_code,
            403,
        )
        propios = cliente.get(
            f"/api/pedidos?negocio_id={neg_a}", headers=cabecera
        )
        self.assertEqual(len(propios.get_json()), 1)

    def test_entregar_usa_identidad_del_token_no_del_body(self):
        uid_a = self._usuario("a@example.com")
        uid_b = self._usuario("b@example.com")
        neg_a = self._negocio_con_membresia(uid_a)
        neg_b = self._negocio_con_membresia(uid_b)
        pedido_a = self._pedido(neg_a, folio="FOLIO-A")
        pedido_b = self._pedido(neg_b, folio="FOLIO-B")

        cliente = backend.app.test_client()
        cabecera_a = self._cabecera("a@example.com")

        # El body dice usuario B, pero el token manda: entrega como A.
        respuesta = cliente.post(
            f"/api/pedidos/{pedido_a}/entregar",
            json={"usuario_id": uid_b, "negocio_id": neg_a},
            headers=cabecera_a,
        )
        self.assertEqual(respuesta.status_code, 200, respuesta.get_json())

        # Pedido de otro negocio: sin acceso.
        ajeno = cliente.post(
            f"/api/pedidos/{pedido_b}/entregar",
            json={"negocio_id": neg_b},
            headers=cabecera_a,
        )
        self.assertEqual(ajeno.status_code, 403)
        with self.Session() as db:
            self.assertEqual(db.get(Pedido, pedido_b).estado, "PAGADO")

    def test_membresia_inactiva_no_da_acceso(self):
        uid = self._usuario("ex@example.com")
        neg = self._negocio_con_membresia(uid, activa=False)
        self._pedido(neg, folio="FOLIO-X")

        cabecera = self._cabecera("ex@example.com")
        respuesta = backend.app.test_client().get("/api/pedidos", headers=cabecera)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.get_json(), [])

    def test_crear_orden_exige_membresia_y_usa_productos_del_negocio(self):
        uid = self._usuario("a@example.com")
        neg = self._negocio_con_membresia(uid)
        otro = self._negocio_con_membresia(None)
        with self.Session() as db:
            db.add(Producto(
                negocio_id=neg, sku="SKU1", nombre="Taco", precio=Decimal("25.00"),
                activo=True,
            ))
            db.commit()

        cabecera = self._cabecera("a@example.com")
        cliente = backend.app.test_client()
        cuerpo = {
            "telefono": "5219990000000",
            "items": [{"sku": "SKU1", "cantidad": 2}],
        }

        prohibida = cliente.post(
            "/api/orders", json={**cuerpo, "negocio_id": otro}, headers=cabecera
        )
        self.assertEqual(prohibida.status_code, 403)

        creada = cliente.post(
            "/api/orders", json={**cuerpo, "negocio_id": neg}, headers=cabecera
        )
        self.assertEqual(creada.status_code, 201, creada.get_json())
        self.assertEqual(creada.get_json()["total"], 50.0)


if __name__ == "__main__":
    unittest.main()
