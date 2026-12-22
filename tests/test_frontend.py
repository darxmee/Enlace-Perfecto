import re
import unittest
from unittest import mock

import backend


class TestFrontendTutorial(unittest.TestCase):
    def setUp(self):
        self.client = backend.app.test_client()

    def _texto(self, ruta):
        with self.client.get(ruta) as respuesta:
            self.assertEqual(respuesta.status_code, 200, ruta)
            return respuesta.get_data(as_text=True)

    def test_tutorial_sirve_html(self):
        for ruta in ("/tutorial", "/app"):
            contenido = self._texto(ruta)
            self.assertIn("Tú cobras con CoDi.", contenido)
            self.assertIn("Pago confirmado por Pey", contenido)
            self.assertIn('href="/panel"', contenido)

    def test_panel_sirve_html(self):
        contenido = self._texto("/panel")
        for identificador in (
            "loginForm", "registerForm", "tabRegisterBtn", "regNegocioNombre",
            "negocioSelect", "cobradoHoy", "listaPagados", "revisionSection",
            "productoForm", "conexionesForm", "qrDialog",
        ):
            self.assertIn(f'id="{identificador}"', contenido)
        for vista in ("inicio", "cobros", "productos", "ajustes"):
            self.assertIn(f'data-vista="{vista}"', contenido)
            self.assertIn(f'data-nav="{vista}"', contenido)
        self.assertIn('href="/tutorial"', contenido)

    def test_acceso_de_demo_solo_local_y_simulado(self):
        acceso = {"email": "demo@ejemplo.mx", "password": "clave-demo-1"}
        for host, cambios, codigo in (
            ("localhost:5000", {}, 200),
            ("127.0.0.1:5077", {}, 200),
            ("demo.ngrok-free.dev", {}, 204),
            ("localhost.ejemplo.mx", {}, 204),
            ("localhost", {"MODO_SIMULADO": False}, 204),
            ("localhost", {"ES_PRODUCCION": True}, 204),
            ("localhost", {"DEMO_PASSWORD": ""}, 204),
        ):
            valores = {
                "MODO_SIMULADO": True, "ES_PRODUCCION": False,
                "DEMO_EMAIL": acceso["email"], "DEMO_PASSWORD": acceso["password"], **cambios,
            }
            with self.subTest(host=host, **cambios), mock.patch.multiple(
                backend, create=True, **valores
            ):
                respuesta = self.client.get("/auth/demo", headers={"Host": host})
                self.assertEqual(respuesta.status_code, codigo)
                self.assertEqual(respuesta.get_json(silent=True), acceso if codigo == 200 else None)

    def test_todos_los_recursos_existen(self):
        for ruta in ("/tutorial", "/panel"):
            recursos = re.findall(r'(?:href|src)="(/tutorial-assets/[^"]+)"', self._texto(ruta))
            self.assertTrue(recursos)
            for recurso in recursos:
                with self.client.get(recurso) as respuesta:
                    self.assertEqual(respuesta.status_code, 200, recurso)
        self.assertIn("hanken-grotesk.woff2", self._texto("/tutorial-assets/base.css"))
        with self.client.get("/tutorial-assets/hanken-grotesk.woff2") as respuesta:
            self.assertEqual(respuesta.status_code, 200)

    def test_panel_js_usa_ids_que_existen(self):
        html, js = self._texto("/panel"), self._texto("/tutorial-assets/panel.js")
        usados = set(re.findall(r"\bels\.(\w+)", js))
        self.assertEqual(usados - set(re.findall(r'\bid="([^"]+)"', html)), set())

    def test_panel_js_no_inserta_html(self):
        self.assertNotIn("innerHTML", self._texto("/tutorial-assets/panel.js"))


if __name__ == "__main__":
    unittest.main()
