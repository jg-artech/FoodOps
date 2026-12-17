"""Movimientos de inventario de una caja: lo que usan Stock en Vivo y el
reporte de cierre, para que los dos den los mismos números (2026-12-17,
pedido de Jorge).

Inv. teórico = apertura + ingreso − salida − consumo − desperdicio, contado
desde la apertura de la caja hasta su cierre (o hasta ahora, si sigue
abierta):

- ingreso: cantidad recibida de los pedidos de reabastecimiento entregados
  (confirmado_at es la hora de recepción): pedidos, ingresos registrados en
  la tienda (migración 024) y transferencias recibidas de otra tienda
  (migración 025), salvo las que ya iban en el conteo de apertura;
- salida: cantidad enviada en transferencias a otra tienda (created_at es la
  hora de la salida), salvo las anuladas; cuenta aunque la otra tienda aún
  no la reciba;
- consumo: componentes por receta de las ventas (transaccion_componentes),
  sin las órdenes canceladas (cancelar no borra su receta);
- desperdicio: lo registrado en Desperdicios con item de inventario.

Se cuenta por la ventana de la caja y no por el día, para que una caja que
se cierra otro día lo cuente todo; lo de antes de la apertura ya está en el
conteo de apertura.
"""
from datetime import datetime
from decimal import Decimal
from typing import NamedTuple, Optional

from sqlalchemy import func, or_, select

from foodops.db.models import Orden, OrdenEstado, TransaccionVenta
from foodops.db.models_caja import Desperdicio
from foodops.db.models_stock import (
    ESTADO_ANULADO,
    ESTADO_RECIBIDO,
    TIPO_TRANSFERENCIA,
    PedidoReabastecimiento,
    PedidoReabastecimientoItem,
    TransaccionComponente,
)


def _decimales(filas) -> dict:
    return {item_id: Decimal(str(total)) for item_id, total in filas if total is not None}


class Movimientos(NamedTuple):
    """Por item_inventario_id, en Decimal."""

    ingreso: dict
    salida: dict
    consumo: dict
    desperdicio: dict


def movimientos_inventario(
    session, punto_id: int, desde: datetime, hasta: Optional[datetime]
) -> Movimientos:
    """Ingreso, salida, consumo y desperdicio por item_inventario_id, en
    Decimal. Sin hasta (caja abierta) cuenta hasta ahora."""

    def ventana(columna):
        condiciones = [columna >= desde]
        if hasta is not None:
            condiciones.append(columna <= hasta)
        return condiciones

    ingreso = _decimales(session.execute(
        select(PedidoReabastecimientoItem.item_inventario_id, func.sum(PedidoReabastecimientoItem.cantidad_recibida))
        .join(PedidoReabastecimiento, PedidoReabastecimiento.id == PedidoReabastecimientoItem.pedido_id)
        .where(
            PedidoReabastecimiento.punto_id == punto_id,
            PedidoReabastecimiento.estado == ESTADO_RECIBIDO,
            PedidoReabastecimiento.recibido_en_apertura.is_(False),
            PedidoReabastecimientoItem.cantidad_recibida.isnot(None),
            *ventana(PedidoReabastecimiento.confirmado_at),
        )
        .group_by(PedidoReabastecimientoItem.item_inventario_id)
    ).all())
    salida = _decimales(session.execute(
        select(PedidoReabastecimientoItem.item_inventario_id, func.sum(PedidoReabastecimientoItem.cantidad_solicitada))
        .join(PedidoReabastecimiento, PedidoReabastecimiento.id == PedidoReabastecimientoItem.pedido_id)
        .where(
            PedidoReabastecimiento.origen_punto_id == punto_id,
            PedidoReabastecimiento.tipo == TIPO_TRANSFERENCIA,
            PedidoReabastecimiento.estado != ESTADO_ANULADO,
            *ventana(PedidoReabastecimiento.created_at),
        )
        .group_by(PedidoReabastecimientoItem.item_inventario_id)
    ).all())
    consumo = _decimales(session.execute(
        select(TransaccionComponente.item_inventario_id, func.sum(TransaccionComponente.cantidad))
        .join(TransaccionVenta, TransaccionVenta.id == TransaccionComponente.transaccion_id)
        .outerjoin(Orden, Orden.id == TransaccionVenta.orden_id)
        .where(
            TransaccionVenta.punto_id == punto_id,
            or_(Orden.id.is_(None), Orden.estado != OrdenEstado.CANCELADO),
            *ventana(TransaccionComponente.created_at),
        )
        .group_by(TransaccionComponente.item_inventario_id)
    ).all())
    desperdicio = _decimales(session.execute(
        select(Desperdicio.item_inventario_id, func.sum(Desperdicio.cantidad))
        .where(
            Desperdicio.punto_id == punto_id,
            Desperdicio.item_inventario_id.isnot(None),
            *ventana(Desperdicio.created_at),
        )
        .group_by(Desperdicio.item_inventario_id)
    ).all())
    return Movimientos(ingreso, salida, consumo, desperdicio)


def inv_teorico(apertura, ingreso, consumo, desperdicio, salida=0) -> Optional[Decimal]:
    """apertura + ingreso − salida − consumo − desperdicio; sin apertura,
    None."""
    if apertura is None:
        return None
    return (Decimal(str(apertura)) + Decimal(str(ingreso or 0)) - Decimal(str(salida or 0))
            - Decimal(str(consumo or 0)) - Decimal(str(desperdicio or 0)))


def diferencia(teorico, cierre) -> Optional[Decimal]:
    """teórico − cierre, con signo (positiva: falta; negativa: sobra); sin
    alguno de los dos, None."""
    if teorico is None or cierre is None:
        return None
    return Decimal(str(teorico)) - Decimal(str(cierre))
