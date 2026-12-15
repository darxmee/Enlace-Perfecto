import os
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv
from sqlalchemy import URL, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

load_dotenv()

ES_PRODUCCION = os.getenv("FLASK_ENV", "development").lower() in {"production", "prod"}
SSLMODES_PRODUCCION = {"require", "verify-ca", "verify-full"}


def _sslmode_desde_url(url: str) -> str:
    valores = parse_qs(urlparse(url).query).get("sslmode", [""])
    return valores[0].strip().lower() if valores else ""


class Base(DeclarativeBase):
    """Clase base única para todos los modelos de Enlace Perfecto.
    Todos los archivos importan `Base` desde aquí."""
    pass


def _construir_database_url() -> URL | str:
    # CAMBIAR cuendo se suba a la nuvbe la base de datos y ya se tenga url
    database_url_env = os.getenv("DATABASE_URL", "").strip()
    if database_url_env:
        if database_url_env.startswith("postgres://"):
            database_url_env = database_url_env.replace("postgres://", "postgresql+psycopg://", 1)
        elif database_url_env.startswith("postgresql://") and "+psycopg" not in database_url_env:
            database_url_env = database_url_env.replace("postgresql://", "postgresql+psycopg://", 1)
        if ES_PRODUCCION and _sslmode_desde_url(database_url_env) not in SSLMODES_PRODUCCION:
            raise RuntimeError(
                "En producción DATABASE_URL debe incluir sslmode=require, "
                "verify-ca o verify-full"
            )
        return database_url_env


    db_user = os.getenv("DB_USER", "enlace_app")
    db_password = os.getenv("DB_PASSWORD", "")
    db_host = os.getenv("DB_HOST", "localhost")
    db_port = int(os.getenv("DB_PORT", "5432"))
    db_name = os.getenv("DB_NAME", "enlace_perfecto")
    db_sslmode = os.getenv("DB_SSLMODE", "").strip()
    if ES_PRODUCCION and db_sslmode.lower() not in SSLMODES_PRODUCCION:
        raise RuntimeError(
            "En producción DB_SSLMODE debe ser require, verify-ca o verify-full"
        )

    query_params: dict[str, str] = {}
    if db_sslmode:
        query_params["sslmode"] = db_sslmode

    return URL.create(
        drivername="postgresql+psycopg",
        username=db_user,
        password=db_password,
        host=db_host,
        port=db_port,
        database=db_name,
        query=query_params or None,
    )


DATABASE_URL = _construir_database_url()

# Cambiar a false para no mostrar las consultas, dejar true para pruebas
DB_ECHO = os.getenv("DB_ECHO", "false").lower() == "true"
if ES_PRODUCCION and DB_ECHO:
    raise RuntimeError("DB_ECHO no puede estar activo en producción (filtraría datos a logs)")

engine = create_engine(
    DATABASE_URL,
    echo=DB_ECHO,
    hide_parameters=True,  # los errores llegan a los logs: sin teléfonos ni QR
    pool_pre_ping=True,  # reconecta si se cerró una conexión inactiva
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)


def get_session():
    """Genera una sesión de base de datos y garantiza cerrarla al terminar."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()