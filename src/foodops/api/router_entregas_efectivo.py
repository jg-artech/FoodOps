"""Entrega de efectivo por lote de órdenes y vuelto por orden (migraciones
018 y 019).

Procedimiento de la tienda: el vendedor no tiene fondo ni da vuelto. Recibe
el efectivo de cada orden (la orden queda PENDIENTE_RECIBIR) y lo entrega en
lote al cajero (ROLES_CONFIRMAR_COBRO). El cajero cuenta y confirma la
entrega: sus órdenes pasan a COBRADA y prepara el vuelto de cada una.

- Efectivo en mano del vendedor: suma de recibido de sus órdenes en efectivo
  PENDIENTE_RECIBIR, sin canceladas, que no están en una entrega activa
  (pendiente o confirmada). No depende de la fecha. Las de domicilio no
  cuentan: ese efectivo lo cobra el piloto y lo entrega el repartidor.
- Repartidor (2026-12-19, decisión de Jorge): entrega al cajero el efectivo
  de las órdenes a domicilio de su tienda que ya salieron de cocina (LISTO o
  ENTREGADO), las haya tomado quien sea. Es el único que entrega efectivo de
  domicilio; el vendedor solo entrega lo suyo que no es a domicilio. Al
  confirmar su entrega, cada orden queda con el vuelto entregado y pasa a
  ENTREGADO: si el piloto volvió con el efectivo, ya entregó la orden y el
  vuelto.
- Recibido de una orden: dinero_recibido; si el vendedor no lo escribió, el
  total (y vuelto 0). El vuelto es el que quedó guardado en la orden.
- La entrega guarda sus órdenes (entrega_ordenes) y monto_declarado, que
  debe igualar la suma de recibido. Un rechazo no cambia órdenes: las libera
  para otra entrega.
- Vuelto: al confirmar, cada orden con vuelto > 0 guarda vuelto_monto. Con
  impresora activa se encola un ticket_vuelto (que también lleva el detalle
  de la orden: un solo papel por orden), y el ok del agente la marca
  'preparado' (router_impresion.agente_resultado). Sin impresora, el cajero
  la marca 'preparado_manual'. Quien entrega el paquete la marca 'entregado'
  (PUT /api/ordenes/{id}/vuelto-entregado).
"""
import logging
from datetime import datetime
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, exists, func, select
from sqlalchemy.exc import IntegrityError

from foodops.api.router_caja import Session, _caja_en_curso, _get_caja_abierta, _resolve_punto_id
from foodops.api.router_ordenes import (
    _ROLES_CONFIRMAR_COBRO,
    _ROLES_OPERACION,
    ESTADO_COBRO_COBRADA,
    ESTADO_COBRO_PENDIENTE,
    _concepto_cobro,
    domicilio_salio_sin_cobro,
    salida_domicilio_impresa,
)
from foodops.core.audit import registrar_auditoria
from foodops.core.auth import TokenData, exigir_punto_propio, requiere_rol
from foodops.core.permisos_ordenes import (
    ROLES_SIN_COBRO_EFECTIVO,
    exigir_operador_efectivo,
    exigir_rol_con_efectivo,
)
from foodops.db.models import (
    TRABAJO_ESTADO_IMPRIMIENDO,
    TRABAJO_ESTADO_PENDIENTE,
    TRABAJO_TIPO_TICKET_VUELTO,
    VUELTO_ENTREGADO,
    VUELTO_PREPARADO,
    VUELTO_PREPARADO_MANUAL,
    MetodoPago,
    Orden,
    OrdenEstado,
    PuntoVenta,
    TrabajoImpresion,
    Usuario,
)
from foodops.db.models_caja import (
    ENTREGA_CONFIRMADA,
    ENTREGA_PENDIENTE,
    ENTREGA_RECHAZADA,
    CajaDiaria,
    EntregaEfectivo,
    EntregaOrden,
)
from foodops.domain.impresion import encolar_cajon_por_entrega, encolar_ticket_orden, encolar_ticket_vuelto
from foodops.domain.schemas_caja import EntregaEfectivoCreate, EntregaEfectivoResolver

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/caja", tags=["entregas-efectivo"])

# Registra y consulta su propio efectivo: cualquiera que pueda tomar órdenes.
_ROLES_VENDEDOR = _ROLES_OPERACION
# Entrega el efectivo de las órdenes a domicilio de su tienda (2026-12-19).
ROL_REPARTIDOR = "repartidor"
# Una orden a domicilio la ve el repartidor cuando ya salió de cocina.
_ESTADOS_EN_LA_CALLE = (OrdenEstado.LISTO, OrdenEstado.ENTREGADO)
# Confirma o rechaza entregas, prepara vueltos y ve el efectivo de todos.
_ROLES_CAJERO = _ROLES_CONFIRMAR_COBRO

_CENTAVO = Decimal("0.01")


def _dec(valor) -> Decimal:
    return Decimal(str(valor or 0)).quantize(_CENTAVO)


def _es_cajero(current_user: TokenData) -> bool:
    return current_user.rol in _ROLES_CAJERO


