"""Orden en espera (migración 023): el cliente pasa a recogerla y paga al llegar.

Caso de Centro (2026-12-15): entran órdenes por teléfono que el cliente pasa
a recoger. No se preparan hasta que llega a pagar.

- Se crea sin método de pago (estado y estado_cobro en_espera). No aparece en
  Cocina, no cambia de estado, no se le asigna responsable ni imprime ticket.
- Su transacción no es venta ni descuenta inventario hasta el envío.
- Al llegar el cliente, quien la tomó (o el responsable) elige el método y la
  envía a cocina (POST /api/ordenes/{id}/enviar-cocina): queda pendiente y
  sigue el flujo de siempre. En efectivo pasa a nombre de quien cobra.
- La caja no cierra con órdenes en espera (ORDENES_EN_ESPERA, 409).
"""
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from foodops.db.models import AuditLog, Empresa, Orden, TrabajoImpresion, TransaccionVenta
from foodops.db.models_caja import ItemInventario
from foodops.db.models_stock import ProductoComponente, ProductoMenu, TransaccionComponente
from foodops.utils import timeutils
from tests.integration.test_entregas_efectivo import (
    RELOJ_HOY,
    VENTA_HOY,
    _auth,
    _crear_tienda,
    _entregar,
    _leer,
    _pendientes_agente,
    _resolver,
    _resultado,
)


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    monkeypatch.setattr(timeutils, "ahora_utc", lambda: RELOJ_HOY)


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


