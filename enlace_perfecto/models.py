from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, column_property, mapped_column, relationship

from .database import Base

#USUARIOS
class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    nombre: Mapped[str | None] = mapped_column(String(150), nullable=True)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    membresias: Mapped[list["Membresia"]] = relationship(
        "Membresia", back_populates="usuario", cascade="all, delete-orphan"
    )
    eventos_pedido: Mapped[list["PedidoEvento"]] = relationship(
        "PedidoEvento", back_populates="usuario"
    )


#NEGOCIOS
class Negocio(Base):
    __tablename__ = "negocios"

    id: Mapped[int] = mapped_column(primary_key=True)

    # NOMBRE UNICO y cuedar variantes escritas distinto
    nombre: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    nombre_normalizado: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)

    # INDICA DE CUAL NEGOCIO PERTENECE UN MENSAJE
    whatsapp_phone_number_id: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True
    )
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    membresias: Mapped[list["Membresia"]] = relationship(
        "Membresia", back_populates="negocio", cascade="all, delete-orphan"
    )
    productos: Mapped[list["Producto"]] = relationship(
        "Producto", back_populates="negocio", cascade="all, delete-orphan"
    )
    # Por regla actual: un negocio -> una cuenta de cobro (uselist=False).
    cuenta_cobro: Mapped["CuentaCobro | None"] = relationship(
        "CuentaCobro", back_populates="negocio", uselist=False, cascade="all, delete-orphan"
    )
    pedidos: Mapped[list["Pedido"]] = relationship(
        "Pedido", back_populates="negocio"
    )
    carritos_pendientes: Mapped[list["CarritoPendiente"]] = relationship(
        "CarritoPendiente", back_populates="negocio", cascade="all, delete-orphan"
    )


# MEMBRESIAS para identificar WOWNER, WORKER
class Membresia(Base):
    __tablename__ = "membresias"
    __table_args__ = (
        UniqueConstraint("usuario_id", "negocio_id", name="uq_membresia_usuario_negocio"),
        # Solo se permiten estos roles
        CheckConstraint("rol IN ('OWNER', 'WORKER')", name="ck_membresia_rol_valido"),
        # SOLO UN OWNER POR NEGOCIO, PERO VARIOS WORKERS
    
        Index(
            "uq_un_owner_por_negocio",
             "negocio_id",
             unique=True,
             postgresql_where=text("rol = 'OWNER' AND activa = true"),
            ),
    )                  

    id: Mapped[int] = mapped_column(primary_key=True)
    usuario_id: Mapped[int] = mapped_column(
        ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False
    )
    negocio_id: Mapped[int] = mapped_column(
        ForeignKey("negocios.id", ondelete="CASCADE"), nullable=False
    )
    rol: Mapped[str] = mapped_column(String(20), nullable=False)  # 'OWNER' | 'WORKER'
    activa: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    usuario: Mapped["Usuario"] = relationship("Usuario", back_populates="membresias")
    negocio: Mapped["Negocio"] = relationship("Negocio", back_populates="membresias")
    entregas_realizadas: Mapped[list["PedidoEvento"]] = relationship(
        "PedidoEvento", back_populates="membresia"
    )