def _es_repartidor(current_user: TokenData) -> bool:
    return current_user.rol == ROL_REPARTIDOR


def recibido_de(o: Orden) -> Decimal:
    """Lo que el vendedor recibió del cliente; sin dato, el total."""
    return _dec(o.dinero_recibido if o.dinero_recibido is not None else o.total)


def vuelto_de(o: Orden) -> Decimal:
    """El vuelto guardado en la orden (no se recalcula); 0 sin recibido."""
    if o.dinero_recibido is None:
        return _dec(0)
    return max(_dec(o.vuelto), _dec(0))


def _recibido_sql():
    return case((Orden.dinero_recibido.is_not(None), Orden.dinero_recibido), else_=Orden.total)


def _en_entrega_activa():
    return exists().where(EntregaOrden.orden_id == Orden.id, EntregaOrden.activa.is_(True))


def _filtro_en_mano(punto_id: int):
    """Órdenes en efectivo que el vendedor todavía tiene en la mano. Las de
    domicilio no: su efectivo lo trae el piloto (_filtro_en_la_calle)."""
    return (
        Orden.punto_id == punto_id,
        Orden.metodo_pago == MetodoPago.EFECTIVO,
        Orden.estado != OrdenEstado.CANCELADO,
        Orden.estado_cobro == ESTADO_COBRO_PENDIENTE,
        Orden.tomada_por.is_not(None),
        Orden.es_domicilio.is_not(True),
        ~_en_entrega_activa(),
    )


def _filtro_en_la_calle(punto_id: int):
    """Órdenes a domicilio en efectivo que ya salieron de cocina y cuyo
    efectivo todavía no entrega el repartidor, las haya tomado quien sea."""
    return (
        Orden.punto_id == punto_id,
        Orden.metodo_pago == MetodoPago.EFECTIVO,
        Orden.es_domicilio.is_(True),
        Orden.estado.in_(_ESTADOS_EN_LA_CALLE),
        Orden.estado_cobro == ESTADO_COBRO_PENDIENTE,
        ~_en_entrega_activa(),
    )


def _nombres(session, ids) -> dict:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    filas = session.execute(select(Usuario.id, Usuario.nombre_completo, Usuario.username).where(Usuario.id.in_(ids)))
    return {uid: (nombre or username) for uid, nombre, username in filas}


def _ids_sin_efectivo(session, ids) -> set:
    """Usuarios cuyo rol no cobra en efectivo (no salen en la tabla)."""
    ids = {i for i in ids if i is not None}
    if not ids:
        return set()
    filas = session.execute(select(Usuario.id, Usuario.rol).where(Usuario.id.in_(ids)))
    return {uid for uid, rol in filas if rol is not None and rol.value in ROLES_SIN_COBRO_EFECTIVO}


def _orden_corta(o: Orden, recibido: Optional[Decimal] = None) -> dict:
    return {
        "id": o.id,
        "numero_orden": o.numero_orden,
        "cliente_nombre": o.cliente_nombre,
        "created_at": o.created_at.isoformat() if o.created_at else None,
        "total": float(_dec(o.total)),
        "recibido": float(recibido if recibido is not None else recibido_de(o)),
        "vuelto": float(vuelto_de(o)),
        "estado": o.estado.value if o.estado else None,
        "estado_cobro": o.estado_cobro,
        "vuelto_estado": o.vuelto_estado,
        "vuelto_monto": float(o.vuelto_monto) if o.vuelto_monto is not None else None,
        # Domicilio en efectivo: el dinero lo trae el piloto al volver.
        "es_domicilio": bool(o.es_domicilio),
        "cliente_direccion": o.cliente_direccion,
        "tomada_por": o.tomada_por,
    }


