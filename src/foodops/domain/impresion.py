"""Lógica de impresión compartida entre routers.

Vive aquí y no en router_impresion.py para que el router de entregas pueda
encolar el ABRIR_CAJON automático y los tickets (de venta y de vuelto) sin un import
circular (router_impresion ya importa de router_ordenes).
"""
import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import select

# _orden_dict vive en un router; router_ordenes no importa este módulo, así
# que no hay import circular.
from foodops.api.router_ordenes import _orden_dict
from foodops.core.audit import registrar_auditoria
from foodops.db.models import (
    MOTIVO_CAJON_ENTREGA_EFECTIVO,
    TRABAJO_ESTADO_PENDIENTE,
    TRABAJO_TIPO_ABRIR_CAJON,
    TRABAJO_TIPO_TICKET,
    TRABAJO_TIPO_TICKET_VUELTO,
    Orden,
    OrdenItem,
    PuntoVenta,
    TrabajoImpresion,
    Usuario,
)

logger = logging.getLogger(__name__)


def encolar_cajon_por_entrega(session, entrega, usuario_id: int) -> Optional[TrabajoImpresion]:
    """Encola el ABRIR_CAJON automático al confirmar una entrega de efectivo
    (migración 019; antes era uno por orden en confirmar-cobro).

    - Solo si la tienda tiene cajon_activo.
    - Una sola vez por entrega (además hay un índice único parcial en la BD).
    - Nunca bloquea la confirmación (docs/DISENO_IMPRESION.md §8): corre en
      un SAVEPOINT y cualquier error se registra en el log y se descarta.
    """
    try:
        with session.begin_nested():
            punto = session.get(PuntoVenta, entrega.punto_id)
            if punto is None or not punto.cajon_activo:
                return None
            ya_existe = session.execute(
                select(TrabajoImpresion.id).where(
                    TrabajoImpresion.entrega_id == entrega.id,
                    TrabajoImpresion.tipo == TRABAJO_TIPO_ABRIR_CAJON,
                )
            ).first()
            if ya_existe:
                return None
            trabajo = TrabajoImpresion(
                punto_id=entrega.punto_id,
                tipo=TRABAJO_TIPO_ABRIR_CAJON,
                payload={},
                estado=TRABAJO_ESTADO_PENDIENTE,
                solicitado_por=usuario_id,
                motivo=MOTIVO_CAJON_ENTREGA_EFECTIVO,
                entrega_id=entrega.id,
            )
            session.add(trabajo)
            session.flush()
            registrar_auditoria(
                session,
                accion="ABRIR_CAJON_AUTOMATICO",
                entidad="trabajo_impresion",
                entidad_id=trabajo.id,
                usuario_id=usuario_id,
                punto_id=entrega.punto_id,
                detalle={"entrega_id": entrega.id, "motivo": MOTIVO_CAJON_ENTREGA_EFECTIVO},
            )
            return trabajo
    except Exception:
        logger.exception("No se pudo encolar ABRIR_CAJON para la entrega %s", entrega.id)
        return None


def nombre_usuario(session, usuario_id: Optional[int]) -> Optional[str]:
    if usuario_id is None:
        return None
    u = session.get(Usuario, usuario_id)
    return (u.nombre_completo or u.username) if u else None


def payload_ticket(session, orden: Orden, punto: PuntoVenta) -> dict:
    """JSON estructurado del ticket de venta para el agente, NUNCA HTML (§9.1).

    Mismos campos que _orden_dict (lo que hoy usa ticket.js en el navegador);
    el agente es quien lo convierte a ESC/POS. Lo usan la impresión o
    reimpresión manual (POST /api/impresion/ticket) y el ticket detallado que
    sale al confirmar una entrega de efectivo.
    """
    items = session.execute(
        select(OrdenItem).where(OrdenItem.orden_id == orden.id).order_by(OrdenItem.id)
    ).scalars().all()
    orden_d = _orden_dict(
        orden,
        items,
        tomada_por_nombre=nombre_usuario(session, orden.tomada_por),
        punto_nombre=punto.nombre,
        confirmado_por_nombre=nombre_usuario(session, orden.confirmado_por),
    )
    # Los datos fiscales (NIT) no van al ticket ni se guardan en la cola de
    # impresión: el ticket no es factura.
    orden_d.pop("datos_factura", None)
    return {"version": 1, "orden": orden_d}


def encolar_ticket_orden(session, orden: Orden, punto: PuntoVenta, usuario_id: int) -> TrabajoImpresion:
    """Crea un trabajo TICKET (ticket de venta detallado) de la orden. Hace
    flush, no commit, y no revisa impresora_activa: eso lo decide quien llama,
    que también pone el SAVEPOINT si el fallo no debe bloquear nada."""
    trabajo = TrabajoImpresion(
        punto_id=orden.punto_id,
        tipo=TRABAJO_TIPO_TICKET,
        payload=payload_ticket(session, orden, punto),
        estado=TRABAJO_ESTADO_PENDIENTE,
        solicitado_por=usuario_id,
        orden_id=orden.id,
    )
    session.add(trabajo)
    session.flush()
    return trabajo


def payload_ticket_vuelto(orden: Orden, punto: PuntoVenta, *, vendedor_nombre: Optional[str],
                          reimpresion: bool) -> dict:
    """JSON del ticket de vuelto para el agente (nunca HTML, §9.1)."""
    return {
        "version": 1,
        "vuelto": {
            "orden_id": orden.id,
            "numero_orden": orden.numero_orden,
            "cliente_nombre": orden.cliente_nombre,
            "punto_nombre": punto.nombre,
            "vendedor_nombre": vendedor_nombre,
            "total": round(float(orden.total), 2),
            "recibido": round(float(orden.dinero_recibido), 2) if orden.dinero_recibido is not None else None,
            "vuelto": round(float(orden.vuelto_monto), 2),
            "reimpresion": reimpresion,
            "creado_at": datetime.utcnow().isoformat(),
        },
    }


def encolar_ticket_vuelto(session, orden: Orden, punto: PuntoVenta, usuario_id: int, *,
                          vendedor_nombre: Optional[str], reimpresion: bool) -> TrabajoImpresion:
    """Crea un trabajo TICKET_VUELTO. Con reimpresion=False, el ok del agente
    marca el vuelto como preparado; con True no cambia vuelto_estado."""
    trabajo = TrabajoImpresion(
        punto_id=orden.punto_id,
        tipo=TRABAJO_TIPO_TICKET_VUELTO,
        payload=payload_ticket_vuelto(orden, punto, vendedor_nombre=vendedor_nombre, reimpresion=reimpresion),
        estado=TRABAJO_ESTADO_PENDIENTE,
        solicitado_por=usuario_id,
        orden_id=orden.id,
    )
    session.add(trabajo)
    session.flush()
    return trabajo


def es_reimpresion_vuelto(trabajo: TrabajoImpresion) -> bool:
    return bool(((trabajo.payload or {}).get("vuelto") or {}).get("reimpresion"))
