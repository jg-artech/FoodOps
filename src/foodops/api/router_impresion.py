"""Impresión por agente de tienda + apertura de cajón.

Ver docs/DISENO_IMPRESION.md §2, §5, §6, §7 y §8.

Regla rectora (§8): la venta nunca se bloquea por la impresora. Todos los
endpoints de aquí solo encolan trabajos y responden de inmediato; ninguno
espera al agente. El cobro (POST /api/ordenes/, /transacciones/,
/confirmar-cobro) no depende de nada de este archivo.
"""
import logging
import secrets
from datetime import datetime, timedelta
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, or_, and_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from foodops.core.audit import registrar_auditoria
from foodops.core.auth import (
    TokenData,
    exigir_acceso_a_punto,
    get_current_user,
    requiere_rol,
    resolver_punto_id,
)
from foodops.core.auth_agente import AgenteData, hash_token_agente, requiere_agente
from foodops.core.config import settings
from foodops.core.permisos_ordenes import ROLES_SOLO_ORDENES_DE_HOY
# _payload_ticket se conserva con su nombre de siempre: lo importan pruebas
# y vive en domain/impresion.py para que lo use también el router de entregas.
from foodops.api.router_ordenes import ticket_espera_confirmacion
from foodops.domain.impresion import encolar_ticket_orden, es_reimpresion_vuelto
from foodops.domain.impresion import payload_ticket as _payload_ticket  # noqa: F401
from foodops.utils.timeutils import limites_hoy_guatemala
from foodops.db.models import (
    TRABAJO_ESTADO_ERROR,
    TRABAJO_ESTADO_IMPRIMIENDO,
    TRABAJO_ESTADO_OK,
    TRABAJO_ESTADO_PENDIENTE,
    TRABAJO_TIPO_ABRIR_CAJON,
    TRABAJO_TIPO_TICKET_VUELTO,
    VUELTO_PREPARADO,
    Orden,
    OrdenEstado,
    PuntoVenta,
    TokenAgente,
    TrabajoImpresion,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/impresion", tags=["impresion"])
# regenerar-token-agente cuelga de /api/puntos-venta (§7), no de /api/impresion.
router_puntos = APIRouter(prefix="/api/puntos-venta", tags=["impresion"])

engine = create_engine(settings.DATABASE_SYNC_URL)
Session = sessionmaker(bind=engine)

# ---------------------------------------------------------------------------
# Permisos (§2). Independientes de _ROLES_TIENDA de router_caja.py, que NO se
# toca: gerente_punto puede imprimir y abrir el CAJÓN físico, pero sigue sin
# poder abrir la CAJA financiera.
# ---------------------------------------------------------------------------

# Puede generar un trabajo TICKET.
ROLES_IMPRESION_TICKET = (
    "tomador_orden", "resp_tienda", "gerente_punto",
    "gerente_general", "admin",
)

# Puede generar un trabajo ABRIR_CAJON (automático vía confirmar-cobro, una
# sola vez por orden, o manual por el botón con motivo). tomador_orden fuera.
ROLES_ABRIR_CAJON = (
    "resp_tienda", "gerente_punto", "gerente_general", "admin",
)

# Ve el heartbeat del agente: _ROLES_TIENDA + gerente_punto (§7). Se escribe
# explícito para no importar ni modificar _ROLES_TIENDA.
ROLES_ESTADO_AGENTE = ("resp_tienda", "gerente_punto", "gerente_general", "admin")

# Emite/rota el token del agente.
ROLES_TOKEN_AGENTE = ("admin", "gerente_general")

# Un trabajo IMPRIMIENDO sin resultado tras este tiempo vuelve a entregarse
# (§5, decisión 6).
TIMEOUT_IMPRIMIENDO = timedelta(seconds=30)
# Agente "conectado" si hizo un request en esta ventana (§7, decisión 7).
VENTANA_CONEXION_AGENTE = timedelta(seconds=30)
# Un ABRIR_CAJON con más de esto desde su creación ya no se ejecuta: abrir la
# gaveta minutos después del cobro (agente que vuelve de estar apagado, o un
# reintento tardío) la deja abierta sin nadie que la espere (§5).
CADUCIDAD_CAJON = timedelta(seconds=120)
ERROR_CADUCADO = "caducado"

MOTIVO_MIN_CARACTERES = 5

# Código del 409 de POST /ticket. El frontend decide por el código, nunca
# por el texto: IMPRIMIR_INACTIVA -> window.print() de siempre.
COD_IMPRIMIR_INACTIVA = "IMPRIMIR_INACTIVA"
# 409 de POST /ticket: orden de un cliente que pasa a recoger con el pago sin
# confirmar; su ticket sale cuando el responsable confirma el efectivo.
COD_TICKET_AL_CONFIRMAR = "TICKET_AL_CONFIRMAR"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class TicketRequest(BaseModel):
    orden_id: int


class AbrirCajonRequest(BaseModel):
    # El mínimo de caracteres se valida en el handler, DESPUÉS del chequeo de
    # rol: así un tomador_orden siempre recibe 403 + audit_log, nunca un 422.
    motivo: str = Field(max_length=200)
    # Solo para roles multitienda sin tienda propia; un rol de tienda no
    # puede apuntar a otra (resolver_punto_id lo rechaza con 403).
    punto_id: Optional[int] = None


class ResultadoTrabajoRequest(BaseModel):
    estado: Literal["ok", "error"]
    error: Optional[str] = Field(default=None, max_length=1000)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _trabajo_dict(t: TrabajoImpresion, incluir_payload: bool = False) -> dict:
    d = {
        "id": t.id,
        "punto_id": t.punto_id,
        "tipo": t.tipo,
        "estado": t.estado,
        "motivo": t.motivo,
        "orden_id": t.orden_id,
        "entrega_id": t.entrega_id,
        "solicitado_por": t.solicitado_por,
        "created_at": str(t.created_at) if t.created_at else None,
        "tomado_at": str(t.tomado_at) if t.tomado_at else None,
        "completado_at": str(t.completado_at) if t.completado_at else None,
        "error": t.error,
    }
    if incluir_payload:
        d["payload"] = t.payload
    return d


def _marcar_vuelto_preparado(session, trabajo: TrabajoImpresion) -> None:
    """El ticket de vuelto salió: la orden pasa a 'preparado'. Solo si sigue
    pendiente de preparar (un ok tardío de un ticket viejo no cambia nada)."""
    orden = session.get(Orden, trabajo.orden_id, with_for_update=True) if trabajo.orden_id else None
    if orden is None or orden.vuelto_estado is not None or orden.vuelto_monto is None:
        return
    orden.vuelto_estado = VUELTO_PREPARADO
    orden.vuelto_preparado_at = datetime.utcnow()
    registrar_auditoria(
        session,
        accion="VUELTO_PREPARADO",
        entidad="orden",
        entidad_id=orden.id,
        punto_id=orden.punto_id,
        detalle={
            "numero_orden": orden.numero_orden,
            "vuelto_monto": float(orden.vuelto_monto),
            "trabajo_id": trabajo.id,
            "antes": {"vuelto_estado": None},
            "despues": {"vuelto_estado": VUELTO_PREPARADO},
        },
    )


def _cajon_caducado(t: TrabajoImpresion, ahora: datetime) -> bool:
    return (
        t.tipo == TRABAJO_TIPO_ABRIR_CAJON
        and t.created_at is not None
        and ahora - t.created_at > CADUCIDAD_CAJON
    )


def _get_punto_activo(session, punto_id: int) -> PuntoVenta:
    punto = session.get(PuntoVenta, punto_id)
    if punto is None or not punto.activo:
        raise HTTPException(status_code=404, detail="Punto de venta no encontrado")
    return punto


# ---------------------------------------------------------------------------
# Endpoints del agente (token de tienda, §6)
# ---------------------------------------------------------------------------

@router.get("/agente/pendientes")
def agente_pendientes(agente: AgenteData = Depends(requiere_agente)):
    """Entrega los trabajos PENDIENTE (o IMPRIMIENDO vencidos hace +30s) de la
    tienda del token y los marca IMPRIMIENDO en la misma transacción.

    FOR UPDATE SKIP LOCKED: si por error corren dos agentes con el mismo
    token, no reciben el mismo trabajo a la vez.

    Un ABRIR_CAJON de hace más de 120s no se entrega: pasa a ERROR con
    error="caducado" y el agente nunca recibe el pulso.
    """
    session = Session()
    try:
        ahora = datetime.utcnow()
        limite = ahora - TIMEOUT_IMPRIMIENDO
        trabajos = session.execute(
            select(TrabajoImpresion)
            .where(
                TrabajoImpresion.punto_id == agente.punto_id,
                or_(
                    TrabajoImpresion.estado == TRABAJO_ESTADO_PENDIENTE,
                    and_(
                        TrabajoImpresion.estado == TRABAJO_ESTADO_IMPRIMIENDO,
                        or_(
                            TrabajoImpresion.tomado_at.is_(None),
                            TrabajoImpresion.tomado_at < limite,
                        ),
                    ),
                ),
            )
            .order_by(TrabajoImpresion.id)
            .limit(20)
            .with_for_update(skip_locked=True)
        ).scalars().all()

        entregar = []
        for t in trabajos:
            if _cajon_caducado(t, ahora):
                t.estado = TRABAJO_ESTADO_ERROR
                t.error = ERROR_CADUCADO
                t.completado_at = ahora
                registrar_auditoria(
                    session,
                    accion="ABRIR_CAJON_CADUCADO",
                    entidad="trabajo_impresion",
                    entidad_id=t.id,
                    punto_id=t.punto_id,
                    detalle={"orden_id": t.orden_id, "created_at": str(t.created_at)},
                )
                continue
            t.estado = TRABAJO_ESTADO_IMPRIMIENDO
            t.tomado_at = ahora
            entregar.append(t)
        session.commit()
        return [_trabajo_dict(t, incluir_payload=True) for t in entregar]
    finally:
        session.close()


@router.post("/agente/trabajos/{trabajo_id}/resultado")
def agente_resultado(
    trabajo_id: int,
    body: ResultadoTrabajoRequest,
    agente: AgenteData = Depends(requiere_agente),
):
    session = Session()
    try:
        trabajo = session.get(TrabajoImpresion, trabajo_id)
        # 404 también si es de otra tienda: no revela que el id existe.
        if trabajo is None or trabajo.punto_id != agente.punto_id:
            raise HTTPException(status_code=404, detail="Trabajo no encontrado")
        if trabajo.estado != TRABAJO_ESTADO_IMPRIMIENDO:
            raise HTTPException(
                status_code=409,
                detail=f"El trabajo está en estado '{trabajo.estado}', no 'imprimiendo'",
            )

        trabajo.estado = TRABAJO_ESTADO_OK if body.estado == "ok" else TRABAJO_ESTADO_ERROR
        trabajo.error = body.error if body.estado == "error" else None
        trabajo.completado_at = datetime.utcnow()

        if (
            trabajo.tipo == TRABAJO_TIPO_TICKET_VUELTO
            and trabajo.estado == TRABAJO_ESTADO_OK
            and not es_reimpresion_vuelto(trabajo)
        ):
            _marcar_vuelto_preparado(session, trabajo)

        if trabajo.estado == TRABAJO_ESTADO_ERROR:
            registrar_auditoria(
                session,
                accion="FALLO_IMPRESION",
                entidad="trabajo_impresion",
                entidad_id=trabajo.id,
                punto_id=trabajo.punto_id,
                detalle={"tipo": trabajo.tipo, "orden_id": trabajo.orden_id, "error": body.error},
            )
        session.commit()
        return _trabajo_dict(trabajo)
    finally:
        session.close()


# ---------------------------------------------------------------------------
# Endpoints de usuario (JWT normal)
# ---------------------------------------------------------------------------

@router.get("/agente/estado")
def agente_estado(
    punto_id: Optional[int] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*ROLES_ESTADO_AGENTE)),
):
    """Heartbeat: conectado = el agente hizo un request en los últimos 30s."""
    session = Session()
    try:
        punto_id = resolver_punto_id(session, current_user, punto_id)
        token = session.execute(
            select(TokenAgente).where(
                TokenAgente.punto_id == punto_id, TokenAgente.activo.is_(True)
            )
        ).scalar_one_or_none()
        ultima = token.ultima_conexion_at if token else None
        conectado = ultima is not None and datetime.utcnow() - ultima <= VENTANA_CONEXION_AGENTE
        return {
            "punto_id": punto_id,
            "tiene_token": token is not None,
            "conectado": conectado,
            "ultima_conexion_at": str(ultima) if ultima else None,
        }
    finally:
        session.close()


