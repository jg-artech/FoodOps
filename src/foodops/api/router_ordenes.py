"""APIs de órdenes"""
import logging
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from typing import List, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from foodops.core.audit import registrar_auditoria
from foodops.core.auth import (
    ROLES_TODAS_TIENDAS,
    TokenData,
    exigir_acceso_a_punto,
    exigir_punto_propio,
    get_current_user,
    requiere_rol,
    resolver_punto_id,
)
from foodops.core.config import settings
from foodops.core.permisos_ordenes import (
    ROLES_ASIGNAR_RESPONSABLE,
    ROLES_CAMBIAR_ESTADO_COCINA,
    ROLES_CANCELAR,
    ROLES_MARCAR_ENTREGADO,
    ROLES_MARCAR_LISTO,
    ROLES_MARCAR_VUELTO_ENTREGADO,
    ROLES_REASIGNAR_RESPONSABLE,
    ROLES_SIN_COBRO_EFECTIVO,
    ROLES_SOLO_IMPORTES_PROPIOS,
    ROLES_SOLO_ORDENES_DE_HOY,
    ROLES_VER_ORDENES_TODAS_FECHAS,
    exigir_operador_efectivo,
)
from foodops.utils.timeutils import hoy_local, limites_hoy_guatemala, local_day_bounds
from foodops.db.models import (
    ESTADO_COBRO_EN_ESPERA,
    ITEM_TIPO_ENTREGA,
    MOTIVO_TICKET_LIBERAR_ESPERA,
    ITEM_TIPO_PRODUCTO,
    MOTIVO_TICKET_SALIDA_DOMICILIO,
    NOMBRE_CARGO_ENTREGA,
    TOPE_CARGO_ENTREGA_DEFAULT,
    TRANSACCION_EN_ESPERA,
    VUELTO_ENTREGADO,
    VUELTO_PREPARADO,
    VUELTO_PREPARADO_MANUAL,
    DatosFacturacion,
    MetodoPago,
    Orden,
    OrdenEstado,
    OrdenItem,
    PersonalCocina,
    PuntoVenta,
    TrabajoImpresion,
    TransaccionVenta,
    TipoVenta,
    Usuario,
)
from foodops.db.models_caja import ENTREGA_PENDIENTE, EntregaEfectivo, EntregaOrden
from foodops.db.models_stock import ProductoComponente, ProductoMenu, TransaccionComponente
from foodops.domain import autorizacion_cargo
from foodops.api.router_auth import verificar_password_con_bloqueo
from foodops.domain.schemas import (
    CancelarCocinaRequest,
    CrearTransaccionRequest,
    DatosEntregaRequest,
    DatosFacturaRequest,
    EnviarCocinaRequest,
    ItemTransaccion,
    OrdenCreate,
    ResponsableCocinaRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ordenes", tags=["ordenes"])

engine = create_engine(settings.DATABASE_SYNC_URL)
Session = sessionmaker(bind=engine)

# Roles que operan órdenes dentro de una tienda (POS, cocina, reparto).
# gerente_central queda fuera a propósito: su ámbito es el abastecimiento
# entre tiendas, no el mostrador ni la cocina.
_ROLES_OPERACION = (
    "tomador_orden",
    "cocinero",
    "repartidor",
    "resp_tienda",
    "gerente_punto",
    "gerente_general",
    "admin",
)

# Estado de cobro: eje independiente de OrdenEstado (que es de cocina - ver
# docs/AUDITORIA_COBRO_EFECTIVO.md). String simple, no Enum nativo de
# Postgres, igual que el resto de "estado" sueltos del proyecto.
ESTADO_COBRO_PENDIENTE = "pendiente_recibir"
ESTADO_COBRO_COBRADA = "cobrada"

# Puede confirmar la recepción de efectivo de una orden, y por eso también
# puede cancelar una orden ya cobrada (ver actualizar_estado_orden) - el
# vendedor no puede ninguna de las dos cosas. Mismo set de roles que
# ROLES_ABRIR_CAJON en router_impresion.py: quien confirma el cobro es quien
# dispara la apertura automática del cajón (ver confirmar_cobro_efectivo y
# docs/DISENO_IMPRESION.md §2, §7). Se mantienen como dos constantes para que
# un cambio de permisos de impresión no altere quién confirma cobros.
_ROLES_CONFIRMAR_COBRO = ("resp_tienda", "gerente_punto", "gerente_general", "admin")

# Pueden capturar datos de factura: cualquier vendedor (mismo conjunto que
# ROLES_IMPRESION_TICKET de router_impresion.py) más quien confirma cobros.
# No se importa de router_impresion porque ese módulo importa de este; una
# prueba verifica que coincidan. tomador_orden solo crea la fila (al cobrar):
# si ya existe, editarla es exclusivo de _ROLES_CONFIRMAR_COBRO.
_ROLES_CAPTURA_FACTURA = ("tomador_orden",) + _ROLES_CONFIRMAR_COBRO

_CAMPOS_FISCALES = ("requiere_factura", "nit", "nombre_fiscal", "direccion_fiscal")


def _enmascarar_nit(nit):
    """Para audit_log: solo los últimos 3 caracteres."""
    if not nit:
        return nit
    return "***" + nit[-3:]


def _datos_factura_dict(df):
    if df is None:
        return None
    return {
        "requiere_factura": df.requiere_factura,
        "nit": df.nit,
        "nombre_fiscal": df.nombre_fiscal,
        "direccion_fiscal": df.direccion_fiscal,
        "factura_generada": df.factura_generada,
        "factura_generada_por": df.factura_generada_por,
        "factura_generada_at": str(df.factura_generada_at) if df.factura_generada_at else None,
        "capturado_por": df.capturado_por,
        "capturado_at": str(df.capturado_at) if df.capturado_at else None,
        "actualizado_por": df.actualizado_por,
        "actualizado_at": str(df.actualizado_at) if df.actualizado_at else None,
    }


def _datos_factura_por_orden(session, orden_ids):
    """Una sola consulta para todas las órdenes de un listado."""
    if not orden_ids:
        return {}
    filas = session.execute(
        select(DatosFacturacion).where(DatosFacturacion.orden_id.in_(orden_ids))
    ).scalars().all()
    return {f.orden_id: _datos_factura_dict(f) for f in filas}


def vuelto_pendiente_de_entregar(o: Orden) -> bool:
    """La orden en efectivo tiene vuelto que el cliente aún no recibió
    (migración 019). Solo cuenta en el flujo por lote: órdenes todavía
    pendientes de recibir, o cobradas por una entrega (vuelto_monto). Las
    cobradas antes con confirmar-cobro no tienen vuelto_monto y quedan fuera."""
    if o.metodo_pago != MetodoPago.EFECTIVO or o.dinero_recibido is None:
        return False
    if not o.vuelto or float(o.vuelto) <= 0:
        return False
    en_flujo_por_lote = o.estado_cobro == ESTADO_COBRO_PENDIENTE or o.vuelto_monto is not None
    return en_flujo_por_lote and o.vuelto_estado != VUELTO_ENTREGADO


def cobra_al_entregar(o: Orden) -> bool:
    """Domicilio en efectivo (2026-12-15): el piloto cobra al dejar la orden y
    trae el dinero después. La orden pasa a listo y a entregado sin cobro
    confirmado; el efectivo entra con la entrega por lote del vendedor, y el
    cierre de caja sigue bloqueado mientras la orden esté pendiente de recibir.
    Para llevar no cambia."""
    return bool(o.es_domicilio) and o.metodo_pago == MetodoPago.EFECTIVO


def salida_domicilio_impresa(session, orden_id: int) -> bool:
    """¿Ya se encoló el ticket de salida de esta orden a domicilio? Desde el
    2026-12-19 ya no se encola: queda para las órdenes liberadas antes, que
    no deben imprimir otro papel al confirmar su efectivo."""
    return session.execute(
        select(TrabajoImpresion.id).where(
            TrabajoImpresion.orden_id == orden_id,
            TrabajoImpresion.motivo == MOTIVO_TICKET_SALIDA_DOMICILIO,
        )
    ).first() is not None


def domicilio_salio_sin_cobro(o: Orden) -> bool:
    """Domicilio en efectivo que salió (o está por salir) sin el cobro
    confirmado: el pago todavía no se confirma, o la orden ya está en listo o
    entregado. Al marcarla LISTO no se imprime nada (2026-12-19): su vuelto
    se prepara a mano en Caja y al confirmar su efectivo no sale papel, porque
    el ticket lo imprime quien la tomó."""
    return cobra_al_entregar(o) and (
        o.estado_cobro == ESTADO_COBRO_PENDIENTE or o.estado in (OrdenEstado.LISTO, OrdenEstado.ENTREGADO)
    )


def es_pasa_a_recoger(o: Orden) -> bool:
    """Cliente que pasa a recoger: en espera o ya enviada a cocina desde ahí
    (migración 023)."""
    return o.estado == OrdenEstado.EN_ESPERA or o.enviada_cocina_at is not None


def ticket_espera_confirmacion(o: Orden) -> bool:
    """Orden de un cliente que pasa a recoger con el pago sin confirmar: no se
    imprime su ticket (ni el vendedor ni nadie); sale una sola vez cuando el
    responsable confirma el efectivo (decisión de Jorge, 2026-12-19). Con
    tarjeta o transferencia queda cobrada al cobrarla y se imprime como
    siempre. Domicilio no entra: quien la tomó imprime su ticket."""
    return es_pasa_a_recoger(o) and o.estado_cobro != ESTADO_COBRO_COBRADA


def _preparar_salida_domicilio(session, orden: Orden, usuario_id: int) -> None:
    """Al marcar LISTO una orden a domicilio en efectivo sin cobrar: fija el
    vuelto (el cajero se lo da al piloto antes de salir y lo marca preparado
    a mano en Caja). No imprime nada (2026-12-19; antes salía aquí un papel
    con motivo salida_domicilio y el responsable lo veía repetido, porque el
    ticket ya lo había impreso quien tomó la orden)."""
    vuelto = Decimal("0")
    if orden.dinero_recibido is not None and orden.vuelto:
        vuelto = max(Decimal(str(orden.vuelto)), Decimal("0"))
    if vuelto > 0 and orden.vuelto_monto is None:
        orden.vuelto_monto = vuelto
    session.flush()
    registrar_auditoria(
        session,
        accion="LIBERAR_DOMICILIO_SIN_COBRO",
        entidad="orden",
        entidad_id=orden.id,
        usuario_id=usuario_id,
        punto_id=orden.punto_id,
        detalle={
            "numero_orden": orden.numero_orden,
            "total": float(orden.total),
            "recibido": float(orden.dinero_recibido) if orden.dinero_recibido is not None else None,
            "vuelto": float(vuelto),
        },
    )


def _orden_dict(
    o, items, tomada_por_nombre=None, punto_nombre=None, confirmado_por_nombre=None,
    datos_factura=None,
):
    return {
        "id": o.id,
        "numero_orden": o.numero_orden,
        "estado": o.estado.value,
        "total": float(o.total),
        "cliente_nombre": o.cliente_nombre,
        "cliente_telefono": o.cliente_telefono,
        "cliente_direccion": o.cliente_direccion,
        "es_domicilio": o.es_domicilio,
        "notas_especiales": o.notas_especiales,
        "metodo_pago": o.metodo_pago.value if o.metodo_pago else None,
        "dinero_recibido": float(o.dinero_recibido) if o.dinero_recibido else None,
        "vuelto": float(o.vuelto) if o.vuelto else None,
        "created_at": str(o.created_at),
        "tomada_por": o.tomada_por,
        "tomada_por_nombre": tomada_por_nombre,
        "punto_id": o.punto_id,
        "punto_nombre": punto_nombre,
        # Eje de cobro, independiente de "estado" (cocina) - ver
        # docs/AUDITORIA_COBRO_EFECTIVO.md.
        "estado_cobro": o.estado_cobro,
        "monto_recibido": float(o.monto_recibido) if o.monto_recibido is not None else None,
        "vuelto_entregado": float(o.vuelto_entregado) if o.vuelto_entregado is not None else None,
        "confirmado_por": o.confirmado_por,
        "confirmado_por_nombre": confirmado_por_nombre,
        "confirmado_at": str(o.confirmado_at) if o.confirmado_at else None,
        # Vuelto por orden (migración 019): lo prepara el cajero al confirmar
        # la entrega y se entrega al cliente con el paquete.
        "vuelto_estado": o.vuelto_estado,
        "vuelto_monto": float(o.vuelto_monto) if o.vuelto_monto is not None else None,
        "vuelto_pendiente_entregar": vuelto_pendiente_de_entregar(o),
        # Responsable de cocina (migración 016): id y nombre actual.
        "responsable_cocina": (
            {"id": o.responsable_cocina.id, "nombre": o.responsable_cocina.nombre}
            if o.responsable_cocina is not None
            else None
        ),
        "en_preparacion_at": str(o.en_preparacion_at) if o.en_preparacion_at else None,
        # Orden que estuvo en espera (023): hora en que se cobró y se envió a cocina.
        "enviada_cocina_at": str(o.enviada_cocina_at) if o.enviada_cocina_at else None,
        "exige_responsable_cocina": bool(o.exige_responsable_cocina),
        # Objeto de _datos_factura_dict, o None si la orden no tiene fila
        # (equivale a requiere_factura = false).
        "datos_factura": datos_factura,
        "items": [
            {
                "producto": i.producto,
                "cantidad": i.cantidad,
                "precio_unitario": float(i.precio_unitario),
                "subtotal": float(i.subtotal),
                "especiales": i.especiales,
                # "producto" | "entrega" (cargo de entrega, migración 014).
                "tipo": i.tipo or ITEM_TIPO_PRODUCTO,
            }
            for i in items
        ],
    }


# Reintentos para numero_orden. El número visible es ORD-{punto}-{segundo};
# solo si otra orden de la misma tienda ya tomó ese número (mismo segundo) se
# agrega un sufijo corto: -2, -3, ... -9. Las órdenes normales no cambian.
_MAX_INTENTOS_NUMERO = 9
_RESTRICCION_NUMERO = "uq_ordenes_punto_numero"


def _es_choque_de_numero(error: IntegrityError) -> bool:
    diag = getattr(error.orig, "diag", None)
    nombre = getattr(diag, "constraint_name", None)
    if nombre is not None:
        return nombre == _RESTRICCION_NUMERO
    return _RESTRICCION_NUMERO in str(error.orig)


def _insertar_con_numero_unico(session, orden: Orden, numero_base: str) -> None:
    """Inserta la orden con numero_base o, si choca, con numero_base-N.

    Solo el INSERT de la orden va en el SAVEPOINT: si choca, se deshace ese
    INSERT y nada más. Items, auditoría y autorización del cargo se escriben
    después, en la transacción externa, con el número ya definitivo.
    """
    for intento in range(1, _MAX_INTENTOS_NUMERO + 1):
        orden.numero_orden = numero_base if intento == 1 else f"{numero_base}-{intento}"
        try:
            with session.begin_nested():
                session.add(orden)
                session.flush()
            return
        except IntegrityError as e:
            if not _es_choque_de_numero(e):
                raise
            logger.warning(
                "numero_orden %s ya existe en la tienda %s (intento %d de %d)",
                orden.numero_orden, orden.punto_id, intento, _MAX_INTENTOS_NUMERO,
            )
    raise HTTPException(
        status_code=409,
        detail="No se pudo asignar un número de orden único. Intenta de nuevo.",
    )


@router.post("/")
def crear_orden(
    orden: OrdenCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_OPERACION)),
):
    """Crear nueva orden. punto_id y tomada_por vienen del token, nunca del cliente."""
    session = Session()
    try:
        # Antes de exigir tienda: la regla vale tenga o no tienda el usuario.
        if orden.metodo_pago == MetodoPago.EFECTIVO and current_user.rol in ROLES_SIN_COBRO_EFECTIVO:
            raise HTTPException(
                status_code=422,
                detail="Tu rol no cobra en efectivo: el efectivo lo cobra un vendedor de la tienda",
            )
        punto_id = exigir_punto_propio(current_user)
        # La tienda va en el número: con 3 tiendas vendiendo a la vez, un
        # sello de segundos no basta para que el número del ticket sea único.
        numero_orden = f"ORD-{punto_id}-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"

        # Cargo de entrega (a lo sumo uno, solo en domicilio: lo valida
        # OrdenCreate). Nombre y cantidad los fija el servidor; el monto va en
        # precio_unitario.
        cargo = next((i for i in orden.items if i.tipo == ITEM_TIPO_ENTREGA), None)
        tope = None
        requiere_autorizacion = False
        if cargo is not None:
            cargo.producto = NOMBRE_CARGO_ENTREGA
            cargo.cantidad = 1
            punto_tope = session.get(PuntoVenta, punto_id)
            tope = Decimal(str(
                punto_tope.tope_cargo_entrega
                if punto_tope is not None and punto_tope.tope_cargo_entrega is not None
                else TOPE_CARGO_ENTREGA_DEFAULT
            ))
            requiere_autorizacion = (
                cargo.precio_unitario > tope and current_user.rol not in _ROLES_CONFIRMAR_COBRO
            )
            if requiere_autorizacion and not orden.autorizacion_cargo:
                raise HTTPException(
                    status_code=403,
                    detail=f"El cargo de entrega supera el tope de la tienda (Q{tope}); requiere autorización de un responsable",
                )

        # Total calculado en el servidor (incluye el cargo de entrega); el
        # cliente no manda total. Decimal para no acumular error de float.
        total = float(sum(
            (Decimal(item.cantidad) * item.precio_unitario for item in orden.items),
            Decimal("0"),
        ))

        nueva_orden = Orden(
            punto_id=punto_id,
            numero_orden=numero_orden,
            cliente_nombre=orden.cliente_nombre,
            cliente_telefono=orden.cliente_telefono,
            cliente_direccion=orden.cliente_direccion,
            # Una orden en espera no tiene método hasta enviarse a cocina.
            metodo_pago=MetodoPago(orden.metodo_pago) if orden.metodo_pago is not None else None,
            total=total,
            es_domicilio=orden.es_domicilio,
            notas_especiales=orden.notas_especiales,
            dinero_recibido=float(orden.dinero_recibido) if orden.dinero_recibido is not None else None,
            vuelto=float(orden.vuelto) if orden.vuelto is not None else None,
            # En espera (el cliente paga al llegar a recogerla): no va a
            # Cocina hasta POST /{id}/enviar-cocina.
            estado=OrdenEstado.EN_ESPERA if orden.en_espera else OrdenEstado.PENDIENTE,
            # En efectivo, el cobro queda pendiente de que el responsable
            # confirme lo que recibió de verdad (ver confirmar_cobro_efectivo
            # más abajo). Tarjeta/transferencia se confirman al momento, no
            # hay entrega física de efectivo que esperar.
            estado_cobro=(
                ESTADO_COBRO_EN_ESPERA
                if orden.en_espera
                else ESTADO_COBRO_PENDIENTE
                if orden.metodo_pago == MetodoPago.EFECTIVO
                else ESTADO_COBRO_COBRADA
            ),
            tomada_por=current_user.user_id,
        )
        _insertar_con_numero_unico(session, nueva_orden, numero_orden)
        numero_orden = nueva_orden.numero_orden

        items_creados = []
        for item in orden.items:
            orden_item = OrdenItem(
                orden_id=nueva_orden.id,
                producto=item.producto,
                cantidad=item.cantidad,
                precio_unitario=float(item.precio_unitario),
                subtotal=item.cantidad * float(item.precio_unitario),
                especiales=item.especiales,
                tipo=item.tipo,
            )
            session.add(orden_item)
            items_creados.append(orden_item)

        if cargo is not None:
            # Sobre el tope: el autorizador es quien crea la orden si ya es
            # responsable, o el del token (validado y consumido aquí, en la
            # misma transacción que la orden: si algo falla, no se gasta).
            autorizado_por = None
            if cargo.precio_unitario > tope:
                if requiere_autorizacion:
                    autorizado_por = autorizacion_cargo.validar_y_consumir(
                        session,
                        orden.autorizacion_cargo,
                        punto_id=punto_id,
                        monto=cargo.precio_unitario,
                        usuario_id=current_user.user_id,
                        orden_id=nueva_orden.id,
                    )
                else:
                    autorizado_por = current_user.user_id
            # TODO(cargo de entrega): cuando exista la edición de órdenes,
            # auditar también el cambio y la eliminación del cargo, con el
            # mismo formato antes/después.
            # Decisión (2026-11-07): el repartidor recibe el dinero del cargo
            # y lo entrega al cobrador. El cargo va en el total de la orden,
            # se cobra con su mismo método de pago y se confirma junto con el
            # cobro (confirmar-cobro audita el concepto). La caja no cierra
            # con órdenes sin liquidar.
            registrar_auditoria(
                session,
                accion="CARGO_ENTREGA_REGISTRADO",
                entidad="orden",
                entidad_id=nueva_orden.id,
                usuario_id=current_user.user_id,
                punto_id=punto_id,
                detalle={
                    "numero_orden": numero_orden,
                    "antes": {"monto": None},
                    "despues": {"monto": autorizacion_cargo.monto_texto(cargo.precio_unitario)},
                    "tope_vigente": autorizacion_cargo.monto_texto(tope),
                    "sobre_tope": cargo.precio_unitario > tope,
                    "autorizado_por": autorizado_por,
                },
            )

        registrar_auditoria(
            session,
            accion="CREAR_ORDEN",
            entidad="orden",
            entidad_id=nueva_orden.id,
            usuario_id=current_user.user_id,
            punto_id=current_user.punto_id,
            detalle={
                "numero_orden": numero_orden,
                "total": total,
                "estado_cobro": nueva_orden.estado_cobro,
            },
        )
        session.commit()
        punto = session.get(PuntoVenta, punto_id)
        return _orden_dict(
            nueva_orden,
            items_creados,
            tomada_por_nombre=current_user.username,
            punto_nombre=punto.nombre if punto else None,
        )
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/")
def listar_ordenes(
    current_user: TokenData = Depends(get_current_user),
    punto_id: Optional[int] = Query(default=None),
    estado_cobro: Optional[str] = Query(default=None),
    periodo: Optional[Literal["hoy", "todas"]] = Query(default=None),
    estado: Optional[List[str]] = Query(default=None),
):
    """
    Listar órdenes del punto de venta del usuario autenticado.

    estado (repetible, p. ej. ?estado=pendiente&estado=preparando): solo las
    órdenes en esos estados; un valor desconocido da 422. Cocina pide solo
    las suyas: sin filtro, el listado trae todas las órdenes de la tienda
    desde el principio (3,656 y ~4 MB el 2026-12-29), y Cocina lo pedía cada
    2 segundos hasta dejar al servidor sin memoria.

    periodo (pantalla de Órdenes): "hoy" = solo las de hoy en hora de
    Guatemala; "todas" = todas las fechas, solo para
    ROLES_VER_ORDENES_TODAS_FECHAS (los demás, 403). Sin periodo, el
    listado no se filtra por fecha: Cocina, Cobros pendientes y el cierre
    de caja necesitan ver órdenes abiertas de días anteriores.
    Solo GERENTE_GENERAL y ADMIN pueden pasar ?punto_id= para ver otra tienda,
    o quitarlo para ver todas (antes caía en silencio a la tienda propia del
    usuario en vez de "todas" - ver AUDITORIA_MULTITIENDA.md, bug reportado
    2026-10-18: el selector de "Todas las tiendas" del frontend nunca
    mostraba realmente todas, solo la tienda de casa del usuario).
    Para el resto, pedir otra tienda es 403 (antes se ignoraba en silencio).

    ROLES_SOLO_ORDENES_DE_HOY (vendedor): además, solo las órdenes de hoy en
    hora de Guatemala, sin parámetro que lo cambie.
    ROLES_SOLO_IMPORTES_PROPIOS (vendedor): "total" solo en las órdenes que
    tomó él; en las demás, total = null y total_oculto = true, y cada item
    sale con precio_unitario = null y subtotal = null. Excepción: una orden
    en espera sin cobrar va con sus importes, porque cualquier vendedor la
    cobra cuando llega el cliente y todavía no es venta (2026-12-19).
    """
    # Este endpoint no exige rol (lo usan cocina y reparto), así que la
    # resolución general de core.auth (que trata a gerente_central como
    # "ve todas las tiendas" para efectos de abastecimiento) se quedaría
    # corta aquí: gerente_central podría leer órdenes de cualquier tienda
    # pasando ?punto_id=, que es justo el alcance que no debe tener (su
    # ámbito es abastecimiento, no el detalle de órdenes de otra tienda).
    if punto_id is not None and current_user.rol not in ROLES_TODAS_TIENDAS:
        raise HTTPException(status_code=403, detail="No autorizado para esa tienda")
    if periodo == "todas" and current_user.rol not in ROLES_VER_ORDENES_TODAS_FECHAS:
        raise HTTPException(status_code=403, detail="No autorizado para ver órdenes de otras fechas")
    estados_filtro = None
    if estado:
        try:
            estados_filtro = {OrdenEstado(e) for e in estado}
        except ValueError:
            raise HTTPException(status_code=422, detail="Estado de orden no válido")

    session = Session()
    try:
        effective_punto_id = resolver_punto_id(session, current_user, punto_id, permitir_todas=True)
        stmt = select(Orden).order_by(Orden.created_at.desc())
        if effective_punto_id is not None:
            stmt = stmt.where(Orden.punto_id == effective_punto_id)
        if current_user.rol in ROLES_SOLO_ORDENES_DE_HOY or periodo == "hoy":
            inicio, fin = limites_hoy_guatemala()
            stmt = stmt.where(Orden.created_at >= inicio, Orden.created_at < fin)
        # Para la pantalla de "Cobros pendientes": pedir solo las que
        # todavía no se confirmaron, en vez de traer toda la tienda y
        # filtrar en el navegador.
        if estado_cobro is not None:
            stmt = stmt.where(Orden.estado_cobro == estado_cobro)
        if estados_filtro:
            stmt = stmt.where(Orden.estado.in_(estados_filtro))
        ordenes = session.execute(stmt).scalars().all()

        # Mapa de nombres de tienda: con "todas las tiendas" las órdenes
        # pueden venir de cualquier punto, así que no alcanza con resolver
        # uno solo como antes.
        nombres_punto = {p.id: p.nombre for p in session.execute(select(PuntoVenta)).scalars()}

        usuario_ids = {o.tomada_por for o in ordenes if o.tomada_por}
        nombres_por_usuario = {}
        if usuario_ids:
            usuarios = session.execute(
                select(Usuario).where(Usuario.id.in_(usuario_ids))
            ).scalars().all()
            nombres_por_usuario = {u.id: (u.nombre_completo or u.username) for u in usuarios}

        datos_factura = _datos_factura_por_orden(session, [o.id for o in ordenes])

        solo_importes_propios = current_user.rol in ROLES_SOLO_IMPORTES_PROPIOS
        # Los items de todas las órdenes en una sola consulta (antes, una
        # por orden).
        items_por_orden = {}
        if ordenes:
            for item in session.execute(
                select(OrdenItem)
                .where(OrdenItem.orden_id.in_([o.id for o in ordenes]))
                .order_by(OrdenItem.id)
            ).scalars():
                items_por_orden.setdefault(item.orden_id, []).append(item)

        result = []
        for o in ordenes:
            items = items_por_orden.get(o.id, [])
            d = _orden_dict(
                o, items,
                tomada_por_nombre=nombres_por_usuario.get(o.tomada_por),
                punto_nombre=nombres_punto.get(o.punto_id),
                datos_factura=datos_factura.get(o.id),
            )
            if (solo_importes_propios and o.tomada_por != current_user.user_id
                    and not _en_espera_sin_cobrar(o)):
                d["total"] = None
                d["total_oculto"] = True
                # Recibido y vuelto también permiten reconstruir el total.
                d["dinero_recibido"] = None
                d["vuelto"] = None
                d["vuelto_monto"] = None
                # Los importes de cada item permiten reconstruir el total.
                for item in d["items"]:
                    item["precio_unitario"] = None
                    item["subtotal"] = None
            result.append(d)
        return result
    finally:
        session.close()


