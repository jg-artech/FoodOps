"""Modelos SQLAlchemy para Módulo D: Caja y Tienda (efectivo, inventario diario, gastos, desperdicios, fondos de repartidor)"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)

from foodops.db.models import Base


class CajaDiaria(Base):
    __tablename__ = "cajas_diarias"

    id = Column(Integer, primary_key=True)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    fecha = Column(Date, nullable=False)
    fondo_inicial = Column(Numeric(10, 2), nullable=False)
    efectivo_esperado = Column(Numeric(10, 2))
    efectivo_contado = Column(Numeric(10, 2))
    descuadre = Column(Numeric(10, 2))
    estado = Column(String(20), nullable=False, default="abierta")
    abierta_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    cerrada_por = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    observacion_gerente = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    cerrada_at = Column(DateTime, nullable=True)
    # Migración 020: desglose del esperado tal como se calculó al cerrar
    # (foto fija para el reporte) y nota opcional de quien cierra.
    cierre_detalle = Column(JSON, nullable=True)
    observacion_cierre = Column(Text, nullable=True)
    # Migración 021: revisión de gerencia (gerente general o admin). La nota
    # va en observacion_gerente.
    revisada_por = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    revisada_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("punto_id", "fecha", name="uq_cajas_punto_fecha"),)


class ArqueoCaja(Base):
    """Billetes y monedas contados al cerrar la caja (migración 020): una
    fila por denominación con cantidad > 0. Su suma es efectivo_contado."""

    __tablename__ = "arqueos_caja"

    id = Column(Integer, primary_key=True)
    caja_id = Column(Integer, ForeignKey("cajas_diarias.id"), nullable=False, index=True)
    tipo = Column(String(10), nullable=False)
    denominacion = Column(Numeric(10, 2), nullable=False)
    cantidad = Column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint("tipo IN ('billete', 'moneda')", name="ck_arqueos_caja_tipo"),
        CheckConstraint("denominacion > 0", name="ck_arqueos_caja_denominacion"),
        CheckConstraint("cantidad > 0", name="ck_arqueos_caja_cantidad"),
        UniqueConstraint("caja_id", "tipo", "denominacion", name="uq_arqueos_caja_denominacion"),
    )


class Gasto(Base):
    __tablename__ = "gastos"

    id = Column(Integer, primary_key=True)
    caja_id = Column(Integer, ForeignKey("cajas_diarias.id"), nullable=False)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    categoria = Column(String(40), nullable=False)
    descripcion = Column(String(200), nullable=False)
    monto = Column(Numeric(10, 2), nullable=False)
    registrado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (CheckConstraint("monto > 0", name="ck_gastos_monto_positivo"),)


class Desperdicio(Base):
    __tablename__ = "desperdicios"

    id = Column(Integer, primary_key=True)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    producto_id = Column(Integer, nullable=True)
    item_inventario_id = Column(Integer, ForeignKey("items_inventario.id"), nullable=True)
    cantidad = Column(Numeric(8, 2), nullable=False)
    unidad = Column(String(20), nullable=False)
    motivo = Column(String(200), nullable=True)
    costo_estimado = Column(Numeric(10, 2), nullable=True)
    registrado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (CheckConstraint("cantidad > 0", name="ck_desperdicios_cantidad_positiva"),)


class ItemInventario(Base):
    """Catálogo de inventario de la EMPRESA, no de la tienda: las recetas
    (producto_componentes) apuntan a estos ids desde cualquier tienda y el
    stock por tienda se calcula en otras tablas. punto_id queda como NULL;
    la migración 010 limpió los valores heredados."""

    __tablename__ = "items_inventario"

    id = Column(Integer, primary_key=True)
    punto_id = Column(Integer, nullable=True)
    nombre = Column(String(100), nullable=False)
    tipo = Column(String(20), nullable=False)
    unidad = Column(String(20), nullable=False)
    producto_menu_id = Column(Integer, nullable=True)
    orden_conteo = Column(Integer, nullable=False)
    activo = Column(Boolean, default=True)
    # Migración 022: en qué conteo del Inventario Diario sale el item. El
    # orden es uno solo (orden_conteo) para apertura y cierre.
    contar_apertura = Column(Boolean, nullable=False, default=True, server_default="true")
    contar_cierre = Column(Boolean, nullable=False, default=True, server_default="true")
    created_at = Column(DateTime, default=datetime.utcnow)
    # Módulo D: responsable de abastecimiento (POLLO/VEGETAL/DESECHABLE_SALSA),
    # ver migración 007_modulo_d_abastecimiento
    responsable_abastecimiento = Column(String(30), nullable=True)


class InventarioDiario(Base):
    __tablename__ = "inventarios_diarios"

    id = Column(Integer, primary_key=True)
    caja_id = Column(Integer, ForeignKey("cajas_diarias.id"), nullable=False)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    fecha = Column(Date, nullable=False)
    momento = Column(String(20), nullable=False)
    registrado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    completado = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("punto_id", "fecha", "momento", name="uq_inv_diario_punto_fecha_momento"),
    )


class InventarioDetalle(Base):
    __tablename__ = "inventario_detalle"

    id = Column(BigInteger, primary_key=True)
    inventario_id = Column(Integer, ForeignKey("inventarios_diarios.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("items_inventario.id"), nullable=False)
    cantidad = Column(Numeric(10, 2), nullable=False)

    __table_args__ = (
        UniqueConstraint("inventario_id", "item_id", name="uq_inv_detalle_inventario_item"),
        CheckConstraint("cantidad >= 0", name="ck_inv_detalle_cantidad_no_negativa"),
    )


class FondoRepartidor(Base):
    __tablename__ = "fondos_repartidor"

    id = Column(Integer, primary_key=True)
    caja_id = Column(Integer, ForeignKey("cajas_diarias.id"), nullable=False)
    repartidor_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    monto_entregado = Column(Numeric(10, 2), nullable=False)
    monto_liquidado = Column(Numeric(10, 2), nullable=True)
    diferencia = Column(Numeric(10, 2), nullable=True)
    estado = Column(String(20), nullable=False, default="entregado")
    entregado_at = Column(DateTime, default=datetime.utcnow)
    liquidado_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class TransaccionPedido(Base):
    __tablename__ = "transacciones_pedidos"

    id = Column(Integer, primary_key=True)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    tipo = Column(String(30), nullable=False)
    items_json = Column(JSON, nullable=False)
    estado = Column(String(20), nullable=False, default="pendiente")
    creado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    completado_por = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    completado_at = Column(DateTime, nullable=True)


# Estados de una entrega de efectivo del vendedor al cajero (migración 018).
ENTREGA_PENDIENTE = "pendiente"
ENTREGA_CONFIRMADA = "confirmada"
ENTREGA_RECHAZADA = "rechazada"


class EntregaEfectivo(Base):
    """Entrega por lote de órdenes en efectivo de un vendedor al cajero
    (ROLES_CONFIRMAR_COBRO), confirmada o rechazada en el momento (migración
    019). Al confirmarla, sus órdenes pasan a COBRADA; un rechazo no cambia
    órdenes. Las órdenes del lote están en entrega_ordenes.

    - monto_declarado: suma de recibido de sus órdenes. Nunca se edita; una
      corrección es una entrega nueva.
    - monto_contado: solo al rechazar, opcional e informativo (lo que contó
      el cajero). No reemplaza a monto_declarado.
    - confirmado_at: hora en que el cajero resolvió la entrega, sea
      confirmación o rechazo.
    """

    __tablename__ = "entregas_efectivo"

    id = Column(Integer, primary_key=True)
    punto_id = Column(Integer, ForeignKey("puntos_venta.id"), nullable=False)
    caja_id = Column(Integer, ForeignKey("cajas_diarias.id"), nullable=False)
    vendedor_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    cajero_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    monto_declarado = Column(Numeric(10, 2), nullable=False)
    monto_contado = Column(Numeric(10, 2), nullable=True)
    estado = Column(String(20), nullable=False, default=ENTREGA_PENDIENTE, server_default=ENTREGA_PENDIENTE)
    observacion = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    confirmado_at = Column(DateTime, nullable=True)

    __table_args__ = (
        CheckConstraint("monto_declarado > 0", name="ck_entregas_efectivo_monto_positivo"),
        CheckConstraint(
            "estado IN ('pendiente', 'confirmada', 'rechazada')",
            name="ck_entregas_efectivo_estado",
        ),
        # Pendiente: sin cajero ni hora. Resuelta: con los dos.
        CheckConstraint(
            "(estado = 'pendiente' AND cajero_id IS NULL AND confirmado_at IS NULL)"
            " OR (estado <> 'pendiente' AND cajero_id IS NOT NULL AND confirmado_at IS NOT NULL)",
            name="ck_entregas_efectivo_resolucion",
        ),
        # Quien registró la entrega no la confirma ni la rechaza.
        CheckConstraint(
            "cajero_id IS NULL OR cajero_id <> vendedor_id",
            name="ck_entregas_efectivo_cajero_distinto",
        ),
        # El rechazo lleva observación; monto_contado solo en el rechazo.
        CheckConstraint(
            "estado <> 'rechazada' OR (observacion IS NOT NULL AND length(trim(observacion)) > 0)",
            name="ck_entregas_efectivo_rechazo_con_observacion",
        ),
        CheckConstraint(
            "monto_contado IS NULL OR (estado = 'rechazada' AND monto_contado >= 0)",
            name="ck_entregas_efectivo_monto_contado",
        ),
        Index("ix_entregas_efectivo_caja_estado", "caja_id", "estado"),
        Index("ix_entregas_efectivo_vendedor", "vendedor_id"),
    )


class EntregaOrden(Base):
    """Órdenes incluidas en una entrega (migración 019).

    - recibido: copia del recibido de la orden al registrar la entrega; la
      suma de las filas iguala monto_declarado.
    - activa: true mientras la entrega está pendiente o confirmada. Al
      rechazarla pasa a false y la orden puede ir en otra entrega. Una orden
      no está en dos entregas activas a la vez (índice único parcial).
    """

    __tablename__ = "entrega_ordenes"

    entrega_id = Column(Integer, ForeignKey("entregas_efectivo.id"), primary_key=True)
    orden_id = Column(Integer, ForeignKey("ordenes.id"), primary_key=True)
    recibido = Column(Numeric(10, 2), nullable=False)
    activa = Column(Boolean, nullable=False, default=True, server_default="true")

    __table_args__ = (
        CheckConstraint("recibido > 0", name="ck_entrega_ordenes_recibido"),
        Index(
            "ux_entrega_ordenes_orden_activa",
            "orden_id",
            unique=True,
            postgresql_where=text("activa"),
        ),
    )
