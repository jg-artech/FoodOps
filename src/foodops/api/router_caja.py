"""APIs de Caja y Tienda (Módulo D): efectivo, inventario diario, gastos, desperdicios, fondos de repartidor"""
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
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
from foodops.db.models import (
    AuditLog,
    ITEM_TIPO_ENTREGA,
    OrdenItem,
    Usuario,
    VUELTO_ENTREGADO,
    VUELTO_PREPARADO,
    VUELTO_PREPARADO_MANUAL,
    Orden,
    OrdenEstado,
    PuntoVenta,
    TransaccionVenta,
)
# Mismo patrón que router_gerencia.py importando de router_stock: reutiliza
# el valor en vez de duplicar el literal "cobrada" en dos archivos.
from foodops.api.router_ordenes import ESTADO_COBRO_COBRADA, ESTADO_COBRO_PENDIENTE
from foodops.db.models import ESTADO_COBRO_EN_ESPERA
from foodops.core.permisos_ordenes import exigir_rol_con_efectivo
from foodops.db.models_caja import (
    ENTREGA_CONFIRMADA,
    ENTREGA_PENDIENTE,
    ArqueoCaja,
    CajaDiaria,
    Desperdicio,
    EntregaEfectivo,
    EntregaOrden,
    FondoRepartidor,
    Gasto,
    InventarioDetalle,
    InventarioDiario,
    ItemInventario,
    TransaccionPedido,
)
from foodops.db.models_stock import (
    CategoriaMenu,
    PedidoReabastecimiento,
    PedidoReabastecimientoItem,
    ProductoComponente,
    ProductoMenu,
    TransaccionComponente,
)
from foodops.domain.schemas_caja import (
    CajaDiariaCerrarRequest,
    CajaDiariaCreate,
    DesperdicioCreate,
    FondoRepartidorCreate,
    FondoRepartidorLiquidarRequest,
    GastoCreate,
    InventarioDiarioSubmit,
    ItemInventarioCreate,
    ItemInventarioUpdate,
    ItemsInventarioOrdenRequest,
    RevisionCierreRequest,
    TransaccionPedidoCreate,
)
from foodops.domain.excel_cierres import libro_historial, libro_reporte_cierre
from foodops.utils.timeutils import hoy_local, local_day_bounds

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["caja"])

engine = create_engine(settings.DATABASE_SYNC_URL)
Session = sessionmaker(bind=engine)

_ROLES_TIENDA = ("resp_tienda", "gerente_general", "admin")
_ROLES_GERENCIA = ("gerente_general", "admin")
_UMBRAL_DESCUADRE = Decimal("10.00")


def _day_bounds(fecha: date) -> tuple[datetime, datetime]:
    return local_day_bounds(fecha)


def _caja_en_curso(session, punto_id: int) -> Optional[CajaDiaria]:
    """La caja con la que trabaja hoy la tienda, la misma para escribir y
    para leer: la abierta (aunque sea de ayer y se cierre pasada la
    medianoche) o, si no hay ninguna abierta, la de hoy ya cerrada.

    Abrir caja exige cerrar antes la de un día anterior, así que solo hay
    una abierta por tienda. Si por datos viejos hubiera varias, gana la de
    hoy y luego la más reciente. Antes se tomaba "la primera abierta" sin
    orden, y Postgres devolvía una de meses atrás: gastos e inventario se
    guardaban en esa y la pantalla de Caja leía la de hoy.
    """
    hoy = hoy_local()
    abiertas = session.execute(
        select(CajaDiaria)
        .where(CajaDiaria.punto_id == punto_id, CajaDiaria.estado == "abierta")
        .order_by(CajaDiaria.fecha.desc(), CajaDiaria.id.desc())
    ).scalars().all()
    if abiertas:
        return next((c for c in abiertas if c.fecha == hoy), abiertas[0])
    return session.execute(
        select(CajaDiaria).where(CajaDiaria.punto_id == punto_id, CajaDiaria.fecha == hoy)
    ).scalars().first()


def _get_caja_abierta(session, punto_id: int) -> CajaDiaria:
    caja = _caja_en_curso(session, punto_id)
    if not caja or caja.estado != "abierta":
        raise HTTPException(status_code=400, detail="No hay caja abierta para este punto de venta")
    return caja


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


def _caja_dict(caja: CajaDiaria) -> dict:
    return {
        "id": caja.id,
        "punto_id": caja.punto_id,
        "fecha": str(caja.fecha),
        "fondo_inicial": float(caja.fondo_inicial),
        "efectivo_esperado": float(caja.efectivo_esperado) if caja.efectivo_esperado is not None else None,
        "efectivo_contado": float(caja.efectivo_contado) if caja.efectivo_contado is not None else None,
        "descuadre": float(caja.descuadre) if caja.descuadre is not None else None,
        "estado": caja.estado,
        "abierta_por": caja.abierta_por,
        "cerrada_por": caja.cerrada_por,
        "observacion_gerente": caja.observacion_gerente,
        "observacion_cierre": caja.observacion_cierre,
        "revisada_por": caja.revisada_por,
        "revisada_at": str(caja.revisada_at) if caja.revisada_at else None,
        "created_at": str(caja.created_at),
        "cerrada_at": str(caja.cerrada_at) if caja.cerrada_at else None,
    }


def _nombres_puntos(session) -> dict:
    """{punto_id: nombre}. Se adjunta a los listados en modo "todas las
    tiendas" para que el frontend pueda agrupar sin una llamada extra."""
    return {p.id: p.nombre for p in session.execute(select(PuntoVenta)).scalars().all()}


def _gasto_dict(g: Gasto) -> dict:
    return {
        "id": g.id,
        "caja_id": g.caja_id,
        "punto_id": g.punto_id,
        "categoria": g.categoria,
        "descripcion": g.descripcion,
        "monto": float(g.monto),
        "registrado_por": g.registrado_por,
        "created_at": str(g.created_at),
    }


def _desperdicio_dict(d: Desperdicio) -> dict:
    return {
        "id": d.id,
        "punto_id": d.punto_id,
        "producto_id": d.producto_id,
        "item_inventario_id": d.item_inventario_id,
        "cantidad": float(d.cantidad),
        "unidad": d.unidad,
        "motivo": d.motivo,
        "costo_estimado": float(d.costo_estimado) if d.costo_estimado is not None else None,
        "registrado_por": d.registrado_por,
        "created_at": str(d.created_at),
    }


def _item_dict(i: ItemInventario) -> dict:
    return {
        "id": i.id,
        "punto_id": i.punto_id,
        "nombre": i.nombre,
        "tipo": i.tipo,
        "unidad": i.unidad,
        "producto_menu_id": i.producto_menu_id,
        "orden_conteo": i.orden_conteo,
        "activo": i.activo,
        "contar_apertura": bool(i.contar_apertura),
        "contar_cierre": bool(i.contar_cierre),
    }


def _fondo_dict(f: FondoRepartidor) -> dict:
    return {
        "id": f.id,
        "caja_id": f.caja_id,
        "repartidor_id": f.repartidor_id,
        "monto_entregado": float(f.monto_entregado),
        "monto_liquidado": float(f.monto_liquidado) if f.monto_liquidado is not None else None,
        "diferencia": float(f.diferencia) if f.diferencia is not None else None,
        "estado": f.estado,
        "entregado_at": str(f.entregado_at),
        "liquidado_at": str(f.liquidado_at) if f.liquidado_at else None,
    }


def _ventas_efectivo_por_orden(session, caja: CajaDiaria):
    """Efectivo cobrado por orden con confirmar-cobro, antes de la entrega por
    lote (migración 019): órdenes COBRADA, no canceladas, del día de la caja,
    que no están en ninguna entrega. Mantiene el cuadre de una caja abierta
    al desplegar la 019."""
    day_start, day_end = _day_bounds(caja.fecha)
    en_alguna_entrega = select(EntregaOrden.orden_id)
    return session.execute(
        select(func.coalesce(func.sum(TransaccionVenta.precio_venta), 0))
        .select_from(TransaccionVenta)
        .join(Orden, Orden.id == TransaccionVenta.orden_id)
        .where(
            TransaccionVenta.punto_id == caja.punto_id,
            TransaccionVenta.metodo_pago == "efectivo",
            TransaccionVenta.created_at >= day_start,
            TransaccionVenta.created_at < day_end,
            Orden.estado_cobro == ESTADO_COBRO_COBRADA,
            Orden.estado != OrdenEstado.CANCELADO,
            Orden.id.not_in(en_alguna_entrega),
        )
    ).scalar_one()


def _efectivo_de_entregas(session, caja: CajaDiaria) -> Decimal:
    """Efectivo de las entregas confirmadas en la caja: recibido de sus
    órdenes menos el vuelto ya entregado al cliente. Sin órdenes canceladas
    (igual que antes: cancelar una orden pagada deja sobrante)."""
    base = (
        select(EntregaOrden.recibido, Orden.vuelto_monto, Orden.vuelto_estado)
        .join(EntregaEfectivo, EntregaEfectivo.id == EntregaOrden.entrega_id)
        .join(Orden, Orden.id == EntregaOrden.orden_id)
        .where(
            EntregaEfectivo.caja_id == caja.id,
            EntregaEfectivo.estado == ENTREGA_CONFIRMADA,
            EntregaOrden.activa.is_(True),
            Orden.estado != OrdenEstado.CANCELADO,
        )
    ).subquery()
    recibido, vuelto = session.execute(
        select(
            func.coalesce(func.sum(base.c.recibido), 0),
            func.coalesce(
                func.sum(base.c.vuelto_monto).filter(base.c.vuelto_estado == VUELTO_ENTREGADO), 0
            ),
        )
    ).one()
    return Decimal(str(recibido)) - Decimal(str(vuelto))


def _ventas_efectivo_cobradas(session, caja: CajaDiaria) -> Decimal:
    """Efectivo de ventas que ya entró al cuadre de la caja: entregas
    confirmadas (recibido − vuelto entregado) más lo cobrado por orden antes
    de la 019."""
    return _efectivo_de_entregas(session, caja) + Decimal(str(_ventas_efectivo_por_orden(session, caja)))


