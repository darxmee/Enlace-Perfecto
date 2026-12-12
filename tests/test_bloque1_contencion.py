import unittest

import backend


class FakeDB:
    def __init__(self, resultado=None):
        self.resultado = resultado
        self.statement = None

    def scalar(self, statement):
        self.statement = statement
        return self.resultado


class TestBloque1Contencion(unittest.TestCase):
    def test_raiz_no_filtra_modo_simulado(self):
        respuesta = backend.app.test_client().get("/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn("modo_simulado", respuesta.get_json())

    def test_no_existen_rutas_de_simulacion(self):
        reglas = [str(r) for r in backend.app.url_map.iter_rules()]
        self.assertFalse(any("simulate" in r for r in reglas))

    def test_negocio_sin_phone_number_id_no_usa_fallback(self):
        # object() explotaría si la función consultara la BD.
        self.assertIsNone(backend.obtener_negocio_para_whatsapp(object(), None))
        self.assertIsNone(backend.obtener_negocio_para_whatsapp(object(), ""))

    def test_cuenta_cobro_solo_busca_activas(self):
        db = FakeDB(resultado="cuenta-activa")
        resultado = backend.obtener_cuenta_cobro_negocio(db, 7)
        self.assertEqual(resultado, "cuenta-activa")
        self.assertIn("estado", str(db.statement))
        self.assertIn("negocio_id", str(db.statement))

    def test_verify_token_whatsapp_valido_e_invalido(self):
        original = backend.WHATSAPP_VERIFY_TOKEN
        backend.WHATSAPP_VERIFY_TOKEN = "token-secreto"
        try:
            cliente = backend.app.test_client()
            ok = cliente.get(
                "/webhooks/whatsapp",
                query_string={
                    "hub.mode": "subscribe",
                    "hub.verify_token": "token-secreto",
                    "hub.challenge": "12345",
                },
            )
            mal = cliente.get(
                "/webhooks/whatsapp",
                query_string={
                    "hub.mode": "subscribe",
                    "hub.verify_token": "incorrecto",
                    "hub.challenge": "12345",
                },
            )
        finally:
            backend.WHATSAPP_VERIFY_TOKEN = original

        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.get_data(as_text=True), "12345")
        self.assertEqual(mal.status_code, 403)


if __name__ == "__main__":
    unittest.main()