# Quién puede pedir cada estado destino por PUT /status. "cancelado" no
# está: se cancela solo por POST /cancelar-cocina o POST /cancelar, con
# motivo y contraseña.
_ROLES_POR_ESTADO_DESTINO = {
    OrdenEstado.PENDIENTE: ROLES_MARCAR_LISTO,
    OrdenEstado.PREPARANDO: ROLES_MARCAR_LISTO,
    OrdenEstado.LISTO: ROLES_MARCAR_LISTO,
    OrdenEstado.ENTREGADO: ROLES_MARCAR_ENTREGADO,
}


# Sin responsable de cocina no se pasa a listo ni a entregado (la entrega
# directa sería una salida a la regla). Las órdenes anteriores a la migración
# 016 (exige_responsable_cocina = false) se cierran sin él.
_ESTADOS_QUE_EXIGEN_RESPONSABLE = (OrdenEstado.LISTO, OrdenEstado.ENTREGADO)
# Sin cobro confirmado la orden no se libera: no pasa a listo ni a entregado
# en ningún método de pago (decisión del 2026-12-10). Preparando y asignar
# responsable siguen permitidos: cocina prepara mientras el vendedor entrega
# el efectivo; la orden pasa a cobrada al confirmarse su entrega por lote.
# Excepción: domicilio en efectivo (cobra_al_entregar).
_ESTADOS_QUE_EXIGEN_COBRO = (OrdenEstado.LISTO, OrdenEstado.ENTREGADO)
# Una orden en espera no está en Cocina: no se prepara, no se le asigna
# responsable ni cambia de estado hasta enviarse (POST /{id}/enviar-cocina).
MSG_ORDEN_EN_ESPERA = (
    "La orden está en espera: va a cocina cuando el cliente llega, la paga "
    "y el vendedor la envía"
)
# Con la orden en estos estados ya no se cambia el responsable.
_ESTADOS_SIN_CAMBIO_DE_RESPONSABLE = (OrdenEstado.LISTO, OrdenEstado.ENTREGADO, OrdenEstado.CANCELADO)


