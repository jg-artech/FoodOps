"""Modelos SQLAlchemy para BD"""

from sqlalchemy import Column, Integer, String, Float, DateTime, Boolean, CheckConstraint, ForeignKey, Enum, Text, JSON, BigInteger, TIMESTAMP, UniqueConstraint, Index, Numeric, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship
from datetime import datetime
from decimal import Decimal
import enum

Base = declarative_base()

# Enums
class UserRol(str, enum.Enum):
    ADMIN = "admin"
    GERENTE_GENERAL = "gerente_general"
    GERENTE_CENTRAL = "gerente_central"
    GERENTE_PUNTO = "gerente_punto"
    RESP_TIENDA = "resp_tienda"
    REPARTIDOR = "repartidor"
    TOMADOR_ORDEN = "tomador_orden"
    COCINERO = "cocinero"
    BODEGUERO = "bodeguero"

class OrdenEstado(str, enum.Enum):
    # Orden que el cliente paga al llegar a recogerla (migración 023): no va a
    # Cocina, no es venta ni descuenta inventario hasta que se cobra y se
    # envía a cocina (POST /api/ordenes/{id}/enviar-cocina).
    EN_ESPERA = "en_espera"
    PENDIENTE = "pendiente"
    PREPARANDO = "preparando"
    LISTO = "listo"
    ENTREGADO = "entregado"
    CANCELADO = "cancelado"

class MetodoPago(str, enum.Enum):
    EFECTIVO = "efectivo"
    TARJETA = "tarjeta"
    TRANSFERENCIA = "transferencia"

# Modelos

class Empresa(Base):
    __tablename__ = "empresas"
    
    id = Column(Integer, primary_key=True)
    nombre = Column(String(255), nullable=False)
    nit = Column(String(20), unique=True, nullable=False)
    registro_tributario = Column(String(20))
    telefono = Column(String(20))
    email = Column(String(255))
    direccion = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    puntos = relationship("PuntoVenta", back_populates="empresa")
    usuarios = relationship("Usuario", back_populates="empresa")

# Tope del cargo de entrega si la tienda no tiene otro (migración 014).
TOPE_CARGO_ENTREGA_DEFAULT = Decimal("200.00")


class PuntoVenta(Base):
    __tablename__ = "puntos_venta"
    
    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    nombre = Column(String(255), nullable=False)
    direccion = Column(Text)
    telefono = Column(String(20))
    activo = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Impresión por agente de tienda (docs/DISENO_IMPRESION.md §3). El token
    # del agente NO va aquí: vive en tokens_agente.
    impresora_ip = Column(String(45), nullable=True)
    impresora_puerto = Column(Integer, nullable=False, default=9100, server_default="9100")
    impresora_activa = Column(Boolean, nullable=False, default=False, server_default="false")
    # Si es False, nunca se generan trabajos ABRIR_CAJON para esta tienda.
    cajon_activo = Column(Boolean, nullable=False, default=False, server_default="false")
    # Cargo de entrega máximo sin autorización de un responsable (migración
    # 014). Lo cambia solo admin/gerente_general (PATCH /api/puntos-venta).
    tope_cargo_entrega = Column(
        Numeric(10, 2), nullable=False, default=TOPE_CARGO_ENTREGA_DEFAULT, server_default=text("200.00")
    )

    __table_args__ = (
        CheckConstraint("tope_cargo_entrega >= 0", name="ck_puntos_venta_tope_cargo_entrega"),
    )
    
    empresa = relationship("Empresa", back_populates="puntos")
    usuarios = relationship("Usuario", back_populates="punto")
    ordenes = relationship("Orden", back_populates="punto")

