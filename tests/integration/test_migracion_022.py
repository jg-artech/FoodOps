"""Migración 022: la renumeración de orden_conteo deja la lista única en el
orden que la pantalla de conteo mostraba por tipo (vendible, desechable,
insumo) y conserva el orden dentro de cada tipo.

Corre el mismo SQL de la migración en una transacción que se deshace, sobre
items de tipos intercalados.
"""

import importlib

from sqlalchemy import text

mig = importlib.import_module("foodops.db.migrations.versions.022_items_conteo_por_momento")


def test_renumera_por_tipo_y_conserva_el_orden_dentro_de_cada_tipo(engine):
    with engine.connect() as conn:
        tx = conn.begin()
        try:
            # Los items que ya existen quedan después de los de la prueba.
            conn.execute(text("UPDATE items_inventario SET orden_conteo = orden_conteo + 100000"))
            for nombre, tipo, orden in [
                ("M insumo A", "insumo", 1), ("M vend A", "vendible", 2), ("M desech A", "desechable", 3),
                ("M vend B", "vendible", 4), ("M insumo B", "insumo", 5), ("M desech B", "desechable", 6),
            ]:
                conn.execute(text(
                    "INSERT INTO items_inventario (nombre, tipo, unidad, orden_conteo, activo) "
                    "VALUES (:n, :t, 'unidad', :o, true)"), {"n": nombre, "t": tipo, "o": orden})

            conn.execute(text(mig.RENUMERAR_SQL))

            orden = [r[0] for r in conn.execute(text(
                "SELECT nombre FROM items_inventario WHERE nombre LIKE 'M %' ORDER BY orden_conteo"))]
            assert orden == ["M vend A", "M vend B", "M desech A", "M desech B", "M insumo A", "M insumo B"]
            numeros = sorted(r[0] for r in conn.execute(text("SELECT orden_conteo FROM items_inventario")))
            assert numeros == list(range(1, len(numeros) + 1))
        finally:
            tx.rollback()