@router.put("/{orden_id}/responsable-cocina")
def asignar_responsable_cocina(
    orden_id: int,
    body: ResponsableCocinaRequest,
    current_user: TokenData = Depends(requiere_rol(*ROLES_ASIGNAR_RESPONSABLE)),
):
    """Asigna quién prepara la orden. Orden de validaciones: orden existe
    (404) -> tienda del usuario (403) -> estado listo/entregado/cancelado (409)
    -> personal existe (404) y es de la tienda de la orden (403) -> activo (422)
    -> el cocinero solo asigna si la orden no tiene responsable (403).

    Sin vínculo entre usuario y personal (decisión del 2026-11-25): el cocinero
    elige a cualquier persona activa de su tienda; reasignar es de gerencia.
    La primera asignación registra en_preparacion_at, y si la orden está en
    pendiente la pasa a preparando.
    """
    session = Session()
    try:
        orden = session.get(Orden, orden_id)
        if not orden:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        exigir_acceso_a_punto(current_user, orden.punto_id)
        if orden.estado == OrdenEstado.EN_ESPERA:
            raise HTTPException(status_code=409, detail=MSG_ORDEN_EN_ESPERA)
        if orden.estado in _ESTADOS_SIN_CAMBIO_DE_RESPONSABLE:
            raise HTTPException(
                status_code=409,
                detail=f"La orden está {orden.estado.value}: ya no se puede cambiar el responsable de cocina",
            )
        persona = session.get(PersonalCocina, body.personal_id)
        if not persona:
            raise HTTPException(status_code=404, detail="Personal de cocina no encontrado")
        if persona.punto_id != orden.punto_id:
            raise HTTPException(status_code=403, detail="Ese personal de cocina pertenece a otra tienda")
        if not persona.activo:
            raise HTTPException(status_code=422, detail=f"{persona.nombre} está inactivo en el personal de cocina")
        reasigna = orden.responsable_cocina_id is not None and orden.responsable_cocina_id != persona.id
        if reasigna and current_user.rol not in ROLES_REASIGNAR_RESPONSABLE:
            raise HTTPException(
                status_code=403,
                detail="Solo un responsable o gerente puede cambiar el responsable de cocina",
            )

        antes = (
            {"id": orden.responsable_cocina.id, "nombre": orden.responsable_cocina.nombre}
            if orden.responsable_cocina is not None
            else None
        )
        estado_previo = orden.estado.value
        if orden.responsable_cocina_id != persona.id:
            orden.responsable_cocina_id = persona.id
            if orden.en_preparacion_at is None:
                orden.en_preparacion_at = datetime.utcnow()
            if orden.estado == OrdenEstado.PENDIENTE:
                orden.estado = OrdenEstado.PREPARANDO
            registrar_auditoria(
                session,
                accion="ORDEN_RESPONSABLE_COCINA_ASIGNADO",
                entidad="orden",
                entidad_id=orden.id,
                usuario_id=current_user.user_id,
                punto_id=orden.punto_id,
                detalle={
                    "numero_orden": orden.numero_orden,
                    "antes": antes,
                    "despues": {"id": persona.id, "nombre": persona.nombre},
                    "estado_previo": estado_previo,
                    "estado_nuevo": orden.estado.value,
                },
            )
            session.commit()
            session.refresh(orden)
        return {
            "id": orden.id,
            "numero_orden": orden.numero_orden,
            "estado": orden.estado.value,
            "responsable_cocina": {"id": orden.responsable_cocina.id, "nombre": orden.responsable_cocina.nombre},
            "en_preparacion_at": str(orden.en_preparacion_at) if orden.en_preparacion_at else None,
        }
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