def _efectivo_de(session, caja: CajaDiaria, vendedor_id: Optional[int] = None) -> list:
    """Por vendedor: en mano (sin fecha) y entregas de la caja por estado."""
    consulta_mano = (
        select(Orden.tomada_por, func.coalesce(func.sum(_recibido_sql()), 0), func.count(Orden.id))
        .where(*_filtro_en_mano(caja.punto_id))
        .group_by(Orden.tomada_por)
    )
    consulta_entregas = (
        select(EntregaEfectivo.vendedor_id, EntregaEfectivo.estado, func.sum(EntregaEfectivo.monto_declarado))
        .where(EntregaEfectivo.caja_id == caja.id)
        .group_by(EntregaEfectivo.vendedor_id, EntregaEfectivo.estado)
    )
    if vendedor_id is not None:
        consulta_mano = consulta_mano.where(Orden.tomada_por == vendedor_id)
        consulta_entregas = consulta_entregas.where(EntregaEfectivo.vendedor_id == vendedor_id)

    en_mano = {vid: (_dec(total), n) for vid, total, n in session.execute(consulta_mano).all()}
    entregas: dict = {}
    for vid, estado, total in session.execute(consulta_entregas).all():
        entregas.setdefault(vid, {})[estado] = _dec(total)

    ids = set(en_mano) | set(entregas)
    if vendedor_id is not None:
        ids.add(vendedor_id)
    else:
        ids -= _ids_sin_efectivo(session, ids)
    nombres = _nombres(session, ids)
    filas = []
    for vid in ids:
        mano, n_ordenes = en_mano.get(vid, (_dec(0), 0))
        por_estado = entregas.get(vid, {})
        pendiente = por_estado.get(ENTREGA_PENDIENTE, _dec(0))
        filas.append({
            "vendedor_id": vid,
            "vendedor_nombre": nombres.get(vid),
            "ordenes_en_mano": n_ordenes,
            "en_mano": float(mano),
            "pendiente_confirmar": float(pendiente),
            "entregado_confirmado": float(por_estado.get(ENTREGA_CONFIRMADA, _dec(0))),
            "rechazado": float(por_estado.get(ENTREGA_RECHAZADA, _dec(0))),
            # Recibido de clientes que todavía no entra a la caja.
            "diferencia": float(mano + pendiente),
        })
    filas.sort(key=lambda f: (-f["pendiente_confirmar"], -f["en_mano"], (f["vendedor_nombre"] or "").lower()))
    if vendedor_id is None:
        # Efectivo de domicilio que traen los pilotos: no es de ningún vendedor
        # y el repartidor todavía no lo entrega (2026-12-19).
        total, n = session.execute(
            select(func.coalesce(func.sum(_recibido_sql()), 0), func.count(Orden.id))
            .where(*_filtro_en_la_calle(caja.punto_id))
        ).one()
        if n:
            filas.append({
                "vendedor_id": None,
                "vendedor_nombre": "🛵 Domicilio en la calle",
                "ordenes_en_mano": n,
                "en_mano": float(_dec(total)),
                "pendiente_confirmar": 0.0,
                "entregado_confirmado": 0.0,
                "rechazado": 0.0,
                "diferencia": float(_dec(total)),
                "en_la_calle": True,
            })
    return filas


def _ordenes_por_entrega(session, entrega_ids) -> dict:
    """{entrega_id: [orden corta con el recibido de la entrega]}"""
    entrega_ids = list(entrega_ids)
    if not entrega_ids:
        return {}
    filas = session.execute(
        select(EntregaOrden.entrega_id, EntregaOrden.recibido, Orden)
        .join(Orden, Orden.id == EntregaOrden.orden_id)
        .where(EntregaOrden.entrega_id.in_(entrega_ids))
        .order_by(Orden.created_at, Orden.id)
    ).all()
    out: dict = {}
    for eid, recibido, orden in filas:
        out.setdefault(eid, []).append(_orden_corta(orden, _dec(recibido)))
    return out


def _entrega_dict(e: EntregaEfectivo, nombres: dict, ordenes: Optional[list] = None) -> dict:
    return {
        "id": e.id,
        "punto_id": e.punto_id,
        "caja_id": e.caja_id,
        "vendedor_id": e.vendedor_id,
        "vendedor_nombre": nombres.get(e.vendedor_id),
        "cajero_id": e.cajero_id,
        "cajero_nombre": nombres.get(e.cajero_id),
        "monto_declarado": float(e.monto_declarado),
        "monto_contado": float(e.monto_contado) if e.monto_contado is not None else None,
        "estado": e.estado,
        "observacion": e.observacion,
        "created_at": e.created_at.isoformat() if e.created_at else None,
        "confirmado_at": e.confirmado_at.isoformat() if e.confirmado_at else None,
        "ordenes": ordenes or [],
    }


def _caja_dict_corta(caja: Optional[CajaDiaria]) -> Optional[dict]:
    if caja is None:
        return None
    return {"id": caja.id, "fecha": caja.fecha.isoformat(), "estado": caja.estado}


def _cerrar_domicilio_del_repartidor(session, o: Orden, usuario_id: int, ahora: datetime, entrega_id: int) -> dict:
    """Entrega de un repartidor confirmada: el piloto volvió con el
    efectivo, así que ya entregó la orden y su vuelto. El vuelto queda
    entregado (aunque el cajero no lo hubiera marcado preparado) y la orden
    pasa de LISTO a ENTREGADO (decisión de Jorge, 2026-12-19). Queda en
    auditoría como ENTREGAR_DOMICILIO_REPARTIDOR."""
    antes = {"estado": o.estado.value, "vuelto_estado": o.vuelto_estado}
    if vuelto_de(o) > 0 and o.vuelto_estado != VUELTO_ENTREGADO:
        if o.vuelto_preparado_at is None:
            o.vuelto_preparado_at = ahora
        o.vuelto_estado = VUELTO_ENTREGADO
        o.vuelto_entregado_at = ahora
    if o.estado == OrdenEstado.LISTO:
        o.estado = OrdenEstado.ENTREGADO
    despues = {"estado": o.estado.value, "vuelto_estado": o.vuelto_estado}
    if despues != antes:
        registrar_auditoria(
            session,
            accion="ENTREGAR_DOMICILIO_REPARTIDOR",
            entidad="orden",
            entidad_id=o.id,
            usuario_id=usuario_id,
            punto_id=o.punto_id,
            detalle={
                "numero_orden": o.numero_orden,
                "entrega_id": entrega_id,
                "vuelto_monto": float(o.vuelto_monto) if o.vuelto_monto is not None else None,
                "responsable_cocina_id": o.responsable_cocina_id,
                "antes": antes,
                "despues": despues,
            },
        )
    return despues