class Usuario(Base):
    __tablename__ = "usuarios"
    
    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=True)
    username = Column(String(100), unique=True, nullable=False)
    email = Column(String(255), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    nombre_completo = Column(String(255))
    rol = Column(Enum(UserRol), default=UserRol.TOMADOR_ORDEN)
    activo = Column(Boolean, default=True)
    intentos_fallidos = Column(Integer, default=0, nullable=False)
    bloqueado_hasta = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    empresa = relationship("Empresa", back_populates="usuarios")
    punto = relationship("PuntoVenta", back_populates="usuarios")

    # Un rol de tienda sin tienda asignada produce una sesión inoperable
    # (ver migración 010). El enum guarda el NOMBRE del miembro, no su valor.
    __table_args__ = (
        CheckConstraint(
            "punto_id IS NOT NULL OR rol::text IN ('ADMIN', 'GERENTE_GENERAL', 'GERENTE_CENTRAL')",
            name="ck_usuarios_tienda_segun_rol",
        ),
    )

# Estados del vuelto de una orden en efectivo (migración 019). Texto con CHECK.
VUELTO_PREPARADO = "preparado"
VUELTO_PREPARADO_MANUAL = "preparado_manual"
VUELTO_ENTREGADO = "entregado"

# ordenes.estado_cobro. en_espera (migración 023): la orden aún no tiene
# método de pago; se fija al enviarla a cocina.
ESTADO_COBRO_EN_ESPERA = "en_espera"
ESTADO_COBRO_VALIDOS = ("pendiente_recibir", "cobrada", ESTADO_COBRO_EN_ESPERA)
# transacciones_venta.estado de una orden en espera: no cuenta como venta ni
# tiene componentes hasta que la orden se envía a cocina.
TRANSACCION_EN_ESPERA = "en_espera"


class Orden(Base):
    __tablename__ = "ordenes"
    
    id = Column(Integer, primary_key=True)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    numero_orden = Column(String(50), nullable=False)
    cliente_nombre = Column(String(255))
    cliente_telefono = Column(String(20))
    cliente_direccion = Column(Text)
    estado = Column(Enum(OrdenEstado), default=OrdenEstado.PENDIENTE)
    metodo_pago = Column(Enum(MetodoPago))
    total = Column(Float, nullable=False)
    dinero_recibido = Column(Float)  # lo que el vendedor estimó al crear la orden
    vuelto = Column(Float)           # vuelto ESPERADO, calculado por el vendedor
    es_domicilio = Column(Boolean, default=False)
    notas_especiales = Column(Text)
    tomada_por = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    actualizado_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Estado de cobro: eje independiente de `estado` (que es exclusivamente
    # de cocina - ver docs/AUDITORIA_COBRO_EFECTIVO.md, hallazgo crítico).
    # String simple, no Enum nativo de Postgres, igual que CajaDiaria.estado/
    # TransaccionVenta.estado/PedidoReabastecimiento.estado en el resto del
    # proyecto - evita el ALTER TYPE ADD VALUE para agregar un estado futuro.
    # Valores: "pendiente_recibir" | "cobrada" | "en_espera". Las órdenes que
    # no son en efectivo nacen directamente en "cobrada" (tarjeta/transferencia
    # se confirman al momento, no hay entrega física de efectivo que esperar);
    # las que esperan al cliente (estado en_espera), en "en_espera".
    estado_cobro = Column(String(20), nullable=False, default="cobrada")
    # Confirmados por el responsable al recibir el efectivo - distintos de
    # dinero_recibido/vuelto (el estimado del vendedor), aunque coincidan.
    monto_recibido = Column(Float, nullable=True)
    vuelto_entregado = Column(Float, nullable=True)
    confirmado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    confirmado_at = Column(DateTime, nullable=True)

    # Quién prepara la orden en cocina (migración 016). Se guarda el id, no el
    # nombre: renombrar a alguien no altera los reportes.
    responsable_cocina_id = Column(Integer, ForeignKey("personal_cocina.id"), nullable=True)
    # Hora de la primera asignación de responsable.
    en_preparacion_at = Column(DateTime, nullable=True)
    # Las órdenes anteriores a la migración 016 quedan en false (se cierran sin
    # responsable); las nuevas no pasan a listo ni a entregado sin él.
    exige_responsable_cocina = Column(Boolean, nullable=False, default=True, server_default="false")

    # Vuelto que prepara el cajero al confirmar la entrega por lote (migración
    # 019). Campo aparte de monto_recibido / vuelto_entregado (montos de la 011).
    # null: sin vuelto o pendiente de preparar; 'preparado': el agente imprimió
    # el ticket de vuelto; 'preparado_manual': tienda sin impresora, lo marcó el
    # cajero; 'entregado': se entregó al cliente con el paquete.
    vuelto_estado = Column(String(20), nullable=True)
    # Copia fija de `vuelto` al confirmar la entrega.
    vuelto_monto = Column(Numeric(10, 2), nullable=True)
    vuelto_preparado_at = Column(DateTime, nullable=True)
    vuelto_entregado_at = Column(DateTime, nullable=True)

    # Hora en que una orden en espera se cobró y se envió a cocina (migración
    # 023). Cocina cuenta el tiempo desde aquí, no desde created_at.
    enviada_cocina_at = Column(DateTime, nullable=True)

    punto = relationship("PuntoVenta", back_populates="ordenes")
    # lazy="selectin": el nombre llega en una segunda consulta (IN), sin una
    # consulta por fila. "joined" no sirve: rompe los SELECT ... FOR UPDATE.
    responsable_cocina = relationship("PersonalCocina", lazy="selectin")
    items = relationship("OrdenItem", back_populates="orden")
    tomada_por_usuario = relationship("Usuario", foreign_keys=[tomada_por])

    # Único por tienda, no global: los números previos al multitienda no
    # llevaban la tienda en el prefijo (ver migración 010).
    __table_args__ = (
        UniqueConstraint("punto_id", "numero_orden", name="uq_ordenes_punto_numero"),
        # Ya existía en la base desde la 011; la 023 le agrega en_espera.
        CheckConstraint(
            "estado_cobro IN (" + ", ".join(f"'{e}'" for e in ESTADO_COBRO_VALIDOS) + ")",
            name="ck_ordenes_estado_cobro_valido",
        ),
        CheckConstraint(
            f"vuelto_estado IS NULL OR vuelto_estado IN ('{VUELTO_PREPARADO}', '{VUELTO_PREPARADO_MANUAL}', '{VUELTO_ENTREGADO}')",
            name="ck_ordenes_vuelto_estado",
        ),
        CheckConstraint(
            "vuelto_estado IS NULL OR (vuelto_monto > 0 AND vuelto_preparado_at IS NOT NULL)",
            name="ck_ordenes_vuelto_preparado",
        ),
        CheckConstraint(
            f"(vuelto_estado = '{VUELTO_ENTREGADO}') = (vuelto_entregado_at IS NOT NULL)",
            name="ck_ordenes_vuelto_entregado",
        ),
    )

class PersonalCocina(Base):
    """Personal de cocina de una tienda (migración 016). Sin borrado físico:
    hay rotación, y las órdenes conservan el id de quien las preparó.
    Sin vínculo con usuarios: la cocina puede usar un usuario compartido."""

    __tablename__ = "personal_cocina"

    id = Column(Integer, primary_key=True)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    nombre = Column(String(100), nullable=False)
    activo = Column(Boolean, nullable=False, default=True, server_default="true")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (Index("ix_personal_cocina_punto_activo", "punto_id", "activo"),)


ITEM_TIPO_PRODUCTO = "producto"
ITEM_TIPO_ENTREGA = "entrega"
NOMBRE_CARGO_ENTREGA = "Cargo de entrega"


class OrdenItem(Base):
    __tablename__ = "orden_items"

    id = Column(Integer, primary_key=True)
    orden_id = Column(Integer, ForeignKey("ordenes.id"), nullable=False)
    producto = Column(String(255), nullable=False)
    cantidad = Column(Integer, nullable=False)
    precio_unitario = Column(Float, nullable=False)
    subtotal = Column(Float, nullable=False)
    especiales = Column(Text)
    # 'producto' | 'entrega' (migración 014). El cargo de entrega es una línea
    # más que suma al total; a lo sumo una por orden.
    tipo = Column(String(20), nullable=False, default=ITEM_TIPO_PRODUCTO, server_default=ITEM_TIPO_PRODUCTO)

    orden = relationship("Orden", back_populates="items")

    __table_args__ = (
        CheckConstraint("tipo IN ('producto', 'entrega')", name="ck_orden_items_tipo"),
        Index(
            "ux_orden_items_entrega_por_orden",
            "orden_id",
            unique=True,
            postgresql_where=text("tipo = 'entrega'"),
        ),
    )


class TipoVenta(str, enum.Enum):
    INDIVIDUAL = "individual"
    COMBO = "combo"
    INICIATIVA = "iniciativa"


class TransaccionVenta(Base):
    __tablename__ = "transacciones_venta"

    id = Column(Integer, primary_key=True)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    orden_id = Column(Integer, ForeignKey("ordenes.id"), nullable=True)

    tipo_venta = Column(Enum(TipoVenta), nullable=False, default=TipoVenta.INDIVIDUAL)
    nombre_iniciativa = Column(String(100), nullable=True)

    cliente_nombre = Column(String(100), nullable=True)
    cliente_telefono = Column(String(20), nullable=True)
    cliente_direccion = Column(Text, nullable=True)
    tipo_cliente = Column(String(20), nullable=False, default="para_llevar")

    precio_venta = Column(Float, nullable=False)
    costo_total = Column(Float, nullable=False, default=0)
    margen_bruto = Column(Float, nullable=False, default=0)
    margen_pct = Column(Float, nullable=False, default=0)

    metodo_pago = Column(String(50), nullable=True)
    items_json = Column(JSON, nullable=False, default=list)
    requerimientos_especiales = Column(Text, nullable=True)
    estado = Column(String(50), nullable=False, default="completada")

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id = Column(BigInteger, primary_key=True)
    usuario_id = Column(Integer, nullable=True)
    punto_id = Column(Integer, nullable=True)
    accion = Column(String(60), nullable=False)
    entidad = Column(String(40), nullable=False)
    entidad_id = Column(String(40), nullable=True)
    detalle = Column(JSON, nullable=True)
    ip = Column(String(45), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Impresión por agente de tienda (docs/DISENO_IMPRESION.md §5, §6)
# ---------------------------------------------------------------------------
# tipo/estado son String + CHECK, no Enum nativo: misma convención que
# ordenes.estado_cobro (migración 011), evita ALTER TYPE y la confusión
# nombre/valor del Enum de SQLAlchemy.

TRABAJO_TIPO_TICKET = "ticket"
TRABAJO_TIPO_ABRIR_CAJON = "abrir_cajon"
TRABAJO_TIPO_TICKET_VUELTO = "ticket_vuelto"

TRABAJO_ESTADO_PENDIENTE = "pendiente"
TRABAJO_ESTADO_IMPRIMIENDO = "imprimiendo"
TRABAJO_ESTADO_OK = "ok"
TRABAJO_ESTADO_ERROR = "error"

# Motivo fijo del trabajo ABRIR_CAJON que crea confirmar-cobro.
MOTIVO_CAJON_COBRO_EFECTIVO = "cobro_efectivo"
# Motivo fijo del ABRIR_CAJON que crea la confirmación de una entrega (019).
MOTIVO_CAJON_ENTREGA_EFECTIVO = "entrega_efectivo"
# Ticket de una orden a domicilio en efectivo que sale al marcarla LISTO,
# antes del cobro (2026-12-15): al confirmar después la entrega del efectivo
# ya no se imprime otro.
MOTIVO_TICKET_SALIDA_DOMICILIO = "salida_domicilio"
# Ticket de una orden en espera ya pagada que sale cuando el responsable la
# envía a cocina (2026-12-15): al confirmar su entrega de efectivo no sale.
MOTIVO_TICKET_LIBERAR_ESPERA = "liberar_espera"


class TrabajoImpresion(Base):
    __tablename__ = "trabajos_impresion"

    id = Column(BigInteger, primary_key=True)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    tipo = Column(String(20), nullable=False)
    # JSON estructurado, NUNCA HTML: el agente arma el ESC/POS.
    payload = Column(JSON, nullable=False, default=dict)
    estado = Column(String(20), nullable=False, default=TRABAJO_ESTADO_PENDIENTE)
    solicitado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    # Obligatorio para ABRIR_CAJON manual; "cobro_efectivo" para el automático.
    motivo = Column(String(200), nullable=True)
    orden_id = Column(Integer, ForeignKey("ordenes.id"), nullable=True)
    # Cajón de una entrega de efectivo confirmada (motivo "entrega_efectivo").
    entrega_id = Column(Integer, ForeignKey("entregas_efectivo.id"), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    tomado_at = Column(DateTime, nullable=True)
    completado_at = Column(DateTime, nullable=True)
    error = Column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "tipo IN ('ticket', 'abrir_cajon', 'ticket_vuelto')", name="ck_trabajos_impresion_tipo"
        ),
        CheckConstraint(
            "estado IN ('pendiente', 'imprimiendo', 'ok', 'error')",
            name="ck_trabajos_impresion_estado",
        ),
        Index("ix_trabajos_impresion_punto_estado", "punto_id", "estado"),
        Index("ix_trabajos_impresion_orden", "orden_id"),
        # Parcial: a lo sumo un ABRIR_CAJON por orden, pero TICKET sin límite
        # (reimpresiones). Los ABRIR_CAJON manuales tienen orden_id NULL y en
        # Postgres los NULL no chocan en un índice único.
        Index(
            "ux_trabajos_impresion_cajon_por_orden",
            "orden_id",
            unique=True,
            postgresql_where=text("tipo = 'abrir_cajon'"),
        ),
        # A lo sumo un ABRIR_CAJON por entrega confirmada.
        Index(
            "ux_trabajos_impresion_cajon_por_entrega",
            "entrega_id",
            unique=True,
            postgresql_where=text("tipo = 'abrir_cajon'"),
        ),
    )


class TokenAgente(Base):
    __tablename__ = "tokens_agente"

    id = Column(Integer, primary_key=True)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    token_hash = Column(String(64), nullable=False, unique=True)  # sha256 hex
    activo = Column(Boolean, nullable=False, default=True)
    creado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    revocado_at = Column(DateTime, nullable=True)
    # Heartbeat: se actualiza en cada request autenticado del agente.
    ultima_conexion_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("ix_tokens_agente_punto_activo", "punto_id", "activo"),
        Index(
            "ux_tokens_agente_punto_unico_activo",
            "punto_id",
            unique=True,
            postgresql_where=text("activo = true"),
        ),
    )


class DatosFacturacion(Base):
    """Datos fiscales capturados al cobrar (migración 013). Fase 1: solo se
    guardan; no se emite factura ni se guarda su número. Una orden sin fila
    equivale a requiere_factura = false."""

    __tablename__ = "datos_facturacion"

    id = Column(Integer, primary_key=True)
    orden_id = Column(Integer, ForeignKey("ordenes.id", ondelete="RESTRICT"), nullable=False)
    requiere_factura = Column(Boolean, nullable=False, default=False, server_default="false")
    nit = Column(String(20), nullable=True)
    nombre_fiscal = Column(String(200), nullable=True)
    direccion_fiscal = Column(String(255), nullable=True)
    factura_generada = Column(Boolean, nullable=False, default=False, server_default="false")
    factura_generada_por = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    factura_generada_at = Column(DateTime, nullable=True)
    capturado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    capturado_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    actualizado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    actualizado_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("orden_id", name="uq_datos_facturacion_orden"),
        CheckConstraint(
            "NOT factura_generada OR (requiere_factura "
            "AND factura_generada_por IS NOT NULL AND factura_generada_at IS NOT NULL)",
            name="ck_datos_facturacion_generada",
        ),
    )


class AutorizacionCargoUsada(Base):
    """Token de autorización de cargo de entrega ya usado (migración 014).
    La PK sobre jti es la que garantiza el uso único."""

    __tablename__ = "autorizaciones_cargo_usadas"

    jti = Column(String(64), primary_key=True)
    orden_id = Column(Integer, ForeignKey("ordenes.id"), nullable=False)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    autorizado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    usado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    monto = Column(Numeric(10, 2), nullable=False)
    usado_at = Column(DateTime, nullable=False, default=datetime.utcnow)
