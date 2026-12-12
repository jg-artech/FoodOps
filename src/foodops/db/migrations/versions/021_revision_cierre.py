"""Revisión de gerencia de un cierre de caja.

- cajas_diarias.revisada_por / revisada_at: quién marcó el cierre como
  revisado y cuándo (gerente general o admin). observacion_gerente, que ya
  existía, guarda su nota opcional.

Sin backfill: las cajas ya cerradas quedan sin revisar.

El downgrade se niega si ya hay cierres revisados, para no borrar la
revisión sin avisar.

Revision ID: 021_revision_cierre
Revises: 020_arqueo_y_foto_cierre
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa

revision = "021_revision_cierre"
down_revision = "020_arqueo_y_foto_cierre"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "cajas_diarias",
        sa.Column("revisada_por", sa.Integer(), sa.ForeignKey("usuarios.id", name="fk_cajas_diarias_revisada_por"),
                  nullable=True),
    )
    op.add_column("cajas_diarias", sa.Column("revisada_at", sa.DateTime(), nullable=True))


def downgrade():
    revisadas = op.get_bind().execute(
        sa.text("SELECT count(*) FROM cajas_diarias WHERE revisada_at IS NOT NULL")
    ).scalar()
    if revisadas:
        raise RuntimeError(
            f"Hay {revisadas} cierre(s) revisado(s): el downgrade borraría la revisión. "
            "Respáldalos y quítalos a mano si de verdad hay que bajar."
        )
    op.drop_constraint("fk_cajas_diarias_revisada_por", "cajas_diarias", type_="foreignkey")
    op.drop_column("cajas_diarias", "revisada_at")
    op.drop_column("cajas_diarias", "revisada_por")