def _encolar_ticket_seguro(session, orden: Orden, punto: PuntoVenta, usuario_id: int, *,
                           vendedor_nombre: Optional[str], reimpresion: bool) -> Optional[int]:
    """Encola un ticket_vuelto sin bloquear la operación: si falla, la orden
    queda pendiente de preparar y el cajero reintenta desde Caja."""
    try:
        with session.begin_nested():
            trabajo = encolar_ticket_vuelto(
                session, orden, punto, usuario_id, vendedor_nombre=vendedor_nombre, reimpresion=reimpresion
            )
            return trabajo.id
    except Exception:
        logger.exception("No se pudo encolar el ticket de vuelto de la orden %s", orden.id)
        return None


def _encolar_ticket_orden_seguro(session, orden: Orden, punto: PuntoVenta, usuario_id: int) -> Optional[int]:
    """Encola el ticket detallado (tipo ticket) de una orden al confirmar la
    entrega, sin bloquearla: si falla, la entrega y la orden quedan
    confirmadas y el ticket se reimprime desde Órdenes."""
    try:
        with session.begin_nested():
            return encolar_ticket_orden(session, orden, punto, usuario_id).id
    except Exception:
        logger.exception("No se pudo encolar el ticket detallado de la orden %s", orden.id)
        return None


# ---------------------------------------------------------------------------
# Vendedor
# ---------------------------------------------------------------------------


@router.get("/ordenes-por-entregar")
def ordenes_por_entregar(current_user: TokenData = Depends(requiere_rol(*_ROLES_VENDEDOR))):
    """Las órdenes en efectivo del vendedor en sesión que aún tiene en la
    mano, para elegir cuáles entrega. Al repartidor, las de domicilio de su
    tienda que ya salieron de cocina, con quién las tomó."""
    session = Session()
    try:
        punto_id = exigir_punto_propio(current_user)
        if _es_repartidor(current_user):
            filtro = _filtro_en_la_calle(punto_id)
        else:
            filtro = (*_filtro_en_mano(punto_id), Orden.tomada_por == current_user.user_id)
        ordenes = session.execute(
            select(Orden).where(*filtro).order_by(Orden.created_at, Orden.id)
        ).scalars().all()
        filas = [_orden_corta(o) for o in ordenes]
        if _es_repartidor(current_user):
            nombres = _nombres(session, [o.tomada_por for o in ordenes])
            for f in filas:
                f["tomada_por_nombre"] = nombres.get(f["tomada_por"])
        return {"ordenes": filas, "en_mano": float(sum((_dec(f["recibido"]) for f in filas), _dec(0)))}
    finally:
        session.close()


