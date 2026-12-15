import os
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from werkzeug.security import generate_password_hash

import backend
from enlace_perfecto import auth
from enlace_perfecto.database import Base
from enlace_perfecto.models import Membresia, Negocio, Producto, RateLimitBucket, Usuario


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Configura TEST_DATABASE_URL apuntando a una BD PostgreSQL desechable (*test*)",
)
class TestBloque8RateLimit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(os.environ["TEST_DATABASE_URL"])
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
        cls._orig_imagen = backend.enviar_imagen
        cls._orig_simulado = backend.MODO_SIMULADO
        cls._orig_login_limit = backend.LOGIN_RATE_LIMIT
        cls._orig_order_limit = backend.ORDER_RATE_LIMIT
        cls._orig_enabled = backend.app.config.get("RATE_LIMIT_ENABLED", True)
        auth.AUTH_TOKEN_SECRET = "secreto-de-prueba-rate-limit"

    @classmethod
    def tearDownClass(cls):
        backend.SessionLocal = cls._orig_backend_session
        auth.SessionLocal = cls._orig_auth_session
        auth.AUTH_TOKEN_SECRET = cls._orig_secret
        backend.enviar_texto = cls._orig_enviar
        backend.enviar_imagen = cls._orig_imagen
        backend.MODO_SIMULADO = cls._orig_simulado
        backend.LOGIN_RATE_LIMIT = cls._orig_login_limit
        backend.ORDER_RATE_LIMIT = cls._orig_order_limit
        backend.app.config["RATE_LIMIT_ENABLED"] = cls._orig_enabled
        cls.engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)
        backend.SessionLocal = self.Session
        auth.SessionLocal = self.Session
        backend.enviar_texto = lambda tel, msg: None
        backend.enviar_imagen = lambda tel, url, pie: None
        backend.MODO_SIMULADO = True
        backend.LOGIN_RATE_LIMIT = self._orig_login_limit
        backend.ORDER_RATE_LIMIT = self._orig_order_limit
        backend.app.config["RATE_LIMIT_ENABLED"] = True

    def tearDown(self):
        backend.MODO_SIMULADO = self._orig_simulado
        backend.LOGIN_RATE_LIMIT = self._orig_login_limit
        backend.ORDER_RATE_LIMIT = self._orig_order_limit
        backend.app.config["RATE_LIMIT_ENABLED"] = True

    def _semilla(self):
        with self.Session() as db:
            usuario = Usuario(
                email="user@example.com",
                password_hash=generate_password_hash("secreto123"),
                activo=True,
            )
            db.add(usuario)
            db.flush()
            negocio = Negocio(
                nombre="Negocio RL", nombre_normalizado="negocio rl", activo=True,
            )
            db.add(negocio)
            db.flush()
            db.add(Membresia(
                usuario_id=usuario.id, negocio_id=negocio.id,
                rol="OWNER", activa=True,
            ))
            db.add(Producto(
                negocio_id=negocio.id, sku="SKU1", nombre="Taco",
                precio=Decimal("10.00"), activo=True,
            ))
            db.commit()
            return usuario.id, negocio.id

    def _login(self, email="user@example.com", password="incorrecta"):
        return backend.app.test_client().post(
            "/auth/login", json={"email": email, "password": password}
        )

    def test_login_rate_limit_por_ip_y_email(self):
        self._semilla()
        backend.LOGIN_RATE_LIMIT = 3
        estados = [self._login().status_code for _ in range(3)]
        self.assertEqual(estados, [401, 401, 401])
        self.assertEqual(self._login().status_code, 429)
        # Otro email tiene otra clave: no está limitado todavía.
        self.assertEqual(self._login(email="otro@example.com").status_code, 401)

    def test_purga_claves_vencidas_que_no_vuelven(self):
        ahora = datetime.now(timezone.utc)
        with self.Session() as db:
            for clave, edad in (("vieja", timedelta(days=2)), ("reciente", timedelta(hours=1))):
                db.add(RateLimitBucket(
                    clave_hash=clave, ventana_inicio=ahora - edad, intentos=1
                ))
            db.commit()
        self._login()
        with self.Session() as db:
            claves = db.scalars(select(RateLimitBucket.clave_hash)).all()
        self.assertNotIn("vieja", claves)
        self.assertIn("reciente", claves)
        self.assertEqual(len(claves), 2)

    def test_json_que_no_es_objeto_da_400(self):
        self._semilla()
        token = self._login(password="secreto123").get_json()["token"]
        cabecera = {"Authorization": f"Bearer {token}"}
        cliente = backend.app.test_client()
        for ruta in ("/auth/login", "/auth/register", "/api/orders",
                     "/api/pedidos/1/listo", "/api/pedidos/1/entregar"):
            for cuerpo in ([1], "texto", 5):
                with self.subTest(ruta=ruta, cuerpo=cuerpo):
                    respuesta = cliente.post(ruta, json=cuerpo, headers=cabecera)
                    self.assertEqual(respuesta.status_code, 400)
        # El cuerpo sigue siendo opcional al avanzar un pedido.
        respuesta = cliente.post("/api/pedidos/1/listo", headers=cabecera)
        self.assertEqual(respuesta.get_json()["error"], "Pedido no encontrado")

    def test_rate_limit_desactivado_por_config(self):
        self._semilla()
        backend.LOGIN_RATE_LIMIT = 1
        backend.app.config["RATE_LIMIT_ENABLED"] = False
        estados = [self._login().status_code for _ in range(3)]
        self.assertEqual(estados, [401, 401, 401])

    def test_orders_rate_limit_por_usuario(self):
        _, negocio_id = self._semilla()
        backend.ORDER_RATE_LIMIT = 2
        login = self._login(password="secreto123")
        self.assertEqual(login.status_code, 200, login.get_json())
        cabecera = {"Authorization": f"Bearer {login.get_json()['token']}"}
        cuerpo = {
            "telefono": "5219990000000",
            "negocio_id": negocio_id,
            "items": [{"sku": "SKU1", "cantidad": 1}],
        }
        cliente = backend.app.test_client()
        estados = [
            cliente.post("/api/orders", json=cuerpo, headers=cabecera).status_code
            for _ in range(3)
        ]
        self.assertEqual(estados, [201, 201, 429])


if __name__ == "__main__":
    unittest.main()