def _calcular_efectivo_esperado(session, caja: CajaDiaria) -> Decimal:
    day_start, day_end = _day_bounds(caja.fecha)

    # Solo cuenta efectivo ya CONFIRMADO por el responsable (ver
    # confirmar_cobro_efectivo en router_ordenes.py) - antes de este cambio
    # una venta en efectivo entraba al cuadre apenas se creaba la orden, sin
    # que nadie hubiera confirmado haber recibido el dinero (ver
    # docs/AUDITORIA_COBRO_EFECTIVO.md, hallazgo crítico #2: cancelar una
    # orden tampoco sacaba su venta del cuadre, porque TransaccionVenta
    # nunca se tocaba al cancelar - eso también queda arreglado aquí, de
    # paso, al excluir Orden.estado == CANCELADO).
    #
    # HOTFIX 2026-10-18: ya NO se admite la rama "orden_id IS NULL". Esa
    # rama dejaba crear una TransaccionVenta en efectivo sin ninguna orden
    # asociada (POST /transacciones/ con orden_id omitido) y que igual
    # contara de inmediato en el cuadre - sin pasar nunca por
    # PENDIENTE_RECIBIR ni por confirmar-cobro. crear_transaccion() ahora
    # rechaza esa combinación con 400 (ver router_ordenes.py), así que de
    # aquí en adelante no deberían crearse transacciones huérfanas nuevas;
    # las que ya existieran de antes (si las hay) simplemente dejan de
    # contar, igual que una orden PENDIENTE_RECIBIR o CANCELADA - no se
    # borran ni se tocan, solo se excluyen de la suma (INNER JOIN: sin
    # Orden asociada, la fila no entra en el resultado).
    ventas_efectivo = _ventas_efectivo_cobradas(session, caja)

    gastos_total = session.execute(
        select(func.coalesce(func.sum(Gasto.monto), 0)).where(Gasto.caja_id == caja.id)
    ).scalar_one()

    fondos_pendientes = session.execute(
        select(func.coalesce(func.sum(FondoRepartidor.monto_entregado), 0)).where(
            FondoRepartidor.caja_id == caja.id,
            FondoRepartidor.monto_liquidado.is_(None),
        )
    ).scalar_one()

    fondos_liquidados_hoy = session.execute(
        select(func.coalesce(func.sum(FondoRepartidor.monto_liquidado), 0)).where(
            FondoRepartidor.caja_id == caja.id,
            FondoRepartidor.liquidado_at >= day_start,
            FondoRepartidor.liquidado_at < day_end,
        )
    ).scalar_one()

    return (
        Decimal(str(caja.fondo_inicial))
        + Decimal(str(ventas_efectivo))
        - Decimal(str(gastos_total))
        - Decimal(str(fondos_pendientes))
        + Decimal(str(fondos_liquidados_hoy))
    )


def _q2(valor) -> float:
    return float(Decimal(str(valor or 0)).quantize(Decimal("0.01")))


def _periodo_ventas_cierre(session, caja) -> tuple[datetime, datetime]:
    """Periodo de ventas de una caja cerrada: desde el cierre de la caja
    anterior de la tienda hasta el cierre de esta, para que una caja abierta
    varios días cuente todas sus ventas y ninguna orden quede entre dos cajas.
    La primera caja de la tienda empieza en su apertura o en el inicio del
    día de su fecha, lo que sea antes."""
    anterior = session.execute(
        select(func.max(CajaDiaria.cerrada_at)).where(
            CajaDiaria.punto_id == caja.punto_id,
            CajaDiaria.id != caja.id,
            CajaDiaria.estado == "cerrada",
            CajaDiaria.cerrada_at < caja.cerrada_at,
        )
    ).scalar_one_or_none()
    if anterior is not None:
        return anterior, caja.cerrada_at
    inicio_dia, _ = _day_bounds(caja.fecha)
    desde = min(caja.created_at, inicio_dia) if caja.created_at else inicio_dia
    return desde, caja.cerrada_at


_SIN_CATEGORIA = "sin_categoria"


def _ventas_por_producto(session, ordenes) -> dict:
    """Unidades vendidas por producto del menú, agrupadas por categoría, con
    el precio que pagó el cliente (precio_unitario de la orden). Un combo
    personalizado se guarda como "Combo Familiar (Pepsi 1.75L, ...)": se
    agrupa en su producto del menú; lo que trae va dentro de su precio. Un
    mismo producto vendido a dos precios sale en dos filas. orden_items no
    guarda producto_menu_id: se busca por nombre exacto o por el nombre del
    menú seguido de " (". Lo que no está en el menú va a "Sin categoría"."""
    orden_ids = [o.id for o in ordenes]
    items = session.execute(
        select(OrdenItem).where(OrdenItem.orden_id.in_(orden_ids))
    ).scalars().all() if orden_ids else []

    # Nombre del menú -> categoría; con nombres repetidos gana el activo.
    categoria_de: dict = {}
    for p in session.execute(
        select(ProductoMenu).order_by(ProductoMenu.activo, ProductoMenu.id)
    ).scalars():
        categoria_de[p.nombre] = p.categoria
    nombres_menu = sorted(categoria_de, key=len, reverse=True)
    categorias = {
        c.clave: c for c in session.execute(select(CategoriaMenu)).scalars()
    }

    def producto_del_menu(nombre: str):
        if nombre in categoria_de:
            return nombre
        for n in nombres_menu:
            if nombre.startswith(n + " ("):
                return n
        return None

    grupos: dict = {}
    entrega = {"cantidad": 0, "total": Decimal("0")}
    for it in items:
        subtotal = Decimal(str(it.subtotal))
        if it.tipo == ITEM_TIPO_ENTREGA:
            entrega["cantidad"] += it.cantidad
            entrega["total"] += subtotal
            continue
        base = producto_del_menu(it.producto)
        if base is None:
            clave = _SIN_CATEGORIA
            nombre = it.producto.split(" (", 1)[0]
        else:
            clave = categoria_de[base]
            nombre = base
        precio = Decimal(str(it.precio_unitario)).quantize(Decimal("0.01"))
        g = grupos.setdefault(clave, {})
        fila = g.setdefault((nombre, precio), {"cantidad": 0, "total": Decimal("0")})
        fila["cantidad"] += it.cantidad
        fila["total"] += subtotal

    def orden_categoria(clave):
        c = categorias.get(clave)
        if clave == _SIN_CATEGORIA or c is None:
            return (1, 0, clave)
        return (0, c.posicion, clave)

    salida = []
    for clave in sorted(grupos, key=orden_categoria):
        c = categorias.get(clave)
        filas = [
            {"producto": nombre, "precio": _q2(precio), "cantidad": f["cantidad"], "total": _q2(f["total"])}
            for (nombre, precio), f in sorted(grupos[clave].items(), key=lambda kv: (kv[0][1], kv[0][0]))
        ]
        salida.append({
            "clave": clave,
            "nombre": c.nombre if c else ("Sin categoría" if clave == _SIN_CATEGORIA else clave),
            "emoji": c.emoji if c else None,
            "unidades": sum(f["cantidad"] for f in filas),
            "total": _q2(sum((f["total"] for f in grupos[clave].values()), Decimal("0"))),
            "productos": filas,
        })

    total_productos = sum(
        (f["total"] for g in grupos.values() for f in g.values()), Decimal("0"))
    return {
        "categorias": salida,
        "unidades": sum(c["unidades"] for c in salida),
        "total_productos": _q2(total_productos),
        "cargos_entrega": {
            "cantidad": entrega["cantidad"], "total": _q2(entrega["total"]),
        } if entrega["cantidad"] else None,
        "total": _q2(total_productos + entrega["total"]),
    }


def _nombres_usuarios(session, ids) -> dict:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    return {
        u.id: (u.nombre_completo or u.username)
        for u in session.execute(select(Usuario).where(Usuario.id.in_(ids))).scalars()
    }


def _desglose_cierre(session, caja: CajaDiaria) -> dict:
    """Desglose del efectivo esperado de la caja, con el detalle de cada
    término (migración 020). Se guarda al cerrar en cajas_diarias.cierre_detalle
    como foto fija: el reporte la lee y no recalcula.

    Usa las mismas reglas que _calcular_efectivo_esperado (entregas
    confirmadas con sus órdenes no canceladas, vuelto ya entregado, cobro por
    orden anterior a la 019, gastos y fondos de repartidor); el resultado
    tiene que coincidir con él.
    """
    day_start, day_end = _day_bounds(caja.fecha)

    entregas = session.execute(
        select(EntregaEfectivo)
        .where(EntregaEfectivo.caja_id == caja.id, EntregaEfectivo.estado == ENTREGA_CONFIRMADA)
        .order_by(EntregaEfectivo.confirmado_at, EntregaEfectivo.id)
    ).scalars().all()
    filas = session.execute(
        select(EntregaOrden, Orden)
        .join(Orden, Orden.id == EntregaOrden.orden_id)
        .where(EntregaOrden.entrega_id.in_([e.id for e in entregas]), EntregaOrden.activa.is_(True))
        .order_by(Orden.id)
    ).all() if entregas else []
    gastos = session.execute(
        select(Gasto).where(Gasto.caja_id == caja.id).order_by(Gasto.created_at, Gasto.id)
    ).scalars().all()
    fondos = session.execute(
        select(FondoRepartidor).where(FondoRepartidor.caja_id == caja.id).order_by(FondoRepartidor.id)
    ).scalars().all()
    nombres = _nombres_usuarios(
        session,
        [e.vendedor_id for e in entregas] + [e.cajero_id for e in entregas]
        + [g.registrado_por for g in gastos] + [f.repartidor_id for f in fondos],
    )

    por_entrega: dict = {e.id: [] for e in entregas}
    for eo, o in filas:
        cancelada = o.estado == OrdenEstado.CANCELADO
        vuelto = Decimal(str(o.vuelto_monto or 0))
        vuelto_entregado = vuelto if (o.vuelto_estado == VUELTO_ENTREGADO and not cancelada) else Decimal("0")
        por_entrega[eo.entrega_id].append({
            "orden_id": o.id,
            "numero_orden": o.numero_orden,
            "cliente_nombre": o.cliente_nombre,
            "total": _q2(o.total),
            "recibido": _q2(eo.recibido),
            "vuelto": _q2(vuelto),
            "vuelto_entregado": _q2(vuelto_entregado),
            "cancelada": cancelada,
        })

    detalle_entregas = []
    recibido_total = Decimal("0")
    vuelto_total = Decimal("0")
    for e in entregas:
        ordenes = por_entrega[e.id]
        recibido = sum((Decimal(str(x["recibido"])) for x in ordenes if not x["cancelada"]), Decimal("0"))
        vuelto = sum((Decimal(str(x["vuelto_entregado"])) for x in ordenes), Decimal("0"))
        recibido_total += recibido
        vuelto_total += vuelto
        detalle_entregas.append({
            "entrega_id": e.id,
            "vendedor_id": e.vendedor_id,
            "vendedor": nombres.get(e.vendedor_id),
            "cajero": nombres.get(e.cajero_id),
            "confirmado_at": e.confirmado_at.isoformat() if e.confirmado_at else None,
            "monto_declarado": _q2(e.monto_declarado),
            "recibido": _q2(recibido),
            "vuelto_entregado": _q2(vuelto),
            "ordenes": ordenes,
        })

    cobro_por_orden = Decimal(str(_ventas_efectivo_por_orden(session, caja)))
    ventas_efectivo = recibido_total - vuelto_total + cobro_por_orden
    gastos_total = sum((Decimal(str(g.monto)) for g in gastos), Decimal("0"))
    pendientes = [f for f in fondos if f.monto_liquidado is None]
    liquidados_hoy = [
        f for f in fondos
        if f.liquidado_at is not None and day_start <= f.liquidado_at < day_end and f.monto_liquidado is not None
    ]
    fondos_pendientes = sum((Decimal(str(f.monto_entregado)) for f in pendientes), Decimal("0"))
    fondos_liquidados = sum((Decimal(str(f.monto_liquidado)) for f in liquidados_hoy), Decimal("0"))
    esperado = (
        Decimal(str(caja.fondo_inicial)) + ventas_efectivo - gastos_total - fondos_pendientes + fondos_liquidados
    )

    def fondo_dict(f):
        return {
            "fondo_id": f.id,
            "repartidor": nombres.get(f.repartidor_id),
            "monto_entregado": _q2(f.monto_entregado),
            "monto_liquidado": _q2(f.monto_liquidado) if f.monto_liquidado is not None else None,
            "estado": f.estado,
            "entregado_at": f.entregado_at.isoformat() if f.entregado_at else None,
            "liquidado_at": f.liquidado_at.isoformat() if f.liquidado_at else None,
        }

    return {
        "version": 1,
        "fondo_inicial": _q2(caja.fondo_inicial),
        "entregas": detalle_entregas,
        "recibido_entregas": _q2(recibido_total),
        "vuelto_entregado": _q2(vuelto_total),
        "cobro_por_orden_sin_entrega": _q2(cobro_por_orden),
        "ventas_efectivo": _q2(ventas_efectivo),
        "gastos": [
            {
                "gasto_id": g.id,
                "categoria": g.categoria,
                "descripcion": g.descripcion,
                "monto": _q2(g.monto),
                "registrado_por": nombres.get(g.registrado_por),
                "created_at": g.created_at.isoformat() if g.created_at else None,
            }
            for g in gastos
        ],
        "total_gastos": _q2(gastos_total),
        "fondos_pendientes": [fondo_dict(f) for f in pendientes],
        "total_fondos_pendientes": _q2(fondos_pendientes),
        "fondos_liquidados": [fondo_dict(f) for f in liquidados_hoy],
        "total_fondos_liquidados": _q2(fondos_liquidados),
        "efectivo_esperado": _q2(esperado),
    }


