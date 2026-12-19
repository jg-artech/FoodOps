"""Lógica de impresión compartida entre routers.

Vive aquí y no en router_impresion.py para que el router de entregas pueda
encolar el ABRIR_CAJON automático y los tickets (de venta y de vuelto) sin un import
circular (router_impresion ya importa de router_ordenes).
"""
import logging
import re
import unicodedata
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
    ITEM_TIPO_PRODUCTO,
    Orden,
    OrdenItem,
    PuntoVenta,
    TrabajoImpresion,
    Usuario,
)
from foodops.db.models_caja import ItemInventario
from foodops.db.models_stock import ProductoComponente, ProductoMenu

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


# Mismo desglose que KitchenTicket.vue: NewOrderView guarda el item como
# "Nombre base (elección, 2x Otra elección (porción))".
_RE_DESGLOSE = re.compile(r"^(.+?)\s\((.+)\)$", re.S)
_RE_UNIDAD_FINAL = re.compile(r"\s*\([^)]*\)\s*$")
_RE_CANTIDAD = re.compile(r"^(\d+)x\s+(.+)$")


def _desglosar(nombre: str) -> tuple[str, list[tuple[str, int]]]:
    m = _RE_DESGLOSE.match(nombre)
    if not m:
        return nombre, []
    extras = []
    for ex in m.group(2).split(", "):
        limpio = _RE_UNIDAD_FINAL.sub("", ex).strip()
        con_cantidad = _RE_CANTIDAD.match(limpio)
        if con_cantidad:
            extras.append((con_cantidad.group(2), int(con_cantidad.group(1))))
        else:
            extras.append((limpio, 1))
    return m.group(1), extras


# Fracciones Unicode que se escriben distinto en el menú y en inventario
# ("½ Lb Costilla" y "1/2 Lb Costilla").
_FRACCIONES = str.maketrans({"½": " 1/2 ", "¼": " 1/4 ", "¾": " 3/4 ", "⅓": " 1/3 ", "⅔": " 2/3 ", "⅛": " 1/8 "})
# Palabras que no cambian el producto: "1/2 de Pollo" es "1/2 Pollo" (orden
# 173447 de Centro, 2026-12-19). "con" y "sin" sí cuentan.
_PALABRAS_IGNORADAS = {"de", "del"}


def clave_nombre(nombre: str) -> tuple:
    """Palabras del nombre sin mayúsculas, tildes ni puntos, en orden
    alfabético, con las fracciones escritas como 1/2 y sin "de" ni "del":
    "½ Lb Costilla", "1/2 lb. costilla" y "Costilla 1/2 Lb" dan lo mismo, y
    también "1/2 de Pollo" y "1/2 Pollo"; "Arroz con verdura" y "Arroz", no."""
    texto = unicodedata.normalize("NFKD", (nombre or "").translate(_FRACCIONES))
    texto = "".join(ch for ch in texto if not unicodedata.combining(ch)).lower()
    palabras = (p.strip(".") for p in re.findall(r"[a-z0-9/.]+", texto))
    return tuple(sorted(p for p in palabras if p and p not in _PALABRAS_IGNORADAS))


def repite_el_producto(componente: str, cantidad_por_unidad: float, clave_producto: tuple) -> bool:
    """El componente es el mismo producto (una unidad por cada una vendida):
    en el ticket sale como "1x ½ Lb Costilla" y debajo "1 1/2 Lb Costilla"
    (pedido de Jorge, 2026-12-17). Solo se omite al imprimir."""
    return round(float(cantidad_por_unidad), 4) == 1 and clave_nombre(componente) == clave_producto


def _formato_cantidad(n: float) -> str:
    """Enteros sin decimales; fracciones con hasta 2 decimales (1.5, no 1.50)."""
    n = round(float(n), 2)
    if n == int(n):
        return str(int(n))
    return f"{n:.2f}".rstrip("0").rstrip(".")


def agregar_componentes(session, items: list) -> None:
    """Agrega a cada item de producto lo que Cocina muestra en su tarjeta:
    producto_base (nombre sin las elecciones) y componentes [{nombre,
    cantidad}]: primero los fijos de la receta (elegible = false), luego las
    elecciones del cliente, con la cantidad de toda la línea.

    El producto se busca por nombre entre los activos del menú, como Cocina
    (orden_items no guarda producto_menu_id). Si no se encuentra, el item
    queda sin componentes y el ticket imprime el nombre completo, como antes.

    Un componente que es el mismo producto (mismo nombre, sin importar
    mayúsculas, tildes, orden de las palabras ni ½ o 1/2, y una unidad por
    cada una vendida) no se imprime: "1x ½ Lb Costilla" no repite debajo
    "1 1/2 Lb Costilla" (pedido de Jorge, 2026-12-17). Es solo el ticket: la
    receta no cambia y el inventario se descuenta igual (sale de
    producto_componentes al registrar la venta, no de aquí); la tarjeta de
    Cocina tampoco cambia.
    """
    nombres = {i["producto"] for i in items if (i.get("tipo") or ITEM_TIPO_PRODUCTO) == ITEM_TIPO_PRODUCTO}
    if not nombres:
        return
    productos: dict = {}
    for p in session.execute(
        select(ProductoMenu).where(ProductoMenu.activo.is_(True)).order_by(ProductoMenu.id)
    ).scalars():
        productos.setdefault(p.nombre, p)
    fijos: dict = {}
    for c, inv in session.execute(
        select(ProductoComponente, ItemInventario)
        .join(ItemInventario, ItemInventario.id == ProductoComponente.item_inventario_id)
        .where(ProductoComponente.elegible.is_not(True))
        .order_by(ProductoComponente.id)
    ).all():
        fijos.setdefault(c.producto_menu_id, []).append((inv.nombre, float(c.cantidad)))

    for item in items:
        if (item.get("tipo") or ITEM_TIPO_PRODUCTO) != ITEM_TIPO_PRODUCTO:
            continue
        nombre = item["producto"] or ""
        # Un nombre del menú con paréntesis propios no se desglosa.
        if nombre in productos:
            base, extras = nombre, []
        else:
            base, extras = _desglosar(nombre)
        producto = productos.get(base)
        if producto is None:
            continue
        cantidad = float(item.get("cantidad") or 0)
        clave = clave_nombre(base)
        componentes = [
            {"nombre": n, "cantidad": _formato_cantidad(c * cantidad)}
            for n, c in fijos.get(producto.id, []) + extras
            if not repite_el_producto(n, c, clave)
        ]
        item["producto_base"] = base
        item["componentes"] = componentes


