import os
from urllib.parse import quote_plus

from dotenv import load_dotenv
from sqlalchemy import URL, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

load_dotenv()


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
        return database_url_env


    # CAMBIO en .env DB_HOST cuando se suba a la nube
    # definir DB_SSLMODE=require si la base remota exige SSL.
    db_user = os.getenv("DB_USER", "enlace_app")
    db_password = os.getenv("DB_PASSWORD", "")
    db_host = os.getenv("DB_HOST", "localhost")
    db_port = int(os.getenv("DB_PORT", "5432"))
    db_name = os.getenv("DB_NAME", "enlace_perfecto")
    db_sslmode = os.getenv("DB_SSLMODE", "").strip()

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

engine = create_engine(
    DATABASE_URL,
    echo=DB_ECHO,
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