@router.put("/{orden_id}/status")
def actualizar_estado_orden(
    orden_id: int,
    data: dict,
    current_user: TokenData = Depends(get_current_user),
):
    """Cambiar el estado de cocina de una orden (solo de la tienda del usuario).

    - "cancelado": 409 para todos los roles; se usa /cancelar-cocina o /cancelar.
    - Rol fuera de ROLES_CAMBIAR_ESTADO_COCINA (p.ej. el vendedor): 403.
    - preparando/listo/pendiente: ROLES_MARCAR_LISTO; entregado:
      ROLES_MARCAR_ENTREGADO (el repartidor solo entrega).
    - Una orden cancelada no se reactiva: 409.
    - Una orden en espera no cambia de estado (409) y ninguna vuelve a
      en_espera (409): sale de la espera solo por POST /{id}/enviar-cocina.
    - listo/entregado sin cobro confirmado (estado_cobro distinto de
      cobrada): 409, en cualquier método de pago, salvo domicilio en efectivo
      (cobra_al_entregar). Al pasar esa orden a listo sin cobro se fija su
      vuelto, sin imprimir nada (_preparar_salida_domicilio): su ticket sale
      al confirmar el efectivo.
    """
    nuevo_estado = data.get("estado")
    try:
        nuevo_estado_enum = OrdenEstado(nuevo_estado)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Estado inválido: {nuevo_estado}")

    if nuevo_estado_enum == OrdenEstado.CANCELADO:
        raise HTTPException(
            status_code=409,
            detail=(
                "Para cancelar una orden usa Cancelar en Cocina (/cancelar-cocina) "
                "o en Órdenes del POS (/cancelar), con motivo y contraseña"
            ),
        )
    if nuevo_estado_enum == OrdenEstado.EN_ESPERA:
        raise HTTPException(status_code=409, detail="Una orden no vuelve a quedar en espera")
    if current_user.rol not in ROLES_CAMBIAR_ESTADO_COCINA:
        raise HTTPException(status_code=403, detail="No autorizado para cambiar el estado de cocina")
    if current_user.rol not in _ROLES_POR_ESTADO_DESTINO[nuevo_estado_enum]:
        raise HTTPException(
            status_code=403,
            detail=f"No autorizado para marcar la orden como {nuevo_estado_enum.value}",
        )

    session = Session()
    try:
        orden = session.get(Orden, orden_id)
        if not orden:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        exigir_acceso_a_punto(current_user, orden.punto_id)
        if orden.estado == OrdenEstado.CANCELADO:
            raise HTTPException(status_code=409, detail="La orden está cancelada y no se puede reactivar")
        if orden.estado == OrdenEstado.EN_ESPERA:
            raise HTTPException(status_code=409, detail=MSG_ORDEN_EN_ESPERA)
        if (
            nuevo_estado_enum in _ESTADOS_QUE_EXIGEN_COBRO
            and orden.estado_cobro != ESTADO_COBRO_COBRADA
            and not cobra_al_entregar(orden)
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"La orden no está cobrada: no se puede marcar como {nuevo_estado_enum.value} "
                    "hasta que se confirme la entrega de efectivo"
                ),
            )
        if (
            nuevo_estado_enum in _ESTADOS_QUE_EXIGEN_RESPONSABLE
            and orden.exige_responsable_cocina
            and orden.responsable_cocina_id is None
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Asigna un responsable de cocina antes de marcar la orden como "
                    f"{nuevo_estado_enum.value}"
                ),
            )
        if nuevo_estado_enum == OrdenEstado.ENTREGADO and vuelto_pendiente_de_entregar(orden):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"La orden tiene vuelto de Q{float(orden.vuelto):,.2f} sin entregar: "
                    "marca primero \"Vuelto entregado\""
                ),
            )

        estado_anterior = orden.estado
        orden.estado = nuevo_estado_enum
        if (
            nuevo_estado_enum == OrdenEstado.LISTO
            and estado_anterior != OrdenEstado.LISTO
            and cobra_al_entregar(orden)
            and orden.estado_cobro == ESTADO_COBRO_PENDIENTE
        ):
            _preparar_salida_domicilio(session, orden, current_user.user_id)
        session.commit()
        return {"id": orden.id, "numero_orden": orden.numero_orden, "estado": orden.estado.value}
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


# Además de quien la tomó, cobran y envían una orden en espera estos roles:
# el cliente que pasa a recoger llega con cualquier vendedor, y el que la
# tomó (domicilio, por teléfono) puede no estar. Cualquier vendedor de la
# tienda la cobra (decisión de Jorge, 2026-12-19; antes solo quien la tomó y
# el responsable). Cocina y reparto no cobran.
ROLES_ENVIAR_EN_ESPERA_AJENA = ("tomador_orden", "resp_tienda", "gerente_punto", "gerente_general", "admin")


def _en_espera_sin_cobrar(o: Orden) -> bool:
    """Orden en espera que el cliente todavía no paga: no es venta, así que
    su total no revela lo vendido."""
    return o.estado == OrdenEstado.EN_ESPERA and o.estado_cobro == ESTADO_COBRO_EN_ESPERA


def _activar_transacciones_en_espera(session, orden: Orden, ahora: datetime) -> int:
    """Las transacciones de una orden en espera pasan a venta al enviarla a
    cocina: toman el método de pago, cuentan desde ahora y registran sus
    componentes (el inventario se descuenta al prepararla, no al tomarla).
    Un componente que ya no cuadra con la receta no frena el envío: queda en
    el log, como cualquier venta no depende del inventario."""
    transacciones = session.execute(
        select(TransaccionVenta).where(
            TransaccionVenta.orden_id == orden.id,
            TransaccionVenta.estado == TRANSACCION_EN_ESPERA,
        )
    ).scalars().all()
    for t in transacciones:
        t.metodo_pago = orden.metodo_pago.value
        t.estado = "completada"
        t.created_at = ahora
        try:
            items = [ItemTransaccion(**d) for d in (t.items_json or [])]
            with session.begin_nested():
                _registrar_componentes_transaccion(session, t.id, items)
        except Exception:
            logger.exception(
                "Orden %s: no se registraron los componentes de la transacción %s al enviarla a cocina",
                orden.numero_orden, t.id,
            )
    return len(transacciones)


@router.post("/{orden_id}/enviar-cocina")
def enviar_a_cocina(
    orden_id: int,
    body: EnviarCocinaRequest,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_OPERACION)),
):
    """El cliente de una orden en espera llegó y pagó (migración 023): se fija
    el método de pago y la orden pasa a pendiente, ya visible en Cocina.
    Con preparar_despues (el cliente la quiere más tarde) queda en espera, ya
    cobrada, hasta que el responsable la envía (POST /{id}/liberar-cocina).

    Validaciones: orden existe (404) -> tienda (403) -> está en espera y sin
    cobrar (409) -> la cobra quien la tomó o ROLES_ENVIAR_EN_ESPERA_AJENA,
    que incluye a cualquier vendedor de la tienda (403 a cocina y reparto)
    -> admin y gerente general no cobran en efectivo (422) -> el efectivo
    recibido alcanza para el total (422). Si dos la cobran a la vez, el
    segundo recibe 409 (la fila se bloquea al leerla).

    Desde aquí sigue el flujo de siempre: en efectivo queda pendiente de
    recibir y entra en "Efectivo en mano" de quien la cobra (si no es quien
    la tomó, la orden pasa a su nombre); con tarjeta o transferencia queda
    cobrada. Sus transacciones pasan a venta (_activar_transacciones_en_espera).
    """
    session = Session()
    try:
        orden = session.get(Orden, orden_id, with_for_update=True)
        if not orden:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        exigir_acceso_a_punto(current_user, orden.punto_id)
        if orden.estado != OrdenEstado.EN_ESPERA:
            raise HTTPException(status_code=409, detail="La orden ya no está en espera")
        if orden.estado_cobro != ESTADO_COBRO_EN_ESPERA:
            raise HTTPException(
                status_code=409,
                detail="La orden ya está cobrada: la envía a cocina el responsable",
            )
        if orden.tomada_por != current_user.user_id and current_user.rol not in ROLES_ENVIAR_EN_ESPERA_AJENA:
            raise HTTPException(
                status_code=403,
                detail="Tu rol no cobra órdenes en espera: la cobra un vendedor o el responsable de la tienda",
            )
        efectivo = body.metodo_pago == MetodoPago.EFECTIVO
        if efectivo and current_user.rol in ROLES_SIN_COBRO_EFECTIVO:
            raise HTTPException(
                status_code=422,
                detail="Tu rol no cobra en efectivo: el efectivo lo cobra un vendedor de la tienda",
            )
        total = Decimal(str(orden.total))
        recibido = body.dinero_recibido
        if recibido is not None and recibido < total:
            raise HTTPException(
                status_code=422,
                detail=f"El efectivo recibido (Q{recibido:,.2f}) no alcanza para el total (Q{total:,.2f})",
            )

        ahora = datetime.utcnow()
        tomada_por_antes = orden.tomada_por
        orden.metodo_pago = body.metodo_pago
        orden.dinero_recibido = float(recibido) if recibido is not None else None
        orden.vuelto = float(recibido - total) if recibido is not None else None
        orden.estado_cobro = ESTADO_COBRO_PENDIENTE if efectivo else ESTADO_COBRO_COBRADA
        if not body.preparar_despues:
            orden.estado = OrdenEstado.PENDIENTE
            orden.enviada_cocina_at = ahora
        # En efectivo el dinero lo tiene quien cobra: la orden pasa a su
        # nombre para que cuadre en su "Efectivo en mano".
        if efectivo:
            orden.tomada_por = current_user.user_id
        transacciones = _activar_transacciones_en_espera(session, orden, ahora)
        registrar_auditoria(
            session,
            accion="ENVIAR_ORDEN_EN_ESPERA",
            entidad="orden",
            entidad_id=orden.id,
            usuario_id=current_user.user_id,
            punto_id=orden.punto_id,
            detalle={
                "numero_orden": orden.numero_orden,
                "metodo_pago": body.metodo_pago.value,
                "total": float(total),
                "recibido": orden.dinero_recibido,
                "vuelto": orden.vuelto,
                "tomada_por_antes": tomada_por_antes,
                "tomada_por": orden.tomada_por,
                "transacciones": transacciones,
                "preparar_despues": body.preparar_despues,
            },
        )
        session.commit()
        session.refresh(orden)
        items = session.execute(
            select(OrdenItem).where(OrdenItem.orden_id == orden.id)
        ).scalars().all()
        tomador = session.get(Usuario, orden.tomada_por) if orden.tomada_por else None
        punto = session.get(PuntoVenta, orden.punto_id)
        return _orden_dict(
            orden, items,
            tomada_por_nombre=(tomador.nombre_completo or tomador.username) if tomador else None,
            punto_nombre=punto.nombre if punto else None,
            datos_factura=_datos_factura_por_orden(session, [orden.id]).get(orden.id),
        )
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