# PRODUCTOS
class Producto(Base):
    __tablename__ = "productos"
    __table_args__ = (
        #Que no se repitan productos en un mismo negocio con el mismo nombre
        UniqueConstraint("negocio_id", "nombre", name="uq_producto_negocio_nombre"),
        CheckConstraint("precio > 0", name="ck_producto_precio_positivo"),
        # SKU único por negocio cuando está presente (varios NULL sí pueden coexistir).
        Index(
            "uq_producto_negocio_sku",
            "negocio_id",
            "sku",
            unique=True,
            postgresql_where=text("sku IS NOT NULL"),
            sqlite_where=text("sku IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    negocio_id: Mapped[int] = mapped_column(
        ForeignKey("negocios.id", ondelete="CASCADE"), nullable=False
    )
    # ID de productos en whatsapp
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nombre: Mapped[str] = mapped_column(String(150), nullable=False)
    precio: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    negocio: Mapped["Negocio"] = relationship("Negocio", back_populates="productos")
    pedido_items: Mapped[list["PedidoItem"]] = relationship(
        "PedidoItem", back_populates="producto"
    )


# CUENTAS DE COBRO VINCULADAS A PEY
class CuentaCobro(Base):
    __tablename__ = "cuentas_cobro"
    __table_args__ = (
        # REGLA: Cada negocio tendrá una sola cuenta asociada por ahora.
        UniqueConstraint("negocio_id", name="uq_cuenta_cobro_negocio"),
        # Objetivo de la FK compuesta desde Pedido: (negocio_id, id) único.
        UniqueConstraint("negocio_id", "id", name="uq_cuenta_cobro_negocio_id"),
        CheckConstraint(
            "estado IN ('PENDING', 'PROCESSING', 'ACTIVE', 'ERROR')",
            name="ck_cuenta_cobro_estado_valido",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    negocio_id: Mapped[int] = mapped_column(
        ForeignKey("negocios.id", ondelete="CASCADE"), nullable=False
    )
    #aca se guarda el indicador ID (UID) de las cuentas pey vinculadas
    bank_account_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    estado: Mapped[str] = mapped_column(String(30), default="PENDING", nullable=False)
    actualizado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    negocio: Mapped["Negocio"] = relationship("Negocio", back_populates="cuenta_cobro")
    pedidos: Mapped[list["Pedido"]] = relationship(
        "Pedido", back_populates="cuenta_cobro", foreign_keys="Pedido.cuenta_cobro_id"
    )


#DETALLES DE LOS PRODUCTOS Y PEDIDOS
class Pedido(Base):
    __tablename__ = "pedidos"
    __table_args__ = (
        CheckConstraint("importe > 0", name="ck_pedido_importe_positivo"),
        CheckConstraint(
            "estado IN ('PENDIENTE', 'PAGADO', 'LISTO', 'ENTREGADO', 'EXPIRADA', 'CANCELADA')",
            name="ck_pedido_estado_valido",
        ),
        # Un folio no puede repetirse dentro del mismo negocio.
        UniqueConstraint("negocio_id", "folio", name="uq_pedido_negocio_folio"),
        # La cuenta de cobro debe pertenecer al mismo negocio que el pedido.
        ForeignKeyConstraint(
            ["negocio_id", "cuenta_cobro_id"],
            ["cuentas_cobro.negocio_id", "cuentas_cobro.id"],
            name="fk_pedido_cuenta_mismo_negocio",
            ondelete="RESTRICT",
        ),
        Index("ix_pedidos_estado_expira", "estado", "expira_en"),
        Index("ix_pedidos_codi_qr_id", "codi_qr_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    negocio_id: Mapped[int] = mapped_column(
        ForeignKey("negocios.id", ondelete="RESTRICT"), nullable=False
    )
    # Sin FK simple: la integridad negocio↔cuenta la impone la FK compuesta.
    cuenta_cobro_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    folio: Mapped[str] = mapped_column(String(32), nullable=False)
    num_ref: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    telefono_cliente: Mapped[str] = mapped_column(String(32), nullable=False)
    importe: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    estado: Mapped[str] = mapped_column(String(30), default="PENDIENTE", nullable=False)
    creado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expira_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pagado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Identificador del QR en Pey: liga el aviso de pago con el pedido.
    codi_qr_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # PNG en base64, sin prefijo data:.
    # Diferida: el tablero se refresca cada 10 s y solo necesita saber si existe.
    qr_imagen: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    tiene_qr: Mapped[bool] = column_property(qr_imagen.is_not(None))
    # En desuso: Pey no devuelve URL. Se conserva por los datos existentes.
    qr_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    pey_respuesta_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    negocio: Mapped["Negocio"] = relationship("Negocio", back_populates="pedidos")
    cuenta_cobro: Mapped["CuentaCobro | None"] = relationship(
        "CuentaCobro", back_populates="pedidos", foreign_keys=[cuenta_cobro_id]
    )
    items: Mapped[list["PedidoItem"]] = relationship(
        "PedidoItem", back_populates="pedido", cascade="all, delete-orphan"
    )
    transacciones: Mapped[list["Transaccion"]] = relationship(
        "Transaccion", back_populates="pedido"
    )
    eventos: Mapped[list["PedidoEvento"]] = relationship(
        "PedidoEvento", back_populates="pedido", cascade="all, delete-orphan"
    )


class PedidoItem(Base):
    """Guarda qué productos y cantidades se pidieron en un Pedido."""
    __tablename__ = "pedido_items"
    __table_args__ = (
        CheckConstraint("cantidad > 0", name="ck_pedido_item_cantidad_positiva"),
        CheckConstraint("precio_unitario > 0", name="ck_pedido_item_precio_positivo"),
        Index("ix_pedido_items_pedido_id", "pedido_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    pedido_id: Mapped[int] = mapped_column(
        ForeignKey("pedidos.id", ondelete="CASCADE"), nullable=False
    )
    producto_id: Mapped[int] = mapped_column(
        ForeignKey("productos.id", ondelete="RESTRICT"), nullable=False
    )
    cantidad: Mapped[int] = mapped_column(Integer, nullable=False)
    precio_unitario: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    pedido: Mapped["Pedido"] = relationship("Pedido", back_populates="items")
    producto: Mapped["Producto"] = relationship("Producto", back_populates="pedido_items")


#TRANSACCIONES DE PAGO 
class Transaccion(Base):
    __tablename__ = "transacciones"
    __table_args__ = (
        CheckConstraint("importe > 0", name="ck_transaccion_importe_positivo"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    pedido_id: Mapped[int] = mapped_column(
        ForeignKey("pedidos.id", ondelete="RESTRICT"), nullable=False
    )
    # Identificador único de la transacción (único para evitar duplicados)
    transaction_id: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    importe: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    fecha_pago: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    pedido: Mapped["Pedido"] = relationship("Pedido", back_populates="transacciones")


# PAGOS FIRMADOS QUE NO CUADRAN CON UN PEDIDO: se conservan para revisarlos
class PagoEnRevision(Base):
    __tablename__ = "pagos_en_revision"
    __table_args__ = (
        UniqueConstraint("evento_id", name="uq_pago_revision_evento"),
        Index("ix_pagos_revision_negocio_recibido", "negocio_id", "recibido_en"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Nulos cuando la referencia no corresponde a ningún pedido.
    negocio_id: Mapped[int | None] = mapped_column(
        ForeignKey("negocios.id", ondelete="RESTRICT"), nullable=True
    )
    pedido_id: Mapped[int | None] = mapped_column(
        ForeignKey("pedidos.id", ondelete="RESTRICT"), nullable=True
    )
    num_ref: Mapped[str] = mapped_column(String(100), nullable=False)
    # Nulo cuando el monto del aviso es ilegible.
    monto: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    transaction_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    evento_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    motivo: Mapped[str] = mapped_column(String(255), nullable=False)
    recibido_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# WEBHOOK PEY | META    
class WebhookEvento(Base):
    #NO pasar dos veces el mismo evento
    __tablename__ = "webhook_eventos"
    __table_args__ = (
        UniqueConstraint("proveedor", "evento_id", name="uq_webhook_proveedor_evento"),
        Index("ix_webhook_eventos_recibido_en", "recibido_en"),
        Index(
            "ix_webhook_eventos_estado_actualizado",
            "proveedor",
            "estado",
            "actualizado_en",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    proveedor: Mapped[str] = mapped_column(String(32), nullable=False)  # 'pey' | 'whatsapp'
    evento_id: Mapped[str] = mapped_column(String(160), nullable=False)
    tipo_evento: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # SHA-256 del cuerpo recibido. No guardamos el payload completo (puede
    # contener datos personales/de pago y se retenía indefinidamente).
    payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # RECIBIDO -> PROCESANDO -> PROCESADO | ERROR (reintentable).
    estado: Mapped[str] = mapped_column(
        String(20), default="RECIBIDO", server_default="RECIBIDO", nullable=False
    )
    intentos: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )
    error_detalle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    procesado_en: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    actualizado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    recibido_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# RATE LIMITING por ventana fija, compartido entre workers/replicas.
class RateLimitBucket(Base):
    __tablename__ = "rate_limit_buckets"
    __table_args__ = (
        UniqueConstraint(
            "clave_hash", "ventana_inicio", name="uq_rate_limit_clave_ventana"
        ),
        Index("ix_rate_limit_ventana_inicio", "ventana_inicio"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # SHA-256 de la clave lógica (p. ej. login:IP:email) para no guardar PII.
    clave_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ventana_inicio: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    intentos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


# PEDIDOS Y EVENTOS | cambio de estado, registro
class PedidoEvento(Base):
    """Registra quién realizó un cambio importante en un pedido, estado anterior, estado nuevo y hora del servidor."""
    __tablename__ = "pedido_eventos"
    __table_args__ = (
        Index("ix_pedido_eventos_pedido_creado", "pedido_id", "creado_en"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    pedido_id: Mapped[int] = mapped_column(
        ForeignKey("pedidos.id", ondelete="CASCADE"), nullable=False
    )
    usuario_id: Mapped[int | None] = mapped_column(
        ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True
    )
    membresia_id: Mapped[int | None] = mapped_column(
        ForeignKey("membresias.id", ondelete="SET NULL"), nullable=True
    )
    estado_anterior: Mapped[str | None] = mapped_column(String(30), nullable=True)
    estado_nuevo: Mapped[str] = mapped_column(String(30), nullable=False)
    detalle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    pedido: Mapped["Pedido"] = relationship("Pedido", back_populates="eventos")
    usuario: Mapped["Usuario | None"] = relationship("Usuario", back_populates="eventos_pedido")
    membresia: Mapped["Membresia | None"] = relationship("Membresia", back_populates="entregas_realizadas")


# CARRITOS DE WHATSAPP EN ESPERA DE CONFIRMACIÓN (persisten entre reinicios/workers)
class CarritoPendiente(Base):
    __tablename__ = "carritos_pendientes"
    __table_args__ = (
        UniqueConstraint(
            "negocio_id", "telefono_cliente", name="uq_carrito_negocio_telefono"
        ),
        Index("ix_carritos_pendientes_expira_en", "expira_en"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    negocio_id: Mapped[int] = mapped_column(
        ForeignKey("negocios.id", ondelete="CASCADE"), nullable=False
    )
    telefono_cliente: Mapped[str] = mapped_column(String(32), nullable=False)
    # Líneas serializadas: producto_id, sku, nombre, cantidad y precio_unitario
    # (como string, para preservar el Decimal). Se revalidan al confirmar.
    lineas_json: Mapped[str] = mapped_column(Text, nullable=False)
    total: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    # SHA-256 del token incluido en los botones de WhatsApp; nunca el token.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expira_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    negocio: Mapped["Negocio"] = relationship("Negocio", back_populates="carritos_pendientes")