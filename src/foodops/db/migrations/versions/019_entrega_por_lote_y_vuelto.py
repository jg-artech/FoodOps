"""Entrega de efectivo por lote de órdenes y vuelto por orden.

- ordenes: vuelto_estado (null | preparado | preparado_manual | entregado),
  vuelto_monto, vuelto_preparado_at, vuelto_entregado_at. Campos aparte de
  monto_recibido / vuelto_entregado (montos de la 011).
- entregas_efectivo: monto pasa a monto_declarado (suma de recibido del lote).
- entrega_ordenes: órdenes de cada entrega, con el recibido copiado y 'activa'
  (false al rechazar). Una orden no está en dos entregas activas a la vez.
- trabajos_impresion: tipo 'ticket_vuelto' y entrega_id para el cajón de una
  entrega confirmada (a lo sumo uno por entrega).

Sin backfill: las órdenes existentes quedan con vuelto_estado null y las
entregas existentes, sin órdenes asociadas.

El downgrade se niega si hay trabajos ticket_vuelto o cajones ligados a una
entrega, para no borrar historial sin avisar.

Revision ID: 019_entrega_por_lote_y_vuelto
Revises: 018_entregas_efectivo
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa

revision = "019_entrega_por_lote_y_vuelto"
down_revision = "018_entregas_efectivo"
branch_labels = None
depends_on = None


def upgrade():
    # ordenes: vuelto por orden
    op.add_column("ordenes", sa.Column("vuelto_estado", sa.String(20), nullable=True))
    op.add_column("ordenes", sa.Column("vuelto_monto", sa.Numeric(10, 2), nullable=True))
    op.add_column("ordenes", sa.Column("vuelto_preparado_at", sa.DateTime(), nullable=True))
    op.add_column("ordenes", sa.Column("vuelto_entregado_at", sa.DateTime(), nullable=True))
    op.create_check_constraint(
        "ck_ordenes_vuelto_estado",
        "ordenes",
        "vuelto_estado IS NULL OR vuelto_estado IN ('preparado', 'preparado_manual', 'entregado')",
    )
    op.create_check_constraint(
        "ck_ordenes_vuelto_preparado",
        "ordenes",
        "vuelto_estado IS NULL OR (vuelto_monto > 0 AND vuelto_preparado_at IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_ordenes_vuelto_entregado",
        "ordenes",
        "(vuelto_estado = 'entregado') = (vuelto_entregado_at IS NOT NULL)",
    )

    # entregas_efectivo: monto -> monto_declarado (el CHECK sigue por nombre)
    op.drop_constraint("ck_entregas_efectivo_monto_positivo", "entregas_efectivo", type_="check")
    op.alter_column("entregas_efectivo", "monto", new_column_name="monto_declarado")
    op.create_check_constraint(
        "ck_entregas_efectivo_monto_positivo", "entregas_efectivo", "monto_declarado > 0"
    )

    # entrega_ordenes
    op.create_table(
        "entrega_ordenes",
        sa.Column("entrega_id", sa.Integer(), sa.ForeignKey("entregas_efectivo.id"), primary_key=True),
        sa.Column("orden_id", sa.Integer(), sa.ForeignKey("ordenes.id"), primary_key=True),
        sa.Column("recibido", sa.Numeric(10, 2), nullable=False),
        sa.Column("activa", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.CheckConstraint("recibido > 0", name="ck_entrega_ordenes_recibido"),
    )
    op.create_index(
        "ux_entrega_ordenes_orden_activa",
        "entrega_ordenes",
        ["orden_id"],
        unique=True,
        postgresql_where=sa.text("activa"),
    )

    # trabajos_impresion: ticket_vuelto y cajón por entrega
    op.drop_constraint("ck_trabajos_impresion_tipo", "trabajos_impresion", type_="check")
    op.create_check_constraint(
        "ck_trabajos_impresion_tipo",
        "trabajos_impresion",
        "tipo IN ('ticket', 'abrir_cajon', 'ticket_vuelto')",
    )
    op.add_column(
        "trabajos_impresion",
        sa.Column("entrega_id", sa.Integer(), sa.ForeignKey("entregas_efectivo.id"), nullable=True),
    )
    op.create_index(
        "ux_trabajos_impresion_cajon_por_entrega",
        "trabajos_impresion",
        ["entrega_id"],
        unique=True,
        postgresql_where=sa.text("tipo = 'abrir_cajon'"),
    )


def downgrade():
    bind = op.get_bind()
    n = bind.execute(
        sa.text(
            "SELECT count(*) FROM trabajos_impresion"
            " WHERE tipo = 'ticket_vuelto' OR entrega_id IS NOT NULL"
        )
    ).scalar()
    if n:
        raise RuntimeError(
            f"Hay {n} trabajo(s) de impresión de vuelto o de entrega: el downgrade los"
            " perdería. Revísalos y bórralos a mano si de verdad hay que bajar."
        )

    op.drop_index("ux_trabajos_impresion_cajon_por_entrega", table_name="trabajos_impresion")
    op.drop_column("trabajos_impresion", "entrega_id")
    op.drop_constraint("ck_trabajos_impresion_tipo", "trabajos_impresion", type_="check")
    op.create_check_constraint(
        "ck_trabajos_impresion_tipo", "trabajos_impresion", "tipo IN ('ticket', 'abrir_cajon')"
    )

    op.drop_index("ux_entrega_ordenes_orden_activa", table_name="entrega_ordenes")
    op.drop_table("entrega_ordenes")

    op.drop_constraint("ck_entregas_efectivo_monto_positivo", "entregas_efectivo", type_="check")
    op.alter_column("entregas_efectivo", "monto_declarado", new_column_name="monto")
    op.create_check_constraint("ck_entregas_efectivo_monto_positivo", "entregas_efectivo", "monto > 0")

    op.drop_constraint("ck_ordenes_vuelto_entregado", "ordenes", type_="check")
    op.drop_constraint("ck_ordenes_vuelto_preparado", "ordenes", type_="check")
    op.drop_constraint("ck_ordenes_vuelto_estado", "ordenes", type_="check")
    op.drop_column("ordenes", "vuelto_entregado_at")
    op.drop_column("ordenes", "vuelto_preparado_at")
    op.drop_column("ordenes", "vuelto_monto")
    op.drop_column("ordenes", "vuelto_estado")
