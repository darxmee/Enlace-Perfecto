"""Configuración de logging JSON a stdout."""

import json
import logging
import os
import sys
from datetime import datetime, timezone


class JsonFormatter(logging.Formatter):
    """Logs JSON de una línea: fáciles de enviar a un agregador y de filtrar."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["error"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configurar_logging() -> None:
    nivel = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)
    if not isinstance(nivel, int):
        nivel = logging.INFO
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(nivel)


def enmascarar_ref(ref) -> str:
    texto = str(ref or "")
    return f"***{texto[-4:]}" if len(texto) >= 4 else "***"


# Alias históricos usados por backend/tests.
_JsonFormatter = JsonFormatter
_configurar_logging = configurar_logging
_enmascarar_ref = enmascarar_ref
