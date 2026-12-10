"""Entregas de efectivo del vendedor al cajero.

El vendedor registra cuánto efectivo entrega y el cajero (los roles que
confirman cobros) lo confirma o lo rechaza en el momento. Convive con
confirmar-cobro: ninguna orden cambia de estado_cobro y el cuadre de caja
sigue igual. Solo se crea la tabla; no hay datos que migrar.

- monto: lo que declara el vendedor, no se edita.
- monto_contado: opcional, solo al rechazar (informativo).
- confirmado_at: hora de la confirmación o del rechazo.

Revision ID: 018_entregas_efectivo
Revises: 017_categorias_menu
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa

revision = "018_entregas_efectivo"
down_revision = "017_categorias_menu"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "entregas_efectivo",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("punto_id", sa.Integer(), sa.ForeignKey("puntos_venta.id"), nullable=False),
        sa.Column("caja_id", sa.Integer(), sa.ForeignKey("cajas_diarias.id"), nullable=False),
        sa.Column("vendedor_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("cajero_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.Column("monto", sa.Numeric(10, 2), nullable=False),
        sa.Column("monto_contado", sa.Numeric(10, 2), nullable=True),
        sa.Column("estado", sa.String(20), nullable=False, server_default="pendiente"),
        sa.Column("observacion", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(now() AT TIME ZONE 'utc')")),
        sa.Column("confirmado_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("monto > 0", name="ck_entregas_efectivo_monto_positivo"),
        sa.CheckConstraint(
            "estado IN ('pendiente', 'confirmada', 'rechazada')",
            name="ck_entregas_efectivo_estado",
        ),
        sa.CheckConstraint(
            "(estado = 'pendiente' AND cajero_id IS NULL AND confirmado_at IS NULL)"
            " OR (estado <> 'pendiente' AND cajero_id IS NOT NULL AND confirmado_at IS NOT NULL)",
            name="ck_entregas_efectivo_resolucion",
        ),
        sa.CheckConstraint(
            "cajero_id IS NULL OR cajero_id <> vendedor_id",
            name="ck_entregas_efectivo_cajero_distinto",
        ),
        sa.CheckConstraint(
            "estado <> 'rechazada' OR (observacion IS NOT NULL AND length(trim(observacion)) > 0)",
            name="ck_entregas_efectivo_rechazo_con_observacion",
        ),
        sa.CheckConstraint(
            "monto_contado IS NULL OR (estado = 'rechazada' AND monto_contado >= 0)",
            name="ck_entregas_efectivo_monto_contado",
        ),
    )
    op.create_index("ix_entregas_efectivo_caja_estado", "entregas_efectivo", ["caja_id", "estado"])
    op.create_index("ix_entregas_efectivo_vendedor", "entregas_efectivo", ["vendedor_id"])


def downgrade():
    op.drop_index("ix_entregas_efectivo_vendedor", table_name="entregas_efectivo")
    op.drop_index("ix_entregas_efectivo_caja_estado", table_name="entregas_efectivo")
    op.drop_table("entregas_efectivo")
