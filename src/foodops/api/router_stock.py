"""APIs de stock en vivo y reabastecimiento (Etapa 2.5)"""
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import create_engine, func, or_, select
from sqlalchemy.orm import sessionmaker

from foodops.core.audit import registrar_auditoria
from foodops.core.auth import (
    TokenData,
    exigir_acceso_a_punto,
    exigir_punto_propio,
    get_current_user,
    requiere_rol,
    resolver_punto_id,
)
from foodops.core.config import settings
from foodops.db.models import Orden, OrdenEstado, TransaccionVenta
from foodops.db.models_caja import CajaDiaria, InventarioDetalle, InventarioDiario, ItemInventario
from foodops.db.models_stock import (
    TIPO_INGRESO,
    TIPO_TRANSFERENCIA,
    PedidoReabastecimiento,
    PedidoReabastecimientoItem,
    ProductoComponente,
    ProductoMenu,
    TransaccionComponente,
)
from foodops.api.router_caja import _caja_en_curso
from foodops.domain import inventario_caja, reabastecimiento
from foodops.domain.schemas_stock import PedidoReabastecimientoCreate, RecibirPedidoRequest
from foodops.utils.timeutils import hoy_local, local_day_bounds

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["stock"])

engine = create_engine(settings.DATABASE_SYNC_URL)
Session = sessionmaker(bind=engine)

_ROLES_TIENDA = ("resp_tienda", "gerente_general", "admin")
_ROLES_GERENCIA = ("gerente_general", "admin")
_DIAS_PROMEDIO = 7


def _day_bounds(fecha: date):
    return local_day_bounds(fecha)


def _resolve_punto_id(
    current_user: TokenData,
    punto_id: Optional[int] = None,
    *,
    permitir_todas: bool = False,
) -> Optional[int]:
    """Wrapper sobre core.auth.resolver_punto_id (fuente de verdad única del
    alcance multitienda). Abre sesión solo cuando hay un punto_id que validar
    contra la BD; sin punto_id la resolución es puramente del token."""
    if punto_id is None:
        return resolver_punto_id(None, current_user, None, permitir_todas=permitir_todas)
    session = Session()
    try:
        return resolver_punto_id(session, current_user, punto_id, permitir_todas=permitir_todas)
    finally:
        session.close()


def _conteo_caja(session, caja_id: int, momento: str) -> dict:
    rows = session.execute(
        select(InventarioDetalle)
        .join(InventarioDiario, InventarioDiario.id == InventarioDetalle.inventario_id)
        .where(InventarioDiario.caja_id == caja_id, InventarioDiario.momento == momento)
    ).scalars().all()
    return {d.item_id: Decimal(str(d.cantidad)) for d in rows}


def _caja_de_stock(session, punto_id: int) -> Optional[CajaDiaria]:
    """La caja en curso (la abierta, aunque sea de ayer, o la de hoy ya
    cerrada) y, si no hay, la última de la tienda: antes de abrir, lo último
    que se sabe del inventario es lo de la caja anterior."""
    caja = _caja_en_curso(session, punto_id)
    if caja is not None:
        return caja
    return session.execute(
        select(CajaDiaria).where(CajaDiaria.punto_id == punto_id)
        .order_by(CajaDiaria.fecha.desc(), CajaDiaria.id.desc())
    ).scalars().first()


# Las órdenes canceladas no consumen: cancelar no borra su receta de
# transaccion_componentes (mismo criterio que domain/inventario_caja.py).
_sin_canceladas = or_(Orden.id.is_(None), Orden.estado != OrdenEstado.CANCELADO)


def _consumo_teorico_exacto(session, punto_id: int, fecha: date) -> dict:
    """SUM(transaccion_componentes.cantidad) del día, exacto por receta (no
    estimado), sin órdenes canceladas."""
    day_start, day_end = _day_bounds(fecha)
    rows = session.execute(
        select(TransaccionComponente.item_inventario_id, func.sum(TransaccionComponente.cantidad))
        .join(TransaccionVenta, TransaccionVenta.id == TransaccionComponente.transaccion_id)
        .outerjoin(Orden, Orden.id == TransaccionVenta.orden_id)
        .where(
            TransaccionVenta.punto_id == punto_id,
            _sin_canceladas,
            TransaccionComponente.created_at >= day_start,
            TransaccionComponente.created_at < day_end,
        )
        .group_by(TransaccionComponente.item_inventario_id)
    ).all()
    return {item_id: Decimal(str(total)) for item_id, total in rows}