def consolidar_items(items: list) -> list:
    """Junta en una línea los productos repetidos (pedido de Centro,
    2026-12-14): el mismo producto del menú al mismo precio, aunque las
    elecciones sean distintas (dos Combo Familiar, uno con Pepsi y otro con
    Mirinda), sale como "2x Combo Familiar" con la suma de la cantidad, del
    subtotal y de cada componente, en el lugar de la primera línea. Con
    elecciones distintas, "producto" pasa a ser el nombre base.

    Lo que no está en el menú (sin producto_base) solo se junta con una línea
    del mismo nombre y precio. El cargo de entrega y las líneas con
    especiales propios no se juntan. Devuelve una lista nueva; los items de
    entrada no cambian.
    """
    resultado: list = []
    por_clave: dict = {}
    for item in items:
        if (item.get("tipo") or ITEM_TIPO_PRODUCTO) != ITEM_TIPO_PRODUCTO or item.get("especiales"):
            resultado.append(item)
            continue
        base = item.get("producto_base")
        clave = ("base", base, item.get("precio_unitario")) if base else (
            "nombre", item.get("producto"), item.get("precio_unitario"))
        previo = por_clave.get(clave)
        if previo is None:
            nuevo = dict(item)
            if isinstance(item.get("componentes"), list):
                nuevo["componentes"] = [dict(c) for c in item["componentes"]]
            por_clave[clave] = nuevo
            resultado.append(nuevo)
            continue
        previo["cantidad"] = (previo.get("cantidad") or 0) + (item.get("cantidad") or 0)
        previo["subtotal"] = round(float(previo.get("subtotal") or 0) + float(item.get("subtotal") or 0), 2)
        if base:
            if previo.get("producto") != item.get("producto"):
                previo["producto"] = base
            componentes = previo.setdefault("componentes", [])
            for c in item.get("componentes") or []:
                igual = next((x for x in componentes if x["nombre"] == c["nombre"]), None)
                if igual is None:
                    componentes.append(dict(c))
                else:
                    igual["cantidad"] = _formato_cantidad(float(igual["cantidad"]) + float(c["cantidad"]))
    return resultado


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
    # Detalle de cada producto como en la tarjeta de Cocina (2026-12-13), con
    # los productos repetidos en una sola línea (2026-12-14).
    agregar_componentes(session, orden_d["items"])
    orden_d["items"] = consolidar_items(orden_d["items"])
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


def payload_ticket_detallado_con_vuelto(session, orden: Orden, punto: PuntoVenta, *,
                                        vendedor_nombre: Optional[str], reimpresion: bool) -> dict:
    """Un solo papel por orden con vuelto (pedido de Centro, 2026-12-13): el
    ticket detallado ("orden", igual que payload_ticket) más el bloque
    "vuelto". El agente actual lo imprime con escpos.ticket, que agrega la
    leyenda VUELTO; un agente anterior solo lee "vuelto" y saca el ticket de
    vuelto de siempre."""
    payload = payload_ticket(session, orden, punto)
    payload["vuelto"] = payload_ticket_vuelto(
        orden, punto, vendedor_nombre=vendedor_nombre, reimpresion=reimpresion
    )["vuelto"]
    return payload


def encolar_ticket_vuelto(session, orden: Orden, punto: PuntoVenta, usuario_id: int, *,
                          vendedor_nombre: Optional[str], reimpresion: bool) -> TrabajoImpresion:
    """Crea un trabajo TICKET_VUELTO con el ticket detallado de la orden y su
    vuelto (payload_ticket_detallado_con_vuelto). Con reimpresion=False, el
    ok del agente marca el vuelto como preparado; con True no cambia
    vuelto_estado."""
    trabajo = TrabajoImpresion(
        punto_id=orden.punto_id,
        tipo=TRABAJO_TIPO_TICKET_VUELTO,
        payload=payload_ticket_detallado_con_vuelto(
            session, orden, punto, vendedor_nombre=vendedor_nombre, reimpresion=reimpresion
        ),
        estado=TRABAJO_ESTADO_PENDIENTE,
        solicitado_por=usuario_id,
        orden_id=orden.id,
    )
    session.add(trabajo)
    session.flush()
    return trabajo


def es_reimpresion_vuelto(trabajo: TrabajoImpresion) -> bool:
    return bool(((trabajo.payload or {}).get("vuelto") or {}).get("reimpresion"))
