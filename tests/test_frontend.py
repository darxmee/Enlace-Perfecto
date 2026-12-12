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

    def test_alias_app_sirve_html(self):
        with self.client.get("/app") as respuesta:
            self.assertEqual(respuesta.status_code, 200)
            self.assertIn("Enlace Perfecto", respuesta.get_data(as_text=True))

    def test_assets_css_y_js(self):
        with self.client.get("/tutorial-assets/styles.css") as css:
            self.assertEqual(css.status_code, 200)
            contenido_css = css.get_data(as_text=True)
        self.assertIn("--violet: #7c3aed", contenido_css)
        self.assertIn("--blue: #2563eb", contenido_css)

        with self.client.get("/tutorial-assets/app.js") as js:
            self.assertEqual(js.status_code, 200)
            contenido_js = js.get_data(as_text=True)
        self.assertIn("Tu cliente pide en WhatsApp", contenido_js)
        self.assertIn("Paga con QR CoDi", contenido_js)
        self.assertIn("Tú preparas y entregas", contenido_js)
        self.assertNotIn("btnCliente", contenido_js)


if __name__ == "__main__":
    unittest.main()