def _stock_actual(session, punto_id: int) -> list:
    """Stock en Vivo con el mismo cálculo que el inventario del reporte de
    cierre (domain/inventario_caja.py, 2026-12-17): sobre la caja en curso,
    desde su apertura hasta ahora (o hasta su cierre). Estimado = apertura +
    ingreso − salida − consumo − desperdicio (salida: lo enviado a otra
    tienda, migración 025); con conteo de cierre, diferencia =
    estimado − cierre (positiva: falta). Antes contaba por el día de hoy: con
    la caja de ayer abierta no veía su apertura, el ingreso y el consumo eran
    solo de hoy, no restaba el desperdicio y contaba las órdenes canceladas.

    El stock parte del conteo de apertura: un item que no se cuenta al abrir
    (migración 022) no tiene stock conocido y no se lista."""
    items = session.execute(
        select(ItemInventario)
        .where(ItemInventario.activo.is_(True), ItemInventario.contar_apertura.is_(True))
        .order_by(ItemInventario.orden_conteo, ItemInventario.id)
    ).scalars().all()

    caja = _caja_de_stock(session, punto_id)
    if caja is not None:
        apertura_map = _conteo_caja(session, caja.id, "apertura")
        cierre_map = _conteo_caja(session, caja.id, "cierre")
        desde = caja.created_at or _day_bounds(caja.fecha)[0]
        mov = inventario_caja.movimientos_inventario(session, punto_id, desde, caja.cerrada_at)
    else:
        apertura_map = cierre_map = {}
        mov = inventario_caja.Movimientos({}, {}, {}, {})

    resultado = []
    for item in items:
        apertura = apertura_map.get(item.id, Decimal("0"))
        recibido = mov.ingreso.get(item.id, Decimal("0"))
        enviado = mov.salida.get(item.id, Decimal("0"))
        consumo = mov.consumo.get(item.id, Decimal("0"))
        desperdicio = mov.desperdicio.get(item.id, Decimal("0"))
        stock_estimado = inventario_caja.inv_teorico(apertura, recibido, consumo, desperdicio, salida=enviado)
        cierre = cierre_map.get(item.id)
        dif = inventario_caja.diferencia(stock_estimado, cierre)
        resultado.append(
            {
                "item_id": item.id,
                "nombre": item.nombre,
                "unidad": item.unidad,
                "tipo": item.tipo,
                "caja_id": caja.id if caja else None,
                "cantidad_apertura": float(apertura),
                "cantidad_recibida": float(recibido),
                "salida": float(enviado),
                "consumo_teorico": float(consumo),
                "desperdicio": float(desperdicio),
                "stock_estimado": float(stock_estimado),
                "cantidad_cierre": float(cierre) if cierre is not None else None,
                "diferencia": float(dif) if dif is not None else None,
                # Nombre anterior de la diferencia, que la API sigue dando.
                "fuga_detectada": float(dif) if dif is not None else None,
            }
        )
    return resultado


def _consumo_promedio_diario(session, punto_id: int) -> dict:
    """Promedio de consumo teórico exacto de los últimos _DIAS_PROMEDIO días (total/dias)."""
    hoy = hoy_local()
    inicio, _ = _day_bounds(hoy - timedelta(days=_DIAS_PROMEDIO))
    _, fin = _day_bounds(hoy - timedelta(days=1))

    rows = session.execute(
        select(TransaccionComponente.item_inventario_id, func.sum(TransaccionComponente.cantidad))
        .join(TransaccionVenta, TransaccionVenta.id == TransaccionComponente.transaccion_id)
        .outerjoin(Orden, Orden.id == TransaccionVenta.orden_id)
        .where(
            TransaccionVenta.punto_id == punto_id,
            _sin_canceladas,
            TransaccionComponente.created_at >= inicio,
            TransaccionComponente.created_at < fin,
        )
        .group_by(TransaccionComponente.item_inventario_id)
    ).all()
    return {item_id: Decimal(str(total)) / _DIAS_PROMEDIO for item_id, total in rows}


