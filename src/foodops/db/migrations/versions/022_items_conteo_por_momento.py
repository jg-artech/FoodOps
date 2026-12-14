"""Items de inventario: en qué conteo salen y un solo orden de conteo.

- items_inventario.contar_apertura / contar_cierre (boolean, default true):
  si el item sale en el Inventario Diario de apertura y de cierre. Gerencia
  lo define al crear el item y lo cambia en Configuración -> Inventario.
- El Inventario Diario pasa a ser una sola lista ordenada por orden_conteo
  (antes agrupaba por tipo). Para que la pantalla de las tiendas no cambie
  al desplegar, se renumera orden_conteo 1..N en el orden que se veía:
  vendible, desechable, insumo y, dentro de cada tipo, el orden anterior.

El downgrade quita las dos columnas. La renumeración no se revierte: dentro
de cada tipo el orden relativo es el mismo, que es lo que usaba la pantalla
anterior.

Revision ID: 022_items_conteo_por_momento
Revises: 021_revision_cierre
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa

revision = "022_items_conteo_por_momento"
down_revision = "021_revision_cierre"
branch_labels = None
depends_on = None

# Lista única en el orden que mostraba la pantalla de conteo por tipo.
RENUMERAR_SQL = """
        UPDATE items_inventario AS i
        SET orden_conteo = n.pos
        FROM (
            SELECT id,
                   row_number() OVER (
                       ORDER BY CASE tipo
                                    WHEN 'vendible' THEN 1
                                    WHEN 'desechable' THEN 2
                                    WHEN 'insumo' THEN 3
                                    ELSE 4
                                END,
                                orden_conteo, id
                   ) AS pos
            FROM items_inventario
        ) AS n
        WHERE n.id = i.id
        """


def upgrade():
    op.add_column(
        "items_inventario",
        sa.Column("contar_apertura", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "items_inventario",
        sa.Column("contar_cierre", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.execute(RENUMERAR_SQL)


def downgrade():
    op.drop_column("items_inventario", "contar_cierre")
    op.drop_column("items_inventario", "contar_apertura")