@router.post("/ticket", status_code=201)
def crear_trabajo_ticket(
    body: TicketRequest,
    current_user: TokenData = Depends(requiere_rol(*ROLES_IMPRESION_TICKET)),
):
    """Encola un TICKET. NUNCA crea ABRIR_CAJON: imprimir o reimprimir no
    abre el cajón bajo ninguna circunstancia (§7).

    409 IMPRIMIR_INACTIVA (detail = {"codigo", "mensaje"}) si la tienda no
    tiene impresora por agente: el frontend cae a window.print().

    Desde la migración 019 el ticket de venta sale desde que se crea la
    orden, también en efectivo: el cobro se confirma después, por lote, y el
    cliente no espera esa entrega para llevarse su ticket (§7).

    Excepción (decisión de Jorge, 2026-12-19): una orden de un cliente que
    pasa a recoger con el pago sin confirmar no se imprime, para nadie y en
    cualquier tienda: 409 TICKET_AL_CONFIRMAR. Su ticket sale una sola vez
    cuando el responsable confirma el efectivo; ya cobrada, se reimprime
    como cualquiera. Domicilio no entra: quien la tomó imprime su ticket."""
    session = Session()
    try:
        orden = session.get(Orden, body.orden_id)
        if orden is None:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        exigir_acceso_a_punto(current_user, orden.punto_id)
        # En espera (023) no tiene método de pago y no va a cocina: su ticket
        # sale cuando el cliente llega y se envía a cocina.
        if orden.estado == OrdenEstado.EN_ESPERA:
            raise HTTPException(
                status_code=409,
                detail="La orden está en espera: su ticket sale al enviarla a cocina",
            )

        if ticket_espera_confirmacion(orden):
            raise HTTPException(
                status_code=409,
                detail={
                    "codigo": COD_TICKET_AL_CONFIRMAR,
                    "mensaje": "El ticket de esta orden sale cuando el responsable confirma el pago",
                },
            )

        punto = _get_punto_activo(session, orden.punto_id)
        if not punto.impresora_activa:
            # El frontend cae al window.print() de siempre.
            raise HTTPException(
                status_code=409,
                detail={
                    "codigo": COD_IMPRIMIR_INACTIVA,
                    "mensaje": "Esta tienda no tiene impresora por agente activa",
                },
            )

        trabajo = encolar_ticket_orden(session, orden, punto, current_user.user_id)
        session.commit()
        return _trabajo_dict(trabajo)
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


