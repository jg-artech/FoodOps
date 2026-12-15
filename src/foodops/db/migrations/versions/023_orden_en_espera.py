"""Orden en espera: el cliente pasa a recogerla y paga al llegar

Revision ID: 023_orden_en_espera
Revises: 022_items_conteo_por_momento
Create Date: 2026-12-15

Una orden que el cliente llama para pedir y paga al llegar a recogerla queda
en espera: no va a Cocina, no es venta ni descuenta inventario. Cuando el
cliente llega, el vendedor que la tomó (o el responsable) elige el método de
pago y la envía a cocina.

- ordenestado: nuevo valor EN_ESPERA (antes de PENDIENTE). Postgres no borra
  valores de un enum: el downgrade lo deja.
- ordenes.estado_cobro admite en_espera (ck_ordenes_estado_cobro_valido).
- ordenes.enviada_cocina_at: hora del envío; Cocina cuenta el tiempo desde
  ahí.
"""
from alembic import op
import sqlalchemy as sa

revision = "023_orden_en_espera"
down_revision = "022_items_conteo_por_momento"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Postgres 12+ permite ADD VALUE dentro de la transacción; el valor nuevo
    # no se usa en esta migración.
    op.execute("ALTER TYPE ordenestado ADD VALUE IF NOT EXISTS 'EN_ESPERA' BEFORE 'PENDIENTE'")
    op.drop_constraint("ck_ordenes_estado_cobro_valido", "ordenes", type_="check")
    op.create_check_constraint(
        "ck_ordenes_estado_cobro_valido",
        "ordenes",
        "estado_cobro IN ('pendiente_recibir', 'cobrada', 'en_espera')",
    )
    op.add_column("ordenes", sa.Column("enviada_cocina_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    en_espera = op.get_bind().execute(
        sa.text("SELECT count(*) FROM ordenes WHERE estado_cobro = 'en_espera' OR estado::text = 'EN_ESPERA'")
    ).scalar_one()
    if en_espera:
        raise RuntimeError(
            f"Hay {en_espera} orden(es) en espera: envíalas a cocina o cancélalas antes del downgrade"
        )
    op.drop_column("ordenes", "enviada_cocina_at")
    op.drop_constraint("ck_ordenes_estado_cobro_valido", "ordenes", type_="check")
    op.create_check_constraint(
        "ck_ordenes_estado_cobro_valido",
        "ordenes",
        "estado_cobro IN ('pendiente_recibir', 'cobrada')",
    )