# Envían a cocina una orden en espera ya cobrada, cuando el cliente la quiere
# más tarde: lo decide el responsable (2026-12-15).
ROLES_LIBERAR_ESPERA = ("resp_tienda", "gerente_punto", "gerente_general", "admin")


def _imprimir_al_liberar(session, orden: Orden, usuario_id: int) -> tuple:
    """El papel de Cocina de una orden que estuvo retenida, ya cobrada. Al
    confirmar su entrega de efectivo no salió (la orden seguía en espera):
    sale aquí, con el vuelto si falta prepararlo (el ok lo marca preparado).
    Devuelve (resultado, trabajo_id): encolado, al_confirmar (efectivo aún
    sin confirmar: sale al confirmar la entrega, como siempre),
    sin_impresora (el navegador lo imprime) o error. Nunca frena el envío."""
    if orden.metodo_pago == MetodoPago.EFECTIVO and orden.estado_cobro == ESTADO_COBRO_PENDIENTE:
        return "al_confirmar", None
    punto = session.get(PuntoVenta, orden.punto_id)
    if punto is None or not punto.impresora_activa:
        return "sin_impresora", None
    # Import local: domain.impresion importa este módulo (_orden_dict).
    from foodops.domain.impresion import encolar_ticket_orden, encolar_ticket_vuelto
    vuelto_por_preparar = (
        orden.vuelto_monto is not None and orden.vuelto_monto > 0 and orden.vuelto_estado is None
    )
    try:
        with session.begin_nested():
            if vuelto_por_preparar:
                vendedor = session.get(Usuario, orden.tomada_por) if orden.tomada_por else None
                trabajo = encolar_ticket_vuelto(
                    session, orden, punto, usuario_id,
                    vendedor_nombre=(vendedor.nombre_completo or vendedor.username) if vendedor else None,
                    reimpresion=False,
                )
            else:
                trabajo = encolar_ticket_orden(session, orden, punto, usuario_id)
            trabajo.motivo = MOTIVO_TICKET_LIBERAR_ESPERA
            session.flush()
            return "encolado", trabajo.id
    except Exception:
        logger.exception("No se pudo encolar el ticket de la orden en espera %s al enviarla a cocina", orden.id)
        return "error", None


@router.post("/{orden_id}/liberar-cocina")
def liberar_a_cocina(
    orden_id: int,
    current_user: TokenData = Depends(requiere_rol(*ROLES_LIBERAR_ESPERA)),
):
    """El responsable envía a cocina una orden en espera ya cobrada: el
    cliente pagó y pidió que se preparara más tarde (2026-12-15).

    Validaciones: rol (403) -> orden existe (404) -> tienda (403) -> está en
    espera (409) -> ya está cobrada (409; si no, se cobra y se envía con
    POST /{id}/enviar-cocina). Pasa a pendiente, Cocina cuenta el tiempo
    desde ahora y sale su papel (_imprimir_al_liberar). Auditoría
    LIBERAR_ORDEN_EN_ESPERA."""
    session = Session()
    try:
        orden = session.get(Orden, orden_id, with_for_update=True)
        if not orden:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        exigir_acceso_a_punto(current_user, orden.punto_id)
        if orden.estado != OrdenEstado.EN_ESPERA:
            raise HTTPException(status_code=409, detail="La orden ya no está en espera")
        if orden.estado_cobro == ESTADO_COBRO_EN_ESPERA:
            raise HTTPException(
                status_code=409,
                detail="La orden aún no está cobrada: cóbrala y envíala a cocina",
            )
        orden.estado = OrdenEstado.PENDIENTE
        orden.enviada_cocina_at = datetime.utcnow()
        impresion, trabajo_id = _imprimir_al_liberar(session, orden, current_user.user_id)
        registrar_auditoria(
            session,
            accion="LIBERAR_ORDEN_EN_ESPERA",
            entidad="orden",
            entidad_id=orden.id,
            usuario_id=current_user.user_id,
            punto_id=orden.punto_id,
            detalle={
                "numero_orden": orden.numero_orden,
                "metodo_pago": orden.metodo_pago.value if orden.metodo_pago else None,
                "estado_cobro": orden.estado_cobro,
                "impresion": impresion,
                "trabajo_id": trabajo_id,
            },
        )
        session.commit()
        session.refresh(orden)
        items = session.execute(
            select(OrdenItem).where(OrdenItem.orden_id == orden.id)
        ).scalars().all()
        tomador = session.get(Usuario, orden.tomada_por) if orden.tomada_por else None
        punto = session.get(PuntoVenta, orden.punto_id)
        d = _orden_dict(
            orden, items,
            tomada_por_nombre=(tomador.nombre_completo or tomador.username) if tomador else None,
            punto_nombre=punto.nombre if punto else None,
            datos_factura=_datos_factura_por_orden(session, [orden.id]).get(orden.id),
        )
        d["impresion"] = impresion
        d["ticket_trabajo_id"] = trabajo_id
        return d
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


# Corrigen el teléfono y la dirección de cualquier orden de la tienda; el
# vendedor, solo los de las órdenes que tomó.
ROLES_EDITAR_ENTREGA_AJENA = _ROLES_CONFIRMAR_COBRO
# Con la orden en estos estados ya no se corrigen los datos de entrega.
_ESTADOS_SIN_EDITAR_ENTREGA = (OrdenEstado.ENTREGADO, OrdenEstado.CANCELADO)


def tiene_datos_entrega(o) -> bool:
    """Domicilio, o cliente que pasa a recoger (en espera o ya enviada)."""
    return bool(o.es_domicilio) or o.estado == OrdenEstado.EN_ESPERA or o.enviada_cocina_at is not None


@router.put("/{orden_id}/datos-entrega")
def editar_datos_entrega(
    orden_id: int,
    body: DatosEntregaRequest,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CAPTURA_FACTURA)),
):
    """Corrige el teléfono (y en domicilio, la dirección) de una orden: a
    domicilio, o de un cliente que pasa a recoger (2026-12-15, pedido de
    Centro: no había forma de corregir un error al tomarla).

    Validaciones: orden existe (404) -> tienda (403) -> el vendedor solo
    corrige las que tomó (403) -> la orden tiene datos de entrega (409) -> no
    está entregada ni cancelada (409) -> en domicilio la dirección es
    obligatoria y fuera de domicilio no se admite (422).

    Cambia también la copia de sus transacciones de venta. Cada corrección
    queda en auditoría (EDITAR_DATOS_ENTREGA) con antes y después. El ticket
    ya impreso no cambia: se reimprime desde Órdenes."""
    session = Session()
    try:
        orden = session.get(Orden, orden_id, with_for_update=True)
        if not orden:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        exigir_acceso_a_punto(current_user, orden.punto_id)
        if orden.tomada_por != current_user.user_id and current_user.rol not in ROLES_EDITAR_ENTREGA_AJENA:
            raise HTTPException(
                status_code=403,
                detail="Solo quien tomó la orden o el responsable corrige sus datos de entrega",
            )
        if not tiene_datos_entrega(orden):
            raise HTTPException(status_code=409, detail="Esta orden es para llevar: no tiene datos de entrega")
        if orden.estado in _ESTADOS_SIN_EDITAR_ENTREGA:
            raise HTTPException(
                status_code=409,
                detail=f"La orden está {orden.estado.value}: ya no se corrigen sus datos de entrega",
            )
        if orden.es_domicilio and body.cliente_direccion is None:
            raise HTTPException(status_code=422, detail="La dirección es obligatoria en una orden a domicilio")
        if not orden.es_domicilio and body.cliente_direccion is not None:
            raise HTTPException(status_code=422, detail="Solo una orden a domicilio lleva dirección")

        antes = {"cliente_telefono": orden.cliente_telefono, "cliente_direccion": orden.cliente_direccion}
        despues = {"cliente_telefono": body.cliente_telefono, "cliente_direccion": body.cliente_direccion}
        if antes != despues:
            orden.cliente_telefono = body.cliente_telefono
            orden.cliente_direccion = body.cliente_direccion
            for t in session.execute(
                select(TransaccionVenta).where(TransaccionVenta.orden_id == orden.id)
            ).scalars():
                t.cliente_telefono = body.cliente_telefono
                t.cliente_direccion = body.cliente_direccion
            registrar_auditoria(
                session,
                accion="EDITAR_DATOS_ENTREGA",
                entidad="orden",
                entidad_id=orden.id,
                usuario_id=current_user.user_id,
                punto_id=orden.punto_id,
                detalle={
                    "numero_orden": orden.numero_orden,
                    "estado": orden.estado.value,
                    "antes": antes,
                    "despues": despues,
                },
            )
            session.commit()
            session.refresh(orden)
        items = session.execute(
            select(OrdenItem).where(OrdenItem.orden_id == orden.id)
        ).scalars().all()
        tomador = session.get(Usuario, orden.tomada_por) if orden.tomada_por else None
        punto = session.get(PuntoVenta, orden.punto_id)
        return _orden_dict(
            orden, items,
            tomada_por_nombre=(tomador.nombre_completo or tomador.username) if tomador else None,
            punto_nombre=punto.nombre if punto else None,
            datos_factura=_datos_factura_por_orden(session, [orden.id]).get(orden.id),
        )
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