@router.post("/abrir-cajon", status_code=201)
def abrir_cajon_manual(
    body: AbrirCajonRequest,
    current_user: TokenData = Depends(get_current_user),
):
    """Botón manual "Abrir cajón" (físico). Ruta abrir-cajon, no abrir-caja:
    abrir-caja es la apertura financiera del día en router_caja.py."""
    session = Session()
    try:
        if current_user.rol == "tomador_orden":
            registrar_auditoria(
                session,
                accion="INTENTO_ABRIR_CAJON_DENEGADO",
                entidad="punto_venta",
                entidad_id=current_user.punto_id,
                usuario_id=current_user.user_id,
                punto_id=current_user.punto_id,
                detalle={"rol": current_user.rol, "motivo": body.motivo},
            )
            session.commit()
            raise HTTPException(status_code=403, detail="No autorizado para abrir el cajón")
        if current_user.rol not in ROLES_ABRIR_CAJON:
            raise HTTPException(status_code=403, detail="No autorizado para abrir el cajón")

        motivo = body.motivo.strip()
        if len(motivo) < MOTIVO_MIN_CARACTERES:
            raise HTTPException(
                status_code=422,
                detail=f"El motivo debe tener al menos {MOTIVO_MIN_CARACTERES} caracteres",
            )

        punto_id = resolver_punto_id(session, current_user, body.punto_id)
        punto = _get_punto_activo(session, punto_id)
        if not punto.cajon_activo:
            raise HTTPException(status_code=409, detail="Esta tienda no tiene el cajón activo")

        trabajo = TrabajoImpresion(
            punto_id=punto_id,
            tipo=TRABAJO_TIPO_ABRIR_CAJON,
            payload={},
            estado=TRABAJO_ESTADO_PENDIENTE,
            solicitado_por=current_user.user_id,
            motivo=motivo,
        )
        session.add(trabajo)
        session.flush()
        registrar_auditoria(
            session,
            accion="ABRIR_CAJON_MANUAL",
            entidad="trabajo_impresion",
            entidad_id=trabajo.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={"motivo": motivo},
        )
        session.commit()
        return _trabajo_dict(trabajo)
    except HTTPException:
        # El audit del intento denegado ya se confirmó antes del raise.
        session.rollback()
        raise
    finally:
        session.close()


