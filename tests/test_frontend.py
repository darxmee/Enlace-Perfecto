import unittest

import backend


class TestFrontendTutorial(unittest.TestCase):
    def setUp(self):
        self.client = backend.app.test_client()

    def test_tutorial_sirve_html(self):
        with self.client.get("/tutorial") as respuesta:
            self.assertEqual(respuesta.status_code, 200)
            self.assertIn("text/html", respuesta.content_type)
            contenido = respuesta.get_data(as_text=True)
        self.assertIn("Tu cliente pide por WhatsApp", contenido)
        self.assertIn("Tú cobras con CoDi", contenido)
        self.assertNotIn("Soy cliente", contenido)
        self.assertNotIn("Soy negocio", contenido)
        self.assertIn("/tutorial-assets/styles.css", contenido)
        self.assertIn("/tutorial-assets/app.js", contenido)
        self.assertIn('href="/panel"', contenido)
        self.assertIn("Pago confirmado por Pey", contenido)
        self.assertIn("mock-qr", contenido)
        self.assertIn("Volver al inicio de sesión", contenido)
        self.assertIn("← Iniciar sesión", contenido)

    def test_alias_app_sirve_html(self):
        with self.client.get("/app") as respuesta:
            self.assertEqual(respuesta.status_code, 200)
            self.assertIn("Enlace Perfecto", respuesta.get_data(as_text=True))

    def test_assets_css_y_js(self):
        with self.client.get("/tutorial-assets/styles.css") as css:
            self.assertEqual(css.status_code, 200)
            contenido_css = css.get_data(as_text=True)
        self.assertIn("--green: #679c76", contenido_css)
        self.assertIn("--green-light: #b5cfae", contenido_css)
        self.assertIn("--green-dark: #4a7a5a", contenido_css)
        self.assertNotIn("#7c3aed", contenido_css)
        self.assertNotIn("#2563eb", contenido_css)

        with self.client.get("/tutorial-assets/app.js") as js:
            self.assertEqual(js.status_code, 200)
            contenido_js = js.get_data(as_text=True)
        self.assertIn("Tu cliente pide en WhatsApp", contenido_js)
        self.assertIn("CoDi · Pey", contenido_js)
        self.assertIn("Paga con QR CoDi", contenido_js)
        self.assertIn("Tú preparas y entregas", contenido_js)
        self.assertNotIn("btnCliente", contenido_js)

    def test_panel_sirve_html_y_assets(self):
        with self.client.get("/panel") as respuesta:
            self.assertEqual(respuesta.status_code, 200)
            contenido = respuesta.get_data(as_text=True)
        self.assertIn("Panel del negocio", contenido)
        self.assertIn('class="brand" href="/panel"', contenido)
        self.assertIn('href="/tutorial">Ver tutorial', contenido)
        self.assertIn('id="loginForm"', contenido)
        self.assertIn('id="registerForm"', contenido)
        self.assertIn("Primer inicio", contenido)
        self.assertIn('id="tabRegisterBtn"', contenido)
        self.assertIn('id="regNegocioNombre"', contenido)
        self.assertIn('id="negocioSelect"', contenido)
        self.assertIn("/tutorial-assets/panel.css", contenido)
        self.assertIn("/tutorial-assets/panel.js", contenido)
        self.assertIn('data-filtro="PAGADO"', contenido)
        self.assertIn('id="amountPagado"', contenido)
        self.assertIn('id="qrDialog"', contenido)
        self.assertIn('id="configuracion"', contenido)
        self.assertIn('id="productoForm"', contenido)
        self.assertIn("Pago confirmado por Pey", contenido)

        with self.client.get("/tutorial-assets/panel.css") as css:
            self.assertEqual(css.status_code, 200)
            self.assertIn("--green: #679c76", css.get_data(as_text=True))

        with self.client.get("/tutorial-assets/panel.js") as js:
            self.assertEqual(js.status_code, 200)
            contenido_js = js.get_data(as_text=True)
        self.assertIn("/auth/login", contenido_js)
        self.assertIn("/auth/register", contenido_js)
        self.assertIn("/api/me", contenido_js)
        self.assertIn("/api/pedidos", contenido_js)
        self.assertIn("amountPagado", contenido_js)
        self.assertIn("/qr`", contenido_js)
        self.assertIn("estado.filtro", contenido_js)


if __name__ == "__main__":
    unittest.main()
