"""Ingresos de inventario por tienda (migración 024; pedido de Jorge,
2026-12-17).

La tienda registra lo que recibe: el origen (el centro de distribución, otra
tienda u otro, con detalle) y la cantidad de cada item que se cuenta en
apertura y cierre. Se guarda como un pedido de reabastecimiento de tipo
'ingreso' ya recibido, en la caja abierta, así que suma en la columna
Ingreso de Stock en Vivo y del reporte de cierre sin otro cambio
(domain/inventario_caja.py).

Reglas, como Gastos: se registra con la caja abierta (lo que llegó antes de
abrir ya está en el conteo de apertura) y se anula, con motivo, solo
mientras esa caja siga abierta; no se edita. Registran el responsable de la
tienda y gerencia con tienda; todo queda en auditoría.
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from foodops.api.router_caja import Session, _caja_en_curso, _nombres_usuarios, _resolve_punto_id
from foodops.core.audit import registrar_auditoria
from foodops.core.auth import TokenData, exigir_acceso_a_punto, exigir_punto_propio, requiere_rol
from foodops.db.models import PuntoVenta
from foodops.db.models_caja import CajaDiaria, ItemInventario
from foodops.db.models_stock import (
    ESTADO_ANULADO,
    ESTADO_RECIBIDO,
    ORIGEN_BODEGA,
    ORIGEN_TIENDA,
    TIPO_INGRESO,
    Bodega,
    PedidoReabastecimiento,
    PedidoReabastecimientoItem,
)
from foodops.domain.schemas_stock import AnularIngresoRequest, IngresoCreate

router = APIRouter(prefix="/api", tags=["ingresos"])

# Mismos roles que Gastos y Desperdicios (ROLES_CAJA en el frontend).
ROLES_INGRESOS = ("resp_tienda", "gerente_general", "admin")


def _items_contables(session) -> list:
    """Los items que se reciben: activos y contados en apertura y cierre."""
    return session.execute(
        select(ItemInventario)
        .where(
            ItemInventario.activo.is_(True),
            ItemInventario.contar_apertura.is_(True),
            ItemInventario.contar_cierre.is_(True),
        )
        .order_by(ItemInventario.orden_conteo, ItemInventario.id)
    ).scalars().all()


def _origen_nombre(p: PedidoReabastecimiento, bodegas: dict, tiendas: dict) -> str:
    if p.origen_tipo == ORIGEN_BODEGA:
        return bodegas.get(p.origen_bodega_id, "Bodega")
    if p.origen_tipo == ORIGEN_TIENDA:
        return tiendas.get(p.origen_punto_id, "Otra tienda")
    return p.origen_detalle or "Otro"


def _ingresos_dict(session, pedidos: list) -> list:
    if not pedidos:
        return []
    ids = [p.id for p in pedidos]
    lineas = session.execute(
        select(PedidoReabastecimientoItem, ItemInventario)
        .join(ItemInventario, ItemInventario.id == PedidoReabastecimientoItem.item_inventario_id)
        .where(PedidoReabastecimientoItem.pedido_id.in_(ids))
        .order_by(ItemInventario.orden_conteo, ItemInventario.id)
    ).all()
    por_pedido: dict = {}
    for linea, item in lineas:
        por_pedido.setdefault(linea.pedido_id, []).append(
            {
                "item_id": item.id,
                "nombre": item.nombre,
                "unidad": item.unidad,
                "cantidad": float(linea.cantidad_recibida if linea.cantidad_recibida is not None
                                  else linea.cantidad_solicitada),
            }
        )
    bodegas = {b.id: b.nombre for b in session.execute(select(Bodega)).scalars()}
    tiendas = {t.id: t.nombre for t in session.execute(select(PuntoVenta)).scalars()}
    nombres = _nombres_usuarios(session, [p.creado_por for p in pedidos] + [p.anulado_por for p in pedidos])
    return [
        {
            "id": p.id,
            "punto_id": p.punto_id,
            "caja_id": p.caja_id,
            "origen_tipo": p.origen_tipo,
            "origen_bodega_id": p.origen_bodega_id,
            "origen_punto_id": p.origen_punto_id,
            "origen_nombre": _origen_nombre(p, bodegas, tiendas),
            "observacion": p.observacion,
            "registrado_por": nombres.get(p.creado_por),
            "registrado_at": (p.confirmado_at or p.created_at).isoformat() if (p.confirmado_at or p.created_at) else None,
            "anulado": p.estado == ESTADO_ANULADO,
            "anulado_por": nombres.get(p.anulado_por),
            "anulado_at": p.anulado_at.isoformat() if p.anulado_at else None,
            "motivo_anulacion": p.motivo_anulacion,
            "items": por_pedido.get(p.id, []),
        }
        for p in pedidos
    ]


def _pedidos_por_recibir(session, punto_id: int) -> list:
    """Pedidos de reabastecimiento de la tienda ya confirmados (los de
    Abastecimiento nacen confirmados) que todavía no recibe. Si lo que llegó
    es de uno de ellos, se recibe en Pedidos de reabastecimiento: anotarlo
    también como ingreso lo sumaría dos veces."""
    pedidos = session.execute(
        select(PedidoReabastecimiento)
        .where(
            PedidoReabastecimiento.punto_id == punto_id,
            PedidoReabastecimiento.tipo != TIPO_INGRESO,
            PedidoReabastecimiento.estado == "confirmado",
        )
        .order_by(PedidoReabastecimiento.created_at, PedidoReabastecimiento.id)
    ).scalars().all()
    if not pedidos:
        return []
    lineas = session.execute(
        select(PedidoReabastecimientoItem, ItemInventario)
        .join(ItemInventario, ItemInventario.id == PedidoReabastecimientoItem.item_inventario_id)
        .where(PedidoReabastecimientoItem.pedido_id.in_([p.id for p in pedidos]))
        .order_by(ItemInventario.orden_conteo, ItemInventario.id)
    ).all()
    por_pedido: dict = {}
    for linea, item in lineas:
        por_pedido.setdefault(linea.pedido_id, []).append(
            {"item_id": item.id, "nombre": item.nombre, "unidad": item.unidad,
             "cantidad": float(linea.cantidad_solicitada)}
        )
    return [
        {
            "id": p.id,
            "responsable_tipo": p.responsable_tipo,
            "fecha_envio": str(p.fecha_envio) if p.fecha_envio else None,
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "items": por_pedido.get(p.id, []),
        }
        for p in pedidos
    ]


@router.get("/ingresos/opciones")
def opciones_ingreso(
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*ROLES_INGRESOS)),
):
    """Lo que se puede elegir al registrar un ingreso: los items contables y
    los orígenes (bodegas activas y las demás tiendas activas)."""
    pid = _resolve_punto_id(current_user, punto_id)
    if pid is None:
        raise HTTPException(status_code=400, detail="Elige una tienda")
    session = Session()
    try:
        punto = session.get(PuntoVenta, pid)
        empresa_id = punto.empresa_id if punto else None
        return {
            "items": [
                {"id": i.id, "nombre": i.nombre, "unidad": i.unidad, "tipo": i.tipo}
                for i in _items_contables(session)
            ],
            "bodegas": [
                {"id": b.id, "nombre": b.nombre}
                for b in session.execute(
                    select(Bodega).where(Bodega.activo.is_(True)).order_by(Bodega.id)).scalars()
            ],
            "tiendas": [
                {"id": t.id, "nombre": t.nombre}
                for t in session.execute(
                    select(PuntoVenta).where(
                        PuntoVenta.activo.is_(True), PuntoVenta.id != pid, PuntoVenta.empresa_id == empresa_id)
                    .order_by(PuntoVenta.id)).scalars()
            ],
        }
    finally:
        session.close()


@router.get("/ingresos/en-curso")
def ingresos_caja_en_curso(
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*ROLES_INGRESOS)),
):
    """Ingresos de la caja en curso de la tienda (la abierta, aunque sea de
    ayer, o la de hoy ya cerrada). puede_registrar y puede_anular: solo con la
    caja abierta. pedidos_por_recibir: para el aviso de no registrar dos veces
    lo que llega en un pedido."""
    pid = _resolve_punto_id(current_user, punto_id)
    if pid is None:
        raise HTTPException(status_code=400, detail="Elige una tienda")
    session = Session()
    try:
        caja = _caja_en_curso(session, pid)
        por_recibir = _pedidos_por_recibir(session, pid)
        if caja is None:
            return {"caja": None, "ingresos": [], "puede_registrar": False, "pedidos_por_recibir": por_recibir}
        pedidos = session.execute(
            select(PedidoReabastecimiento)
            .where(PedidoReabastecimiento.caja_id == caja.id, PedidoReabastecimiento.tipo == TIPO_INGRESO)
            .order_by(PedidoReabastecimiento.created_at.desc(), PedidoReabastecimiento.id.desc())
        ).scalars().all()
        return {
            "caja": {"id": caja.id, "fecha": str(caja.fecha), "estado": caja.estado},
            "ingresos": _ingresos_dict(session, pedidos),
            "puede_registrar": caja.estado == "abierta",
            "pedidos_por_recibir": por_recibir,
        }
    finally:
        session.close()


@router.post("/ingresos", status_code=201)
def registrar_ingreso(
    body: IngresoCreate,
    current_user: TokenData = Depends(requiere_rol(*ROLES_INGRESOS)),
):
    punto_id = exigir_punto_propio(current_user)
    session = Session()
    try:
        caja = _caja_en_curso(session, punto_id)
        caja = session.get(CajaDiaria, caja.id, with_for_update=True) if caja is not None else None
        if caja is None or caja.estado != "abierta":
            raise HTTPException(
                status_code=409,
                detail="Abre la caja para registrar ingresos: lo que llegó antes de abrir se cuenta en el "
                       "inventario de apertura",
            )

        if body.origen_tipo == ORIGEN_BODEGA:
            bodega = session.get(Bodega, body.origen_bodega_id)
            if bodega is None or not bodega.activo:
                raise HTTPException(status_code=422, detail="Bodega no encontrada")
        elif body.origen_tipo == ORIGEN_TIENDA:
            origen = session.get(PuntoVenta, body.origen_punto_id)
            propia = session.get(PuntoVenta, punto_id)
            if origen is None or not origen.activo or origen.empresa_id != propia.empresa_id:
                raise HTTPException(status_code=422, detail="Tienda de origen no encontrada")
            if origen.id == punto_id:
                raise HTTPException(status_code=422, detail="El ingreso no puede venir de la misma tienda")

        contables = {i.id: i for i in _items_contables(session)}
        fuera = [i.item_id for i in body.items if i.item_id not in contables]
        if fuera:
            nombres = {
                i.id: i.nombre
                for i in session.execute(select(ItemInventario).where(ItemInventario.id.in_(fuera))).scalars()
            }
            lista = ", ".join(nombres.get(i, f"#{i}") for i in fuera)
            raise HTTPException(
                status_code=422,
                detail=f"Solo se registran items activos que se cuentan en apertura y cierre: {lista}",
            )

        ahora = datetime.utcnow()
        pedido = PedidoReabastecimiento(
            punto_id=punto_id,
            tipo=TIPO_INGRESO,
            estado=ESTADO_RECIBIDO,
            creado_por=current_user.user_id,
            confirmado_por=current_user.user_id,
            created_at=ahora,
            confirmado_at=ahora,
            origen_tipo=body.origen_tipo,
            origen_bodega_id=body.origen_bodega_id,
            origen_punto_id=body.origen_punto_id,
            origen_detalle=body.origen_detalle,
            caja_id=caja.id,
            observacion=body.observacion,
        )
        session.add(pedido)
        session.flush()
        for linea in body.items:
            session.add(
                PedidoReabastecimientoItem(
                    pedido_id=pedido.id,
                    item_inventario_id=linea.item_id,
                    cantidad_solicitada=linea.cantidad,
                    cantidad_recibida=linea.cantidad,
                )
            )
        session.flush()
        (dato,) = _ingresos_dict(session, [pedido])
        registrar_auditoria(
            session,
            accion="REGISTRAR_INGRESO",
            entidad="ingreso_inventario",
            entidad_id=pedido.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={
                "caja_id": caja.id,
                "origen_tipo": body.origen_tipo,
                "origen": dato["origen_nombre"],
                "items": [{"item_id": i["item_id"], "nombre": i["nombre"], "cantidad": i["cantidad"]}
                          for i in dato["items"]],
            },
        )
        session.commit()
        return dato
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/ingresos/{ingreso_id}/anular")
def anular_ingreso(
    ingreso_id: int,
    body: AnularIngresoRequest,
    current_user: TokenData = Depends(requiere_rol(*ROLES_INGRESOS)),
):
    """Anula un ingreso registrado por error, con motivo, solo mientras su
    caja siga abierta (409 si ya se cerró). Queda en la lista como anulado y
    deja de sumar; no se edita: se anula y se registra de nuevo."""
    session = Session()
    try:
        pedido = session.get(PedidoReabastecimiento, ingreso_id, with_for_update=True)
        if pedido is None or pedido.tipo != TIPO_INGRESO:
            raise HTTPException(status_code=404, detail="Ingreso no encontrado")
        exigir_acceso_a_punto(current_user, pedido.punto_id)
        if pedido.estado == ESTADO_ANULADO:
            raise HTTPException(status_code=409, detail="Este ingreso ya está anulado")
        caja = session.get(CajaDiaria, pedido.caja_id, with_for_update=True) if pedido.caja_id else None
        if caja is None or caja.estado != "abierta":
            raise HTTPException(
                status_code=409, detail="La caja de este ingreso ya está cerrada: no se puede anular")
        (antes,) = _ingresos_dict(session, [pedido])
        pedido.estado = ESTADO_ANULADO
        pedido.anulado_por = current_user.user_id
        pedido.anulado_at = datetime.utcnow()
        pedido.motivo_anulacion = body.motivo
        registrar_auditoria(
            session,
            accion="ANULAR_INGRESO",
            entidad="ingreso_inventario",
            entidad_id=pedido.id,
            usuario_id=current_user.user_id,
            punto_id=pedido.punto_id,
            detalle={"motivo": body.motivo, "antes": antes},
        )
        session.commit()
        session.refresh(pedido)
        (dato,) = _ingresos_dict(session, [pedido])
        return dato
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()