# Cancelan (cocina y POS): ver ROLES_CANCELAR en core/permisos_ordenes.py.
# Una prueba verifica que siguen siendo los mismos que confirman cobros.
_ROLES_CANCELAR_COCINA = ROLES_CANCELAR

# Mismo mensaje y código para contraseña incorrecta y usuario bloqueado: no
# se revela si la cuenta está bloqueada. 401: el frontend exceptúa esta ruta
# de su cierre de sesión por 401 (services/api.js).
def _contrasena_incorrecta() -> HTTPException:
    return HTTPException(status_code=401, detail="Contraseña incorrecta")


def _errores_sin_input(exc: ValidationError) -> list:
    """Errores de validación sin el campo "input" de Pydantic, que en un
    campo faltante trae el cuerpo completo (con la contraseña)."""
    return [
        {"loc": ["body", *e["loc"]], "msg": e["msg"], "type": e["type"]}
        for e in exc.errors(include_url=False, include_input=False, include_context=False)
    ]


_ORIGEN_COCINA = "cocina"
_ORIGEN_POS = "pos"


def _exigir_fuera_de_entrega_pendiente(session, orden: Orden) -> None:
    """Una orden dentro de una entrega de efectivo pendiente no se cancela
    (409, 2026-12-16): la entrega quedaba atorada con una orden cancelada, no
    se podía confirmar y bloqueaba el cierre sin que nadie lo supiera (orden
    #182011 de Centro, entrega 677). Primero un cajero rechaza la entrega (el
    dinero vuelve al vendedor) y después se cancela; el vendedor entrega de
    nuevo lo demás. No se saca la orden de la entrega por su cuenta: el monto
    declarado dejaría de cuadrar con el dinero que el cajero tiene."""
    fila = session.execute(
        select(EntregaEfectivo, Usuario)
        .join(EntregaOrden, EntregaOrden.entrega_id == EntregaEfectivo.id)
        .outerjoin(Usuario, Usuario.id == EntregaEfectivo.vendedor_id)
        .where(
            EntregaOrden.orden_id == orden.id,
            EntregaOrden.activa.is_(True),
            EntregaEfectivo.estado == ENTREGA_PENDIENTE,
        )
    ).first()
    if fila is None:
        return
    entrega, vendedor = fila
    nombre = (vendedor.nombre_completo or vendedor.username) if vendedor else "el vendedor"
    raise HTTPException(
        status_code=409,
        detail=(
            f"La orden está en una entrega de efectivo pendiente de {nombre} "
            f"(Q{entrega.monto_declarado:,.2f}). Primero un cajero rechaza esa entrega en Caja o "
            "Cobros (no puede ser quien la entregó); después cancela la orden."
        ),
    )


def _cancelar_orden(orden_id: int, body, current_user: TokenData, *, origen: str) -> dict:
    """Cancelación con motivo y contraseña personal de quien cancela (el rol
    lo exige la dependencia del endpoint). Orden de validaciones: motivo y
    cuerpo (422) -> orden existe (404) -> tienda (403) -> ya cancelada (409)
    -> cobrada, solo en cocina (409) -> en una entrega de efectivo pendiente
    (409) -> bloqueo o contraseña (401, mismo mensaje) -> cancelar.

    Una orden cancelada no se reactiva por aquí (no hay endpoint para eso).
    La contraseña nunca se guarda: ni en auditoría, ni en logs, ni en los
    mensajes de error.
    """
    # body sin modelo en la firma y validación a mano: el 422 sale sin "input".
    try:
        datos = CancelarCocinaRequest.model_validate(body if isinstance(body, dict) else {})
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_errores_sin_input(exc))

    session = Session()
    try:
        # FOR UPDATE: registrar una entrega también bloquea sus órdenes, así
        # que una orden no entra a una entrega mientras se cancela.
        orden = session.get(Orden, orden_id, with_for_update=True)
        if not orden:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        exigir_acceso_a_punto(current_user, orden.punto_id)
        if orden.estado == OrdenEstado.CANCELADO:
            raise HTTPException(status_code=409, detail="La orden ya está cancelada")
        cobrada = orden.estado_cobro == ESTADO_COBRO_COBRADA
        if cobrada and origen == _ORIGEN_COCINA:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Esta orden ya fue cobrada y no se puede cancelar desde cocina; "
                    "cancélala desde Órdenes (POS) con el motivo"
                ),
            )
        _exigir_fuera_de_entrega_pendiente(session, orden)

        usuario = session.get(Usuario, current_user.user_id)
        resultado = (
            verificar_password_con_bloqueo(usuario, datos.password) if usuario else "password_incorrecto"
        )
        if resultado:
            # El intento cuenta en el mismo contador del login: se guarda
            # aunque la cancelación se rechace.
            registrar_auditoria(
                session,
                accion="CANCELACION_COCINA_RECHAZADA" if origen == _ORIGEN_COCINA else "CANCELACION_ORDEN_RECHAZADA",
                entidad="orden",
                entidad_id=orden.id,
                usuario_id=current_user.user_id,
                punto_id=orden.punto_id,
                detalle={
                    "numero_orden": orden.numero_orden,
                    "origen": origen,
                    "motivo_rechazo": resultado,
                    "intentos": usuario.intentos_fallidos if usuario else None,
                },
            )
            session.commit()
            raise _contrasena_incorrecta()

        estado_previo = orden.estado.value
        estado_cobro_previo = orden.estado_cobro
        cancelada_at = datetime.utcnow()
        orden.estado = OrdenEstado.CANCELADO
        # TODO: si la orden tiene datos de factura capturados y la factura no
        # está generada, quedan como están (no se borran). Falta decidir qué
        # pasa con ellos al cancelar.
        # TODO: órdenes activas antiguas (p. ej. pendientes de hace semanas):
        # falta decidir qué hacer con ellas. Este endpoint no las cancela en
        # bloque ni cambia su estado.
        detalle = {
            "orden_id": orden.id,
            "numero_orden": orden.numero_orden,
            "origen": origen,
            "estado_previo": estado_previo,
            "estado_cobro_previo": estado_cobro_previo,
            "motivo": datos.motivo,
            "cancelada_at": cancelada_at.isoformat(),
        }
        if cobrada:
            # TODO(devolución): el flujo de devolución al cliente está
            # pendiente de definir. Mientras tanto queda registrado aquí qué
            # se cobró y que la devolución está pendiente. Una orden en
            # efectivo cancelada deja de contar en el cuadre (solo cuenta
            # COBRADA y no cancelada): el dinero sale de caja al devolverlo.
            detalle.update({
                "monto_cobrado": float(orden.total),
                "metodo_pago": orden.metodo_pago.value if orden.metodo_pago else None,
                "devolucion_pendiente": True,
            })
        registrar_auditoria(
            session,
            accion="ORDEN_CANCELADA_DESDE_COCINA" if origen == _ORIGEN_COCINA else "ORDEN_CANCELADA",
            entidad="orden",
            entidad_id=orden.id,
            usuario_id=current_user.user_id,
            punto_id=orden.punto_id,
            detalle=detalle,
        )
        session.commit()
        return {
            "id": orden.id,
            "numero_orden": orden.numero_orden,
            "estado": orden.estado.value,
            "devolucion_pendiente": cobrada,
        }
    except HTTPException:
        raise
    except Exception:
        session.rollback()
        logger.exception("Error inesperado al cancelar la orden %s (%s)", orden_id, origen)
        raise HTTPException(status_code=500, detail="Error interno del servidor")
    finally:
        session.close()


@router.post("/{orden_id}/cancelar-cocina")
def cancelar_desde_cocina(
    orden_id: int,
    body: object = Body(None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CANCELAR_COCINA)),
):
    """Cancelar desde cocina: motivo y contraseña personal. No cancela
    órdenes cobradas (409); esas se cancelan desde el POS."""
    return _cancelar_orden(orden_id, body, current_user, origen=_ORIGEN_COCINA)


@router.post("/{orden_id}/cancelar")
def cancelar_orden(
    orden_id: int,
    body: object = Body(None),
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CANCELAR_COCINA)),
):
    """Cancelar desde Órdenes (POS): motivo y contraseña personal, mismos
    roles que cocina. Sí cancela órdenes cobradas: la auditoría registra el
    monto, el método y que la devolución queda pendiente.

    Decisión (2026-11-07): quien puede cancelar da siempre el motivo, y con
    más razón si la orden ya fue pagada. Esto resuelve, para el POS, la
    opción A del TODO de órdenes cobradas; cocina sigue sin cancelarlas.
    """
    return _cancelar_orden(orden_id, body, current_user, origen=_ORIGEN_POS)


def _concepto_cobro(session, orden: Orden) -> dict:
    """Desglose del total de la orden: productos y cargo de entrega."""
    cargo = session.execute(
        select(func.coalesce(func.sum(OrdenItem.subtotal), 0)).where(
            OrdenItem.orden_id == orden.id, OrdenItem.tipo == ITEM_TIPO_ENTREGA
        )
    ).scalar_one()
    cargo = round(float(cargo), 2)
    return {"productos": round(float(orden.total) - cargo, 2), "cargo_entrega": cargo}


@router.post("/{orden_id}/confirmar-cobro")
def confirmar_cobro_efectivo(
    orden_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CONFIRMAR_COBRO)),
):
    """Reemplazado por la entrega por lote (migración 019): el efectivo de una
    orden se confirma cuando el cajero confirma la entrega del vendedor que la
    incluye (PUT /api/caja/entregas-efectivo/{id}/confirmar). Responde 409 a
    toda orden en efectivo; se mantiene la ruta para dar un mensaje claro."""
    session = Session()
    try:
        orden = session.get(Orden, orden_id)
        if not orden:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        exigir_acceso_a_punto(current_user, orden.punto_id)
        if orden.metodo_pago != MetodoPago.EFECTIVO:
            raise HTTPException(status_code=400, detail="Esta orden no es en efectivo")
        exigir_operador_efectivo(current_user, orden.punto_id)
        raise HTTPException(
            status_code=409,
            detail=(
                "El efectivo ya no se confirma por orden: se confirma al recibir "
                "la entrega del vendedor que incluye esta orden"
            ),
        )
    finally:
        session.close()