@router.post("/entregas-efectivo")
def registrar_entrega(
    body: EntregaEfectivoCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_VENDEDOR)),
):
    """El vendedor en sesión entrega un lote de sus órdenes en efectivo.
    monto_declarado debe igualar la suma de recibido de esas órdenes (422).
    Las de domicilio solo las entrega el repartidor, las haya tomado quien
    sea, cuando ya salieron de cocina (2026-12-19)."""
    session = Session()
    try:
        exigir_rol_con_efectivo(current_user)
        punto_id = exigir_punto_propio(current_user)
        caja = _get_caja_abierta(session, punto_id)
        # Serializa las entregas de la tienda: una orden no entra en dos
        # entregas a la vez (además del índice único parcial).
        session.execute(select(CajaDiaria.id).where(CajaDiaria.id == caja.id).with_for_update()).first()

        ordenes = {
            o.id: o
            for o in session.execute(
                select(Orden).where(Orden.id.in_(body.orden_ids)).with_for_update()
            ).scalars()
        }
        en_entrega = set(
            session.execute(
                select(EntregaOrden.orden_id).where(
                    EntregaOrden.orden_id.in_(body.orden_ids), EntregaOrden.activa.is_(True)
                )
            ).scalars()
        )
        repartidor = _es_repartidor(current_user)
        for oid in body.orden_ids:
            o = ordenes.get(oid)
            if o is None or o.punto_id != punto_id:
                raise HTTPException(status_code=404, detail=f"Orden {oid} no encontrada")
            if repartidor:
                if not o.es_domicilio:
                    raise HTTPException(
                        status_code=403, detail=f"La orden {o.numero_orden} no es a domicilio: la entrega quien la tomó"
                    )
                if o.estado not in _ESTADOS_EN_LA_CALLE and o.estado != OrdenEstado.CANCELADO:
                    raise HTTPException(
                        status_code=409, detail=f"La orden {o.numero_orden} todavía no sale de cocina"
                    )
            else:
                if o.es_domicilio:
                    raise HTTPException(
                        status_code=409,
                        detail=f"La orden {o.numero_orden} es a domicilio: su efectivo lo entrega el repartidor",
                    )
                if o.tomada_por != current_user.user_id:
                    raise HTTPException(status_code=403, detail=f"La orden {o.numero_orden} no es tuya")
            if o.metodo_pago != MetodoPago.EFECTIVO:
                raise HTTPException(status_code=422, detail=f"La orden {o.numero_orden} no es en efectivo")
            if o.estado == OrdenEstado.CANCELADO:
                raise HTTPException(status_code=409, detail=f"La orden {o.numero_orden} está cancelada")
            if o.estado_cobro != ESTADO_COBRO_PENDIENTE:
                raise HTTPException(status_code=409, detail=f"La orden {o.numero_orden} ya está cobrada")
            if oid in en_entrega:
                raise HTTPException(status_code=409, detail=f"La orden {o.numero_orden} ya está en otra entrega")

        recibidos = {oid: recibido_de(ordenes[oid]) for oid in body.orden_ids}
        suma = sum(recibidos.values(), _dec(0))
        declarado = _dec(body.monto_declarado)
        if declarado != suma:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"El monto declarado (Q{declarado:,.2f}) no coincide con lo recibido "
                    f"en las órdenes elegidas (Q{suma:,.2f})"
                ),
            )

        entrega = EntregaEfectivo(
            punto_id=punto_id,
            caja_id=caja.id,
            vendedor_id=current_user.user_id,
            monto_declarado=declarado,
            estado=ENTREGA_PENDIENTE,
            created_at=datetime.utcnow(),
        )
        session.add(entrega)
        session.flush()
        for oid in body.orden_ids:
            session.add(EntregaOrden(entrega_id=entrega.id, orden_id=oid, recibido=recibidos[oid], activa=True))
        session.flush()
        registrar_auditoria(
            session,
            accion="REGISTRAR_ENTREGA_EFECTIVO",
            entidad="entrega_efectivo",
            entidad_id=entrega.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={
                "caja_id": caja.id,
                "monto_declarado": float(declarado),
                "repartidor": repartidor,
                "ordenes": [
                    {"id": oid, "numero_orden": ordenes[oid].numero_orden, "recibido": float(recibidos[oid])}
                    for oid in body.orden_ids
                ],
            },
        )
        session.commit()
        return _entrega_dict(
            entrega,
            _nombres(session, [entrega.vendedor_id]),
            _ordenes_por_entrega(session, [entrega.id]).get(entrega.id),
        )
    except HTTPException:
        session.rollback()
        raise
    except IntegrityError:
        session.rollback()
        raise HTTPException(status_code=409, detail="Alguna de las órdenes ya está en otra entrega")
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Cajero
# ---------------------------------------------------------------------------


