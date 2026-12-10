
import os

from dotenv import load_dotenv
from sqlalchemy import URL, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

# Cargar variables del archivo .env
load_dotenv()

# Construir la dirección de conexión
DATABASE_URL = URL.create(
    drivername="postgresql+psycopg",
    username=os.getenv("DB_USER"),
    password=os.getenv("DB_PASSWORD"),
    host=os.getenv("DB_HOST", "localhost"),
    port=int(os.getenv("DB_PORT", "5432")),
    database=os.getenv("DB_NAME")
)

# Motor de conexión con PostgreSQL
engine = create_engine(
    DATABASE_URL,
    echo=True,
    pool_pre_ping=True
)

# Fábrica de sesiones para consultar y modificar datos
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False
)

# Clase base de nuestros modelos
class Base(DeclarativeBase):
    pass
