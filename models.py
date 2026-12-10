from decimal import Decimal

from sqlalchemy import (
    String,
    Integer,
    ForeignKey,
    Numeric,
    Boolean,
    DateTime,
    func
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


# 1 USUARIOS
class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False
    )
    password_hash: Mapped[str] = mapped_column(
        String(255), nullable=False
    )
#El hash e spara no guardar contraseñas en texto 
    negocios = relationship("Negocio", back_populates="usuario")


# 2 NEGOCIOS
class Negocio(Base):
    __tablename__ = "negocios"

    id: Mapped[int] = mapped_column(primary_key=True)
    usuario_id: Mapped[int] = mapped_column(
        ForeignKey("usuarios.id"), nullable=False
    )
    nombre: Mapped[str] = mapped_column(
        String(150), nullable=False
    )

    usuario = relationship("Usuario", back_populates="negocios")
    productos = relationship("Producto", back_populates="negocio")
    cuentas_cobro = relationship("CuentaCobro", back_populates="negocio")
    pedidos = relationship("Pedido", back_populates="negocio")
#Conecta al negocio con los usuarios, sus productos, una cuenta y los pedidos

# 3 PRODUCTOS
class Producto(Base):
    __tablename__ = "productos"

    id: Mapped[int] = mapped_column(primary_key=True)
    negocio_id: Mapped[int] = mapped_column(
        ForeignKey("negocios.id"), nullable=False
    )
    nombre: Mapped[str] = mapped_column(
        String(150), nullable=False
    )
    precio: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False
    )
    activo: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )

    negocio = relationship("Negocio", back_populates="productos")


# 4 CUENTAS CODI
class CuentaCobro(Base):
    __tablename__ = "cuentas_cobro"

    id: Mapped[int] = mapped_column(primary_key=True)
    negocio_id: Mapped[int] = mapped_column(
        ForeignKey("negocios.id"), nullable=False
    )
    bank_account_id: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False
    )
    estado: Mapped[str] = mapped_column(
        String(30), default="PENDING", nullable=False
    )

    negocio = relationship("Negocio", back_populates="cuentas_cobro")
    pedidos = relationship("Pedido", back_populates="cuenta_cobro")
#SOLO PUEDE HABER UNA CUENTA DE COBRO POR NEGOCIO,

# 5 PEDIDOS
class Pedido(Base):
    __tablename__ = "pedidos"

    id: Mapped[int] = mapped_column(primary_key=True)
    negocio_id: Mapped[int] = mapped_column(
        ForeignKey("negocios.id"), nullable=False
    )
    cuenta_cobro_id: Mapped[int | None] = mapped_column(
        ForeignKey("cuentas_cobro.id"), nullable=True
    )
    num_ref: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False
    )
    importe: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False
    )
    estado: Mapped[str] = mapped_column(
        String(30), default="PENDIENTE", nullable=False
    )
    creado_en: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    negocio = relationship("Negocio", back_populates="pedidos")
    cuenta_cobro = relationship("CuentaCobro", back_populates="pedidos")
    transacciones = relationship("Transaccion", back_populates="pedido")


# 6 TRANSACCIONES
class Transaccion(Base):
    __tablename__ = "transacciones"

    id: Mapped[int] = mapped_column(primary_key=True)
    pedido_id: Mapped[int] = mapped_column(
        ForeignKey("pedidos.id"), nullable=False
    )
    transaction_id: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False
    )
    importe: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False
    )
    fecha_pago: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    pedido = relationship("Pedido", back_populates="transacciones")
