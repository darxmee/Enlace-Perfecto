import os
import unittest
from decimal import Decimal
from unittest import mock

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import backend
from enlace_perfecto import auth
from enlace_perfecto.database import Base
from enlace_perfecto.models import CuentaCobro, Membresia, Negocio, Producto, Usuario


@unittest.skipUnless(
    os.getenv("TEST_DATABASE_URL"),
    "Configura TEST_DATABASE_URL apuntando a una BD PostgreSQL desechable (*test*)",
)
class TestConfiguracionNegocio(unittest.TestCase):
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
        for objeto, nombre, valor in (
            (backend, "SessionLocal", self.Session),
            (auth, "SessionLocal", self.Session),
            (auth, "AUTH_TOKEN_SECRET", "secreto-config"),
        ):
            parche = mock.patch.object(objeto, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)
        with self.Session() as db:
            uno = Negocio(nombre="Uno", nombre_normalizado="uno", activo=True)
            dos = Negocio(nombre="Dos", nombre_normalizado="dos", activo=True)
            usuarios = {
                n: Usuario(email=f"{n}@x.mx", password_hash="x", activo=True)
                for n in ("owner", "worker", "ajeno")
            }
            db.add_all([uno, dos, *usuarios.values()])
            db.flush()
            for nombre, negocio, rol in (
                ("owner", uno, "OWNER"), ("worker", uno, "WORKER"), ("ajeno", dos, "OWNER"),
            ):
                db.add(Membresia(
                    usuario_id=usuarios[nombre].id, negocio_id=negocio.id,
                    rol=rol, activa=True,
                ))
            db.commit()
            self.uno, self.dos = uno.id, dos.id
            self.tokens = {n: auth.crear_token(u.id) for n, u in usuarios.items()}
        self.cliente = backend.app.test_client()

    def _pedir(self, metodo, ruta, datos=None, *, como="owner", negocio=None):
        cabeceras = {"Authorization": f"Bearer {self.tokens[como]}"} if como else {}
        return self.cliente.open(
            f"/api/negocios/{negocio or self.uno}/{ruta}",
            method=metodo, json=datos, headers=cabeceras,
        )

    def _producto(self, **cambios):
        return {"nombre": "Taco", "sku": "T1", "precio": "25.00", "activo": True, **cambios}

    def _crear(self, **cambios):
        respuesta = self._pedir("POST", "productos", self._producto(**cambios))
        self.assertEqual(respuesta.status_code, 201, respuesta.get_json())
        return respuesta.get_json()

    def test_permisos(self):
        producto = self._crear()
        conexiones = {"whatsapp_phone_number_id": "1", "bank_account_id": "b"}
        for metodo, ruta, datos in (
            ("GET", "configuracion", None),
            ("PUT", "configuracion", conexiones),
            ("POST", "productos", self._producto(nombre="Otro", sku=None)),
            ("PUT", f"productos/{producto['id']}", self._producto(precio="1")),
        ):
            for como, codigo in ((None, 401), ("worker", 403), ("ajeno", 403)):
                with self.subTest(metodo=metodo, ruta=ruta, como=como):
                    respuesta = self._pedir(metodo, ruta, datos, como=como)
                    self.assertEqual(respuesta.status_code, codigo)
        config = self._pedir("GET", "configuracion").get_json()
        self.assertEqual(config, {
            "productos": [producto],
            "whatsapp_phone_number_id": None,
            "bank_account_id": None,
        })

    def test_crear_editar_desactivar(self):
        producto = self._crear()
        self.assertEqual(
            producto,
            {"id": producto["id"], "nombre": "Taco", "sku": "T1",
             "precio": "25.00", "activo": True},
        )
        respuesta = self._pedir(
            "PUT", f"productos/{producto['id']}",
            self._producto(nombre=" Taco doble ", precio="30.5", activo=False),
        )
        self.assertEqual(respuesta.status_code, 200)
        esperado = {**producto, "nombre": "Taco doble", "precio": "30.50", "activo": False}
        self.assertEqual(respuesta.get_json(), esperado)
        self.assertEqual(
            self._pedir("GET", "configuracion").get_json()["productos"], [esperado]
        )
        with self.Session() as db:
            lineas, _, _ = backend.armar_lineas_desde_bd(
                db, self.uno, [{"sku": "T1", "cantidad": 1}]
            )
        self.assertEqual(lineas, [])

    def test_precios(self):
        for i, precio in enumerate(("25", "25.5", "0.01", "99999.99")):
            creado = self._crear(nombre=f"P{i}", sku=None, precio=precio)
            self.assertEqual(Decimal(creado["precio"]), Decimal(precio))
        for precio in (
            "0", "0.00", "-1", "25.555", "25,50", "1e2", "NaN", "100000", "", "٢٥",
            "25\n", None, True, 25, [],
        ):
            with self.subTest(precio=precio):
                respuesta = self._pedir(
                    "POST", "productos", self._producto(nombre="X", sku=None, precio=precio)
                )
                self.assertEqual(respuesta.status_code, 400)
                self.assertTrue(respuesta.get_json()["error"])

    def test_nombre_y_sku(self):
        for cambios in (
            {"nombre": " "}, {"nombre": "x" * 151}, {"nombre": None}, {"nombre": "a\x00b"},
            {"nombre": "a\ud800"},
            {"sku": "x" * 65}, {"sku": 5}, {"activo": "si"},
        ):
            with self.subTest(cambios=cambios):
                respuesta = self._pedir("POST", "productos", self._producto(**cambios))
                self.assertEqual(respuesta.status_code, 400)
        self.assertIsNone(self._crear(nombre="Sin SKU", sku=" ")["sku"])
        self._crear()
        for cambios in ({"sku": "T2"}, {"nombre": "Otro"}, {"nombre": "TACO", "sku": "T3"}):
            with self.subTest(cambios=cambios):
                respuesta = self._pedir("POST", "productos", self._producto(**cambios))
                self.assertEqual(respuesta.status_code, 409)

    def test_desactivar_no_restaura_otros_datos(self):
        producto = self._crear()
        ruta = f"productos/{producto['id']}"
        self._pedir("PUT", ruta, self._producto(precio="90.00"))
        respuesta = self._pedir("PUT", ruta, {"activo": False})
        self.assertEqual(
            respuesta.get_json(), {**producto, "precio": "90.00", "activo": False}
        )

    def test_identificador_fuera_de_rango(self):
        cabeceras = {"Authorization": f"Bearer {self.tokens['owner']}"}
        self.assertEqual(
            self._pedir("PUT", f"productos/{10**12}", self._producto()).status_code, 404
        )
        for ruta, metodo in (("qr", "GET"), ("listo", "POST"), ("entregar", "POST")):
            respuesta = self.cliente.open(
                f"/api/pedidos/{10**12}/{ruta}", method=metodo, headers=cabeceras
            )
            self.assertEqual(respuesta.status_code, 404, ruta)

    def test_total_excesivo(self):
        for i in (1, 2):
            self._crear(nombre=f"Caro {i}", sku=f"C{i}", precio="99999.99")
        with mock.patch.object(backend, "MODO_SIMULADO", True):
            respuesta = self.cliente.post(
                "/api/orders",
                json={"negocio_id": self.uno, "telefono": "5219990000000",
                      "items": [{"sku": f"C{i}", "cantidad": 1000} for i in (1, 2)]},
                headers={"Authorization": f"Bearer {self.tokens['owner']}"},
            )
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("total", respuesta.get_json()["error"])

    def test_total_excesivo_por_whatsapp_se_avisa(self):
        for i in (1, 2):
            self._crear(nombre=f"Caro {i}", sku=f"C{i}", precio="99999.99")
        self._pedir("PUT", "configuracion",
                    {"whatsapp_phone_number_id": "555", "bank_account_id": "b"})
        textos = []
        with mock.patch.object(backend, "enviar_texto", lambda tel, msg: textos.append(msg)):
            backend.procesar_mensaje_whatsapp(
                {"id": "m1", "from": "5219990000000", "type": "order", "order": {
                    "product_items": [
                        {"product_retailer_id": f"C{i}", "quantity": 1000} for i in (1, 2)
                    ]}},
                phone_number_id="555",
            )
        self.assertEqual(len(textos), 1)
        self.assertIn("demasiado grande", textos[0])

    def test_editar_puede_cambiar_mayusculas_del_mismo_producto(self):
        producto = self._crear()
        respuesta = self._pedir(
            "PUT", f"productos/{producto['id']}", self._producto(nombre="TACO")
        )
        self.assertEqual(respuesta.status_code, 200)

    def test_cuerpo_que_no_es_objeto(self):
        for datos in ([], "x", None):
            self.assertEqual(self._pedir("POST", "productos", datos).status_code, 400)
            self.assertEqual(self._pedir("PUT", "configuracion", datos).status_code, 400)

    def test_producto_ajeno(self):
        producto = self._crear()
        respuesta = self._pedir(
            "PUT", f"productos/{producto['id']}", self._producto(precio="1"),
            como="ajeno", negocio=self.dos,
        )
        self.assertEqual(respuesta.status_code, 404)
        with self.Session() as db:
            self.assertEqual(db.get(Producto, producto["id"]).precio, Decimal("25.00"))

    def test_conexiones(self):
        datos = {"whatsapp_phone_number_id": "555", "bank_account_id": "01BANK"}
        respuesta = self._pedir("PUT", "configuracion", datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.get_json(), {**datos, "productos": []})
        with self.Session() as db:
            self.assertEqual(db.scalar(select(CuentaCobro)).estado, "ACTIVE")

        for choque in ({**datos, "bank_account_id": "otra"},
                       {**datos, "whatsapp_phone_number_id": "556"}):
            respuesta = self._pedir(
                "PUT", "configuracion", choque, como="ajeno", negocio=self.dos
            )
            self.assertEqual(respuesta.status_code, 409)

        vacio = self._pedir("PUT", "configuracion", {**datos, "whatsapp_phone_number_id": ""})
        self.assertIsNone(vacio.get_json()["whatsapp_phone_number_id"])
        for malo in ({**datos, "bank_account_id": ""}, {**datos, "bank_account_id": "a b"},
                     {**datos, "whatsapp_phone_number_id": 5},
                     {"whatsapp_phone_number_id": "555"}):
            with self.subTest(malo=malo):
                respuesta = self._pedir("PUT", "configuracion", malo)
                self.assertEqual(respuesta.status_code, 400)


if __name__ == "__main__":
    unittest.main()