@router.get("/trabajos")
def listar_trabajos(
    punto_id: Optional[int] = Query(default=None),
    orden_id: Optional[int] = Query(default=None),
    estado: Optional[Literal["pendiente", "imprimiendo", "ok", "error"]] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol(*ROLES_IMPRESION_TICKET)),
):
    session = Session()
    try:
        punto_id = resolver_punto_id(session, current_user, punto_id, permitir_todas=True)
        stmt = select(TrabajoImpresion).order_by(TrabajoImpresion.id.desc()).limit(100)
        if punto_id is not None:
            stmt = stmt.where(TrabajoImpresion.punto_id == punto_id)
        if orden_id is not None:
            stmt = stmt.where(TrabajoImpresion.orden_id == orden_id)
        if estado is not None:
            stmt = stmt.where(TrabajoImpresion.estado == estado)
        # El vendedor solo ve los trabajos de hoy (hora de Guatemala) de su
        # tienda, igual que su listado de órdenes.
        if current_user.rol in ROLES_SOLO_ORDENES_DE_HOY:
            inicio, fin = limites_hoy_guatemala()
            stmt = stmt.where(TrabajoImpresion.created_at >= inicio, TrabajoImpresion.created_at < fin)
        return [_trabajo_dict(t) for t in session.execute(stmt).scalars().all()]
    finally:
        session.close()


