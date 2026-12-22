import os
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from werkzeug.security import generate_password_hash

import backend
from enlace_perfecto import auth
from enlace_perfecto.database import Base
from enlace_perfecto.models import (
    CarritoPendiente, Membresia, Negocio, Pedido, PedidoItem, Producto, Usuario,
)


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
        imagen = mock.patch.object(backend, "enviar_imagen", return_value=False)
        imagen.start()
        self.addCleanup(imagen.stop)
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

    # --- QR del pedido -----------------------------------------------------
    def test_qr_permisos_y_estado(self):
        dueno = self._usuario("qr@example.com")
        negocio = self._negocio_con_membresia(dueno)
        ajeno = self._negocio_con_membresia(None)
        ids = {
            "ok": self._pedido(negocio, folio="QR1", estado="PENDIENTE"),
            "pagado": self._pedido(negocio, folio="QR2"),
            "vencido": self._pedido(negocio, folio="QR3", estado="PENDIENTE"),
            "sin_imagen": self._pedido(negocio, folio="QR4", estado="PENDIENTE"),
            "ajeno": self._pedido(ajeno, folio="QR5", estado="PENDIENTE"),
        }
        with self.Session() as db:
            for nombre, pedido_id in ids.items():
                if nombre != "sin_imagen":
                    db.get(Pedido, pedido_id).qr_imagen = "UE5H"
            db.get(Pedido, ids["vencido"]).expira_en = _ahora() - timedelta(seconds=1)
            db.commit()
        cliente = backend.app.test_client()
        cabecera = self._cabecera("qr@example.com")
        esperados = {
            "ok": 200, "pagado": 409, "vencido": 409, "sin_imagen": 404, "ajeno": 404,
        }
        for nombre, codigo in esperados.items():
            with self.subTest(nombre):
                respuesta = cliente.get(f"/api/pedidos/{ids[nombre]}/qr", headers=cabecera)
                self.assertEqual(respuesta.status_code, codigo)
        self.assertEqual(
            cliente.get("/api/pedidos/999999/qr", headers=cabecera).status_code, 404
        )
        self.assertEqual(cliente.get(f"/api/pedidos/{ids['ok']}/qr").status_code, 401)
        respuesta = cliente.get(f"/api/pedidos/{ids['ok']}/qr", headers=cabecera)
        self.assertEqual(respuesta.get_json(), {"imagen": "UE5H"})

    def test_resumen_de_cobros(self):
        dueno = self._usuario("resumen@example.com")
        negocio = self._negocio_con_membresia(dueno)
        ajeno = self._negocio_con_membresia(None)
        hoy = _ahora()
        ayer = hoy - timedelta(days=1)
        with self.Session() as db:
            for i, (negocio_id, estado, pagado_en) in enumerate((
                (negocio, "PAGADO", hoy), (negocio, "ENTREGADO", hoy),
                (negocio, "ENTREGADO", ayer), (ajeno, "PAGADO", hoy),
                (negocio, "PENDIENTE", None), (negocio, "EXPIRADA", None),
            )):
                pedido = db.get(Pedido, self._pedido(negocio_id, folio=f"R{i}", estado=estado))
                pedido.pagado_en = pagado_en
            vencido = db.get(Pedido, self._pedido(negocio, folio="R9", estado="PENDIENTE"))
            vencido.expira_en = ayer
            db.commit()
        cliente = backend.app.test_client()
        cabecera = self._cabecera("resumen@example.com")

        def pedir(negocio_id, desde, **kwargs):
            return cliente.get(
                f"/api/negocios/{negocio_id}/resumen", query_string={"desde": desde}, **kwargs
            )

        desde = (hoy - timedelta(hours=1)).isoformat()
        respuesta = pedir(negocio, desde, headers=cabecera)
        self.assertEqual(respuesta.get_json(), {
            "cobrado": 100.0, "pagos": 2, "por_cobrar": 50.0, "pendientes": 1,
            "simulado": True, "por_dia": [],
        })
        cortes = [(hoy - timedelta(hours=h)).isoformat() for h in (49, 25, 1)]
        por_dia = cliente.get(
            f"/api/negocios/{negocio}/resumen", headers=cabecera,
            query_string={"desde": desde, "dia": cortes},
        ).get_json()["por_dia"]
        self.assertEqual(por_dia, [
            {"cobrado": 0.0, "pagos": 0}, {"cobrado": 50.0, "pagos": 1},
            {"cobrado": 100.0, "pagos": 2},
        ])
        for malos in (["ayer"], cortes[::-1], cortes * 3):
            self.assertEqual(cliente.get(
                f"/api/negocios/{negocio}/resumen", headers=cabecera,
                query_string={"desde": desde, "dia": malos},
            ).status_code, 400)
        vacio = self._negocio_con_membresia(dueno)
        self.assertEqual(pedir(vacio, desde, headers=cabecera).get_json()["cobrado"], 0)
        self.assertEqual(pedir(ajeno, desde, headers=cabecera).status_code, 403)
        self.assertEqual(pedir(negocio, desde).status_code, 401)
        for malo in ("", "ayer", "2026-12-15T00:00:00"):
            self.assertEqual(pedir(negocio, malo, headers=cabecera).status_code, 400)

    def test_detalle_del_pedido(self):
        dueno = self._usuario("detalle@example.com")
        negocio = self._negocio_con_membresia(dueno)
        propio = self._pedido(negocio, folio="D1")
        ajeno = self._pedido(self._negocio_con_membresia(None), folio="D2")
        with self.Session() as db:
            producto = Producto(negocio_id=negocio, nombre="Taco", precio=Decimal("30.00"))
            db.add(producto)
            db.flush()
            # El precio del pedido manda aunque el producto haya cambiado.
            db.add(PedidoItem(
                pedido_id=propio, producto_id=producto.id, cantidad=2,
                precio_unitario=Decimal("25.00"),
            ))
            pedido = db.get(Pedido, propio)
            for anterior, nuevo in (
                (None, "PENDIENTE"), ("PENDIENTE", "PENDIENTE"), ("PENDIENTE", "PAGADO"),
            ):
                backend.registrar_evento_pedido(db, pedido, anterior, nuevo, detalle="interno")
            db.commit()
        cliente = backend.app.test_client()
        cabecera = self._cabecera("detalle@example.com")
        datos = cliente.get(f"/api/pedidos/{propio}", headers=cabecera).get_json()
        self.assertEqual(
            datos["lineas"], [{"nombre": "Taco", "cantidad": 2, "subtotal": 50.0}]
        )
        self.assertEqual([p["estado"] for p in datos["pasos"]], ["PENDIENTE", "PAGADO"])
        self.assertEqual(set(datos["pasos"][0]), {"estado", "fecha"})
        self.assertEqual(cliente.get(f"/api/pedidos/{ajeno}", headers=cabecera).status_code, 404)
        self.assertEqual(cliente.get("/api/pedidos/999999", headers=cabecera).status_code, 404)
        self.assertEqual(cliente.get(f"/api/pedidos/{propio}").status_code, 401)

    def test_pedidos_abiertos_no_dependen_de_los_recientes(self):
        dueno = self._usuario("abiertos@example.com")
        negocio = self._negocio_con_membresia(dueno)
        for estado in ("PENDIENTE", "PAGADO", "LISTO", "ENTREGADO", "EXPIRADA", "CANCELADA"):
            self._pedido(negocio, folio=estado, estado=estado)
        cliente = backend.app.test_client()
        cabecera = self._cabecera("abiertos@example.com")

        def folios(consulta):
            ruta = f"/api/pedidos?negocio_id={negocio}&{consulta}"
            return [p["folio"] for p in cliente.get(ruta, headers=cabecera).get_json()]

        self.assertEqual(folios("limit=2"), ["CANCELADA", "EXPIRADA"])
        self.assertEqual(folios("abiertos=1"), ["LISTO", "PAGADO", "PENDIENTE"])

    def test_fechas_con_zona(self):
        dueno = self._usuario("hora@example.com")
        negocio = self._negocio_con_membresia(dueno)
        self._pedido(negocio, folio="HORA")
        pedido = backend.app.test_client().get(
            "/api/pedidos", headers=self._cabecera("hora@example.com")
        ).get_json()[0]
        self.assertIsNotNone(datetime.fromisoformat(pedido["creado"]).tzinfo)
        self.assertIsNone(pedido["pagado"])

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

    # --- Bloque 4: validación y límites -----------------------------------
    def test_crear_orden_rechaza_entradas_invalidas(self):
        uid = self._usuario("a@example.com")
        neg = self._negocio_con_membresia(uid)
        with self.Session() as db:
            db.add(Producto(
                negocio_id=neg, sku="SKU1", nombre="Taco", precio=Decimal("25.00"),
                activo=True,
            ))
            db.commit()

        cabecera = self._cabecera("a@example.com")
        cliente = backend.app.test_client()
        base = {
            "telefono": "5219990000000",
            "negocio_id": neg,
            "items": [{"sku": "SKU1", "cantidad": 1}],
        }
        casos = [
            {**base, "telefono": "no-soy-numero"},
            {**base, "telefono": "123"},
            {**base, "telefono": 5219990000000},
            {**base, "items": "SKU1"},
            {**base, "items": ["SKU1"]},
            {**base, "items": [{"sku": "SKU1", "cantidad": 0}]},
            {**base, "items": [{"sku": "SKU1", "cantidad": -3}]},
            {**base, "items": [{"sku": "SKU1", "cantidad": 100000}]},
            {**base, "items": [{"sku": "SKU1", "cantidad": True}]},
            {**base, "items": [{"sku": "SKU1", "cantidad": 1}] * 101},
            {**base, "negocio_id": "no-es-id"},
            {**base, "negocio_id": 1.5},
        ]
        for cuerpo in casos:
            with self.subTest(cuerpo=str(cuerpo)[:80]):
                respuesta = cliente.post("/api/orders", json=cuerpo, headers=cabecera)
                self.assertEqual(respuesta.status_code, 400, respuesta.get_json())

        with self.Session() as db:
            self.assertEqual(db.scalar(select(Pedido).limit(1)), None)

        # Cantidad como string (formato WhatsApp) sí es válida.
        valida = cliente.post(
            "/api/orders",
            json={**base, "items": [{"sku": "SKU1", "cantidad": "2"}]},
            headers=cabecera,
        )
        self.assertEqual(valida.status_code, 201, valida.get_json())

    def test_armar_lineas_items_no_es_lista(self):
        uid = self._usuario("a@example.com")
        neg = self._negocio_con_membresia(uid)
        with self.Session() as db:
            lineas, total, desconocidos = backend.armar_lineas_desde_bd(db, neg, "basura")
        self.assertEqual(lineas, [])
        self.assertEqual(total, Decimal("0.00"))
        self.assertTrue(desconocidos)

    def test_listar_pedidos_pagina_y_acota(self):
        uid = self._usuario("a@example.com")
        neg = self._negocio_con_membresia(uid)
        for i in range(3):
            self._pedido(neg, folio=f"F-{i}")

        cabecera = self._cabecera("a@example.com")
        cliente = backend.app.test_client()

        pagina = cliente.get("/api/pedidos?limit=2&offset=2", headers=cabecera)
        self.assertEqual(len(pagina.get_json()), 1)

        acotada = cliente.get("/api/pedidos?limit=99999", headers=cabecera)
        self.assertEqual(len(acotada.get_json()), 3)

        invalida = cliente.get("/api/pedidos?limit=abc", headers=cabecera)
        self.assertEqual(invalida.status_code, 400)

    def test_cuerpo_demasiado_grande_es_413(self):
        self.assertEqual(backend.app.config["MAX_CONTENT_LENGTH"], 1_000_000)
        respuesta = backend.app.test_client().post(
            "/auth/login",
            data="x" * 1_000_001,
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 413)

    def test_whatsapp_order_gigante_se_rechaza(self):
        with self.Session() as db:
            negocio = Negocio(
                nombre="Negocio WA",
                nombre_normalizado="negocio wa",
                activo=True,
                whatsapp_phone_number_id="1234567890",
            )
            db.add(negocio)
            db.commit()
            negocio_id = negocio.id

        mensaje = {
            "id": "wamid-gigante",
            "from": "5219990000000",
            "type": "order",
            "order": {"product_items": [
                {"product_retailer_id": "SKU1", "quantity": "1"} for _ in range(101)
            ]},
        }
        backend.procesar_mensaje_whatsapp(mensaje, phone_number_id="1234567890")

        with self.Session() as db:
            self.assertIsNone(db.scalar(
                select(CarritoPendiente).where(
                    CarritoPendiente.negocio_id == negocio_id
                )
            ))
        self.assertTrue(any("demasiado grande" in texto for _, texto in self.enviados))

    # --- Panel: /api/me y marcar listo --------------------------------------
    def test_me_lista_solo_negocios_con_membresia_activa(self):
        uid = self._usuario("a@example.com")
        neg_activo = self._negocio_con_membresia(uid, rol="OWNER", activa=True)
        self._negocio_con_membresia(uid, activa=False)

        cabecera = self._cabecera("a@example.com")
        respuesta = backend.app.test_client().get("/api/me", headers=cabecera)
        self.assertEqual(respuesta.status_code, 200, respuesta.get_json())
        datos = respuesta.get_json()
        self.assertEqual(datos["usuario"]["email"], "a@example.com")
        self.assertEqual([n["id"] for n in datos["negocios"]], [neg_activo])
        self.assertEqual(datos["negocios"][0]["rol"], "OWNER")

        sin_token = backend.app.test_client().get("/api/me")
        self.assertEqual(sin_token.status_code, 401)

    def test_listo_pasa_pagado_a_listo_y_avisa(self):
        uid = self._usuario("a@example.com")
        neg = self._negocio_con_membresia(uid)
        otro = self._negocio_con_membresia(None)
        pedido_pagado = self._pedido(neg, folio="F-LISTO", estado="PAGADO")
        pedido_pendiente = self._pedido(neg, folio="F-PEND", estado="PENDIENTE")
        pedido_ajeno = self._pedido(otro, folio="F-AJENO", estado="PAGADO")

        cabecera = self._cabecera("a@example.com")
        cliente = backend.app.test_client()

        listo = cliente.post(
            f"/api/pedidos/{pedido_pagado}/listo",
            json={"negocio_id": neg},
            headers=cabecera,
        )
        self.assertEqual(listo.status_code, 200, listo.get_json())
        self.assertEqual(listo.get_json()["pedido"]["estado"], "LISTO")
        self.assertTrue(any("está listo" in texto for _, texto in self.enviados))

        pendiente = cliente.post(
            f"/api/pedidos/{pedido_pendiente}/listo",
            json={"negocio_id": neg},
            headers=cabecera,
        )
        self.assertEqual(pendiente.status_code, 400)

        ajeno = cliente.post(
            f"/api/pedidos/{pedido_ajeno}/listo",
            json={"negocio_id": otro},
            headers=cabecera,
        )
        self.assertEqual(ajeno.status_code, 403)

    def test_primer_registro_crea_owner_y_luego_se_cierra(self):
        from werkzeug.security import check_password_hash

        cliente = backend.app.test_client()

        debil = cliente.post("/auth/register", json={
            "negocio_nombre": "Taquería Luna",
            "email": "duena@example.com",
            "password": "debil",
        })
        self.assertEqual(debil.status_code, 400)

        creada = cliente.post("/auth/register", json={
            "negocio_nombre": "Taquería Luna",
            "email": "Duena@Example.com",
            "password": "secreto123",
        })
        self.assertEqual(creada.status_code, 201, creada.get_json())
        datos = creada.get_json()
        self.assertIn("token", datos)
        self.assertEqual(datos["negocio"]["rol"], "OWNER")

        cabecera = {"Authorization": f"Bearer {datos['token']}"}
        me = cliente.get("/api/me", headers=cabecera)
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.get_json()["negocios"][0]["nombre"], "Taquería Luna")

        with self.Session() as db:
            usuario = db.scalar(select(Usuario))
            self.assertTrue(check_password_hash(usuario.password_hash, "secreto123"))
            self.assertNotEqual(usuario.password_hash, "secreto123")

        segunda = cliente.post("/auth/register", json={
            "negocio_nombre": "Otro Negocio",
            "email": "otra@example.com",
            "password": "secreto123",
        })
        self.assertEqual(segunda.status_code, 409)


if __name__ == "__main__":
    unittest.main()
