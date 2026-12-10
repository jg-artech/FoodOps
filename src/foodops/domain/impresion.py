"""Lógica de impresión compartida entre routers.

Vive aquí y no en router_impresion.py para que el router de entregas pueda
encolar el ABRIR_CAJON automático y los tickets de vuelto sin un import
circular (router_impresion ya importa de router_ordenes).
"""
import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import select

from foodops.core.audit import registrar_auditoria
from foodops.db.models import (
    MOTIVO_CAJON_ENTREGA_EFECTIVO,
    TRABAJO_ESTADO_PENDIENTE,
    TRABAJO_TIPO_ABRIR_CAJON,
    TRABAJO_TIPO_TICKET_VUELTO,
    Orden,
    PuntoVenta,
    TrabajoImpresion,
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