@router.post("/trabajos/{trabajo_id}/reintentar")
def reintentar_trabajo(
    trabajo_id: int,
    current_user: TokenData = Depends(requiere_rol(*ROLES_IMPRESION_TICKET)),
):
    """Solo trabajos en ERROR. Vuelve a PENDIENTE con el mismo id y
    created_at (trazabilidad). Puede quien lo creó o la gerencia de esa
    tienda; un ABRIR_CAJON solo lo reintenta un rol de ROLES_ABRIR_CAJON."""
    session = Session()
    try:
        trabajo = session.get(TrabajoImpresion, trabajo_id)
        if trabajo is None:
            raise HTTPException(status_code=404, detail="Trabajo no encontrado")
        exigir_acceso_a_punto(current_user, trabajo.punto_id)

        es_gerencia = current_user.rol in ROLES_ABRIR_CAJON
        if trabajo.tipo == TRABAJO_TIPO_ABRIR_CAJON and not es_gerencia:
            raise HTTPException(status_code=403, detail="No autorizado para abrir el cajón")
        if not es_gerencia and trabajo.solicitado_por != current_user.user_id:
            raise HTTPException(status_code=403, detail="Solo quien lo creó o la gerencia")
        if trabajo.estado != TRABAJO_ESTADO_ERROR:
            raise HTTPException(status_code=409, detail="Solo se reintentan trabajos en error")
        if _cajon_caducado(trabajo, datetime.utcnow()):
            # Reencolarlo no serviría: caducaría en el siguiente poll.
            raise HTTPException(
                status_code=409,
                detail="Apertura de cajón caducada: use el botón Abrir cajón con motivo",
            )
        if trabajo.tipo == TRABAJO_TIPO_ABRIR_CAJON:
            punto = _get_punto_activo(session, trabajo.punto_id)
            if not punto.cajon_activo:
                raise HTTPException(status_code=409, detail="Esta tienda no tiene el cajón activo")

        trabajo.estado = TRABAJO_ESTADO_PENDIENTE
        trabajo.error = None
        trabajo.tomado_at = None
        trabajo.completado_at = None
        registrar_auditoria(
            session,
            accion="REINTENTAR_TRABAJO_IMPRESION",
            entidad="trabajo_impresion",
            entidad_id=trabajo.id,
            usuario_id=current_user.user_id,
            punto_id=trabajo.punto_id,
            detalle={"tipo": trabajo.tipo, "orden_id": trabajo.orden_id},
        )
        session.commit()
        return _trabajo_dict(trabajo)
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