@router.put("/entregas-efectivo/{entrega_id}/confirmar")
def resolver_entrega(
    entrega_id: int,
    body: EntregaEfectivoResolver,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CAJERO)),
):
    """El cajero confirma o rechaza una entrega pendiente.

    Confirmar: sus órdenes pasan a COBRADA y, por cada una con vuelto > 0, se
    guarda vuelto_monto. Con impresora activa sale un solo ticket por orden:
    ticket_vuelto (detalle de la orden más la leyenda VUELTO) si tiene
    vuelto, ticket detallado (tipo ticket) si no.
    También el ABRIR_CAJON de la entrega si la tienda tiene cajón. Nada de lo
    de impresión bloquea la confirmación. Si la entregó un repartidor, sus
    órdenes a domicilio quedan con el vuelto entregado y en ENTREGADO.
    Rechazar: exige observación y libera las órdenes para otra entrega."""
    session = Session()
    try:
        entrega = session.execute(
            select(EntregaEfectivo).where(EntregaEfectivo.id == entrega_id).with_for_update()
        ).scalar_one_or_none()
        if entrega is None:
            raise HTTPException(status_code=404, detail="Entrega no encontrada")
        # Solo un usuario de la misma tienda; admin y gerente general nunca,
        # tengan o no tienda (no les basta ver todas las tiendas).
        exigir_operador_efectivo(current_user, entrega.punto_id)
        if entrega.vendedor_id == current_user.user_id:
            raise HTTPException(status_code=403, detail="No puedes confirmar ni rechazar tu propia entrega")
        if entrega.estado != ENTREGA_PENDIENTE:
            raise HTTPException(
                status_code=409,
                detail=f"La entrega ya está {entrega.estado}: no se modifica. Si hay que corregir, registra una entrega nueva",
            )

        filas = session.execute(
            select(EntregaOrden).where(EntregaOrden.entrega_id == entrega.id, EntregaOrden.activa.is_(True))
        ).scalars().all()
        ordenes = {
            o.id: o
            for o in session.execute(
                select(Orden).where(Orden.id.in_([f.orden_id for f in filas])).order_by(Orden.id).with_for_update()
            ).scalars()
        }
        ahora = datetime.utcnow()
        punto = session.get(PuntoVenta, entrega.punto_id)
        vendedor_nombre = _nombres(session, [entrega.vendedor_id]).get(entrega.vendedor_id)
        quien_entrego = session.get(Usuario, entrega.vendedor_id)
        de_repartidor = quien_entrego is not None and quien_entrego.rol.value == ROL_REPARTIDOR

        def resolver_como(estado):
            # Todo junto: el CHECK de resolución no admite estados a medias.
            entrega.estado = estado
            entrega.cajero_id = current_user.user_id
            entrega.confirmado_at = ahora
            entrega.observacion = body.observacion

        detalle_ordenes = []
        tickets = []
        tickets_orden = []

        if body.accion == "confirmar":
            for f in filas:
                o = ordenes[f.orden_id]
                if o.estado == OrdenEstado.CANCELADO or o.estado_cobro != ESTADO_COBRO_PENDIENTE:
                    motivo = "fue cancelada" if o.estado == OrdenEstado.CANCELADO else "ya está cobrada"
                    raise HTTPException(
                        status_code=409,
                        detail=f"La orden {o.numero_orden} {motivo}: rechaza la entrega y que el vendedor registre una nueva",
                    )
            resolver_como(ENTREGA_CONFIRMADA)
            accion = "CONFIRMAR_ENTREGA_EFECTIVO"
            for f in filas:
                o = ordenes[f.orden_id]
                vuelto = vuelto_de(o)
                o.estado_cobro = ESTADO_COBRO_COBRADA
                # Columnas de la 011 (montos), para reportes y tickets.
                o.monto_recibido = float(f.recibido)
                o.vuelto_entregado = float(vuelto)
                o.confirmado_por = current_user.user_id
                o.confirmado_at = ahora
                trabajo_id = None
                if vuelto > 0:
                    o.vuelto_monto = vuelto
                session.flush()
                # Un solo papel por orden, ya con los montos confirmados, para
                # quien prepara antes de que la orden esté lista. Solo con
                # impresora por agente. Con vuelto, el ticket_vuelto lleva el
                # detalle de la orden y la leyenda VUELTO; sin vuelto, el
                # ticket detallado (pedido de Centro, 2026-12-13).
                ticket_orden_id = None
                # Domicilio en efectivo que ya salió sin cobro: su ticket lo
                # imprimió quien la tomó (hasta el 2026-12-19 también salía un
                # papel al marcarla LISTO); no sale otro al confirmar.
                ya_salio = salida_domicilio_impresa(session, o.id) or domicilio_salio_sin_cobro(o)
                # En espera ya cobrada (el cliente la quiere más tarde): su
                # papel sale cuando el responsable la envía a cocina.
                retenida = o.estado == OrdenEstado.EN_ESPERA
                if punto is not None and punto.impresora_activa and not ya_salio and not retenida:
                    if vuelto > 0:
                        trabajo_id = _encolar_ticket_seguro(
                            session, o, punto, current_user.user_id,
                            vendedor_nombre=vendedor_nombre, reimpresion=False,
                        )
                        if trabajo_id is not None:
                            tickets.append(trabajo_id)
                    else:
                        ticket_orden_id = _encolar_ticket_orden_seguro(session, o, punto, current_user.user_id)
                        if ticket_orden_id is not None:
                            tickets_orden.append(ticket_orden_id)
                entregada = None
                if de_repartidor and o.es_domicilio:
                    entregada = _cerrar_domicilio_del_repartidor(session, o, current_user.user_id, ahora, entrega.id)
                detalle_ordenes.append({
                    "id": o.id,
                    "numero_orden": o.numero_orden,
                    "recibido": float(f.recibido),
                    "vuelto": float(vuelto),
                    # Productos y cargo de entrega de lo recibido.
                    "concepto": _concepto_cobro(session, o),
                    "ticket_vuelto_id": trabajo_id,
                    "ticket_orden_id": ticket_orden_id,
                    "entregada_por_repartidor": entregada,
                })
            session.flush()
            encolar_cajon_por_entrega(session, entrega, current_user.user_id)
        else:
            resolver_como(ENTREGA_RECHAZADA)
            entrega.monto_contado = body.monto_contado
            accion = "RECHAZAR_ENTREGA_EFECTIVO"
            for f in filas:
                f.activa = False
                detalle_ordenes.append({"id": f.orden_id, "recibido": float(f.recibido)})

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
                "monto_declarado": float(entrega.monto_declarado),
                "monto_contado": float(body.monto_contado) if body.monto_contado is not None else None,
                "observacion": body.observacion,
                "ordenes": detalle_ordenes,
                "tickets_vuelto": tickets,
                "tickets_orden": tickets_orden,
            },
        )
        session.commit()
        return _entrega_dict(
            entrega,
            _nombres(session, [entrega.vendedor_id, entrega.cajero_id]),
            _ordenes_por_entrega(session, [entrega.id]).get(entrega.id),
        )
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
    """Entregas de la caja en curso, con sus órdenes: las pendientes primero y
    luego las más recientes. El vendedor solo ve las suyas."""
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
        ordenes = _ordenes_por_entrega(session, [e.id for e in entregas])
        return {
            "caja": _caja_dict_corta(caja),
            "entregas": [_entrega_dict(e, nombres, ordenes.get(e.id)) for e in entregas],
        }
    finally:
        session.close()


