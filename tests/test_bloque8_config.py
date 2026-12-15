import json
import logging
import os
import subprocess
import sys
import unittest
from pathlib import Path

import backend

RAIZ = Path(__file__).resolve().parents[1]


def _importar_database(env_extra, modulo="database"):
    env = os.environ.copy()
    # Aislar de un .env local: load_dotenv() no sobrescribe lo ya presente.
    env["DATABASE_URL"] = ""
    env["DB_SSLMODE"] = ""
    env["DB_ECHO"] = "false"
    env["FLASK_ENV"] = "development"
    env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-c", f"import enlace_perfecto.{modulo}; print('ok')"],
        cwd=RAIZ,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


class TestBloque8ConfigProduccion(unittest.TestCase):
    def test_produccion_exige_sslmode_en_database_url(self):
        sin_ssl = _importar_database({
            "FLASK_ENV": "production",
            "DATABASE_URL": "postgresql+psycopg://u:p@host:5432/db",
        })
        self.assertNotEqual(sin_ssl.returncode, 0)
        self.assertIn("sslmode", sin_ssl.stderr)

        con_ssl = _importar_database({
            "FLASK_ENV": "production",
            "DATABASE_URL": "postgresql+psycopg://u:p@host:5432/db?sslmode=require",
        })
        self.assertEqual(con_ssl.returncode, 0, con_ssl.stderr)

    def test_produccion_exige_db_sslmode_por_partes(self):
        sin_ssl = _importar_database({"FLASK_ENV": "production", "DB_SSLMODE": ""})
        self.assertNotEqual(sin_ssl.returncode, 0)
        self.assertIn("DB_SSLMODE", sin_ssl.stderr)

        con_ssl = _importar_database({
            "FLASK_ENV": "production", "DB_SSLMODE": "verify-full",
        })
        self.assertEqual(con_ssl.returncode, 0, con_ssl.stderr)

    def test_produccion_prohibe_db_echo(self):
        resultado = _importar_database({
            "FLASK_ENV": "production",
            "DB_SSLMODE": "require",
            "DB_ECHO": "true",
        })
        self.assertNotEqual(resultado.returncode, 0)
        self.assertIn("DB_ECHO", resultado.stderr)

    def test_desarrollo_no_exige_ssl(self):
        resultado = _importar_database({"FLASK_ENV": "development"})
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_errores_de_bd_no_muestran_parametros(self):
        from enlace_perfecto.database import engine
        self.assertTrue(engine.hide_parameters)

    def test_vigencia_minima_de_pey(self):
        env = {"VIGENCIA_SEGUNDOS": "300", "MODO_SIMULADO": "false"}
        con_llave = _importar_database({**env, "PEY_API_KEY": "llave"}, "configuracion")
        self.assertNotEqual(con_llave.returncode, 0)
        self.assertIn("360", con_llave.stderr)

        sin_llave = _importar_database({**env, "PEY_API_KEY": ""}, "configuracion")
        self.assertEqual(sin_llave.returncode, 0, sin_llave.stderr)


class TestBloque8Logging(unittest.TestCase):
    def test_formatter_json(self):
        registro = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hola %s",
            args=("mundo",),
            exc_info=None,
        )
        carga = json.loads(backend._JsonFormatter().format(registro))
        self.assertEqual(carga["level"], "INFO")
        self.assertEqual(carga["msg"], "hola mundo")
        self.assertIn("ts", carga)

    def test_enmascarar_ref(self):
        self.assertEqual(backend._enmascarar_ref("123456789"), "***6789")
        self.assertEqual(backend._enmascarar_ref("ab"), "***")
        self.assertEqual(backend._enmascarar_ref(None), "***")


if __name__ == "__main__":
    unittest.main()