@router.get("/stock/actual")
def stock_actual(
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    effective_punto_id = _resolve_punto_id(current_user, punto_id)
    session = Session()
    try:
        stock = _stock_actual(session, effective_punto_id)
        return _con_estado(stock, _recomendaciones(session, effective_punto_id, stock))
    finally:
        session.close()


@router.get("/stock/proyeccion")
def stock_proyeccion(
    punto_id: Optional[int] = Query(default=None),
    dias: int = Query(default=3, ge=1, le=30),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_GERENCIA)),
):
    effective_punto_id = _resolve_punto_id(current_user, punto_id)
    session = Session()
    try:
        stock_hoy = {s["item_id"]: s for s in _stock_actual(session, effective_punto_id)}
        promedio_map = _consumo_promedio_diario(session, effective_punto_id)

        resultado = []
        for item_id, s in stock_hoy.items():
            promedio = promedio_map.get(item_id, Decimal("0"))
            stock_proyectado = Decimal(str(s["stock_estimado"])) - promedio * dias
            resultado.append(
                {
                    "item_id": item_id,
                    "nombre": s["nombre"],
                    "consumo_promedio_diario": float(promedio),
                    "stock_proyectado": float(stock_proyectado),
                }
            )
        return resultado
    finally:
        session.close()


def _recomendaciones(session, punto_id: int, stock: Optional[list] = None) -> list:
    """Estado de cada item de Stock en Vivo (domain/reabastecimiento.py): con
    regla, por su mínimo y máximo, como Abastecimiento; sin regla, por los
    días que alcanza el stock con el consumo promedio de los últimos 7 días;
    sin regla ni consumo, SIN_DATOS."""
    stock = _stock_actual(session, punto_id) if stock is None else stock
    promedio_map = _consumo_promedio_diario(session, punto_id)
    reglas = reabastecimiento.reglas_por_item(session, punto_id)
    hoy = hoy_local()
    consumo_ayer_map = _consumo_teorico_exacto(session, punto_id, hoy - timedelta(days=1)) if reglas else {}

    resultado = []
    for s in stock:
        stock_val = Decimal(str(s["stock_estimado"]))
        promedio = promedio_map.get(s["item_id"], Decimal("0"))
        dias = stock_val / promedio if promedio else None
        regla = reglas.get(s["item_id"])
        if regla is not None:
            minimo, maximo = float(regla.stock_minimo), float(regla.stock_maximo)
            consumo_esperado = float(consumo_ayer_map.get(s["item_id"], 0)) * reabastecimiento.factor_dia_semana(
                hoy, regla)
            recomendacion = reabastecimiento.urgencia_por_regla(float(stock_val), minimo)
            cantidad = Decimal(str(reabastecimiento.cantidad_por_regla(
                float(stock_val), minimo, maximo, consumo_esperado)))
            criterio = reabastecimiento.CRITERIO_REGLA
        else:
            recomendacion, dias, cantidad = reabastecimiento.estado_por_consumo(stock_val, promedio)
            minimo = maximo = None
            criterio = (reabastecimiento.CRITERIO_SIN_DATOS if recomendacion == reabastecimiento.SIN_DATOS
                        else reabastecimiento.CRITERIO_CONSUMO)

        resultado.append(
            {
                "item_id": s["item_id"],
                "nombre": s["nombre"],
                "stock_actual": float(stock_val),
                "consumo_diario_promedio": float(promedio),
                "dias_disponibles": float(dias) if dias is not None else None,
                "recomendacion": recomendacion,
                "criterio": criterio,
                "stock_minimo": minimo,
                "stock_maximo": maximo,
                "cantidad_sugerida": float(cantidad),
            }
        )
    return resultado


def _con_estado(stock: list, recomendaciones: list) -> list:
    """Stock en Vivo con el estado de cada item, para todos los roles (antes
    solo gerencia lo veía calculado; al responsable le salía todo OK)."""
    por_item = {r["item_id"]: r for r in recomendaciones}
    campos = ("recomendacion", "criterio", "dias_disponibles", "consumo_diario_promedio", "stock_minimo",
              "stock_maximo")
    return [
        {**s, "estado": por_item[s["item_id"]]["recomendacion"],
         **{c: por_item[s["item_id"]][c] for c in campos if c != "recomendacion"}}
        for s in stock
    ]