@router.get("/efectivo-por-vendedor")
def efectivo_por_vendedor(
    punto_id: Optional[int] = Query(None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_VENDEDOR)),
):
    """Por vendedor: en mano, pendiente de confirmar, entregado confirmado y
    diferencia (recibido que aún no entra a la caja). El vendedor solo recibe
    su propia fila; admin y gerente general no aparecen."""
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


# ---------------------------------------------------------------------------
# Vueltos
# ---------------------------------------------------------------------------


def _ultimo_ticket_vuelto(session, orden_ids) -> dict:
    """{orden_id: último trabajo ticket_vuelto}"""
    orden_ids = list(orden_ids)
    if not orden_ids:
        return {}
    trabajos = session.execute(
        select(TrabajoImpresion)
        .where(TrabajoImpresion.orden_id.in_(orden_ids), TrabajoImpresion.tipo == TRABAJO_TIPO_TICKET_VUELTO)
        .order_by(TrabajoImpresion.id)
    ).scalars().all()
    return {t.orden_id: t for t in trabajos}


def _vuelto_dict(o: Orden, trabajo: Optional[TrabajoImpresion], nombres: dict) -> dict:
    d = _orden_corta(o)
    d["vendedor_nombre"] = nombres.get(o.tomada_por)
    d["vuelto_preparado_at"] = o.vuelto_preparado_at.isoformat() if o.vuelto_preparado_at else None
    d["ticket"] = (
        {"id": trabajo.id, "estado": trabajo.estado, "error": trabajo.error,
         "created_at": trabajo.created_at.isoformat() if trabajo.created_at else None}
        if trabajo is not None else None
    )
    return d


@router.get("/vueltos")
def listar_vueltos(
    punto_id: Optional[int] = Query(None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CAJERO)),
):
    """Vueltos de órdenes cobradas por entrega que el cliente aún no recibe:
    pendientes de preparar (vuelto_estado null) y preparados. Sin canceladas.
    Incluye las órdenes a domicilio en efectivo ya en LISTO, cuyo vuelto lleva
    el piloto antes del cobro. No depende de la caja: un vuelto pendiente
    sigue aquí hasta resolverse."""
    pid = _resolve_punto_id(current_user, punto_id)
    if pid is None:
        raise HTTPException(status_code=400, detail="Elige una tienda")
    session = Session()
    try:
        punto = session.get(PuntoVenta, pid)
        ordenes = session.execute(
            select(Orden)
            .where(
                Orden.punto_id == pid,
                Orden.vuelto_monto.is_not(None),
                Orden.estado != OrdenEstado.CANCELADO,
                (Orden.vuelto_estado.is_(None)) | (Orden.vuelto_estado.in_((VUELTO_PREPARADO, VUELTO_PREPARADO_MANUAL))),
            )
            .order_by(Orden.confirmado_at, Orden.id)
        ).scalars().all()
        trabajos = _ultimo_ticket_vuelto(session, [o.id for o in ordenes])
        nombres = _nombres(session, [o.tomada_por for o in ordenes])
        filas = [_vuelto_dict(o, trabajos.get(o.id), nombres) for o in ordenes]
        # Se prepara a mano (sin ticket): tienda sin impresora, o domicilio
        # que salió sin cobro (al marcarlo LISTO ya no se imprime su vuelto).
        impresora = bool(punto and punto.impresora_activa)
        for o, f in zip(ordenes, filas):
            f["preparar_a_mano"] = not impresora or domicilio_salio_sin_cobro(o)
        return {
            "impresora_activa": bool(punto and punto.impresora_activa),
            "pendientes": [f for f in filas if f["vuelto_estado"] is None],
            "preparados": [f for f in filas if f["vuelto_estado"] is not None],
        }
    finally:
        session.close()


def _cargar_orden_vuelto(session, orden_id: int, current_user: TokenData) -> Orden:
    orden = session.get(Orden, orden_id, with_for_update=True)
    if orden is None:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    exigir_operador_efectivo(current_user, orden.punto_id)
    if orden.vuelto_monto is None:
        raise HTTPException(status_code=409, detail="La orden no tiene vuelto por preparar")
    if orden.estado == OrdenEstado.CANCELADO:
        raise HTTPException(status_code=409, detail="La orden está cancelada")
    return orden


def _ticket_en_cola(session, orden_id: int) -> bool:
    return session.execute(
        select(TrabajoImpresion.id).where(
            TrabajoImpresion.orden_id == orden_id,
            TrabajoImpresion.tipo == TRABAJO_TIPO_TICKET_VUELTO,
            TrabajoImpresion.estado.in_((TRABAJO_ESTADO_PENDIENTE, TRABAJO_ESTADO_IMPRIMIENDO)),
        )
    ).first() is not None


