"""Arqueo por denominación y foto fija del cierre de caja.

- arqueos_caja: billetes y monedas contados al cerrar (una fila por
  denominación con cantidad > 0). La suma es cajas_diarias.efectivo_contado.
- cajas_diarias.cierre_detalle: desglose del efectivo esperado tal como se
  calculó al cerrar (fondo, entregas con sus órdenes, vueltos, gastos y
  fondos de repartidor). El reporte de cierre lo lee en vez de recalcular.
- cajas_diarias.observacion_cierre: nota opcional de quien cierra.

Sin backfill: las cajas ya cerradas quedan sin arqueo ni foto; su reporte se
reconstruye con los datos actuales y se marca como reconstruido.

El downgrade se niega si ya hay arqueos o fotos guardadas, para no borrar
historial de cierres sin avisar.

Revision ID: 020_arqueo_y_foto_cierre
Revises: 019_entrega_por_lote_y_vuelto
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa

revision = "020_arqueo_y_foto_cierre"
down_revision = "019_entrega_por_lote_y_vuelto"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("cajas_diarias", sa.Column("cierre_detalle", sa.JSON(), nullable=True))
    op.add_column("cajas_diarias", sa.Column("observacion_cierre", sa.Text(), nullable=True))

    op.create_table(
        "arqueos_caja",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("caja_id", sa.Integer(), sa.ForeignKey("cajas_diarias.id"), nullable=False),
        sa.Column("tipo", sa.String(10), nullable=False),
        sa.Column("denominacion", sa.Numeric(10, 2), nullable=False),
        sa.Column("cantidad", sa.Integer(), nullable=False),
        sa.CheckConstraint("tipo IN ('billete', 'moneda')", name="ck_arqueos_caja_tipo"),
        sa.CheckConstraint("denominacion > 0", name="ck_arqueos_caja_denominacion"),
        sa.CheckConstraint("cantidad > 0", name="ck_arqueos_caja_cantidad"),
        sa.UniqueConstraint("caja_id", "tipo", "denominacion", name="uq_arqueos_caja_denominacion"),
    )
    op.create_index("ix_arqueos_caja_caja_id", "arqueos_caja", ["caja_id"])


def downgrade():
    conn = op.get_bind()
    arqueos = conn.execute(sa.text("SELECT count(*) FROM arqueos_caja")).scalar()
    fotos = conn.execute(sa.text("SELECT count(*) FROM cajas_diarias WHERE cierre_detalle IS NOT NULL")).scalar()
    if arqueos or fotos:
        raise RuntimeError(
            f"Downgrade cancelado: hay {arqueos} fila(s) de arqueo y {fotos} cierre(s) con foto fija. "
            "Respáldalos y bórralos a mano si de verdad hay que revertir."
        )
    op.drop_index("ix_arqueos_caja_caja_id", table_name="arqueos_caja")
    op.drop_table("arqueos_caja")
    op.drop_column("cajas_diarias", "observacion_cierre")
    op.drop_column("cajas_diarias", "cierre_detalle")