@router.put("/{orden_id}/vuelto-entregado")
def marcar_vuelto_entregado(
    orden_id: int,
    current_user: TokenData = Depends(requiere_rol(*ROLES_MARCAR_VUELTO_ENTREGADO)),
):
    """Quien entrega el paquete marca que el cliente recibió su vuelto. Solo
    con el vuelto preparado (por ticket o a mano). La auditoría guarda el
    responsable de cocina de la orden: el personal de cocina no inicia sesión."""
    session = Session()
    try:
        orden = session.get(Orden, orden_id, with_for_update=True)
        if not orden:
            raise HTTPException(status_code=404, detail="Orden no encontrada")
        exigir_acceso_a_punto(current_user, orden.punto_id)
        if orden.estado == OrdenEstado.CANCELADO:
            raise HTTPException(status_code=409, detail="La orden está cancelada")
        if orden.vuelto_estado == VUELTO_ENTREGADO:
            raise HTTPException(status_code=409, detail="El vuelto ya se marcó como entregado")
        if orden.vuelto_estado not in (VUELTO_PREPARADO, VUELTO_PREPARADO_MANUAL):
            raise HTTPException(
                status_code=409,
                detail="El vuelto todavía no está preparado: lo prepara el cajero al confirmar la entrega",
            )
        antes = orden.vuelto_estado
        orden.vuelto_estado = VUELTO_ENTREGADO
        orden.vuelto_entregado_at = datetime.utcnow()
        registrar_auditoria(
            session,
            accion="VUELTO_ENTREGADO",
            entidad="orden",
            entidad_id=orden.id,
            usuario_id=current_user.user_id,
            punto_id=orden.punto_id,
            detalle={
                "numero_orden": orden.numero_orden,
                "vuelto_monto": float(orden.vuelto_monto),
                "antes": {"vuelto_estado": antes},
                "despues": {"vuelto_estado": VUELTO_ENTREGADO},
                "responsable_cocina_id": orden.responsable_cocina_id,
                "estado_orden": orden.estado.value,
            },
        )
        session.commit()
        return {
            "id": orden.id,
            "numero_orden": orden.numero_orden,
            "vuelto_estado": orden.vuelto_estado,
            "vuelto_monto": float(orden.vuelto_monto),
            "vuelto_entregado_at": str(orden.vuelto_entregado_at),
        }
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()


def _cargar_orden_para_factura(session, orden_id: int, current_user: TokenData):
    """Orden bloqueada (FOR UPDATE) + control de tienda. La fila de datos
    fiscales también se bloquea, para que "marcar generada" y una edición
    simultánea no se crucen."""
    orden = session.get(Orden, orden_id, with_for_update=True)
    if not orden:
        raise HTTPException(status_code=404, detail="Orden no encontrada")
    exigir_acceso_a_punto(current_user, orden.punto_id)
    df = session.execute(
        select(DatosFacturacion).where(DatosFacturacion.orden_id == orden_id).with_for_update()
    ).scalar_one_or_none()
    return orden, df


@router.put("/{orden_id}/datos-factura")
def guardar_datos_factura(
    orden_id: int,
    body: DatosFacturaRequest,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CAPTURA_FACTURA)),
):
    """Captura o edita los datos fiscales de una orden. No emite factura.

    - Vendedor (tomador_orden): solo crea la fila, al cobrar. Si ya existe, 403.
    - Cobrador (_ROLES_CONFIRMAR_COBRO): edita mientras la factura no esté
      marcada como generada.
    - 409 para cualquier rol si la factura ya se generó o la orden está
      cancelada.
    """
    session = Session()
    try:
        orden, df = _cargar_orden_para_factura(session, orden_id, current_user)
        if orden.estado == OrdenEstado.CANCELADO:
            raise HTTPException(status_code=409, detail="La orden está cancelada; no se pueden cambiar sus datos de factura")
        if df is not None and df.factura_generada:
            raise HTTPException(status_code=409, detail="La factura ya fue generada; los datos fiscales están bloqueados")
        if df is not None and current_user.rol not in _ROLES_CONFIRMAR_COBRO:
            raise HTTPException(
                status_code=403,
                detail="Los datos de factura ya fueron capturados; solo un responsable puede editarlos",
            )

        nuevos = {c: getattr(body, c) for c in _CAMPOS_FISCALES}
        ahora = datetime.utcnow()
        if df is None:
            antes_vals = {c: None for c in _CAMPOS_FISCALES}
            df = DatosFacturacion(
                orden_id=orden.id,
                capturado_por=current_user.user_id,
                capturado_at=ahora,
                **nuevos,
            )
            session.add(df)
            cambiados = [c for c in _CAMPOS_FISCALES if nuevos[c] is not None]
        else:
            antes_vals = {c: getattr(df, c) for c in _CAMPOS_FISCALES}
            cambiados = [c for c in _CAMPOS_FISCALES if nuevos[c] != antes_vals[c]]
            if cambiados:
                for c in cambiados:
                    setattr(df, c, nuevos[c])
                df.actualizado_por = current_user.user_id
                df.actualizado_at = ahora

        if cambiados:
            def _para_log(campo, valor):
                return _enmascarar_nit(valor) if campo == "nit" else valor

            registrar_auditoria(
                session,
                accion="DATOS_FACTURA_ACTUALIZADOS",
                entidad="orden",
                entidad_id=orden.id,
                usuario_id=current_user.user_id,
                punto_id=orden.punto_id,
                detalle={
                    "numero_orden": orden.numero_orden,
                    "antes": {c: _para_log(c, antes_vals[c]) for c in cambiados},
                    "despues": {c: _para_log(c, nuevos[c]) for c in cambiados},
                },
            )
        session.commit()
        return _datos_factura_dict(df)
    except HTTPException:
        session.rollback()
        raise
    except IntegrityError:
        # Dos capturas simultáneas de la misma orden: gana la primera.
        session.rollback()
        raise HTTPException(status_code=409, detail="Los datos de factura de esta orden ya fueron capturados")
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.post("/{orden_id}/datos-factura/marcar-generada")
def marcar_factura_generada(
    orden_id: int,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_CONFIRMAR_COBRO)),
):
    """El cobrador indica que ya hizo la factura (manual). No guarda número
    de factura. Después de esto los datos fiscales quedan bloqueados."""
    session = Session()
    try:
        orden, df = _cargar_orden_para_factura(session, orden_id, current_user)
        if orden.estado == OrdenEstado.CANCELADO:
            raise HTTPException(status_code=409, detail="La orden está cancelada")
        if orden.estado_cobro != ESTADO_COBRO_COBRADA:
            raise HTTPException(status_code=409, detail="La orden todavía no está cobrada")
        if df is None or not df.requiere_factura:
            raise HTTPException(status_code=422, detail="Esta orden no requiere factura")
        if df.factura_generada:
            raise HTTPException(status_code=409, detail="La factura ya estaba marcada como generada")

        df.factura_generada = True
        df.factura_generada_por = current_user.user_id
        df.factura_generada_at = datetime.utcnow()
        registrar_auditoria(
            session,
            accion="FACTURA_MARCADA_GENERADA",
            entidad="orden",
            entidad_id=orden.id,
            usuario_id=current_user.user_id,
            punto_id=orden.punto_id,
            detalle={"numero_orden": orden.numero_orden, "nit": _enmascarar_nit(df.nit)},
        )
        session.commit()
        return _datos_factura_dict(df)
    except HTTPException:
        session.rollback()
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/reporte/{punto_id}")
def reporte_cierre(
    punto_id: int,
    current_user: TokenData = Depends(
        requiere_rol("admin", "gerente_general", "gerente_punto")
    ),
):
    """Reporte de cierre del día."""
    session = Session()
    try:
        resolver_punto_id(session, current_user, punto_id)
        # Inicio de hoy en Guatemala (antes: medianoche UTC = 18:00 de ayer).
        today = hoy_local()
        today_start, _ = local_day_bounds(today)

        ordenes = session.execute(
            select(Orden).where(
                Orden.punto_id == punto_id,
                Orden.created_at >= today_start,
                # Una orden en espera sin cobrar todavía no es venta; la que
                # ya se cobró (el cliente la quiere más tarde) sí.
                Orden.estado != OrdenEstado.CANCELADO,
                Orden.estado_cobro != ESTADO_COBRO_EN_ESPERA,
            )
        ).scalars().all()

        total_dinero = sum(float(o.total) for o in ordenes)
        por_metodo = {"efectivo": 0.0, "tarjeta": 0.0, "transferencia": 0.0}
        for o in ordenes:
            if o.metodo_pago:
                por_metodo[o.metodo_pago.value] = por_metodo.get(o.metodo_pago.value, 0.0) + float(o.total)

        producto_counter: Counter = Counter()
        for o in ordenes:
            items = session.execute(select(OrdenItem).where(OrdenItem.orden_id == o.id)).scalars().all()
            for item in items:
                # El cargo de entrega no es un producto vendido.
                if item.tipo == ITEM_TIPO_ENTREGA:
                    continue
                producto_counter[item.producto] += item.cantidad

        total_efectivo_recibido = sum(
            float(o.dinero_recibido) for o in ordenes
            if o.dinero_recibido and o.metodo_pago and o.metodo_pago.value == "efectivo"
        )
        total_vuelto_dado = sum(
            float(o.vuelto) for o in ordenes
            if o.vuelto and o.metodo_pago and o.metodo_pago.value == "efectivo"
        )

        return {
            "fecha": str(today),
            "total_ordenes": len(ordenes),
            "total_dinero": round(total_dinero, 2),
            "por_metodo_pago": por_metodo,
            "efectivo_recibido": round(total_efectivo_recibido, 2),
            "vuelto_dado": round(total_vuelto_dado, 2),
            "top_productos": [
                {"producto": p, "cantidad": c} for p, c in producto_counter.most_common(5)
            ],
        }
    finally:
        session.close()