@router.get("/stock/recomendaciones")
def stock_recomendaciones(
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_GERENCIA)),
):
    effective_punto_id = _resolve_punto_id(current_user, punto_id)
    session = Session()
    try:
        return _recomendaciones(session, effective_punto_id)
    finally:
        session.close()


def _pedido_dict(session, pedido: PedidoReabastecimiento) -> dict:
    items = session.execute(
        select(PedidoReabastecimientoItem, ItemInventario)
        .join(ItemInventario, ItemInventario.id == PedidoReabastecimientoItem.item_inventario_id)
        .where(PedidoReabastecimientoItem.pedido_id == pedido.id)
    ).all()
    return {
        "id": pedido.id,
        "punto_id": pedido.punto_id,
        "tipo": pedido.tipo,
        "estado": pedido.estado,
        "total_estimado": float(pedido.total_estimado) if pedido.total_estimado is not None else None,
        "creado_por": pedido.creado_por,
        "confirmado_por": pedido.confirmado_por,
        "created_at": str(pedido.created_at),
        "confirmado_at": str(pedido.confirmado_at) if pedido.confirmado_at else None,
        "responsable_tipo": pedido.responsable_tipo,
        "fecha_envio": str(pedido.fecha_envio) if pedido.fecha_envio else None,
        "items": [
            {
                "id": pi.id,
                "item_inventario_id": pi.item_inventario_id,
                "nombre": it.nombre,
                "cantidad_solicitada": float(pi.cantidad_solicitada),
                "cantidad_recibida": float(pi.cantidad_recibida) if pi.cantidad_recibida is not None else None,
                "precio_unitario": float(pi.precio_unitario) if pi.precio_unitario is not None else None,
                "costo_total": float(pi.costo_total) if pi.costo_total is not None else None,
                "razon_solicitud": pi.razon_solicitud,
            }
            for pi, it in items
        ],
    }


@router.post("/pedidos-reabastecimiento")
def crear_pedido_reabastecimiento(
    body: PedidoReabastecimientoCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        punto_id = exigir_punto_propio(current_user)
        pedido = PedidoReabastecimiento(
            punto_id=punto_id,
            tipo=body.tipo.value,
            estado="pendiente",
            creado_por=current_user.user_id,
        )
        session.add(pedido)
        session.flush()

        for entry in body.items:
            session.add(
                PedidoReabastecimientoItem(
                    pedido_id=pedido.id,
                    item_inventario_id=entry.item_id,
                    cantidad_solicitada=entry.cantidad,
                    razon_solicitud=entry.razon.value if entry.razon else None,
                )
            )

        registrar_auditoria(
            session,
            accion="CREAR_PEDIDO_REABASTECIMIENTO",
            entidad="pedido_reabastecimiento",
            entidad_id=pedido.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={"tipo": body.tipo.value, "items": len(body.items)},
        )
        session.commit()
        return _pedido_dict(session, pedido)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/pedidos-reabastecimiento")
def listar_pedidos_reabastecimiento(
    estado: Optional[str] = Query(default=None),
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    effective_punto_id = _resolve_punto_id(current_user, punto_id)
    session = Session()
    try:
        # Los ingresos (migración 024) y las transferencias entre tiendas
        # (migración 025) tienen su propia pantalla.
        stmt = select(PedidoReabastecimiento).where(
            PedidoReabastecimiento.punto_id == effective_punto_id,
            PedidoReabastecimiento.tipo.notin_((TIPO_INGRESO, TIPO_TRANSFERENCIA)))
        if estado:
            stmt = stmt.where(PedidoReabastecimiento.estado == estado)
        pedidos = session.execute(stmt.order_by(PedidoReabastecimiento.created_at.desc())).scalars().all()
        return [_pedido_dict(session, p) for p in pedidos]
    finally:
        session.close()


@router.post("/pedidos-reabastecimiento/{pedido_id}/confirmar")
def confirmar_pedido_reabastecimiento(
    pedido_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_GERENCIA)),
):
    session = Session()
    try:
        pedido = session.get(PedidoReabastecimiento, pedido_id)
        if not pedido:
            raise HTTPException(status_code=404, detail="Pedido no encontrado")
        exigir_acceso_a_punto(current_user, pedido.punto_id)
        if pedido.estado != "pendiente":
            raise HTTPException(status_code=400, detail="Solo se puede confirmar un pedido pendiente")

        pedido.estado = "confirmado"
        pedido.confirmado_por = current_user.user_id

        registrar_auditoria(
            session,
            accion="CONFIRMAR_PEDIDO_REABASTECIMIENTO",
            entidad="pedido_reabastecimiento",
            entidad_id=pedido.id,
            usuario_id=current_user.user_id,
            punto_id=pedido.punto_id,
        )
        session.commit()
        return _pedido_dict(session, pedido)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.post("/pedidos-reabastecimiento/{pedido_id}/recibir")