def _lookup_costo_unitario(session, punto_id: int, nombre: str) -> Optional[Decimal]:
    """Best-effort: no hay catálogo canónico de costos, así que se usa el
    costo_unitario más reciente registrado en una venta con el mismo nombre de item."""
    recientes = session.execute(
        select(TransaccionVenta.items_json)
        .where(TransaccionVenta.punto_id == punto_id)
        .order_by(TransaccionVenta.created_at.desc())
        .limit(50)
    ).scalars().all()
    nombre_lower = nombre.strip().lower()
    for items_json in recientes:
        for item in items_json or []:
            if str(item.get("nombre", "")).strip().lower() == nombre_lower:
                costo = item.get("costo_unitario")
                if costo:
                    return Decimal(str(costo))
    return None


# ---------------------------------------------------------------------------
# Caja diaria
# ---------------------------------------------------------------------------


@router.post("/caja/abrir")
def abrir_caja(
    body: CajaDiariaCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        punto_id = exigir_punto_propio(current_user)
        hoy = hoy_local()
        existente = session.execute(
            select(CajaDiaria).where(
                CajaDiaria.punto_id == punto_id,
                CajaDiaria.fecha == hoy,
            )
        ).scalars().first()
        if existente:
            raise HTTPException(status_code=400, detail="Ya existe una caja para hoy en este punto de venta")

        anterior = session.execute(
            select(CajaDiaria)
            .where(
                CajaDiaria.punto_id == punto_id,
                CajaDiaria.estado == "abierta",
                CajaDiaria.fecha < hoy,
            )
            .order_by(CajaDiaria.fecha)
        ).scalars().first()
        if anterior:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Cierra la caja de ayer para abrir hoy "
                    f"(la del {anterior.fecha:%d/%m/%Y} sigue abierta)."
                ),
            )

        caja = CajaDiaria(
            punto_id=punto_id,
            fecha=hoy,
            fondo_inicial=body.fondo_inicial,
            estado="abierta",
            abierta_por=current_user.user_id,
        )
        session.add(caja)
        session.flush()

        inv_apertura = InventarioDiario(
            caja_id=caja.id,
            punto_id=punto_id,
            fecha=hoy,
            momento="apertura",
            registrado_por=current_user.user_id,
            completado=False,
        )
        session.add(inv_apertura)
        session.flush()

        # Pre-llenar con el cierre del día anterior, si existe
        ayer = hoy - timedelta(days=1)
        caja_ayer = session.execute(
            select(CajaDiaria).where(
                CajaDiaria.punto_id == punto_id,
                CajaDiaria.fecha == ayer,
            )
        ).scalars().first()
        if caja_ayer:
            inv_cierre_ayer = session.execute(
                select(InventarioDiario).where(
                    InventarioDiario.caja_id == caja_ayer.id,
                    InventarioDiario.momento == "cierre",
                )
            ).scalars().first()
            if inv_cierre_ayer:
                # Solo los items que hoy se cuentan en apertura (migración 022).
                detalle_ayer = session.execute(
                    select(InventarioDetalle)
                    .join(ItemInventario, ItemInventario.id == InventarioDetalle.item_id)
                    .where(
                        InventarioDetalle.inventario_id == inv_cierre_ayer.id,
                        ItemInventario.activo.is_(True),
                        ItemInventario.contar_apertura.is_(True),
                    )
                ).scalars().all()
                for d in detalle_ayer:
                    session.add(
                        InventarioDetalle(
                            inventario_id=inv_apertura.id,
                            item_id=d.item_id,
                            cantidad=d.cantidad,
                        )
                    )

        registrar_auditoria(
            session,
            accion="ABRIR_CAJA",
            entidad="caja_diaria",
            entidad_id=caja.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={"fondo_inicial": float(body.fondo_inicial)},
        )
        session.commit()
        return _caja_dict(caja)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/caja/actual")
def caja_actual(current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA))):
    session = Session()
    try:
        caja = _caja_en_curso(session, exigir_punto_propio(current_user))
        if not caja:
            raise HTTPException(status_code=404, detail="No hay caja registrada hoy")

        gastos_hoy = session.execute(
            select(func.coalesce(func.sum(Gasto.monto), 0)).where(Gasto.caja_id == caja.id)
        ).scalar_one()
        fondos_entregados = session.execute(
            select(func.coalesce(func.sum(FondoRepartidor.monto_entregado), 0)).where(
                FondoRepartidor.caja_id == caja.id,
                FondoRepartidor.monto_liquidado.is_(None),
            )
        ).scalar_one()

        return {
            "id": caja.id,
            "fecha": caja.fecha.isoformat(),
            "es_de_hoy": caja.fecha == hoy_local(),
            "fondo_inicial": float(caja.fondo_inicial),
            "ventas_efectivo": float(_ventas_efectivo_cobradas(session, caja)),
            "gastos_hoy": float(gastos_hoy),
            "fondos_entregados": float(fondos_entregados),
            "estado": caja.estado,
            "efectivo_esperado": float(caja.efectivo_esperado) if caja.efectivo_esperado is not None else None,
            "efectivo_contado": float(caja.efectivo_contado) if caja.efectivo_contado is not None else None,
            "descuadre": float(caja.descuadre) if caja.descuadre is not None else None,
        }
    except HTTPException:
        raise
    finally:
        session.close()


def _bloqueos_cierre(session, caja: CajaDiaria, punto_id: int) -> list[dict]:
    """Todo lo que hoy impide cerrar la caja, en el orden en que
    POST /caja/cerrar lo evalúa (el cierre responde con el primero).

    Fuente única de la regla: la pantalla de cierre la lee por
    GET /caja/bloqueos-cierre en vez de contar por su cuenta. Cada bloqueo:
    {codigo, cantidad, mensaje, status_code}; VUELTOS_SIN_ENTREGAR trae
    además sus órdenes. Las órdenes canceladas nunca
    bloquean (una orden en efectivo cancelada antes de entregarse conserva
    estado_cobro = pendiente_recibir).
    """
    bloqueos = []

    def agregar(codigo, cantidad, status_code, mensaje):
        if cantidad:
            bloqueos.append({"codigo": codigo, "cantidad": int(cantidad),
                             "status_code": status_code, "mensaje": mensaje})

    # Órdenes en espera (migración 023): sin cobrar, el cliente no llegó a
    # pagarlas (se cobran y se envían, o el responsable las cancela); ya
    # cobradas, el responsable no las envió a cocina. Van primero: al
    # enviarse en efectivo pasan a pendiente de recibir.
    en_espera = session.execute(
        select(Orden).where(
            Orden.punto_id == punto_id,
            Orden.estado == OrdenEstado.EN_ESPERA,
        ).order_by(Orden.id)
    ).scalars().all()
    n = len(en_espera)
    agregar("ORDENES_EN_ESPERA", n, 409,
            f"No se puede cerrar la caja: hay {n} orden(es) en espera de que el cliente llegue a pagar")
    if n:
        bloqueos[-1]["ordenes"] = [
            {
                "id": o.id,
                "numero_orden": o.numero_orden,
                "cliente_nombre": o.cliente_nombre,
                "estado": o.estado.value,
                "total": float(o.total),
                "pagada": o.estado_cobro != ESTADO_COBRO_EN_ESPERA,
            }
            for o in en_espera
        ]

    # Entregas de efectivo sin confirmar ni rechazar (migraciones 018 y 019):
    # el cajero las resuelve antes de cerrar. Va primero: sus órdenes siguen
    # PENDIENTE_RECIBIR hasta confirmarla.
    n = session.execute(
        select(func.count(EntregaEfectivo.id)).where(
            EntregaEfectivo.caja_id == caja.id,
            EntregaEfectivo.estado == ENTREGA_PENDIENTE,
        )
    ).scalar_one()
    agregar("ENTREGAS_PENDIENTES", n, 409,
            f"No se puede cerrar la caja: hay {n} entrega(s) de efectivo sin confirmar")

    # Efectivo sin confirmar: cada orden PENDIENTE_RECIBIR es dinero que,
    # hasta este momento, nadie ha verificado que realmente llegó a la caja.
    n = session.execute(
        select(func.count(Orden.id)).where(
            Orden.punto_id == punto_id,
            Orden.estado_cobro == ESTADO_COBRO_PENDIENTE,
            Orden.estado != OrdenEstado.CANCELADO,
        )
    ).scalar_one()
    agregar("ORDENES_PENDIENTES_RECIBIR", n, 400,
            f"No se puede cerrar la caja: hay {n} orden(es) en efectivo sin confirmar el cobro")

    # Vueltos sin preparar de entregas confirmadas (019): el ticket de vuelto
    # falló o sigue en cola, o falta marcarlo a mano. Si se cerrara, el
    # vuelto que se entregue después quedaría fuera del cuadre.
    n = session.execute(
        select(func.count(Orden.id)).where(
            Orden.punto_id == punto_id,
            Orden.vuelto_monto.is_not(None),
            Orden.vuelto_estado.is_(None),
            Orden.estado != OrdenEstado.CANCELADO,
        )
    ).scalar_one()
    agregar("VUELTOS_SIN_PREPARAR", n, 409,
            f"No se puede cerrar la caja: hay {n} vuelto(s) pendiente(s) de preparar")

    # Vueltos preparados que el cliente aún no recibe (019). Van con sus
    # órdenes: "Vuelto entregado" se marca en Cocina (pendiente o
    # preparando) o en Órdenes del POS (listo), y la pantalla lleva a cada una.
    sin_entregar = session.execute(
        select(Orden).where(
            Orden.punto_id == punto_id,
            Orden.vuelto_estado.in_((VUELTO_PREPARADO, VUELTO_PREPARADO_MANUAL)),
            Orden.estado != OrdenEstado.CANCELADO,
        ).order_by(Orden.id)
    ).scalars().all()
    n = len(sin_entregar)
    agregar("VUELTOS_SIN_ENTREGAR", n, 409,
            f"No se puede cerrar la caja: hay {n} vuelto(s) preparado(s) sin entregar al cliente")
    if n:
        bloqueos[-1]["ordenes"] = [
            {
                "id": o.id,
                "numero_orden": o.numero_orden,
                "cliente_nombre": o.cliente_nombre,
                "estado": o.estado.value,
                "vuelto": float(o.vuelto_monto) if o.vuelto_monto is not None else None,
            }
            for o in sin_entregar
        ]

    inv_cierre = session.execute(
        select(InventarioDiario).where(
            InventarioDiario.caja_id == caja.id,
            InventarioDiario.momento == "cierre",
        )
    ).scalars().first()
    agregar("INVENTARIO_CIERRE", 0 if inv_cierre and inv_cierre.completado else 1, 400,
            "Debe completar el conteo de inventario de cierre antes de cerrar la caja")
    return bloqueos