@pytest.fixture(scope="module")
def empresa(S):
    s = S()
    e = Empresa(nombre="Orden en espera Test", nit=f"TEST-OE-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.commit()
    eid = e.id
    s.close()
    return eid


@pytest.fixture
def tienda(S, empresa):
    """Sin impresora, con caja de hoy abierta."""
    return _crear_tienda(S, empresa)


@pytest.fixture(scope="module")
def producto(S):
    """Producto del menú con un componente en su receta (2 por unidad)."""
    s = S()
    item = ItemInventario(nombre=f"Pollo espera {uuid.uuid4().hex[:6]}", tipo="vendible",
                          unidad="pieza", orden_conteo=900)
    prod = ProductoMenu(nombre=f"Combo espera {uuid.uuid4().hex[:6]}", precio=75,
                        categoria="combos", activo=True)
    s.add_all([item, prod])
    s.flush()
    s.add(ProductoComponente(producto_menu_id=prod.id, item_inventario_id=item.id, cantidad=2))
    s.commit()
    datos = {"id": prod.id, "nombre": prod.nombre, "item_id": item.id}
    s.close()
    return datos


def _crear(api, quien, producto, **extra):
    body = {
        "cliente_nombre": "Marta",
        "cliente_telefono": "55550000",
        "en_espera": True,
        "items": [{"producto": producto["nombre"], "cantidad": 2, "precio_unitario": "75.00"}],
    }
    body.update(extra)
    return api.post("/api/ordenes/", json=body, headers=_auth(quien))


def _transaccion(api, quien, orden_id, producto, **extra):
    body = {
        "orden_id": orden_id,
        "cliente_nombre": "Marta",
        "precio_venta": 150,
        "items": [{"nombre": producto["nombre"], "cantidad": 2, "precio_unitario": 75,
                   "subtotal": 150, "producto_menu_id": producto["id"]}],
    }
    body.update(extra)
    return api.post("/api/ordenes/transacciones/", json=body, headers=_auth(quien))


def _enviar(api, quien, orden_id, metodo, recibido=None, *, despues=False):
    body = {"metodo_pago": metodo, "preparar_despues": despues}
    if recibido is not None:
        body["dinero_recibido"] = recibido
    return api.post(f"/api/ordenes/{orden_id}/enviar-cocina", json=body, headers=_auth(quien))


def _liberar(api, quien, orden_id):
    return api.post(f"/api/ordenes/{orden_id}/liberar-cocina", headers=_auth(quien))


def _trabajos(S, orden_id):
    s = S()
    try:
        return s.execute(select(TrabajoImpresion).where(
            TrabajoImpresion.orden_id == orden_id, TrabajoImpresion.tipo != "abrir_cajon",
        ).order_by(TrabajoImpresion.id)).scalars().all()
    finally:
        s.close()


@pytest.fixture
def tienda_imp(S, empresa, api):
    t = _crear_tienda(S, empresa, impresora=True)
    r = api.post(f"/api/puntos-venta/{t['punto']}/regenerar-token-agente", headers=_auth(t["admin"]))
    assert r.status_code == 200, r.text
    t["token"] = r.json()["token"]
    return t


def _en_espera(api, t, producto, quien=None):
    r = _crear(api, quien or t["vendedor"], producto)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _transacciones(S, orden_id):
    s = S()
    try:
        return s.execute(
            select(TransaccionVenta).where(TransaccionVenta.orden_id == orden_id)
        ).scalars().all()
    finally:
        s.close()


def _componentes(S, transaccion_id):
    s = S()
    try:
        return s.execute(
            select(func.coalesce(func.sum(TransaccionComponente.cantidad), 0))
            .where(TransaccionComponente.transaccion_id == transaccion_id)
        ).scalar_one()
    finally:
        s.close()


def _bloqueos(api, t):
    r = api.get("/api/caja/bloqueos-cierre", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    return {b["codigo"]: b for b in r.json()["bloqueos"]}


def test_se_crea_en_espera_sin_metodo_y_no_va_a_cocina(api, S, tienda, producto):
    t = tienda
    r = _crear(api, t["vendedor"], producto)
    assert r.status_code == 200, r.text
    o = r.json()
    assert (o["estado"], o["estado_cobro"], o["metodo_pago"], o["total"]) == ("en_espera", "en_espera", None, 150.0)

    # No cambia de estado, no se le asigna responsable ni imprime ticket.
    for quien, estado in ((t["cocinero"], "preparando"), (t["resp"], "listo"), (t["resp"], "entregado")):
        r = api.put(f"/api/ordenes/{o['id']}/status", json={"estado": estado}, headers=_auth(quien))
        assert r.status_code == 409, r.text
        assert "en espera" in r.json()["detail"]
    r = api.put(f"/api/ordenes/{o['id']}/responsable-cocina", json={"personal_id": t["personal_cocina"]},
                headers=_auth(t["cocinero"]))
    assert r.status_code == 409, r.text
    assert _leer(S, Orden, o["id"]).responsable_cocina_id is None

    # El vendedor la encuentra entre sus órdenes en espera (ve solo las de
    # hoy, y el reloj de la prueba está fijo).
    s = S()
    s.get(Orden, o["id"]).created_at = VENTA_HOY
    s.commit()
    s.close()
    r = api.get("/api/ordenes/", params={"estado_cobro": "en_espera"}, headers=_auth(t["vendedor"]))
    assert [x["id"] for x in r.json()] == [o["id"]]


def test_ninguna_orden_vuelve_a_espera(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    assert _enviar(api, t["vendedor"], oid, "tarjeta").status_code == 200
    r = api.put(f"/api/ordenes/{oid}/status", json={"estado": "en_espera"}, headers=_auth(t["resp"]))
    assert r.status_code == 409, r.text
    assert _leer(S, Orden, oid).estado.value == "pendiente"


@pytest.mark.parametrize("extra, mensaje", [
    ({"metodo_pago": "efectivo"}, "no lleva método de pago"),
    ({"dinero_recibido": "200.00"}, "no lleva método de pago"),
    ({"es_domicilio": True, "cliente_direccion": "zona 1"}, "domicilio no queda en espera"),
    ({"en_espera": False}, "Elige el método de pago"),
])
def test_validaciones_al_crear(api, tienda, producto, extra, mensaje):
    r = _crear(api, tienda["vendedor"], producto, **extra)
    assert r.status_code == 422, r.text
    assert mensaje in r.text


def test_transaccion_en_espera_no_es_venta_hasta_el_envio(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    r = _transaccion(api, t["vendedor"], oid, producto)
    assert r.status_code == 200, r.text
    [tx] = _transacciones(S, oid)
    assert (tx.estado, tx.metodo_pago) == ("en_espera", None)
    assert _componentes(S, tx.id) == 0

    r = _enviar(api, t["vendedor"], oid, "tarjeta")
    assert r.status_code == 200, r.text
    o = r.json()
    assert (o["estado"], o["estado_cobro"], o["metodo_pago"]) == ("pendiente", "cobrada", "tarjeta")
    assert o["enviada_cocina_at"] is not None
    [tx] = _transacciones(S, oid)
    assert (tx.estado, tx.metodo_pago) == ("completada", "tarjeta")
    assert _componentes(S, tx.id) == 4  # 2 combos x 2 de la receta

    s = S()
    try:
        audit = s.execute(select(AuditLog).where(
            AuditLog.accion == "ENVIAR_ORDEN_EN_ESPERA", AuditLog.entidad_id == str(oid),
        )).scalar_one()
    finally:
        s.close()
    assert audit.detalle["metodo_pago"] == "tarjeta"
    assert audit.detalle["transacciones"] == 1
    assert audit.detalle["tomada_por"] == t["vendedor"]["user_id"]


def test_transaccion_que_llega_despues_del_envio_se_registra_como_venta(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    assert _enviar(api, t["vendedor"], oid, "transferencia").status_code == 200
    r = _transaccion(api, t["vendedor"], oid, producto)
    assert r.status_code == 200, r.text
    [tx] = _transacciones(S, oid)
    assert (tx.estado, tx.metodo_pago) == ("completada", "transferencia")
    assert _componentes(S, tx.id) == 4


def test_en_efectivo_sigue_el_flujo_de_entrega(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    r = _enviar(api, t["vendedor"], oid, "efectivo", "200.00")
    assert r.status_code == 200, r.text
    o = r.json()
    assert (o["estado"], o["estado_cobro"], o["dinero_recibido"], o["vuelto"]) == (
        "pendiente", "pendiente_recibir", 200.0, 50.0)

    r = api.get("/api/caja/ordenes-por-entregar", headers=_auth(t["vendedor"]))
    assert oid in [x["id"] for x in r.json()["ordenes"]], r.text
    r = _entregar(api, t["vendedor"], [oid], 200)
    assert r.status_code == 200, r.text
    assert _resolver(api, t["resp"], r.json()["id"]).status_code == 200
    assert _leer(S, Orden, oid).estado_cobro == "cobrada"


def test_permisos_para_enviar(api, S, empresa, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    # Cocina no cobra; un vendedor de otra tienda, tampoco.
    otra = _crear_tienda(S, empresa)
    for quien in (t["cocinero"], otra["vendedor"]):
        r = _enviar(api, quien, oid, "tarjeta")
        assert r.status_code == 403, r.text
    # Admin y gerente general no cobran en efectivo.
    r = _enviar(api, t["gerente_general"], oid, "efectivo", "150.00")
    assert r.status_code == 422, r.text
    assert _leer(S, Orden, oid).estado.value == "en_espera"


def test_cualquier_vendedor_de_la_tienda_la_cobra(api, S, tienda, producto):
    """Decisión de Jorge (2026-12-19): el cliente que pasa a recoger llega
    con cualquier vendedor. En efectivo el dinero queda a nombre de quien
    cobra, para que cuadre en su Efectivo en mano."""
    t = tienda
    oid = _en_espera(api, t, producto)
    r = _enviar(api, t["vendedor2"], oid, "efectivo", "200.00")
    assert r.status_code == 200, r.text
    assert (r.json()["estado"], r.json()["estado_cobro"]) == ("pendiente", "pendiente_recibir")
    o = _leer(S, Orden, oid)
    assert (o.tomada_por, o.vuelto) == (t["vendedor2"]["user_id"], 50.0)

    por_entregar = lambda quien: [x["id"] for x in api.get(  # noqa: E731
        "/api/caja/ordenes-por-entregar", headers=_auth(quien)).json()["ordenes"]]
    assert oid in por_entregar(t["vendedor2"])
    assert oid not in por_entregar(t["vendedor"])
    # Ya cobrada: el que la tomó no la cobra otra vez.
    assert _enviar(api, t["vendedor"], oid, "tarjeta").status_code == 409


def test_el_vendedor_ve_el_total_de_las_que_esperan_pago(api, S, tienda, producto):
    """Para cobrarla, el vendedor que no la tomó ve su total y precios
    mientras espera el pago; ya cobrada es venta y se le oculta, como las
    demás órdenes ajenas."""
    t = tienda

    def vista(oid):
        r = api.get("/api/ordenes/", headers=_auth(t["vendedor2"]))
        assert r.status_code == 200, r.text
        return next(o for o in r.json() if o["id"] == oid)

    oid = _en_espera(api, t, producto)
    # El vendedor ve solo las de hoy, y el reloj de la prueba está fijo.
    s = S()
    s.get(Orden, oid).created_at = VENTA_HOY
    s.commit()
    s.close()
    o = vista(oid)
    assert (o["total"], o.get("total_oculto", False)) == (150.0, False)
    assert [(i["precio_unitario"], i["subtotal"]) for i in o["items"]] == [(75.0, 150.0)]

    # Pagada con tarjeta y retenida: sigue a nombre de quien la tomó.
    assert _enviar(api, t["vendedor"], oid, "tarjeta", despues=True).status_code == 200
    o = vista(oid)
    assert (o["estado"], o["total"], o["total_oculto"]) == ("en_espera", None, True)
    assert [(i["precio_unitario"], i["subtotal"]) for i in o["items"]] == [(None, None)]


def test_el_responsable_la_envia_y_el_efectivo_queda_a_su_nombre(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    r = _enviar(api, t["resp"], oid, "efectivo", "150.00")
    assert r.status_code == 200, r.text
    o = _leer(S, Orden, oid)
    assert (o.tomada_por, o.vuelto) == (t["resp"]["user_id"], 0.0)


def test_con_tarjeta_conserva_a_quien_la_tomo(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    assert _enviar(api, t["gerente_punto"], oid, "tarjeta").status_code == 200
    assert _leer(S, Orden, oid).tomada_por == t["vendedor"]["user_id"]


def test_validaciones_al_enviar(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    r = _enviar(api, t["vendedor"], oid, "efectivo", "100.00")
    assert r.status_code == 422, r.text
    assert "no alcanza" in r.json()["detail"]
    r = _enviar(api, t["vendedor"], oid, "tarjeta", "200.00")
    assert r.status_code == 422, r.text
    assert _leer(S, Orden, oid).estado.value == "en_espera"

    assert _enviar(api, t["vendedor"], oid, "efectivo").status_code == 200
    r = _enviar(api, t["vendedor"], oid, "tarjeta")
    assert r.status_code == 409, r.text
    assert _leer(S, Orden, oid).metodo_pago.value == "efectivo"


def test_bloquea_el_cierre_hasta_enviarla_o_cancelarla(api, S, tienda, producto):
    t = tienda
    enviada = _en_espera(api, t, producto)
    cancelada = _en_espera(api, t, producto)
    b = _bloqueos(api, t)["ORDENES_EN_ESPERA"]
    assert b["cantidad"] == 2
    assert {o["id"] for o in b["ordenes"]} == {enviada, cancelada}
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 500}, headers=_auth(t["resp"]))
    assert r.status_code == 409, r.text
    assert "en espera" in r.json()["detail"]

    assert _enviar(api, t["vendedor"], enviada, "tarjeta").status_code == 200
    r = api.post(f"/api/ordenes/{cancelada}/cancelar", json={"motivo": "No llegó", "password": "x"},
                 headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert "ORDENES_EN_ESPERA" not in _bloqueos(api, t)


def test_no_imprime_ticket_en_espera(api, S, empresa, producto):
    t = _crear_tienda(S, empresa, impresora=True)
    oid = _en_espera(api, t, producto)
    r = api.post("/api/impresion/ticket", json={"orden_id": oid}, headers=_auth(t["vendedor"]))
    assert r.status_code == 409, r.text
    assert "en espera" in r.json()["detail"]


def test_el_reporte_del_dia_no_la_cuenta(api, S, tienda, producto):
    t = tienda
    _en_espera(api, t, producto)
    r = api.post("/api/ordenes/", json={
        "cliente_nombre": "Luis", "metodo_pago": "tarjeta",
        "items": [{"producto": producto["nombre"], "cantidad": 1, "precio_unitario": "75.00"}],
    }, headers=_auth(t["vendedor"]))
    assert r.status_code == 200, r.text
    r = api.get(f"/api/ordenes/reporte/{t['punto']}", headers=_auth(t["gerente_punto"]))
    assert r.status_code == 200, r.text
    assert (r.json()["total_ordenes"], r.json()["total_dinero"]) == (1, 75.0)


# ---------------------------------------------------------------------------
# Pagada ahora, preparada más tarde (2026-12-15): el cliente paga y pide que
# la tengan lista horas después. Queda en espera, ya cobrada, hasta que el
# responsable la envía a cocina.
# ---------------------------------------------------------------------------

def test_pagada_con_tarjeta_queda_en_espera_hasta_que_el_responsable_la_envia(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    assert _transaccion(api, t["vendedor"], oid, producto).status_code == 200
    r = _enviar(api, t["vendedor"], oid, "tarjeta", despues=True)
    assert r.status_code == 200, r.text
    o = r.json()
    assert (o["estado"], o["estado_cobro"], o["enviada_cocina_at"]) == ("en_espera", "cobrada", None)
    # Ya es venta (con sus componentes), pero no va a Cocina.
    [tx] = _transacciones(S, oid)
    assert (tx.estado, tx.metodo_pago) == ("completada", "tarjeta")
    assert _componentes(S, tx.id) == 4
    r = api.put(f"/api/ordenes/{oid}/status", json={"estado": "preparando"}, headers=_auth(t["cocinero"]))
    assert r.status_code == 409, r.text
    # No se cobra dos veces, y el cierre la sigue marcando, como pagada.
    assert _enviar(api, t["vendedor"], oid, "tarjeta").status_code == 409
    [b] = _bloqueos(api, t)["ORDENES_EN_ESPERA"]["ordenes"]
    assert (b["id"], b["pagada"]) == (oid, True)

    # La envía el responsable, no el vendedor.
    for quien in (t["vendedor"], t["cocinero"]):
        assert _liberar(api, quien, oid).status_code == 403
    r = _liberar(api, t["resp"], oid)
    assert r.status_code == 200, r.text
    o = r.json()
    assert (o["estado"], o["impresion"]) == ("pendiente", "sin_impresora")
    assert o["enviada_cocina_at"] is not None
    assert "ORDENES_EN_ESPERA" not in _bloqueos(api, t)
    assert _liberar(api, t["resp"], oid).status_code == 409


def test_pasa_a_recoger_en_efectivo_imprime_solo_al_confirmar(api, S, tienda_imp, producto):
    """Decisión de Jorge (2026-12-19): el vendedor que la cobra no imprime su
    ticket; sale una sola vez cuando el responsable confirma el efectivo."""
    t = tienda_imp
    oid = _en_espera(api, t, producto)
    assert _enviar(api, t["vendedor"], oid, "efectivo", "200.00").status_code == 200
    for quien in (t["vendedor"], t["resp"]):
        r = api.post("/api/impresion/ticket", json={"orden_id": oid}, headers=_auth(quien))
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["codigo"] == "TICKET_AL_CONFIRMAR"
    assert _trabajos(S, oid) == []

    r = _entregar(api, t["vendedor"], [oid], 200)
    assert r.status_code == 200, r.text
    assert _resolver(api, t["resp"], r.json()["id"]).status_code == 200
    assert [x.tipo for x in _trabajos(S, oid)] == ["ticket_vuelto"]


def test_pasa_a_recoger_con_tarjeta_se_imprime_al_cobrar(api, S, tienda_imp, producto):
    """Con tarjeta nace cobrada: no hay confirmación que espere."""
    t = tienda_imp
    oid = _en_espera(api, t, producto)
    assert _enviar(api, t["vendedor2"], oid, "tarjeta").status_code == 200
    r = api.post("/api/impresion/ticket", json={"orden_id": oid}, headers=_auth(t["vendedor2"]))
    assert r.status_code == 201, r.text


def test_no_se_libera_sin_cobrar(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    r = _liberar(api, t["resp"], oid)
    assert r.status_code == 409, r.text
    assert "no está cobrada" in r.json()["detail"]


def test_pagada_en_efectivo_el_dinero_llega_al_responsable_y_el_papel_sale_al_enviarla(api, S, tienda_imp, producto):
    t = tienda_imp
    oid = _en_espera(api, t, producto)
    r = _enviar(api, t["vendedor"], oid, "efectivo", "200.00", despues=True)
    assert r.status_code == 200, r.text
    assert (r.json()["estado"], r.json()["estado_cobro"]) == ("en_espera", "pendiente_recibir")

    # El vendedor entrega el efectivo y el cajero confirma: no sale papel,
    # la orden sigue en espera.
    r = api.get("/api/caja/ordenes-por-entregar", headers=_auth(t["vendedor"]))
    assert oid in [x["id"] for x in r.json()["ordenes"]], r.text
    r = _entregar(api, t["vendedor"], [oid], 200)
    assert r.status_code == 200, r.text
    assert _resolver(api, t["resp"], r.json()["id"]).status_code == 200
    o = _leer(S, Orden, oid)
    assert (o.estado.value, o.estado_cobro, float(o.vuelto_monto), o.vuelto_estado) == (
        "en_espera", "cobrada", 50.0, None)
    assert _trabajos(S, oid) == []
    # Caja no reimprime el vuelto antes de tiempo: sale al enviarla.
    r = api.post(f"/api/caja/vueltos/{oid}/reintentar", headers=_auth(t["resp"]))
    assert r.status_code == 409, r.text
    assert _trabajos(S, oid) == []

    # Al enviarla sale un solo papel, con el vuelto; su ok lo marca preparado.
    r = _liberar(api, t["resp"], oid)
    assert r.status_code == 200, r.text
    assert r.json()["impresion"] == "encolado"
    [trabajo] = _trabajos(S, oid)
    assert (trabajo.tipo, trabajo.motivo, trabajo.id) == ("ticket_vuelto", "liberar_espera", r.json()["ticket_trabajo_id"])
    pendientes = _pendientes_agente(api, t)
    assert trabajo.id in [p["id"] for p in pendientes]
    _resultado(api, t, trabajo.id, "ok")
    assert _leer(S, Orden, oid).vuelto_estado == "preparado"


def test_pagada_en_efectivo_sin_confirmar_el_papel_sale_al_confirmar(api, S, tienda_imp, producto):
    t = tienda_imp
    oid = _en_espera(api, t, producto)
    assert _enviar(api, t["vendedor"], oid, "efectivo", "150.00", despues=True).status_code == 200
    r = _liberar(api, t["resp"], oid)
    assert r.status_code == 200, r.text
    assert r.json()["impresion"] == "al_confirmar"
    assert _trabajos(S, oid) == []
    r = _entregar(api, t["vendedor"], [oid], 150)
    assert _resolver(api, t["resp"], r.json()["id"]).status_code == 200
    [trabajo] = _trabajos(S, oid)
    assert trabajo.tipo == "ticket"


def test_pagada_en_espera_cuenta_en_el_reporte_del_dia(api, S, tienda, producto):
    t = tienda
    oid = _en_espera(api, t, producto)
    _en_espera(api, t, producto)
    assert _enviar(api, t["vendedor"], oid, "tarjeta", despues=True).status_code == 200
    r = api.get(f"/api/ordenes/reporte/{t['punto']}", headers=_auth(t["gerente_punto"]))
    assert (r.json()["total_ordenes"], r.json()["total_dinero"]) == (1, 150.0)
