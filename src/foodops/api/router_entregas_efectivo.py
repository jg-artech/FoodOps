"""Entregas de efectivo del vendedor al cajero (migración 018).

El vendedor cobra en efectivo (la orden queda PENDIENTE_RECIBIR), y en
algún momento entrega ese efectivo al cajero. Cada entrega se registra con
su monto y el cajero (ROLES_CONFIRMAR_COBRO) la confirma o la rechaza en el
momento.

Convive con confirmar-cobro: una entrega no cambia el estado_cobro de
ninguna orden ni el cuadre de caja (_calcular_efectivo_esperado).

Efectivo por vendedor, en la caja en curso de la tienda:
- neto_cobrado: suma del neto (recibido − vuelto) de sus órdenes en
  efectivo de la caja, PENDIENTE_RECIBIR y COBRADA, sin las canceladas.
  Incluye las cobradas para que confirmar el cobro de una orden no altere
  la diferencia.
- entregado_confirmado / pendiente_confirmar: entregas por estado.
- en_mano = neto_cobrado − entregado_confirmado − pendiente_confirmar.
- diferencia = neto_cobrado − entregado_confirmado.

Una orden cae en la caja con la misma regla de fecha que el cuadre: su
TransaccionVenta en efectivo con created_at dentro del día local de
caja.fecha (ver _ventas_efectivo_cobradas en router_caja.py).
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case, func, select

from foodops.api.router_caja import Session, _caja_en_curso, _get_caja_abierta, _resolve_punto_id
from foodops.api.router_ordenes import (
    _ROLES_CONFIRMAR_COBRO,
    _ROLES_OPERACION,
    ESTADO_COBRO_COBRADA,
    ESTADO_COBRO_PENDIENTE,
)
from foodops.core.audit import registrar_auditoria
from foodops.core.auth import TokenData, exigir_acceso_a_punto, exigir_punto_propio, requiere_rol
from foodops.db.models import MetodoPago, Orden, OrdenEstado, TransaccionVenta, Usuario
from foodops.db.models_caja import (
    ENTREGA_CONFIRMADA,
    ENTREGA_PENDIENTE,
    ENTREGA_RECHAZADA,
    CajaDiaria,
    EntregaEfectivo,
)
from foodops.domain.schemas_caja import EntregaEfectivoCreate, EntregaEfectivoResolver
from foodops.utils.timeutils import local_day_bounds

router = APIRouter(prefix="/api/caja", tags=["entregas-efectivo"])

# Registra y consulta su propio efectivo: cualquiera que pueda tomar órdenes.
_ROLES_VENDEDOR = _ROLES_OPERACION
# Confirma o rechaza entregas y ve el efectivo de todos los vendedores.
_ROLES_CAJERO = _ROLES_CONFIRMAR_COBRO

_CENTAVO = Decimal("0.01")


def _dec(valor) -> Decimal:
    return Decimal(str(valor or 0)).quantize(_CENTAVO)


def _es_cajero(current_user: TokenData) -> bool:
    return current_user.rol in _ROLES_CAJERO


def _neto_orden():
    """Neto de efectivo de una orden: lo confirmado por el responsable si ya
    está cobrada; si no, lo que registró el vendedor; sin recibido, el total.
    No recalcula el vuelto: usa el que quedó guardado."""
    return case(
        (
            and_(Orden.estado_cobro == ESTADO_COBRO_COBRADA, Orden.monto_recibido.is_not(None)),
            Orden.monto_recibido - func.coalesce(Orden.vuelto_entregado, 0),
        ),
        (Orden.dinero_recibido.is_not(None), Orden.dinero_recibido - func.coalesce(Orden.vuelto, 0)),
        else_=Orden.total,
    )


def _neto_por_vendedor(session, caja: CajaDiaria, vendedor_id: Optional[int] = None) -> dict:
    """{vendedor_id: (neto, cantidad_ordenes)} de las órdenes en efectivo de la caja."""
    inicio, fin = local_day_bounds(caja.fecha)
    ordenes_de_la_caja = (
        select(TransaccionVenta.orden_id)
        .where(
            TransaccionVenta.punto_id == caja.punto_id,
            TransaccionVenta.metodo_pago == "efectivo",
            TransaccionVenta.orden_id.is_not(None),
            TransaccionVenta.created_at >= inicio,
            TransaccionVenta.created_at < fin,
        )
    )
    consulta = (
        select(Orden.tomada_por, func.coalesce(func.sum(_neto_orden()), 0), func.count(Orden.id))
        .where(
            Orden.id.in_(ordenes_de_la_caja),
            Orden.punto_id == caja.punto_id,
            Orden.metodo_pago == MetodoPago.EFECTIVO,
            Orden.estado != OrdenEstado.CANCELADO,
            Orden.estado_cobro.in_((ESTADO_COBRO_PENDIENTE, ESTADO_COBRO_COBRADA)),
            Orden.tomada_por.is_not(None),
        )
        .group_by(Orden.tomada_por)
    )
    if vendedor_id is not None:
        consulta = consulta.where(Orden.tomada_por == vendedor_id)
    return {vid: (_dec(neto), n) for vid, neto, n in session.execute(consulta).all()}


def _entregas_por_vendedor(session, caja: CajaDiaria, vendedor_id: Optional[int] = None) -> dict:
    """{vendedor_id: {estado: suma}} de las entregas de la caja."""
    consulta = (
        select(EntregaEfectivo.vendedor_id, EntregaEfectivo.estado, func.sum(EntregaEfectivo.monto))
        .where(EntregaEfectivo.caja_id == caja.id)
        .group_by(EntregaEfectivo.vendedor_id, EntregaEfectivo.estado)
    )
    if vendedor_id is not None:
        consulta = consulta.where(EntregaEfectivo.vendedor_id == vendedor_id)
    out: dict = {}
    for vid, estado, total in session.execute(consulta).all():
        out.setdefault(vid, {})[estado] = _dec(total)
    return out


def _nombres(session, ids) -> dict:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    filas = session.execute(select(Usuario.id, Usuario.nombre_completo, Usuario.username).where(Usuario.id.in_(ids)))
    return {uid: (nombre or username) for uid, nombre, username in filas}


def _efectivo_de(session, caja: CajaDiaria, vendedor_id: Optional[int] = None) -> list:
    netos = _neto_por_vendedor(session, caja, vendedor_id)
    entregas = _entregas_por_vendedor(session, caja, vendedor_id)
    ids = set(netos) | set(entregas)
    if vendedor_id is not None:
        ids.add(vendedor_id)
    nombres = _nombres(session, ids)
    filas = []
    for vid in ids:
        neto, n_ordenes = netos.get(vid, (_dec(0), 0))
        por_estado = entregas.get(vid, {})
        confirmado = por_estado.get(ENTREGA_CONFIRMADA, _dec(0))
        pendiente = por_estado.get(ENTREGA_PENDIENTE, _dec(0))
        filas.append({
            "vendedor_id": vid,
            "vendedor_nombre": nombres.get(vid),
            "ordenes": n_ordenes,
            "neto_cobrado": float(neto),
            "entregado_confirmado": float(confirmado),
            "pendiente_confirmar": float(pendiente),
            "rechazado": float(por_estado.get(ENTREGA_RECHAZADA, _dec(0))),
            "en_mano": float(neto - confirmado - pendiente),
            "diferencia": float(neto - confirmado),
        })
    filas.sort(key=lambda f: (-f["pendiente_confirmar"], (f["vendedor_nombre"] or "").lower()))
    return filas


def _entrega_dict(e: EntregaEfectivo, nombres: dict) -> dict:
    return {
        "id": e.id,
        "punto_id": e.punto_id,
        "caja_id": e.caja_id,
        "vendedor_id": e.vendedor_id,
        "vendedor_nombre": nombres.get(e.vendedor_id),
        "cajero_id": e.cajero_id,
        "cajero_nombre": nombres.get(e.cajero_id),
        "monto": float(e.monto),
        "monto_contado": float(e.monto_contado) if e.monto_contado is not None else None,
        "estado": e.estado,
        "observacion": e.observacion,
        "created_at": e.created_at.isoformat() if e.created_at else None,
        "confirmado_at": e.confirmado_at.isoformat() if e.confirmado_at else None,
    }


def _caja_dict_corta(caja: Optional[CajaDiaria]) -> Optional[dict]:
    if caja is None:
        return None
    return {"id": caja.id, "fecha": caja.fecha.isoformat(), "estado": caja.estado}


@router.post("/entregas-efectivo")
def registrar_entrega(
    body: EntregaEfectivoCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_VENDEDOR)),
):
    """El vendedor en sesión registra una entrega pendiente. No puede pasar
    del efectivo que tiene en mano en la caja abierta (422)."""
    session = Session()
    try:
        punto_id = exigir_punto_propio(current_user)
        caja = _get_caja_abierta(session, punto_id)
        # Bloquea la caja: dos entregas simultáneas del mismo vendedor no
        # pueden pasar juntas el tope.
        session.execute(select(CajaDiaria.id).where(CajaDiaria.id == caja.id).with_for_update()).first()

        fila = _efectivo_de(session, caja, current_user.user_id)[0]
        en_mano = _dec(fila["en_mano"])
        monto = _dec(body.monto)
        if monto > en_mano:
            raise HTTPException(
                status_code=422,
                detail=f"El monto supera el efectivo que tienes pendiente de entregar (Q{en_mano:,.2f})",
            )

        entrega = EntregaEfectivo(
            punto_id=punto_id,
            caja_id=caja.id,
            vendedor_id=current_user.user_id,
            monto=monto,
            estado=ENTREGA_PENDIENTE,
            created_at=datetime.utcnow(),
        )
        session.add(entrega)
        session.flush()
        registrar_auditoria(
            session,
            accion="REGISTRAR_ENTREGA_EFECTIVO",
            entidad="entrega_efectivo",
            entidad_id=entrega.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={"caja_id": caja.id, "monto": float(monto), "en_mano_antes": float(en_mano)},
        )
        session.commit()
        return _entrega_dict(entrega, _nombres(session, [entrega.vendedor_id]))
    except HTTPException:
        session.rollback()
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.put("/entregas-efectivo/{entrega_id}/confirmar")
def resolver_entrega(
    entrega_id: int,
    body: EntregaEfectivoResolver,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CAJERO)),
):
    """El cajero confirma o rechaza una entrega pendiente. Solo pasa de
    pendiente a confirmada o rechazada; el monto declarado no se edita."""
    session = Session()
    try:
        entrega = session.execute(
            select(EntregaEfectivo).where(EntregaEfectivo.id == entrega_id).with_for_update()
        ).scalar_one_or_none()
        if entrega is None:
            raise HTTPException(status_code=404, detail="Entrega no encontrada")
        exigir_acceso_a_punto(current_user, entrega.punto_id)
        if entrega.vendedor_id == current_user.user_id:
            raise HTTPException(status_code=403, detail="No puedes confirmar ni rechazar tu propia entrega")
        if entrega.estado != ENTREGA_PENDIENTE:
            raise HTTPException(
                status_code=409,
                detail=f"La entrega ya está {entrega.estado}: no se modifica. Si hay que corregir, registra una entrega nueva",
            )

        entrega.cajero_id = current_user.user_id
        entrega.confirmado_at = datetime.utcnow()
        entrega.observacion = body.observacion
        if body.accion == "confirmar":
            entrega.estado = ENTREGA_CONFIRMADA
            accion = "CONFIRMAR_ENTREGA_EFECTIVO"
        else:
            entrega.estado = ENTREGA_RECHAZADA
            entrega.monto_contado = body.monto_contado
            accion = "RECHAZAR_ENTREGA_EFECTIVO"

        registrar_auditoria(
            session,
            accion=accion,
            entidad="entrega_efectivo",
            entidad_id=entrega.id,
            usuario_id=current_user.user_id,
            punto_id=entrega.punto_id,
            detalle={
                "antes": {"estado": ENTREGA_PENDIENTE},
                "despues": {"estado": entrega.estado},
                "vendedor_id": entrega.vendedor_id,
                "monto": float(entrega.monto),
                "monto_contado": float(body.monto_contado) if body.monto_contado is not None else None,
                "observacion": body.observacion,
            },
        )
        session.commit()
        return _entrega_dict(entrega, _nombres(session, [entrega.vendedor_id, entrega.cajero_id]))
    except HTTPException:
        session.rollback()
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/entregas-efectivo")
def listar_entregas(
    estado: Optional[str] = Query(None, pattern="^(pendiente|confirmada|rechazada)$"),
    punto_id: Optional[int] = Query(None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_VENDEDOR)),
):
    """Entregas de la caja en curso: las pendientes primero y luego las más
    recientes. El vendedor solo ve las suyas."""
    pid = _resolve_punto_id(current_user, punto_id)
    session = Session()
    try:
        caja = _caja_en_curso(session, pid)
        if caja is None:
            return {"caja": None, "entregas": []}
        consulta = select(EntregaEfectivo).where(EntregaEfectivo.caja_id == caja.id)
        if not _es_cajero(current_user):
            consulta = consulta.where(EntregaEfectivo.vendedor_id == current_user.user_id)
        if estado:
            consulta = consulta.where(EntregaEfectivo.estado == estado)
        consulta = consulta.order_by(
            case((EntregaEfectivo.estado == ENTREGA_PENDIENTE, 0), else_=1),
            EntregaEfectivo.created_at.desc(),
            EntregaEfectivo.id.desc(),
        )
        entregas = session.execute(consulta).scalars().all()
        nombres = _nombres(session, [x for e in entregas for x in (e.vendedor_id, e.cajero_id)])
        return {"caja": _caja_dict_corta(caja), "entregas": [_entrega_dict(e, nombres) for e in entregas]}
    finally:
        session.close()


@router.get("/efectivo-por-vendedor")
def efectivo_por_vendedor(
    punto_id: Optional[int] = Query(None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_VENDEDOR)),
):
    """Por vendedor, en la caja en curso: neto cobrado, entregado confirmado,
    pendiente de confirmar, en mano y diferencia. El vendedor solo recibe
    su propia fila."""
    pid = _resolve_punto_id(current_user, punto_id)
    session = Session()
    try:
        caja = _caja_en_curso(session, pid)
        if caja is None:
            return {"caja": None, "vendedores": []}
        vendedor_id = None if _es_cajero(current_user) else current_user.user_id
        return {"caja": _caja_dict_corta(caja), "vendedores": _efectivo_de(session, caja, vendedor_id)}
    finally:
        session.close()