@router.get("/caja/bloqueos-cierre")
def bloqueos_cierre(current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA))):
    """Lo que impide cerrar la caja abierta de la tienda, con los mismos
    permisos y la misma regla que POST /caja/cerrar. Solo lectura."""
    session = Session()
    try:
        exigir_rol_con_efectivo(current_user)
        punto_id = exigir_punto_propio(current_user)
        caja = _get_caja_abierta(session, punto_id)
        bloqueos = _bloqueos_cierre(session, caja, punto_id)
        return {
            "caja_id": caja.id,
            "fecha": caja.fecha.isoformat(),
            "puede_cerrar": not bloqueos,
            "bloqueos": [{k: v for k, v in b.items() if k != "status_code"} for b in bloqueos],
        }
    finally:
        session.close()


@router.post("/caja/cerrar")
def cerrar_caja(
    body: CajaDiariaCerrarRequest,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        # El cierre cuenta y cuadra efectivo: admin y gerente general no lo
        # operan, tengan o no tienda (403).
        exigir_rol_con_efectivo(current_user)
        punto_id = exigir_punto_propio(current_user)
        caja = _get_caja_abierta(session, punto_id)

        # Mismos bloqueos, en el mismo orden, que muestra
        # GET /caja/bloqueos-cierre: se responde con el primero.
        bloqueos = _bloqueos_cierre(session, caja, punto_id)
        if bloqueos:
            raise HTTPException(status_code=bloqueos[0]["status_code"], detail=bloqueos[0]["mensaje"])

        efectivo_esperado = _calcular_efectivo_esperado(session, caja)
        descuadre = body.efectivo_contado - efectivo_esperado

        # Foto fija del cierre (migración 020): el reporte lee este desglose.
        # Debe dar el mismo esperado; si no, se guarda igual y queda en el log.
        detalle = _desglose_cierre(session, caja)
        if Decimal(str(detalle["efectivo_esperado"])) != Decimal(str(efectivo_esperado)).quantize(Decimal("0.01")):
            logger.error(
                "Desglose de cierre de la caja %s no coincide: %s vs %s",
                caja.id, detalle["efectivo_esperado"], efectivo_esperado,
            )
            detalle["efectivo_esperado_calculado"] = _q2(efectivo_esperado)

        caja.efectivo_esperado = efectivo_esperado
        caja.efectivo_contado = body.efectivo_contado
        caja.descuadre = descuadre
        caja.estado = "cerrada"
        caja.cerrada_por = current_user.user_id
        caja.cerrada_at = datetime.utcnow()
        caja.cierre_detalle = detalle
        caja.observacion_cierre = body.observacion
        for linea in body.arqueo or []:
            if linea.cantidad:
                session.add(ArqueoCaja(caja_id=caja.id, tipo=linea.tipo,
                                       denominacion=linea.denominacion, cantidad=linea.cantidad))

        registrar_auditoria(
            session,
            accion="CERRAR_CAJA",
            entidad="caja_diaria",
            entidad_id=caja.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={
                "efectivo_esperado": float(efectivo_esperado),
                "efectivo_contado": float(body.efectivo_contado),
                "descuadre": float(descuadre),
                "con_arqueo": body.arqueo is not None,
                "observacion": body.observacion,
            },
        )
        session.commit()
        return _caja_dict(caja)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Gastos
# ---------------------------------------------------------------------------


@router.post("/gastos")
def registrar_gasto(
    body: GastoCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        punto_id = exigir_punto_propio(current_user)
        caja = _get_caja_abierta(session, punto_id)
        gasto = Gasto(
            caja_id=caja.id,
            punto_id=punto_id,
            categoria=body.categoria.value,
            descripcion=body.descripcion,
            monto=body.monto,
            registrado_por=current_user.user_id,
        )
        session.add(gasto)
        session.flush()

        registrar_auditoria(
            session,
            accion="REGISTRAR_GASTO",
            entidad="gasto",
            entidad_id=gasto.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={"categoria": body.categoria.value, "monto": float(body.monto)},
        )
        session.commit()
        return _gasto_dict(gasto)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/gastos")
def listar_gastos(
    fecha: Optional[date] = Query(default=None),
    categoria: Optional[str] = Query(default=None),
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    """Gastos de la tienda del usuario. Gerencia puede pedir otra con
    ?punto_id= u omitirlo para ver todas."""
    effective_punto_id = _resolve_punto_id(current_user, punto_id, permitir_todas=True)
    session = Session()
    try:
        stmt = select(Gasto)
        if effective_punto_id is not None:
            stmt = stmt.where(Gasto.punto_id == effective_punto_id)
        if fecha:
            day_start, day_end = _day_bounds(fecha)
            stmt = stmt.where(Gasto.created_at >= day_start, Gasto.created_at < day_end)
        if categoria:
            stmt = stmt.where(Gasto.categoria == categoria)
        gastos = session.execute(stmt.order_by(Gasto.created_at.desc())).scalars().all()
        nombres = _nombres_puntos(session) if effective_punto_id is None else {}
        return [
            {**_gasto_dict(g), "punto_nombre": nombres.get(g.punto_id)} if nombres else _gasto_dict(g)
            for g in gastos
        ]
    finally:
        session.close()


@router.get("/gastos/en-curso")
def listar_gastos_caja_en_curso(
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    """Gastos de la caja en curso de la tienda: la abierta (aunque sea de un
    día anterior, ahí se guardan los gastos) o, sin abierta, la de hoy ya
    cerrada. Es lo que muestra la pantalla de Gastos: antes pedía
    GET /api/gastos sin filtro y salían los gastos de todos los días
    (2026-12-13). puede_eliminar: solo con la caja abierta."""
    pid = _resolve_punto_id(current_user, punto_id)
    if pid is None:
        raise HTTPException(status_code=400, detail="Elige una tienda")
    session = Session()
    try:
        caja = _caja_en_curso(session, pid)
        if caja is None:
            return {"caja": None, "gastos": [], "total": 0.0, "puede_eliminar": False}
        gastos = session.execute(
            select(Gasto).where(Gasto.caja_id == caja.id).order_by(Gasto.created_at.desc(), Gasto.id.desc())
        ).scalars().all()
        return {
            "caja": {"id": caja.id, "fecha": str(caja.fecha), "estado": caja.estado},
            "gastos": [_gasto_dict(g) for g in gastos],
            "total": float(sum((Decimal(str(g.monto)) for g in gastos), Decimal("0"))),
            "puede_eliminar": caja.estado == "abierta",
        }
    finally:
        session.close()


@router.delete("/gastos/{gasto_id}")
def eliminar_gasto(
    gasto_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    """Elimina un gasto registrado por error, solo mientras su caja siga
    abierta (409 si ya se cerró: el cierre guardó su foto). La auditoría
    ELIMINAR_GASTO guarda todos sus datos. No hay edición: se elimina y se
    registra de nuevo (pedido de Centro, 2026-12-13)."""
    session = Session()
    try:
        gasto = session.get(Gasto, gasto_id, with_for_update=True)
        if gasto is None:
            raise HTTPException(status_code=404, detail="Gasto no encontrado")
        exigir_acceso_a_punto(current_user, gasto.punto_id)
        caja = session.get(CajaDiaria, gasto.caja_id, with_for_update=True)
        if caja is None or caja.estado != "abierta":
            raise HTTPException(status_code=409, detail="La caja de este gasto ya está cerrada: no se puede eliminar")
        detalle = {"antes": _gasto_dict(gasto)}
        session.delete(gasto)
        registrar_auditoria(
            session,
            accion="ELIMINAR_GASTO",
            entidad="gasto",
            entidad_id=gasto_id,
            usuario_id=current_user.user_id,
            punto_id=gasto.punto_id,
            detalle=detalle,
        )
        session.commit()
        return {"id": gasto_id, "eliminado": True}
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Desperdicios
# ---------------------------------------------------------------------------


@router.post("/desperdicios")
def registrar_desperdicio(
    body: DesperdicioCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        punto_id = exigir_punto_propio(current_user)
        costo_estimado = None
        if body.item_inventario_id:
            item = session.get(ItemInventario, body.item_inventario_id)
            if item:
                costo_unitario = _lookup_costo_unitario(session, punto_id, item.nombre)
                if costo_unitario is not None:
                    costo_estimado = Decimal(str(body.cantidad)) * costo_unitario

        desperdicio = Desperdicio(
            punto_id=punto_id,
            producto_id=body.producto_id,
            item_inventario_id=body.item_inventario_id,
            cantidad=body.cantidad,
            unidad=body.unidad,
            motivo=body.motivo,
            costo_estimado=costo_estimado,
            registrado_por=current_user.user_id,
        )
        session.add(desperdicio)
        session.flush()

        registrar_auditoria(
            session,
            accion="REGISTRAR_DESPERDICIO",
            entidad="desperdicio",
            entidad_id=desperdicio.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={"cantidad": body.cantidad, "unidad": body.unidad},
        )
        session.commit()
        return _desperdicio_dict(desperdicio)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/desperdicios")
def listar_desperdicios(
    fecha: Optional[date] = Query(default=None),
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    """Ver listar_gastos: mismo contrato de alcance."""
    effective_punto_id = _resolve_punto_id(current_user, punto_id, permitir_todas=True)
    session = Session()
    try:
        stmt = select(Desperdicio)
        if effective_punto_id is not None:
            stmt = stmt.where(Desperdicio.punto_id == effective_punto_id)
        if fecha:
            day_start, day_end = _day_bounds(fecha)
            stmt = stmt.where(Desperdicio.created_at >= day_start, Desperdicio.created_at < day_end)
        desperdicios = session.execute(stmt.order_by(Desperdicio.created_at.desc())).scalars().all()
        nombres = _nombres_puntos(session) if effective_punto_id is None else {}
        return [
            {**_desperdicio_dict(d), "punto_nombre": nombres.get(d.punto_id)} if nombres else _desperdicio_dict(d)
            for d in desperdicios
        ]
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Items de inventario
# ---------------------------------------------------------------------------


def _validar_nombre_item_unico(session, nombre: str, excluir_id: int = None) -> None:
    stmt = select(ItemInventario).where(func.lower(ItemInventario.nombre) == nombre.lower())
    if excluir_id is not None:
        stmt = stmt.where(ItemInventario.id != excluir_id)
    if session.execute(stmt).scalars().first():
        raise HTTPException(status_code=400, detail=f"Ya existe un item llamado '{nombre}' (activo o inactivo)")


@router.post("/inventario/items", status_code=201)
def crear_item_inventario(
    body: ItemInventarioCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_GERENCIA)),
):
    """Catálogo de empresa (punto_id NULL). Nombre único sin importar
    mayúsculas. Sin orden_conteo, queda al final del conteo."""
    session = Session()
    try:
        _validar_nombre_item_unico(session, body.nombre)
        orden = body.orden_conteo
        if orden is None:
            orden = (session.execute(select(func.max(ItemInventario.orden_conteo))).scalar() or 0) + 1
        item = ItemInventario(
            # Catálogo de empresa: no se etiqueta a la tienda del creador
            # (era lo que dejaba la tabla a medio llenar). Ver migración 010.
            punto_id=None,
            nombre=body.nombre,
            tipo=body.tipo.value,
            unidad=body.unidad,
            producto_menu_id=body.producto_menu_id,
            orden_conteo=orden,
            activo=True,
            contar_apertura=body.contar_apertura,
            contar_cierre=body.contar_cierre,
        )
        session.add(item)
        session.flush()
        registrar_auditoria(
            session, accion="INVENTARIO_ITEM_CREADO", entidad="item_inventario", entidad_id=item.id,
            usuario_id=current_user.user_id, detalle=_item_dict(item),
        )
        session.commit()
        return _item_dict(item)
    except HTTPException:
        session.rollback()
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


# Antes de /inventario/items/{item_id}: si no, "orden" se lee como id (422).
@router.put("/inventario/items/orden")
def ordenar_items_inventario(
    body: ItemsInventarioOrdenRequest,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_GERENCIA)),
):
    """Recibe todos los items en el orden nuevo y renumera orden_conteo (1..N).
    El conteo diario agrupa por tipo y ordena por orden_conteo dentro de cada uno."""
    session = Session()
    try:
        items = session.execute(
            select(ItemInventario).order_by(ItemInventario.orden_conteo, ItemInventario.id)
        ).scalars().all()
        por_id = {i.id: i for i in items}
        if len(body.ids) != len(set(body.ids)) or set(body.ids) != set(por_id):
            raise HTTPException(
                status_code=400,
                detail="Envía todos los items, cada uno una sola vez. Recarga la página e intenta de nuevo.",
            )
        antes = [i.id for i in items]
        for posicion, iid in enumerate(body.ids, start=1):
            por_id[iid].orden_conteo = posicion
        if body.ids != antes:
            registrar_auditoria(
                session, accion="INVENTARIO_ITEMS_ORDENADOS", entidad="item_inventario", entidad_id=None,
                usuario_id=current_user.user_id, detalle={"antes": antes, "despues": list(body.ids)},
            )
        session.commit()
        return [_item_dict(por_id[iid]) for iid in body.ids]
    finally:
        session.close()


@router.put("/inventario/items/{item_id}")
def actualizar_item_inventario(
    item_id: int,
    body: ItemInventarioUpdate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_GERENCIA)),
):
    """Nombre, tipo, unidad, orden, activo o en qué conteo sale (apertura,
    cierre). No se desactiva un item que esté en la receta de un producto
    activo del menú (409)."""
    session = Session()
    try:
        item = session.get(ItemInventario, item_id)
        if not item:
            raise HTTPException(status_code=404, detail="Item no encontrado")
        # Catálogo global: punto_id es NULL y esto no filtra nada. Se deja por
        # si algún item quedara etiquetado a una tienda.
        exigir_acceso_a_punto(current_user, item.punto_id)
        antes = _item_dict(item)
        updates = body.model_dump(exclude_unset=True)
        if updates.get("nombre") is not None:
            _validar_nombre_item_unico(session, updates["nombre"], excluir_id=item.id)
        if updates.get("activo") is False and item.activo:
            productos = session.execute(
                select(ProductoMenu.nombre)
                .join(ProductoComponente, ProductoComponente.producto_menu_id == ProductoMenu.id)
                .where(ProductoComponente.item_inventario_id == item.id, ProductoMenu.activo.is_(True))
                .distinct()
                .order_by(ProductoMenu.nombre)
            ).scalars().all()
            if productos:
                raise HTTPException(
                    status_code=409,
                    detail=f"'{item.nombre}' está en la receta de: {', '.join(productos)}. "
                           "Quítalo de esas recetas (🧩 en Configuración → Menú) antes de desactivarlo.",
                )
        for field, value in updates.items():
            if value is None and field in (
                "nombre", "tipo", "unidad", "orden_conteo", "activo", "contar_apertura", "contar_cierre",
            ):
                continue
            if field == "tipo":
                value = value.value if hasattr(value, "value") else value
            setattr(item, field, value)
        despues = _item_dict(item)
        if despues != antes:
            registrar_auditoria(
                session, accion="INVENTARIO_ITEM_ACTUALIZADO", entidad="item_inventario", entidad_id=item.id,
                usuario_id=current_user.user_id, detalle={"antes": antes, "despues": despues},
            )
        session.commit()
        return despues
    except HTTPException:
        session.rollback()
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/inventario/items")
def listar_items_inventario(
    # Inactivos solo para gerencia (pestaña Inventario de Configuración).
    incluir_inactivos: bool = Query(default=False),
    # Catálogo, no información sensible - también accesible a gerente_central
    # (lo necesita para el selector de item en /central/reglas), sin ampliar
    # _ROLES_TIENDA global (que también protege caja/gastos/desperdicios).
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA, "gerente_central")),
):
    session = Session()
    try:
        stmt = select(ItemInventario).order_by(ItemInventario.orden_conteo, ItemInventario.id)
        if not (incluir_inactivos and current_user.rol in _ROLES_GERENCIA):
            stmt = stmt.where(ItemInventario.activo.is_(True))
        items = session.execute(stmt).scalars().all()
        return [_item_dict(i) for i in items]
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Inventario diario (apertura / cierre)
# ---------------------------------------------------------------------------