def recibir_pedido_reabastecimiento(
    pedido_id: int,
    body: RecibirPedidoRequest,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        pedido = session.get(PedidoReabastecimiento, pedido_id)
        if not pedido:
            raise HTTPException(status_code=404, detail="Pedido no encontrado")
        exigir_acceso_a_punto(current_user, pedido.punto_id)
        if pedido.estado not in ("confirmado", "pendiente"):
            raise HTTPException(status_code=400, detail="Este pedido ya fue recibido o fue cancelado")

        items_por_id = {
            pi.item_inventario_id: pi
            for pi in session.execute(
                select(PedidoReabastecimientoItem).where(PedidoReabastecimientoItem.pedido_id == pedido.id)
            ).scalars().all()
        }
        diferencias = []
        for entry in body.items_recibidos:
            pi = items_por_id.get(entry.item_id)
            if not pi:
                continue
            pi.cantidad_recibida = entry.cantidad
            if float(pi.cantidad_solicitada) != entry.cantidad:
                diferencias.append(
                    {"item_id": entry.item_id, "solicitado": float(pi.cantidad_solicitada), "recibido": entry.cantidad}
                )

        pedido.estado = "entregado"
        # confirmado_at se usa también como "recibido_at" (no existe columna separada):
        # se sobreescribe aquí para que Stock en Vivo y el reporte de cierre cuenten el
        # ingreso en la caja en que se recibió (domain/inventario_caja.py).
        pedido.confirmado_at = datetime.utcnow()

        registrar_auditoria(
            session,
            accion="RECIBIR_PEDIDO_REABASTECIMIENTO",
            entidad="pedido_reabastecimiento",
            entidad_id=pedido.id,
            usuario_id=current_user.user_id,
            punto_id=pedido.punto_id,
            detalle={"diferencias": diferencias} if diferencias else None,
        )
        session.commit()
        return _pedido_dict(session, pedido)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/productos-menu")
def listar_productos_menu(current_user: TokenData = Depends(get_current_user)):
    """Catálogo de productos con su receta (producto_componentes), para que el POS
    pueda previsualizar qué componentes de inventario se consumirán al vender.
    Abierto a cualquier rol autenticado (lo usa la pantalla de nueva orden)."""
    session = Session()
    try:
        productos = session.execute(
            select(ProductoMenu).where(ProductoMenu.activo.is_(True))
        ).scalars().all()
        componentes = session.execute(
            select(ProductoComponente, ItemInventario)
            .join(ItemInventario, ItemInventario.id == ProductoComponente.item_inventario_id)
        ).all()
        por_producto: dict = {}
        for c, item in componentes:
            por_producto.setdefault(c.producto_menu_id, []).append(
                {
                    "item_id": item.id,
                    "nombre": item.nombre,
                    "unidad": item.unidad,
                    "tipo": item.tipo,
                    "cantidad": float(c.cantidad),
                    "elegible": c.elegible,
                    "grupo_elegible": c.grupo_elegible,
                    "nombre_grupo": c.nombre_grupo,
                    "cantidad_elegible_minima": c.cantidad_elegible_minima,
                    "cantidad_elegible_maxima": c.cantidad_elegible_maxima,
                }
            )
        return [
            {
                "id": p.id,
                "nombre": p.nombre,
                "tipo": p.tipo,
                "precio": float(p.precio),
                "categoria": p.categoria,
                "unidad": p.unidad,
                "contenido": p.contenido,
                "componentes": por_producto.get(p.id, []),
            }
            for p in productos
        ]
    finally:
        session.close()
