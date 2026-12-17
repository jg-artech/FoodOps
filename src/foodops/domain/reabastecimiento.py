"""Criterio de reabastecimiento compartido por Stock en Vivo (estado de cada
item) y por las sugerencias de Abastecimiento, para que "urgente" signifique
lo mismo en las dos pantallas (2026-12-17, pedido de Jorge).

Con regla (mínimo y máximo, por tienda o general) manda la regla: por debajo
de la mitad del mínimo es URGENTE, por debajo del mínimo NORMAL y si no OK.
Sin regla se usan los días que alcanza el stock con el consumo promedio:
menos de 2, URGENTE; menos de 5, NORMAL; si no, OK. Sin regla y sin consumo
en los últimos días no hay con qué juzgar: SIN_DATOS (antes salía OK, en
verde, aunque el item estuviera en 0).
"""
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import select

from foodops.db.models_stock import ReglaReabastecimiento

URGENTE = "URGENTE"
NORMAL = "NORMAL"
OK = "OK"
SIN_DATOS = "SIN_DATOS"

CRITERIO_REGLA = "regla"
CRITERIO_CONSUMO = "consumo"
CRITERIO_SIN_DATOS = "sin_datos"

DIAS_URGENTE = Decimal("2")
DIAS_NORMAL = Decimal("5")


def factor_dia_semana(fecha: date, regla: ReglaReabastecimiento) -> float:
    dia = fecha.weekday()  # lunes=0 ... sábado=5, domingo=6
    if dia == 6:
        return float(regla.factor_domingo)
    if dia == 5:
        return float(regla.factor_sabado)
    return 1.0


def _elegir(reglas: list, punto_id: int) -> Optional[ReglaReabastecimiento]:
    especifica = next((r for r in reglas if r.punto_venta_id == punto_id), None)
    return especifica or next((r for r in reglas if r.punto_venta_id is None), None)


def regla_para(session, item_id: int, punto_id: int) -> Optional[ReglaReabastecimiento]:
    """La regla activa del item en la tienda; si no tiene, la general."""
    reglas = session.execute(
        select(ReglaReabastecimiento).where(
            ReglaReabastecimiento.item_inventario_id == item_id,
            ReglaReabastecimiento.activo.is_(True),
            (ReglaReabastecimiento.punto_venta_id == punto_id) | (ReglaReabastecimiento.punto_venta_id.is_(None)),
        )
    ).scalars().all()
    return _elegir(reglas, punto_id)


def reglas_por_item(session, punto_id: int) -> dict:
    """regla_para() de todos los items de una vez: {item_id: regla}."""
    reglas = session.execute(
        select(ReglaReabastecimiento).where(
            ReglaReabastecimiento.activo.is_(True),
            (ReglaReabastecimiento.punto_venta_id == punto_id) | (ReglaReabastecimiento.punto_venta_id.is_(None)),
        )
    ).scalars().all()
    por_item: dict = {}
    for r in reglas:
        por_item.setdefault(r.item_inventario_id, []).append(r)
    return {item_id: _elegir(lista, punto_id) for item_id, lista in por_item.items()}


def urgencia_por_regla(stock: float, minimo: float) -> str:
    if stock < minimo * 0.5:
        return URGENTE
    if stock < minimo:
        return NORMAL
    return OK


def cantidad_por_regla(stock: float, minimo: float, maximo: float, consumo_esperado: float) -> float:
    """Lo que falta para el mínimo más medio día de consumo esperado, sin
    pasar del máximo."""
    cantidad = max(0.0, minimo - stock + consumo_esperado * 0.5)
    return min(cantidad, max(0.0, maximo - stock))


def estado_por_consumo(stock: Decimal, promedio: Decimal) -> tuple[str, Optional[Decimal], Decimal]:
    """(estado, días disponibles, cantidad sugerida) sin regla. Sin consumo,
    SIN_DATOS."""
    if not promedio:
        return SIN_DATOS, None, Decimal("0")
    dias = stock / promedio
    if dias < DIAS_URGENTE:
        return URGENTE, dias, promedio * 5
    if dias < DIAS_NORMAL:
        return NORMAL, dias, promedio * 7
    return OK, dias, Decimal("0")