def _submit_inventario(session, current_user: TokenData, momento: str, body: InventarioDiarioSubmit) -> InventarioDiario:
    punto_id = exigir_punto_propio(current_user)
    caja = _get_caja_abierta(session, punto_id)

    inv = session.execute(
        select(InventarioDiario).where(
            InventarioDiario.caja_id == caja.id,
            InventarioDiario.momento == momento,
        )
    ).scalars().first()
    if not inv:
        inv = InventarioDiario(
            caja_id=caja.id,
            punto_id=punto_id,
            fecha=caja.fecha,
            momento=momento,
            registrado_por=current_user.user_id,
            completado=False,
        )
        session.add(inv)
        session.flush()

    existentes = {
        d.item_id: d
        for d in session.execute(
            select(InventarioDetalle).where(InventarioDetalle.inventario_id == inv.id)
        ).scalars().all()
    }
    # Solo se guardan los items que se cuentan en este momento (migración 022);
    # el resto se ignora (p. ej. una pantalla abierta antes de que gerencia
    # cambiara la configuración).
    columna = ItemInventario.contar_apertura if momento == "apertura" else ItemInventario.contar_cierre
    se_cuentan = set(session.execute(
        select(ItemInventario.id).where(ItemInventario.activo.is_(True), columna.is_(True))
    ).scalars().all())
    for entry in body.items:
        if entry.item_id not in se_cuentan:
            continue
        if entry.item_id in existentes:
            existentes[entry.item_id].cantidad = entry.cantidad
        else:
            session.add(
                InventarioDetalle(inventario_id=inv.id, item_id=entry.item_id, cantidad=entry.cantidad)
            )

    inv.completado = True
    session.flush()
    return inv


def _inventario_dict(session, inv: InventarioDiario) -> dict:
    detalle = session.execute(
        select(InventarioDetalle, ItemInventario)
        .join(ItemInventario, ItemInventario.id == InventarioDetalle.item_id)
        .where(InventarioDetalle.inventario_id == inv.id)
    ).all()
    return {
        "id": inv.id,
        "caja_id": inv.caja_id,
        "punto_id": inv.punto_id,
        "fecha": str(inv.fecha),
        "momento": inv.momento,
        "completado": inv.completado,
        "detalle": [
            {"item_id": d.item_id, "nombre": i.nombre, "unidad": i.unidad, "cantidad": float(d.cantidad)}
            for d, i in detalle
        ],
    }