@router_puntos.post("/{punto_id}/regenerar-token-agente")
def regenerar_token_agente(
    punto_id: int,
    response: Response,
    current_user: TokenData = Depends(requiere_rol(*ROLES_TOKEN_AGENTE)),
):
    """Emite un token nuevo y revoca el anterior en la misma transacción.

    El token en claro se devuelve UNA sola vez; en BD solo queda su sha256.
    Nunca se escribe en logs ni en audit_log.
    """
    session = Session()
    try:
        resolver_punto_id(session, current_user, punto_id)
        _get_punto_activo(session, punto_id)

        ahora = datetime.utcnow()
        revocados = session.execute(
            update(TokenAgente)
            .where(TokenAgente.punto_id == punto_id, TokenAgente.activo.is_(True))
            .values(activo=False, revocado_at=ahora)
        ).rowcount
        # Flush explícito: la revocación tiene que llegar a la BD antes del
        # INSERT por el índice único parcial (un token activo por tienda).
        session.flush()

        token_claro = secrets.token_urlsafe(32)
        nuevo = TokenAgente(
            punto_id=punto_id,
            token_hash=hash_token_agente(token_claro),
            activo=True,
            creado_por=current_user.user_id,
            created_at=ahora,
        )
        session.add(nuevo)
        session.flush()

        registrar_auditoria(
            session,
            accion="REGENERAR_TOKEN_AGENTE",
            entidad="token_agente",
            entidad_id=nuevo.id,
            usuario_id=current_user.user_id,
            punto_id=punto_id,
            detalle={"tokens_revocados": revocados},
        )
        session.commit()

        response.headers["Cache-Control"] = "no-store"
        return {
            "punto_id": punto_id,
            "token_id": nuevo.id,
            "token": token_claro,
            "aviso": "Copie este token ahora: no se volverá a mostrar.",
        }
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status_code=409, detail="Otra regeneración de token está en curso, intente de nuevo"
        )
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()
