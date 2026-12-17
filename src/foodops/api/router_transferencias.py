"""Transferencias de producto entre tiendas (migración 025; pedido de
Jorge, 2026-12-17).

Una tienda manda producto a otra (por ejemplo, el pollo que no vendió al
final del día):

1. Salida: la que manda la registra con su caja abierta (Caja → Salidas).
   Resta en su inventario desde ese momento, en la columna Salida de Stock
   en Vivo y del reporte de cierre, aunque la otra aún no la reciba.
2. Recepción: la que recibe confirma lo que de verdad llegó (Caja →
   Ingresos, "Por recibir de otras tiendas"), con su caja abierta. Suma en su
   columna Ingreso desde ese momento. Si llegó con la caja cerrada y ya lo
   contó en la apertura, la marca así y queda recibida sin sumar.

Cada tienda cuenta el movimiento en su propia caja, aunque cierren a horas
distintas. La salida se anula con motivo solo mientras no se haya recibido y
la caja de la que manda siga abierta. Lo recibido no se edita.

Se guarda en pedidos_reabastecimiento (tipo 'transferencia', punto_id = la
que recibe, origen_punto_id = la que manda), así que el cálculo del
inventario (domain/inventario_caja.py) la cuenta en los dos lados.
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from foodops.api.router_caja import Session, _caja_en_curso, _nombres_usuarios, _resolve_punto_id
from foodops.api.router_ingresos import ROLES_INGRESOS, _items_contables
from foodops.core.audit import registrar_auditoria
from foodops.core.auth import TokenData, exigir_acceso_a_punto, exigir_punto_propio, requiere_rol
from foodops.db.models import PuntoVenta
from foodops.db.models_caja import CajaDiaria, ItemInventario
from foodops.db.models_stock import (
    ESTADO_ANULADO,
    ESTADO_EN_CAMINO,
    ESTADO_RECIBIDO,
    ORIGEN_TIENDA,
    TIPO_TRANSFERENCIA,
    PedidoReabastecimiento,
    PedidoReabastecimientoItem,
)
from foodops.domain.schemas_stock import AnularIngresoRequest, RecibirTransferenciaRequest, TransferenciaCreate

router = APIRouter(prefix="/api", tags=["transferencias"])

_ESTADOS = {ESTADO_EN_CAMINO: "en_camino", ESTADO_RECIBIDO: "recibida", ESTADO_ANULADO: "anulada"}


def _iso(valor) -> Optional[str]:
    return valor.isoformat() if valor else None


def _transferencias_dict(session, pedidos: list) -> list:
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
            {
                "item_id": item.id,
                "nombre": item.nombre,
                "unidad": item.unidad,
                "enviado": float(linea.cantidad_solicitada),
                "recibido": float(linea.cantidad_recibida) if linea.cantidad_recibida is not None else None,
            }
        )
    tiendas = {t.id: t.nombre for t in session.execute(select(PuntoVenta)).scalars()}
    nombres = _nombres_usuarios(
        session,
        [p.creado_por for p in pedidos] + [p.confirmado_por for p in pedidos] + [p.anulado_por for p in pedidos],
    )
    resultado = []
    for p in pedidos:
        items = por_pedido.get(p.id, [])
        recibida = p.estado == ESTADO_RECIBIDO
        resultado.append(
            {
                "id": p.id,
                "origen_punto_id": p.origen_punto_id,
                "origen_nombre": tiendas.get(p.origen_punto_id),
                "destino_punto_id": p.punto_id,
                "destino_nombre": tiendas.get(p.punto_id),
                "estado": _ESTADOS.get(p.estado, p.estado),
                "observacion": p.observacion,
                "enviado_por": nombres.get(p.creado_por),
                "enviado_at": _iso(p.created_at),
                "caja_origen_id": p.caja_origen_id,
                "recibido_por": nombres.get(p.confirmado_por) if recibida else None,
                "recibido_at": _iso(p.confirmado_at) if recibida else None,
                "caja_destino_id": p.caja_id,
                "recibido_en_apertura": bool(p.recibido_en_apertura),
                "anulado_por": nombres.get(p.anulado_por),
                "anulado_at": _iso(p.anulado_at),
                "motivo_anulacion": p.motivo_anulacion,
                "items": items,
                "con_diferencia": recibida and any(i["recibido"] != i["enviado"] for i in items),
            }
        )
    return resultado


def _transferencias(session, *condiciones, asc: bool = False) -> list:
    orden = PedidoReabastecimiento.created_at.asc() if asc else PedidoReabastecimiento.created_at.desc()
    return session.execute(
        select(PedidoReabastecimiento)
        .where(PedidoReabastecimiento.tipo == TIPO_TRANSFERENCIA, *condiciones)
        .order_by(orden, PedidoReabastecimiento.id)
    ).scalars().all()


@router.get("/transferencias/en-curso")
def transferencias_en_curso(
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*ROLES_INGRESOS)),
):
    """Para las pantallas de Salidas e Ingresos de la tienda:

    - salidas: las que mandó en la caja en curso;
    - por_recibir: las que vienen en camino hacia ella (de cualquier fecha);
    - recibidas: las que recibió en la caja en curso.
    puede_registrar: solo con la caja abierta (salir, recibir y anular)."""
    pid = _resolve_punto_id(current_user, punto_id)
    if pid is None:
        raise HTTPException(status_code=400, detail="Elige una tienda")
    session = Session()
    try:
        caja = _caja_en_curso(session, pid)
        por_recibir = _transferencias(
            session, PedidoReabastecimiento.punto_id == pid, PedidoReabastecimiento.estado == ESTADO_EN_CAMINO,
            asc=True)
        if caja is None:
            salidas, recibidas = [], []
        else:
            salidas = _transferencias(
                session, PedidoReabastecimiento.origen_punto_id == pid, PedidoReabastecimiento.caja_origen_id == caja.id)
            recibidas = _transferencias(
                session, PedidoReabastecimiento.punto_id == pid, PedidoReabastecimiento.caja_id == caja.id,
                PedidoReabastecimiento.estado == ESTADO_RECIBIDO)
        return {
            "caja": {"id": caja.id, "fecha": str(caja.fecha), "estado": caja.estado,
                     "abierta_at": _iso(caja.created_at)} if caja else None,
            "puede_registrar": bool(caja and caja.estado == "abierta"),
            "salidas": _transferencias_dict(session, salidas),
            "por_recibir": _transferencias_dict(session, por_recibir),
            "recibidas": _transferencias_dict(session, recibidas),
        }
    finally:
        session.close()


def _caja_abierta(session, punto_id: int, mensaje: str) -> CajaDiaria:
    caja = _caja_en_curso(session, punto_id)
    caja = session.get(CajaDiaria, caja.id, with_for_update=True) if caja is not None else None
    if caja is None or caja.estado != "abierta":
        raise HTTPException(status_code=409, detail=mensaje)
    return caja


@router.post("/transferencias", status_code=201)
def registrar_salida(
    body: TransferenciaCreate,
    current_user: TokenData = Depends(requiere_rol(*ROLES_INGRESOS)),
):
    """Salida a otra tienda: resta ya en el inventario de la que manda."""
    punto_id = exigir_punto_propio(current_user)
    session = Session()
    try:
        caja = _caja_abierta(
            session, punto_id,
            "Abre la caja para registrar una salida: lo que salió con la caja cerrada ya no está en el conteo")
        propia = session.get(PuntoVenta, punto_id)
        destino = session.get(PuntoVenta, body.destino_punto_id)
        if destino is None or not destino.activo or destino.empresa_id != propia.empresa_id:
            raise HTTPException(status_code=422, detail="Tienda de destino no encontrada")
        if destino.id == punto_id:
            raise HTTPException(status_code=422, detail="La salida no puede ser a la misma tienda")

        contables = {i.id for i in _items_contables(session)}
        fuera = [i.item_id for i in body.items if i.item_id not in contables]
        if fuera:
            nombres = {
                i.id: i.nombre
                for i in session.execute(select(ItemInventario).where(ItemInventario.id.in_(fuera))).scalars()
            }
            lista = ", ".join(nombres.get(i, f"#{i}") for i in fuera)
            raise HTTPException(
                status_code=422,
                detail=f"Solo se transfieren items activos que se cuentan en apertura y cierre: {lista}",
            )

        ahora = datetime.utcnow()
        pedido = PedidoReabastecimiento(
            punto_id=destino.id,
            tipo=TIPO_TRANSFERENCIA,
            estado=ESTADO_EN_CAMINO,
            creado_por=current_user.user_id,
            created_at=ahora,
            origen_tipo=ORIGEN_TIENDA,
            origen_punto_id=punto_id,
            caja_origen_id=caja.id,
            observacion=body.observacion,
        )
        session.add(pedido)
        session.flush()
        for linea in body.items:
            session.add(PedidoReabastecimientoItem(
                pedido_id=pedido.id, item_inventario_id=linea.item_id, cantidad_solicitada=linea.cantidad))
        session.flush()
        (dato,) = _transferencias_dict(session, [pedido])
        registrar_auditoria(
            session,
            accion="REGISTRAR_SALIDA_TRANSFERENCIA",
            entidad="transferencia_inventario",
            entidad_id=pedido.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={
                "caja_id": caja.id,
                "destino_punto_id": destino.id,
                "destino": destino.nombre,
                "items": [{"item_id": i["item_id"], "nombre": i["nombre"], "cantidad": i["enviado"]}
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


@router.post("/transferencias/{transferencia_id}/recibir")
def recibir_transferencia(
    transferencia_id: int,
    body: RecibirTransferenciaRequest,
    current_user: TokenData = Depends(requiere_rol(*ROLES_INGRESOS)),
):
    """La tienda que recibe anota lo que de verdad llegó de cada item (0 si
    no llegó). Suma como ingreso en su caja abierta; con en_apertura (solo si
    salió antes de abrir esa caja) queda recibida sin sumar, porque ya va en
    el conteo de apertura."""
    punto_id = exigir_punto_propio(current_user)
    session = Session()
    try:
        pedido = session.get(PedidoReabastecimiento, transferencia_id, with_for_update=True)
        if pedido is None or pedido.tipo != TIPO_TRANSFERENCIA:
            raise HTTPException(status_code=404, detail="Transferencia no encontrada")
        if pedido.punto_id != punto_id:
            raise HTTPException(status_code=403, detail="Esta transferencia es para otra tienda")
        if pedido.estado == ESTADO_ANULADO:
            raise HTTPException(status_code=409, detail="La tienda que la mandó anuló esta salida")
        if pedido.estado != ESTADO_EN_CAMINO:
            raise HTTPException(status_code=409, detail="Esta transferencia ya se recibió")
        caja = _caja_abierta(
            session, punto_id,
            "Abre la caja para recibir: si llegó con la caja cerrada, cuéntala en la apertura y después "
            "recíbela marcando que ya va en el conteo de apertura")
        if body.en_apertura and not (pedido.created_at and caja.created_at and pedido.created_at < caja.created_at):
            raise HTTPException(
                status_code=422,
                detail="Esta salida se registró con tu caja ya abierta: no pudo ir en el conteo de apertura")

        lineas = {
            pi.item_inventario_id: pi
            for pi in session.execute(
                select(PedidoReabastecimientoItem).where(PedidoReabastecimientoItem.pedido_id == pedido.id)
            ).scalars()
        }
        recibido = {i.item_id: i.cantidad for i in body.items}
        if set(recibido) != set(lineas):
            raise HTTPException(
                status_code=422, detail="Anota lo que llegó de cada item de la transferencia (0 si no llegó)")
        for item_id, linea in lineas.items():
            linea.cantidad_recibida = recibido[item_id]

        pedido.estado = ESTADO_RECIBIDO
        pedido.confirmado_por = current_user.user_id
        pedido.confirmado_at = datetime.utcnow()
        pedido.caja_id = caja.id
        pedido.recibido_en_apertura = body.en_apertura
        session.flush()
        (dato,) = _transferencias_dict(session, [pedido])
        registrar_auditoria(
            session,
            accion="RECIBIR_TRANSFERENCIA",
            entidad="transferencia_inventario",
            entidad_id=pedido.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={
                "caja_id": caja.id,
                "origen_punto_id": pedido.origen_punto_id,
                "en_apertura": body.en_apertura,
                "items": [{"item_id": i["item_id"], "nombre": i["nombre"], "enviado": i["enviado"],
                           "recibido": i["recibido"]} for i in dato["items"]],
            },
        )
        session.commit()
        return dato
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/transferencias/{transferencia_id}/anular")
def anular_salida(
    transferencia_id: int,
    body: AnularIngresoRequest,
    current_user: TokenData = Depends(requiere_rol(*ROLES_INGRESOS)),
):
    """La tienda que mandó anula la salida, con motivo, mientras la otra no la
    haya recibido y su propia caja de la salida siga abierta. Deja de restar."""
    session = Session()
    try:
        pedido = session.get(PedidoReabastecimiento, transferencia_id, with_for_update=True)
        if pedido is None or pedido.tipo != TIPO_TRANSFERENCIA:
            raise HTTPException(status_code=404, detail="Transferencia no encontrada")
        exigir_acceso_a_punto(current_user, pedido.origen_punto_id)
        if pedido.estado == ESTADO_ANULADO:
            raise HTTPException(status_code=409, detail="Esta salida ya está anulada")
        if pedido.estado == ESTADO_RECIBIDO:
            raise HTTPException(status_code=409, detail="La otra tienda ya la recibió: no se puede anular")
        caja = session.get(CajaDiaria, pedido.caja_origen_id, with_for_update=True)
        if caja is None or caja.estado != "abierta":
            raise HTTPException(
                status_code=409, detail="La caja de esta salida ya está cerrada: no se puede anular")
        (antes,) = _transferencias_dict(session, [pedido])
        pedido.estado = ESTADO_ANULADO
        pedido.anulado_por = current_user.user_id
        pedido.anulado_at = datetime.utcnow()
        pedido.motivo_anulacion = body.motivo
        registrar_auditoria(
            session,
            accion="ANULAR_TRANSFERENCIA",
            entidad="transferencia_inventario",
            entidad_id=pedido.id,
            usuario_id=current_user.user_id,
            punto_id=pedido.origen_punto_id,
            detalle={"motivo": body.motivo, "antes": antes},
        )
        session.commit()
        session.refresh(pedido)
        (dato,) = _transferencias_dict(session, [pedido])
        return dato
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()