@router.get("/inventario/diario/{momento}")
def get_inventario_diario(
    momento: str,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    if momento not in ("apertura", "cierre"):
        raise HTTPException(status_code=400, detail="Momento inválido")
    session = Session()
    try:
        caja = _caja_en_curso(session, exigir_punto_propio(current_user))
        if not caja:
            return {"completado": False, "detalle": []}

        inv = session.execute(
            select(InventarioDiario).where(
                InventarioDiario.caja_id == caja.id,
                InventarioDiario.momento == momento,
            )
        ).scalars().first()
        if not inv:
            return {"completado": False, "detalle": []}
        return _inventario_dict(session, inv)
    finally:
        session.close()


@router.post("/inventario/diario/apertura")
def submit_inventario_apertura(
    body: InventarioDiarioSubmit,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        inv = _submit_inventario(session, current_user, "apertura", body)
        session.commit()
        return _inventario_dict(session, inv)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.post("/inventario/diario/cierre")
def submit_inventario_cierre(
    body: InventarioDiarioSubmit,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        inv = _submit_inventario(session, current_user, "cierre", body)
        session.commit()
        return _inventario_dict(session, inv)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


def _calcular_consumo(session, punto_id: int, fecha: date) -> list:
    """Consumo del día por item, solo para la API: GET /inventario/consumo y el
    reporte del día (total_merma); ninguna pantalla lo usa, y la tabla de
    inventario del reporte de cierre tampoco (sale de
    _movimientos_inventario_caja). consumo_real = apertura + recibido − cierre
    − desperdicio ya resta el desperdicio: no se combina con inv_teorico.
    inv_teorico = apertura + recibido − consumo_teorico − desperdicio, y
    diferencia_inventario = inv_teorico − cierre, con signo. Ojo: recibido
    lee transacciones_pedido (recepcion_central), que nada escribe, y
    consumo_teorico cruza las ventas por nombre; el reporte de cierre usa las
    fuentes de Stock en Vivo."""
    day_start, day_end = _day_bounds(fecha)

    # Consumo real = apertura + recibido - cierre - desperdicio: solo tiene
    # sentido para los items que se cuentan en los dos momentos (migración 022).
    items = session.execute(
        select(ItemInventario)
        .where(
            ItemInventario.activo.is_(True),
            ItemInventario.contar_apertura.is_(True),
            ItemInventario.contar_cierre.is_(True),
        )
        .order_by(ItemInventario.orden_conteo)
    ).scalars().all()

    def _detalle_map(momento: str) -> dict:
        rows = session.execute(
            select(InventarioDetalle)
            .join(InventarioDiario, InventarioDiario.id == InventarioDetalle.inventario_id)
            .where(
                InventarioDiario.punto_id == punto_id,
                InventarioDiario.fecha == fecha,
                InventarioDiario.momento == momento,
            )
        ).scalars().all()
        return {d.item_id: Decimal(str(d.cantidad)) for d in rows}

    apertura_map = _detalle_map("apertura")
    cierre_map = _detalle_map("cierre")

    desperdicio_rows = session.execute(
        select(Desperdicio.item_inventario_id, func.coalesce(func.sum(Desperdicio.cantidad), 0))
        .where(
            Desperdicio.punto_id == punto_id,
            Desperdicio.created_at >= day_start,
            Desperdicio.created_at < day_end,
            Desperdicio.item_inventario_id.isnot(None),
        )
        .group_by(Desperdicio.item_inventario_id)
    ).all()
    desperdicio_map = {item_id: Decimal(str(total)) for item_id, total in desperdicio_rows}

    recibido_rows = session.execute(
        select(TransaccionPedido.items_json).where(
            TransaccionPedido.punto_id == punto_id,
            TransaccionPedido.tipo == "recepcion_central",
            TransaccionPedido.estado == "completada",
            TransaccionPedido.completado_at >= day_start,
            TransaccionPedido.completado_at < day_end,
        )
    ).scalars().all()
    recibido_map: dict = {}
    for items_json in recibido_rows:
        for entry in items_json or []:
            item_id = entry.get("item_id")
            cantidad = Decimal(str(entry.get("cantidad", 0)))
            recibido_map[item_id] = recibido_map.get(item_id, Decimal("0")) + cantidad

    ventas = session.execute(
        select(TransaccionVenta.items_json).where(
            TransaccionVenta.punto_id == punto_id,
            TransaccionVenta.created_at >= day_start,
            TransaccionVenta.created_at < day_end,
            TransaccionVenta.estado == "completada",
        )
    ).scalars().all()
    # No existe un catálogo canónico de productos vendidos por id: el cruce con
    # ventas se hace por nombre de item (normalizado), ya que items_json solo guarda nombre.
    teorico_map: dict = {}
    for items_json in ventas:
        for entry in items_json or []:
            nombre = str(entry.get("nombre", "")).strip().lower()
            cantidad = Decimal(str(entry.get("cantidad", 0)))
            teorico_map[nombre] = teorico_map.get(nombre, Decimal("0")) + cantidad

    resultado = []
    for item in items:
        apertura = apertura_map.get(item.id, Decimal("0"))
        cierre = cierre_map.get(item.id, Decimal("0"))
        desperdicio = desperdicio_map.get(item.id, Decimal("0"))
        recibido = recibido_map.get(item.id, Decimal("0"))
        consumo_real = apertura + recibido - cierre - desperdicio
        consumo_teorico = teorico_map.get(item.nombre.strip().lower(), Decimal("0"))
        diferencia = abs(consumo_real - consumo_teorico)
        inv_teorico = apertura + recibido - consumo_teorico - desperdicio
        contado_cierre = cierre_map.get(item.id)
        resultado.append(
            {
                "item_id": item.id,
                "nombre": item.nombre,
                "apertura": float(apertura),
                "recibido_envios": float(recibido),
                "cierre": float(cierre),
                "desperdicio": float(desperdicio),
                "consumo_real": float(consumo_real),
                "consumo_teorico": float(consumo_teorico),
                "diferencia": float(diferencia),
                "inv_teorico": float(inv_teorico),
                "diferencia_inventario": (
                    float(inv_teorico - contado_cierre) if contado_cierre is not None else None
                ),
            }
        )
    return resultado


@router.get("/inventario/consumo")
def reporte_consumo(
    fecha: date = Query(...),
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    """Consumo del día. Gerencia puede omitir punto_id para recibir un bloque
    por tienda en vez de un único listado."""
    effective_punto_id = _resolve_punto_id(current_user, punto_id, permitir_todas=True)
    session = Session()
    try:
        if effective_punto_id is not None:
            return {
                "fecha": str(fecha),
                "punto_id": effective_punto_id,
                "items": _calcular_consumo(session, effective_punto_id, fecha),
            }
        puntos = session.execute(
            select(PuntoVenta).where(PuntoVenta.activo.is_(True)).order_by(PuntoVenta.id)
        ).scalars().all()
        return {
            "fecha": str(fecha),
            "punto_id": None,
            "por_tienda": [
                {
                    "punto_id": p.id,
                    "punto_nombre": p.nombre,
                    "items": _calcular_consumo(session, p.id, fecha),
                }
                for p in puntos
            ],
        }
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Fondos de repartidor
# ---------------------------------------------------------------------------


@router.post("/fondos-repartidor")
def entregar_fondo_repartidor(
    body: FondoRepartidorCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        punto_id = exigir_punto_propio(current_user)
        caja = _get_caja_abierta(session, punto_id)
        fondo = FondoRepartidor(
            caja_id=caja.id,
            repartidor_id=body.repartidor_id,
            monto_entregado=body.monto_entregado,
            estado="entregado",
        )
        session.add(fondo)
        session.flush()

        registrar_auditoria(
            session,
            accion="ENTREGAR_FONDO_REPARTIDOR",
            entidad="fondo_repartidor",
            entidad_id=fondo.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={"repartidor_id": body.repartidor_id, "monto_entregado": float(body.monto_entregado)},
        )
        session.commit()
        return _fondo_dict(fondo)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/fondos-repartidor")
def listar_fondos_repartidor(current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA))):
    session = Session()
    try:
        caja = _caja_en_curso(session, exigir_punto_propio(current_user))
        if not caja:
            return []
        fondos = session.execute(
            select(FondoRepartidor)
            .where(FondoRepartidor.caja_id == caja.id)
            .order_by(FondoRepartidor.entregado_at.desc())
        ).scalars().all()
        return [_fondo_dict(f) for f in fondos]
    finally:
        session.close()


@router.post("/fondos-repartidor/{fondo_id}/liquidar")
def liquidar_fondo_repartidor(
    fondo_id: int,
    body: FondoRepartidorLiquidarRequest,
    current_user: TokenData = Depends(requiere_rol("repartidor", *_ROLES_TIENDA)),
):
    session = Session()
    try:
        fondo = session.get(FondoRepartidor, fondo_id)
        if not fondo:
            raise HTTPException(status_code=404, detail="Fondo no encontrado")
        caja = session.get(CajaDiaria, fondo.caja_id)
        exigir_acceso_a_punto(current_user, caja.punto_id if caja else None)
        if current_user.rol == "repartidor" and fondo.repartidor_id != current_user.user_id:
            raise HTTPException(status_code=403, detail="Solo puede liquidar su propio fondo")
        if fondo.estado == "liquidado":
            raise HTTPException(status_code=400, detail="Este fondo ya fue liquidado")

        fondo.monto_liquidado = body.monto_liquidado
        fondo.diferencia = body.monto_liquidado - fondo.monto_entregado
        fondo.estado = "liquidado"
        fondo.liquidado_at = datetime.utcnow()

        registrar_auditoria(
            session,
            accion="LIQUIDAR_FONDO_REPARTIDOR",
            entidad="fondo_repartidor",
            entidad_id=fondo.id,
            usuario_id=current_user.user_id,
            detalle={
                "monto_entregado": float(fondo.monto_entregado),
                "monto_liquidado": float(body.monto_liquidado),
                "diferencia": float(fondo.diferencia),
            },
        )
        session.commit()
        return _fondo_dict(fondo)
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Transacciones de pedidos (compras a proveedor / envíos con central)
# ---------------------------------------------------------------------------


@router.post("/pedidos")
def crear_transaccion_pedido(
    body: TransaccionPedidoCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        pedido = TransaccionPedido(
            punto_id=exigir_punto_propio(current_user),
            tipo=body.tipo,
            items_json=[item.model_dump() for item in body.items],
            estado="pendiente",
            creado_por=current_user.user_id,
        )
        session.add(pedido)
        session.commit()
        return {
            "id": pedido.id,
            "punto_id": pedido.punto_id,
            "tipo": pedido.tipo,
            "items_json": pedido.items_json,
            "estado": pedido.estado,
            "creado_por": pedido.creado_por,
            "created_at": str(pedido.created_at),
        }
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.put("/pedidos/{pedido_id}/completar")
def completar_transaccion_pedido(
    pedido_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    session = Session()
    try:
        pedido = session.get(TransaccionPedido, pedido_id)
        if not pedido:
            raise HTTPException(status_code=404, detail="Pedido no encontrado")
        exigir_acceso_a_punto(current_user, pedido.punto_id)
        pedido.estado = "completada"
        pedido.completado_por = current_user.user_id
        pedido.completado_at = datetime.utcnow()
        session.commit()
        return {"id": pedido.id, "estado": pedido.estado}
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Reporte de cierre
# ---------------------------------------------------------------------------


_ACCIONES_CANCELACION = ("ORDEN_CANCELADA", "ORDEN_CANCELADA_DESDE_COCINA")


def _caja_cerrada_accesible(session, caja_id: int, current_user: TokenData):
    """Caja cerrada de la empresa del usuario y de una tienda que puede ver.
    404 si no existe o es de otra empresa, 403 si es de otra tienda (rol de
    tienda), 409 si sigue abierta."""
    caja = session.get(CajaDiaria, caja_id)
    if caja is None:
        raise HTTPException(status_code=404, detail="Caja no encontrada")
    exigir_acceso_a_punto(current_user, caja.punto_id)
    punto = session.get(PuntoVenta, caja.punto_id)
    if punto is None or punto.empresa_id != current_user.empresa_id:
        raise HTTPException(status_code=404, detail="Caja no encontrada")
    if caja.estado != "cerrada":
        raise HTTPException(status_code=409, detail="La caja sigue abierta: el reporte se genera al cerrarla")
    return caja, punto


def _movimientos_inventario_caja(session, caja: CajaDiaria) -> tuple[dict, dict, dict]:
    """Ingreso, consumo y desperdicio por item mientras la caja estuvo abierta
    (de la apertura al cierre). Ingreso y consumo, de las mismas fuentes que
    Stock en Vivo (router_stock): ingreso = cantidad recibida de los pedidos
    de reabastecimiento entregados; consumo = componentes por receta de las
    ventas (transaccion_componentes). Desperdicio = lo registrado en
    Desperdicios con item de inventario. Se cuenta por la ventana de la caja y no
    por el día, para que una caja cerrada otro día lo cuente todo; lo de antes
    de la apertura ya está en el conteo de apertura. Las órdenes canceladas
    no cuentan, como en las ventas del reporte (su receta sigue en
    transaccion_componentes: cancelar no la toca)."""
    desde = caja.created_at or _day_bounds(caja.fecha)[0]
    hasta = caja.cerrada_at
    ingreso = dict(session.execute(
        select(PedidoReabastecimientoItem.item_inventario_id, func.sum(PedidoReabastecimientoItem.cantidad_recibida))
        .join(PedidoReabastecimiento, PedidoReabastecimiento.id == PedidoReabastecimientoItem.pedido_id)
        .where(
            PedidoReabastecimiento.punto_id == caja.punto_id,
            PedidoReabastecimiento.estado == "entregado",
            PedidoReabastecimientoItem.cantidad_recibida.isnot(None),
            PedidoReabastecimiento.confirmado_at >= desde,
            PedidoReabastecimiento.confirmado_at <= hasta,
        )
        .group_by(PedidoReabastecimientoItem.item_inventario_id)
    ).all())
    consumo = dict(session.execute(
        select(TransaccionComponente.item_inventario_id, func.sum(TransaccionComponente.cantidad))
        .join(TransaccionVenta, TransaccionVenta.id == TransaccionComponente.transaccion_id)
        .outerjoin(Orden, Orden.id == TransaccionVenta.orden_id)
        .where(
            TransaccionVenta.punto_id == caja.punto_id,
            TransaccionComponente.created_at >= desde,
            TransaccionComponente.created_at <= hasta,
            or_(Orden.id.is_(None), Orden.estado != OrdenEstado.CANCELADO),
        )
        .group_by(TransaccionComponente.item_inventario_id)
    ).all())
    desperdicio = dict(session.execute(
        select(Desperdicio.item_inventario_id, func.sum(Desperdicio.cantidad))
        .where(
            Desperdicio.punto_id == caja.punto_id,
            Desperdicio.item_inventario_id.isnot(None),
            Desperdicio.created_at >= desde,
            Desperdicio.created_at <= hasta,
        )
        .group_by(Desperdicio.item_inventario_id)
    ).all())
    return ingreso, consumo, desperdicio


def _fila_inventario(item: ItemInventario, cantidades: dict, ingreso: dict, consumo: dict,
                     desperdicio: dict) -> dict:
    """Inv. teórico = apertura + ingreso − consumo − desperdicio; diferencia =
    teórico − cierre (positiva: falta; negativa: sobra). El desperdicio se
    resta una sola vez: el consumo es el de la receta de las ventas, no
    apertura − cierre. Sin apertura no hay teórico, y sin cierre no hay
    diferencia: quedan nulos y la fila se sigue mostrando."""
    apertura = cantidades.get("apertura")
    cierre = cantidades.get("cierre")
    entra = Decimal(str(ingreso.get(item.id) or 0))
    sale = Decimal(str(consumo.get(item.id) or 0))
    merma = Decimal(str(desperdicio.get(item.id) or 0))
    teorico = Decimal(str(apertura)) + entra - sale - merma if apertura is not None else None
    diferencia = teorico - Decimal(str(cierre)) if teorico is not None and cierre is not None else None
    return {
        "item_id": item.id,
        "nombre": item.nombre,
        "tipo": item.tipo,
        "unidad": item.unidad,
        "apertura": apertura,
        "ingreso": _q2(entra),
        "consumo": _q2(sale),
        "desperdicio": _q2(merma),
        "inv_teorico": _q2(teorico) if teorico is not None else None,
        "cierre": cierre,
        "diferencia": _q2(diferencia) if diferencia is not None else None,
    }


def _armar_reporte(session, caja: CajaDiaria, punto: PuntoVenta) -> dict:
    """Reporte completo de una caja cerrada (ver reporte_de_cierre). Lo usan
    la pantalla y la exportación a Excel."""
    detalle = caja.cierre_detalle
    reconstruido = detalle is None
    if reconstruido:
        detalle = _desglose_cierre(session, caja)

    arqueo = session.execute(
        select(ArqueoCaja).where(ArqueoCaja.caja_id == caja.id)
        .order_by(ArqueoCaja.tipo, ArqueoCaja.denominacion.desc())
    ).scalars().all()
    arqueo_lineas = [
        {
            "tipo": a.tipo,
            "denominacion": _q2(a.denominacion),
            "cantidad": a.cantidad,
            "subtotal": _q2(Decimal(str(a.denominacion)) * a.cantidad),
        }
        for a in arqueo
    ]

    # Ventas de la caja: órdenes creadas desde el cierre de la caja
    # anterior hasta este cierre, con cualquier método de pago. Solo el
    # efectivo entra al cuadre (por sus entregas).
    desde, hasta = _periodo_ventas_cierre(session, caja)
    ordenes_dia = session.execute(
        select(Orden).where(
            Orden.punto_id == caja.punto_id,
            Orden.created_at >= desde,
            Orden.created_at <= hasta,
            # Una orden en espera sin cobrar aún no es venta (el cierre no
            # pasa con alguna, pero el reporte no depende de eso).
            Orden.estado != OrdenEstado.CANCELADO,
            Orden.estado_cobro != ESTADO_COBRO_EN_ESPERA,
        ).order_by(Orden.created_at, Orden.id)
    ).scalars().all()
    por_metodo: dict = {}
    otros_metodos = []
    for o in ordenes_dia:
        metodo = o.metodo_pago.value if o.metodo_pago else "sin_metodo"
        m = por_metodo.setdefault(metodo, {"metodo": metodo, "ordenes": 0, "total": Decimal("0")})
        m["ordenes"] += 1
        m["total"] += Decimal(str(o.total))
        if metodo != "efectivo":
            otros_metodos.append({
                "orden_id": o.id, "numero_orden": o.numero_orden, "cliente_nombre": o.cliente_nombre,
                "metodo": metodo, "total": _q2(o.total), "estado_cobro": o.estado_cobro,
                "created_at": o.created_at.isoformat() if o.created_at else None,
            })

    # Inventario de apertura y de cierre de esta caja.
    inventarios = {
        inv.momento: inv
        for inv in session.execute(
            select(InventarioDiario).where(InventarioDiario.caja_id == caja.id)
        ).scalars()
    }
    cantidades = {}
    for momento, inv in inventarios.items():
        for d in session.execute(
            select(InventarioDetalle).where(InventarioDetalle.inventario_id == inv.id)
        ).scalars():
            cantidades.setdefault(d.item_id, {})[momento] = _q2(d.cantidad)
    # Mismo orden que el conteo diario: una sola lista por orden_conteo
    # (migración 022), no agrupada por tipo.
    items = session.execute(
        select(ItemInventario).where(ItemInventario.id.in_(list(cantidades)))
        .order_by(ItemInventario.orden_conteo, ItemInventario.id)
    ).scalars().all() if cantidades else []
    ingreso, consumo, desperdicio = _movimientos_inventario_caja(session, caja) if items else ({}, {}, {})

    cancelaciones = session.execute(
        select(AuditLog).where(
            AuditLog.punto_id == caja.punto_id,
            AuditLog.accion.in_(_ACCIONES_CANCELACION),
            AuditLog.created_at >= caja.created_at,
            AuditLog.created_at <= caja.cerrada_at,
        ).order_by(AuditLog.created_at)
    ).scalars().all()

    nombres = _nombres_usuarios(
        session,
        [caja.abierta_por, caja.cerrada_por, caja.revisada_por]
        + [inv.registrado_por for inv in inventarios.values()]
        + [a.usuario_id for a in cancelaciones],
    )

    def inventario_dict(momento):
        inv = inventarios.get(momento)
        if inv is None:
            return None
        return {
            "completado": bool(inv.completado),
            "registrado_por": nombres.get(inv.registrado_por),
            "created_at": inv.created_at.isoformat() if inv.created_at else None,
        }

    return {
        "caja": {
            **_caja_dict(caja),
            "punto_nombre": punto.nombre,
            "abierta_por_nombre": nombres.get(caja.abierta_por),
            "cerrada_por_nombre": nombres.get(caja.cerrada_por),
            "revisada_por_nombre": nombres.get(caja.revisada_por),
        },
        "reconstruido": reconstruido,
        "cuadre": detalle,
        "arqueo": {
            "lineas": arqueo_lineas,
            "total": _q2(sum((Decimal(str(x["subtotal"])) for x in arqueo_lineas), Decimal("0"))),
        } if arqueo_lineas else None,
        "ventas": {
            "desde": desde.isoformat(),
            "hasta": hasta.isoformat(),
            "por_metodo": [
                {"metodo": m["metodo"], "ordenes": m["ordenes"], "total": _q2(m["total"])}
                for m in sorted(por_metodo.values(), key=lambda m: m["metodo"])
            ],
            "total": _q2(sum((m["total"] for m in por_metodo.values()), Decimal("0"))),
            "otros_metodos": otros_metodos,
            "por_producto": _ventas_por_producto(session, ordenes_dia),
        },
        "inventario": {
            "apertura": inventario_dict("apertura"),
            "cierre": inventario_dict("cierre"),
            "items": [_fila_inventario(i, cantidades[i.id], ingreso, consumo, desperdicio) for i in items],
        },
        "cancelaciones": [
            {
                "orden_id": int(a.entidad_id) if a.entidad_id and a.entidad_id.isdigit() else None,
                "numero_orden": (a.detalle or {}).get("numero_orden"),
                "motivo": (a.detalle or {}).get("motivo"),
                "origen": "cocina" if a.accion == "ORDEN_CANCELADA_DESDE_COCINA" else "ordenes",
                "cancelada_por": nombres.get(a.usuario_id),
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in cancelaciones
        ],
    }


@router.get("/caja/cierres/{caja_id}/reporte")
def reporte_de_cierre(
    caja_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    """Reporte completo de un cierre (migración 020): cuadre paso a paso,
    arqueo, ventas que forman el efectivo, gastos, fondos de repartidor,
    ventas de la caja por método y por producto del menú, inventario de
    apertura y cierre, cancelaciones y revisión de gerencia.

    Responsable: solo su tienda. Gerente general y admin: cualquier tienda
    de su empresa. Solo cajas cerradas (409 con la caja abierta). Las cajas
    cerradas antes de la 020 no tienen foto fija: se reconstruye con los
    datos actuales y se marca reconstruido = true."""
    session = Session()
    try:
        caja, punto = _caja_cerrada_accesible(session, caja_id, current_user)
        return _armar_reporte(session, caja, punto)
    finally:
        session.close()


_MIME_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_MAX_DIAS_HISTORIAL = 366


def _excel(contenido: bytes, nombre: str) -> Response:
    return Response(
        content=contenido,
        media_type=_MIME_XLSX,
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


def _historial_cierres(session, current_user, punto_id, desde, hasta, revision):
    """Cajas cerradas de la empresa en el rango de fechas de caja. Rol de
    tienda: solo la suya. revision: todas, pendientes o revisadas."""
    efectivo = _resolve_punto_id(current_user, punto_id, permitir_todas=True)
    hasta = hasta or hoy_local()
    desde = desde or (hasta - timedelta(days=30))
    if desde > hasta:
        raise HTTPException(status_code=422, detail="La fecha inicial es posterior a la final")
    if (hasta - desde).days > _MAX_DIAS_HISTORIAL:
        raise HTTPException(status_code=422, detail=f"El rango máximo es de {_MAX_DIAS_HISTORIAL} días")

    q = (
        select(CajaDiaria, PuntoVenta)
        .join(PuntoVenta, PuntoVenta.id == CajaDiaria.punto_id)
        .where(
            PuntoVenta.empresa_id == current_user.empresa_id,
            CajaDiaria.estado == "cerrada",
            CajaDiaria.fecha >= desde,
            CajaDiaria.fecha <= hasta,
        )
        .order_by(CajaDiaria.fecha.desc(), PuntoVenta.nombre, CajaDiaria.id.desc())
    )
    if efectivo is not None:
        q = q.where(CajaDiaria.punto_id == efectivo)
    if revision == "pendientes":
        q = q.where(CajaDiaria.revisada_at.is_(None))
    elif revision == "revisadas":
        q = q.where(CajaDiaria.revisada_at.is_not(None))
    filas = session.execute(q).all()

    ids = [c.id for c, _ in filas]
    con_arqueo = set(session.execute(
        select(ArqueoCaja.caja_id).where(ArqueoCaja.caja_id.in_(ids)).distinct()
    ).scalars()) if ids else set()
    nombres = _nombres_usuarios(session, [u for c, _ in filas for u in (c.cerrada_por, c.revisada_por)])

    cierres = []
    for c, p in filas:
        descuadre = Decimal(str(c.descuadre)) if c.descuadre is not None else None
        cierres.append({
            "id": c.id,
            "punto_id": c.punto_id,
            "punto_nombre": p.nombre,
            "fecha": str(c.fecha),
            "abierta_at": c.created_at.isoformat() if c.created_at else None,
            "cerrada_at": c.cerrada_at.isoformat() if c.cerrada_at else None,
            "cerrada_por_nombre": nombres.get(c.cerrada_por),
            "fondo_inicial": _q2(c.fondo_inicial),
            "efectivo_esperado": _q2(c.efectivo_esperado) if c.efectivo_esperado is not None else None,
            "efectivo_contado": _q2(c.efectivo_contado) if c.efectivo_contado is not None else None,
            "descuadre": _q2(descuadre) if descuadre is not None else None,
            "fuera_de_margen": descuadre is not None and abs(descuadre) > _UMBRAL_DESCUADRE,
            "con_arqueo": c.id in con_arqueo,
            "observacion_cierre": c.observacion_cierre,
            "revisada": c.revisada_at is not None,
            "revisada_por_nombre": nombres.get(c.revisada_por),
            "revisada_at": c.revisada_at.isoformat() if c.revisada_at else None,
            "observacion_gerente": c.observacion_gerente,
        })

    def suma(clave):
        return _q2(sum((Decimal(str(x[clave])) for x in cierres if x[clave] is not None), Decimal("0")))

    resumen = {
        "cierres": len(cierres),
        "total_esperado": suma("efectivo_esperado"),
        "total_contado": suma("efectivo_contado"),
        "total_descuadre": suma("descuadre"),
        "fuera_de_margen": sum(1 for x in cierres if x["fuera_de_margen"]),
        "sin_revisar": sum(1 for x in cierres if not x["revisada"]),
    }
    tienda = session.get(PuntoVenta, efectivo).nombre if efectivo is not None else "Todas las tiendas"
    filtros = {"punto_id": efectivo, "tienda": tienda, "desde": str(desde), "hasta": str(hasta),
               "revision": revision}
    return cierres, resumen, filtros


_REVISION = Query(default="todas", pattern="^(todas|pendientes|revisadas)$")


@router.get("/caja/cierres")
def historial_de_cierres(
    punto_id: Optional[int] = Query(default=None),
    desde: Optional[date] = Query(default=None),
    hasta: Optional[date] = Query(default=None),
    revision: str = _REVISION,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    """Historial de cierres por fecha de caja (por defecto, los últimos 30
    días; máximo 366). Responsable: su tienda. Gerente general y admin: todas
    las tiendas o la que elijan. Con resumen de totales y cierres sin revisar."""
    session = Session()
    try:
        cierres, resumen, filtros = _historial_cierres(session, current_user, punto_id, desde, hasta, revision)
        return {"filtros": filtros, "resumen": resumen, "cierres": cierres}
    finally:
        session.close()


@router.get("/caja/cierres/excel")
def historial_de_cierres_excel(
    punto_id: Optional[int] = Query(default=None),
    desde: Optional[date] = Query(default=None),
    hasta: Optional[date] = Query(default=None),
    revision: str = _REVISION,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    """El historial de cierres con los mismos filtros, en Excel."""
    session = Session()
    try:
        cierres, resumen, f = _historial_cierres(session, current_user, punto_id, desde, hasta, revision)
        texto = f"{f['tienda']} · cajas del {f['desde']} al {f['hasta']}"
        if revision != "todas":
            texto += f" · {revision}"
        return _excel(libro_historial(cierres, resumen, texto), f"cierres_{f['desde']}_{f['hasta']}.xlsx")
    finally:
        session.close()


@router.get("/caja/cierres/{caja_id}/reporte/excel")
def reporte_de_cierre_excel(
    caja_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    """El reporte de un cierre en Excel, una hoja por sección. Mismos
    permisos que el reporte."""
    session = Session()
    try:
        caja, punto = _caja_cerrada_accesible(session, caja_id, current_user)
        rep = _armar_reporte(session, caja, punto)
        return _excel(libro_reporte_cierre(rep), f"cierre_{caja.punto_id}_{caja.fecha}_{caja.id}.xlsx")
    finally:
        session.close()


@router.put("/caja/cierres/{caja_id}/revision")
def revisar_cierre(
    caja_id: int,
    body: RevisionCierreRequest,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_GERENCIA)),
):
    """Gerente general o admin marca un cierre como revisado, con una nota
    opcional (migración 021). Se puede volver a guardar para cambiar la nota:
    queda quién y cuándo revisó por última vez, y cada cambio en auditoría
    con antes y después."""
    session = Session()
    try:
        caja, _ = _caja_cerrada_accesible(session, caja_id, current_user)
        antes = {
            "revisada_por": caja.revisada_por,
            "revisada_at": caja.revisada_at.isoformat() if caja.revisada_at else None,
            "observacion": caja.observacion_gerente,
        }
        caja.revisada_por = current_user.user_id
        caja.revisada_at = datetime.utcnow()
        caja.observacion_gerente = body.observacion
        registrar_auditoria(
            session,
            accion="CIERRE_REVISADO",
            entidad="caja_diaria",
            entidad_id=caja.id,
            usuario_id=current_user.user_id,
            punto_id=caja.punto_id,
            detalle={"antes": antes, "despues": {"observacion": body.observacion}},
        )
        session.commit()
        nombres = _nombres_usuarios(session, [caja.revisada_por])
        return {
            **_caja_dict(caja),
            "revisada_por_nombre": nombres.get(caja.revisada_por),
        }
    finally:
        session.close()


@router.get("/caja/reporte-cierre")
def reporte_cierre(
    fecha: date = Query(...),
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_TIENDA)),
):
    effective_punto_id = _resolve_punto_id(current_user, punto_id)

    session = Session()
    try:
        caja = session.execute(
            select(CajaDiaria).where(
                CajaDiaria.punto_id == effective_punto_id,
                CajaDiaria.fecha == fecha,
            )
        ).scalars().first()
        if not caja:
            raise HTTPException(status_code=404, detail="No hay caja registrada para esa fecha")

        gastos = session.execute(
            select(Gasto).where(Gasto.caja_id == caja.id)
        ).scalars().all()
        day_start, day_end = _day_bounds(fecha)
        desperdicios = session.execute(
            select(Desperdicio).where(
                Desperdicio.punto_id == effective_punto_id,
                Desperdicio.created_at >= day_start,
                Desperdicio.created_at < day_end,
            )
        ).scalars().all()
        fondos = session.execute(
            select(FondoRepartidor).where(FondoRepartidor.caja_id == caja.id)
        ).scalars().all()
        consumo = _calcular_consumo(session, effective_punto_id, fecha)

        total_ventas = session.execute(
            select(func.coalesce(func.sum(TransaccionVenta.precio_venta), 0)).where(
                TransaccionVenta.punto_id == effective_punto_id,
                TransaccionVenta.created_at >= day_start,
                TransaccionVenta.created_at < day_end,
                TransaccionVenta.estado == "completada",
            )
        ).scalar_one()
        total_gastos = sum(float(g.monto) for g in gastos)
        total_desperdicios = sum(float(d.costo_estimado) for d in desperdicios if d.costo_estimado is not None)
        total_fondos = sum(float(f.monto_entregado) for f in fondos)
        total_margen_bruto = float(total_ventas) - total_gastos - total_desperdicios

        return {
            "caja": _caja_dict(caja),
            "gastos": [_gasto_dict(g) for g in gastos],
            "desperdicios": [_desperdicio_dict(d) for d in desperdicios],
            "fondos_repartidor": [_fondo_dict(f) for f in fondos],
            "consumo": consumo,
            "resumen": {
                "total_ventas": round(float(total_ventas), 2),
                "total_gastos": round(total_gastos, 2),
                "total_desperdicios": round(total_desperdicios, 2),
                "total_fondos": round(total_fondos, 2),
                "total_margen_bruto": round(total_margen_bruto, 2),
                "total_merma": round(sum(c["diferencia"] for c in consumo), 2),
            },
        }
    except HTTPException:
        raise
    finally:
        session.close()
