"""Transferencias de producto entre tiendas

Revision ID: 025_transferencias_tiendas
Revises: 024_ingresos_inventario
Create Date: 2026-12-17

Pedido de Jorge (2026-12-17): una tienda manda producto a otra (por ejemplo,
el pollo que no vendió al final del día). La que manda registra la salida y
la que recibe confirma lo que le llegó. La salida resta en la tienda que
manda (columna Salida del inventario) y la recepción suma en la que recibe
(columna Ingreso).

Se guarda en pedidos_reabastecimiento con tipo 'transferencia': punto_id es
la tienda que recibe y origen_punto_id la que manda; estado 'enviado' (en
camino), 'entregado' (recibida) o 'anulado'. created_at es la hora de la
salida y confirmado_at la de la recepción. Columnas nuevas:

- caja_origen_id: la caja abierta de la tienda que manda al registrar la
  salida (caja_id queda para la caja en que se recibe).
- recibido_en_apertura: la tienda que recibe ya lo contó en su inventario de
  apertura (llegó con la caja cerrada); queda recibida sin sumar como
  ingreso.
"""
from alembic import op
import sqlalchemy as sa

revision = "025_transferencias_tiendas"
down_revision = "024_ingresos_inventario"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pedidos_reabastecimiento",
        sa.Column("caja_origen_id", sa.Integer(), sa.ForeignKey("cajas_diarias.id"), nullable=True),
    )
    op.add_column(
        "pedidos_reabastecimiento",
        sa.Column("recibido_en_apertura", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_check_constraint(
        "ck_pedidos_reabastecimiento_transferencia",
        "pedidos_reabastecimiento",
        "tipo <> 'transferencia'"
        " OR (origen_tipo = 'tienda' AND origen_punto_id IS NOT NULL AND origen_punto_id <> punto_id"
        "     AND caja_origen_id IS NOT NULL)",
    )
    op.create_index(
        "ix_pedidos_reabastecimiento_origen_punto_id", "pedidos_reabastecimiento", ["origen_punto_id"])


def downgrade() -> None:
    op.drop_index("ix_pedidos_reabastecimiento_origen_punto_id", table_name="pedidos_reabastecimiento")
    op.drop_constraint("ck_pedidos_reabastecimiento_transferencia", "pedidos_reabastecimiento", type_="check")
    op.drop_column("pedidos_reabastecimiento", "recibido_en_apertura")
    op.drop_column("pedidos_reabastecimiento", "caja_origen_id")
