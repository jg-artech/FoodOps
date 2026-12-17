"""Ingresos de inventario por tienda y bodega de distribución

Revision ID: 024_ingresos_inventario
Revises: 023_orden_en_espera
Create Date: 2026-12-17

Pedido de Jorge (2026-12-17): cada tienda registra lo que recibe (los items
que se cuentan en apertura y cierre) para que el inventario teórico de Stock
en Vivo y del reporte de cierre lo sume. Lo que llega viene del centro de
distribución, de otra tienda o de otro origen (compra, proveedor).

- bodegas: ubicaciones que no son tiendas. Se crea "Centro de distribución",
  de donde salen los productos a las tiendas; por ahora lo lleva el
  responsable de la tienda #1 y su inventario propio queda para después.
- pedidos_reabastecimiento: un ingreso es un registro de tipo 'ingreso' ya
  recibido (estado 'entregado', confirmado_at = hora del registro), así que el
  cálculo del inventario lo suma sin cambios. Columnas nuevas: origen
  (origen_tipo bodega/tienda/otro, con su bodega, tienda o detalle), caja_id
  (la caja abierta al registrarlo), observacion y la anulación (anulado_por,
  anulado_at, motivo_anulacion; estado 'anulado', que no suma).
"""
from alembic import op
import sqlalchemy as sa

revision = "024_ingresos_inventario"
down_revision = "023_orden_en_espera"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bodegas",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("nombre", sa.String(100), nullable=False),
        sa.Column("activo", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=True, server_default=sa.text("(now() at time zone 'utc')")),
        sa.UniqueConstraint("nombre", name="uq_bodegas_nombre"),
    )
    op.execute("INSERT INTO bodegas (nombre) VALUES ('Centro de distribución')")

    op.add_column("pedidos_reabastecimiento", sa.Column("origen_tipo", sa.String(20), nullable=True))
    op.add_column(
        "pedidos_reabastecimiento",
        sa.Column("origen_bodega_id", sa.Integer(), sa.ForeignKey("bodegas.id"), nullable=True),
    )
    op.add_column(
        "pedidos_reabastecimiento",
        sa.Column("origen_punto_id", sa.Integer(), sa.ForeignKey("puntos_venta.id"), nullable=True),
    )
    op.add_column("pedidos_reabastecimiento", sa.Column("origen_detalle", sa.String(100), nullable=True))
    op.add_column(
        "pedidos_reabastecimiento",
        sa.Column("caja_id", sa.Integer(), sa.ForeignKey("cajas_diarias.id"), nullable=True),
    )
    op.add_column("pedidos_reabastecimiento", sa.Column("observacion", sa.String(300), nullable=True))
    op.add_column(
        "pedidos_reabastecimiento",
        sa.Column("anulado_por", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
    )
    op.add_column("pedidos_reabastecimiento", sa.Column("anulado_at", sa.DateTime(), nullable=True))
    op.add_column("pedidos_reabastecimiento", sa.Column("motivo_anulacion", sa.String(200), nullable=True))
    op.create_check_constraint(
        "ck_pedidos_reabastecimiento_origen",
        "pedidos_reabastecimiento",
        "origen_tipo IS NULL"
        " OR (origen_tipo = 'bodega' AND origen_bodega_id IS NOT NULL AND origen_punto_id IS NULL)"
        " OR (origen_tipo = 'tienda' AND origen_punto_id IS NOT NULL AND origen_bodega_id IS NULL)"
        " OR (origen_tipo = 'otro' AND origen_detalle IS NOT NULL"
        "     AND origen_bodega_id IS NULL AND origen_punto_id IS NULL)",
    )
    op.create_index("ix_pedidos_reabastecimiento_caja_id", "pedidos_reabastecimiento", ["caja_id"])


def downgrade() -> None:
    op.drop_index("ix_pedidos_reabastecimiento_caja_id", table_name="pedidos_reabastecimiento")
    op.drop_constraint("ck_pedidos_reabastecimiento_origen", "pedidos_reabastecimiento", type_="check")
    for columna in (
        "motivo_anulacion", "anulado_at", "anulado_por", "observacion", "caja_id",
        "origen_detalle", "origen_punto_id", "origen_bodega_id", "origen_tipo",
    ):
        op.drop_column("pedidos_reabastecimiento", columna)
    op.drop_table("bodegas")