def _imprimir_vuelto(orden_id: int, current_user: TokenData, *, reimpresion: bool) -> dict:
    session = Session()
    try:
        orden = _cargar_orden_vuelto(session, orden_id, current_user)
        if reimpresion and orden.vuelto_estado != VUELTO_PREPARADO:
            raise HTTPException(status_code=409, detail="Solo se reimprime un vuelto ya preparado con ticket")
        if not reimpresion and orden.vuelto_estado is not None:
            raise HTTPException(status_code=409, detail="El vuelto ya está preparado: usa Reimprimir")
        # Pagada y retenida (el cliente la quiere más tarde): su ticket con el
        # vuelto sale cuando el responsable la envía a cocina.
        if not reimpresion and orden.estado == OrdenEstado.EN_ESPERA:
            raise HTTPException(
                status_code=409,
                detail="La orden está en espera: su ticket con el vuelto sale cuando el responsable la envía a cocina",
            )
        # Domicilio que salió sin cobro: su vuelto no imprime papel, se marca
        # preparado a mano (2026-12-19).
        if not reimpresion and domicilio_salio_sin_cobro(orden):
            raise HTTPException(
                status_code=409,
                detail="Orden a domicilio: marca el vuelto como preparado, sin ticket",
            )
        punto = session.get(PuntoVenta, orden.punto_id)
        if punto is None or not punto.impresora_activa:
            raise HTTPException(
                status_code=409,
                detail="Esta tienda no tiene impresora activa: marca el vuelto como preparado a mano",
            )
        if _ticket_en_cola(session, orden.id):
            raise HTTPException(status_code=409, detail="Ya hay un ticket de vuelto en cola para esta orden")

        trabajo = encolar_ticket_vuelto(
            session, orden, punto, current_user.user_id,
            vendedor_nombre=_nombres(session, [orden.tomada_por]).get(orden.tomada_por),
            reimpresion=reimpresion,
        )
        registrar_auditoria(
            session,
            accion="REIMPRIMIR_TICKET_VUELTO" if reimpresion else "REINTENTAR_TICKET_VUELTO",
            entidad="orden",
            entidad_id=orden.id,
            usuario_id=current_user.user_id,
            punto_id=orden.punto_id,
            detalle={
                "numero_orden": orden.numero_orden,
                "trabajo_id": trabajo.id,
                "vuelto_monto": float(orden.vuelto_monto),
                "vuelto_estado": orden.vuelto_estado,
                "reimpreso": reimpresion,
            },
        )
        session.commit()
        return {"orden_id": orden.id, "trabajo_id": trabajo.id, "vuelto_estado": orden.vuelto_estado}
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/vueltos/{orden_id}/reintentar")
def reintentar_ticket_vuelto(
    orden_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CAJERO)),
):
    """Solo vueltos pendientes de preparar: un ticket nuevo; si el agente
    responde ok, el vuelto pasa a preparado."""
    return _imprimir_vuelto(orden_id, current_user, reimpresion=False)


@router.post("/vueltos/{orden_id}/reimprimir")
def reimprimir_ticket_vuelto(
    orden_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CAJERO)),
):
    """Solo vueltos ya preparados con ticket: otro ticket, sin cambiar
    vuelto_estado. Queda en auditoría como reimpreso."""
    return _imprimir_vuelto(orden_id, current_user, reimpresion=True)


@router.put("/vueltos/{orden_id}/preparado-manual")
def marcar_vuelto_preparado_manual(
    orden_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CAJERO)),
):
    """Tiendas sin impresora activa: el cajero marca el vuelto como preparado.
    No se marca al abrir window.print(), que no confirma que salió papel.
    Con impresora, solo el de un domicilio que salió sin cobro: al marcarlo
    LISTO ya no se imprime su vuelto (2026-12-19)."""
    session = Session()
    try:
        orden = _cargar_orden_vuelto(session, orden_id, current_user)
        punto = session.get(PuntoVenta, orden.punto_id)
        if punto is not None and punto.impresora_activa and not domicilio_salio_sin_cobro(orden):
            raise HTTPException(
                status_code=409,
                detail="Esta tienda imprime el ticket de vuelto: usa Reintentar",
            )
        if orden.vuelto_estado is not None:
            raise HTTPException(status_code=409, detail="El vuelto ya está preparado")
        orden.vuelto_estado = VUELTO_PREPARADO_MANUAL
        orden.vuelto_preparado_at = datetime.utcnow()
        registrar_auditoria(
            session,
            accion="VUELTO_PREPARADO_MANUAL",
            entidad="orden",
            entidad_id=orden.id,
            usuario_id=current_user.user_id,
            punto_id=orden.punto_id,
            detalle={
                "numero_orden": orden.numero_orden,
                "vuelto_monto": float(orden.vuelto_monto),
                "antes": {"vuelto_estado": None},
                "despues": {"vuelto_estado": VUELTO_PREPARADO_MANUAL},
            },
        )
        session.commit()
        return {"orden_id": orden.id, "vuelto_estado": orden.vuelto_estado}
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()