def _validar_componentes_grupo(componentes, elegidos: Counter) -> None:
    """Valida que la cantidad de opciones elegidas por grupo_elegible esté
    dentro de [cantidad_elegible_minima, cantidad_elegible_maxima]. `elegidos`
    es un Counter (item_inventario_id -> veces elegido) para permitir repetir
    la misma opción varias veces (p.ej. 2x Arroz de las 3 guarniciones que
    permite el combo) - cada repetición cuenta contra el máximo del grupo.
    Grupos legacy sin grupo_elegible formal no se validan aquí (no hay regla
    que aplicar)."""
    grupos: dict = {}
    for c in componentes:
        if c.grupo_elegible is None:
            continue
        grupo = grupos.setdefault(
            c.grupo_elegible,
            {
                "nombre": c.nombre_grupo or f"Grupo {c.grupo_elegible}",
                "min": c.cantidad_elegible_minima,
                "max": c.cantidad_elegible_maxima,
                "item_ids": set(),
            },
        )
        grupo["item_ids"].add(c.item_inventario_id)

    for grupo in grupos.values():
        cantidad_elegida = sum(elegidos[iid] for iid in grupo["item_ids"])
        if cantidad_elegida < grupo["min"]:
            raise HTTPException(
                status_code=400,
                detail=f"{grupo['nombre']}: debes elegir mín. {grupo['min']} opción(es)",
            )
        if cantidad_elegida > grupo["max"]:
            raise HTTPException(
                status_code=400,
                detail=f"{grupo['nombre']}: máximo {grupo['max']} opción(es)",
            )


def _registrar_componentes_transaccion(session, transaccion_id: int, items) -> None:
    """Para cada item vendido con producto_menu_id, expande su receta
    (producto_componentes) y registra el consumo exacto por componente.

    Los componentes marcados elegible=True (p.ej. la guarnición a elegir dentro de
    un combo) solo se registran si el cliente frontend indicó explícitamente cuál
    eligió vía item.componentes_elegidos (lista de item_inventario_id). Sin esa
    lista, se omiten (no hay dato real que registrar para esos slots).
    """
    producto_ids = [item.producto_menu_id for item in items if item.producto_menu_id]
    if not producto_ids:
        return

    productos = {
        p.id: p
        for p in session.execute(
            select(ProductoMenu).where(ProductoMenu.id.in_(producto_ids))
        ).scalars().all()
    }
    componentes_por_producto: dict = {}
    for c in session.execute(
        select(ProductoComponente).where(ProductoComponente.producto_menu_id.in_(producto_ids))
    ).scalars().all():
        componentes_por_producto.setdefault(c.producto_menu_id, []).append(c)

    for item in items:
        if not item.producto_menu_id:
            continue
        producto = productos.get(item.producto_menu_id)
        if not producto:
            continue
        tipo_origen_base = "combo" if producto.tipo == "combo" else "producto_individual"
        elegidos = Counter(item.componentes_elegidos or [])
        componentes_producto = componentes_por_producto.get(item.producto_menu_id, [])
        _validar_componentes_grupo(componentes_producto, elegidos)
        for componente in componentes_producto:
            veces_elegido = elegidos[componente.item_inventario_id]
            if componente.elegible and veces_elegido == 0:
                continue
            # Componentes fijos se consumen una vez por unidad vendida; los
            # elegibles se multiplican también por cuántas veces se repitió esa
            # misma opción dentro del grupo (p.ej. 2x Arroz de las 3 guarniciones).
            multiplicador = veces_elegido if componente.elegible else 1
            tipo_origen = "componente_elegible" if componente.elegible else tipo_origen_base
            session.add(
                TransaccionComponente(
                    transaccion_id=transaccion_id,
                    item_inventario_id=componente.item_inventario_id,
                    cantidad=float(componente.cantidad) * item.cantidad * multiplicador,
                    tipo_origen=tipo_origen,
                )
            )


@router.post("/transacciones/")
def crear_transaccion(
    req: CrearTransaccionRequest,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_OPERACION)),
):
    """Registrar transacción financiera con datos de costo y margen."""
    session = Session()
    try:
        punto_id = exigir_punto_propio(current_user)

        # Todo cobro en efectivo tiene que venir de una orden ya creada
        # (PENDIENTE_RECIBIR hasta que el responsable confirme, ver
        # confirmar_cobro_efectivo) - sin esto, cualquier rol de
        # _ROLES_OPERACION podía crear una TransaccionVenta en efectivo sin
        # orden asociada, y _calcular_efectivo_esperado() la contaba de
        # inmediato sin que nadie confirmara haber recibido el dinero
        # (hotfix: ver docs/AUDITORIA_COBRO_EFECTIVO.md, reproducido en la
        # revisión del 2026-10-18 con una transacción de Q777 sin orden_id).
        # Tarjeta/transferencia sin orden_id no cambian: no hay recepción
        # física de efectivo que confirmar en esos métodos.
        if req.metodo_pago == MetodoPago.EFECTIVO and req.orden_id is None:
            raise HTTPException(
                status_code=400,
                detail="Un cobro en efectivo debe registrarse como orden primero (POST /api/ordenes/)",
            )

        # orden_id viene del cliente: sin esto se podría colgar una venta de
        # esta tienda de una orden de otra.
        precio_venta = req.precio_venta
        costo_total = req.costo_total
        margen_bruto = req.margen_bruto
        margen_pct = req.margen_pct
        metodo_pago = req.metodo_pago
        en_espera = False
        if req.orden_id is not None:
            orden = session.get(Orden, req.orden_id)
            if orden is None:
                raise HTTPException(status_code=404, detail="Orden no encontrada")
            if orden.punto_id != punto_id:
                raise HTTPException(status_code=403, detail="Esa orden pertenece a otra tienda")
            # El cuadre de caja suma precio_venta (_calcular_efectivo_esperado
            # en router_caja.py): con orden, el monto es el total que calculó
            # el servidor al crearla (incluye el cargo de entrega), nunca el
            # que manda el cliente. Costo y margen también se calculan aquí,
            # desde los ítems.
            # TODO(costos): el costo unitario sigue llegando del navegador
            # (ConfigView lo guarda en localStorage); la base no tiene costos
            # por producto. El cargo de entrega no va en los ítems: costo 0.
            precio_venta = float(orden.total)
            costo_total = round(sum(i.costo_unitario * i.cantidad for i in req.items), 2)
            margen_bruto = round(precio_venta - costo_total, 2)
            margen_pct = round(margen_bruto / precio_venta * 100) if precio_venta > 0 else 0
            # Orden en espera (023): la transacción no es venta ni tiene
            # componentes hasta enviarla a cocina. Si la orden ya salió de la
            # espera (el envío ganó la carrera), se registra como cualquiera,
            # con el método de la orden.
            en_espera = orden.estado == OrdenEstado.EN_ESPERA
            if en_espera:
                metodo_pago = None
            elif metodo_pago is None:
                metodo_pago = orden.metodo_pago
            if metodo_pago is None and not en_espera:
                raise HTTPException(status_code=422, detail="Elige el método de pago")

        t = TransaccionVenta(
            punto_id=punto_id,
            orden_id=req.orden_id,
            tipo_venta=TipoVenta(req.tipo_venta),
            nombre_iniciativa=req.nombre_iniciativa,
            cliente_nombre=req.cliente_nombre,
            cliente_telefono=req.cliente_telefono,
            cliente_direccion=req.cliente_direccion,
            tipo_cliente=req.tipo_cliente,
            precio_venta=precio_venta,
            costo_total=costo_total,
            margen_bruto=margen_bruto,
            margen_pct=margen_pct,
            metodo_pago=metodo_pago.value if metodo_pago is not None else None,
            items_json=[item.model_dump() for item in req.items],
            requerimientos_especiales=req.requerimientos_especiales,
            estado=TRANSACCION_EN_ESPERA if en_espera else "completada",
        )
        session.add(t)
        session.flush()

        if not en_espera:
            _registrar_componentes_transaccion(session, t.id, req.items)

        registrar_auditoria(
            session,
            accion="CREAR_TRANSACCION",
            entidad="transacciones_venta",
            entidad_id=t.id,
            usuario_id=current_user.user_id,
            punto_id=current_user.punto_id,
            detalle={
                "metodo_pago": metodo_pago.value if metodo_pago is not None else None,
                "en_espera": en_espera,
                "total": precio_venta,
                # Lo que mandó el cliente, si difiere del total del servidor.
                "precio_venta_cliente": req.precio_venta if req.precio_venta != precio_venta else None,
            },
        )
        session.commit()
        return {"id_transaccion": t.id, "status": "creada"}
    except HTTPException:
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.get("/reporte-rentabilidad/{punto_id}")
def reporte_rentabilidad(
    punto_id: int,
    current_user: TokenData = Depends(
        requiere_rol("admin", "gerente_general", "gerente_punto")
    ),
):
    """Análisis de rentabilidad del día actual."""
    session = Session()
    try:
        resolver_punto_id(session, current_user, punto_id)
        today_start, _ = local_day_bounds(hoy_local())

        transacciones = session.execute(
            select(TransaccionVenta).where(
                TransaccionVenta.punto_id == punto_id,
                TransaccionVenta.created_at >= today_start,
                TransaccionVenta.estado == "completada",
            )
        ).scalars().all()

        if not transacciones:
            return {
                "total_ordenes": 0,
                "total_venta": 0,
                "total_costo": 0,
                "margen_total": 0,
                "margen_promedio_pct": 0,
                "por_tipo_venta": [],
                "por_metodo_pago": {},
                "top_productos": [],
                "tiene_costos": False,
            }

        total_venta = sum(t.precio_venta for t in transacciones)
        total_costo = sum(t.costo_total for t in transacciones)
        margen_total = total_venta - total_costo
        margen_pct = round((margen_total / total_venta * 100) if total_venta else 0, 2)
        tiene_costos = total_costo > 0

        por_tipo: dict = {}
        for t in transacciones:
            tipo = t.tipo_venta.value if hasattr(t.tipo_venta, "value") else str(t.tipo_venta)
            if tipo not in por_tipo:
                por_tipo[tipo] = {"tipo_venta": tipo, "cantidad": 0, "total_venta": 0, "margen_total": 0}
            por_tipo[tipo]["cantidad"] += 1
            por_tipo[tipo]["total_venta"] += t.precio_venta
            por_tipo[tipo]["margen_total"] += t.margen_bruto

        por_metodo: dict = {"efectivo": 0.0, "tarjeta": 0.0, "transferencia": 0.0}
        for t in transacciones:
            if t.metodo_pago in por_metodo:
                por_metodo[t.metodo_pago] += t.precio_venta

        producto_counter: Counter = Counter()
        for t in transacciones:
            items = t.items_json or []
            for item in items:
                nombre = item.get("nombre", "")
                cantidad = item.get("cantidad", 1)
                producto_counter[nombre] += cantidad

        return {
            "total_ordenes": len(transacciones),
            "total_venta": round(total_venta, 2),
            "total_costo": round(total_costo, 2),
            "margen_total": round(margen_total, 2),
            "margen_promedio_pct": margen_pct,
            "por_tipo_venta": list(por_tipo.values()),
            "por_metodo_pago": {k: round(v, 2) for k, v in por_metodo.items()},
            "top_productos": [
                {"producto": p, "cantidad": c} for p, c in producto_counter.most_common(10)
            ],
            "tiene_costos": tiene_costos,
        }
    finally:
        session.close()
