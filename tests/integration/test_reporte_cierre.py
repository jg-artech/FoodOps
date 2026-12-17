"""Arqueo por denominación, foto fija del cierre y reporte de un cierre
(migración 020).

Al cerrar, el cajero cuenta billetes y monedas; el total es el efectivo
contado. El desglose del esperado se guarda tal cual (cierre_detalle) y el
reporte lo lee sin recalcular. GET /api/caja/cierres/{id}/reporte: el
responsable ve los de su tienda; gerente general y admin, los de todas.
"""

import uuid
from io import BytesIO
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.db.models import AuditLog, Empresa, MetodoPago, Orden, OrdenEstado, OrdenItem, TransaccionVenta
from foodops.db.models_stock import (
    CategoriaMenu,
    PedidoReabastecimiento,
    PedidoReabastecimientoItem,
    ProductoMenu,
    ReglaReabastecimiento,
    TransaccionComponente,
)
from foodops.db.models_caja import (
    ArqueoCaja,
    CajaDiaria,
    Desperdicio,
    Gasto,
    InventarioDetalle,
    InventarioDiario,
    ItemInventario,
)
from foodops.utils import timeutils
from tests.integration.test_entregas_efectivo import (
    HOY,
    RELOJ_HOY,
    VENTA_AYER,
    VENTA_HOY,
    URL_VUELTOS,
    _auth,
    _crear_tienda,
    _entregar,
    _inventario_cierre,
    _orden,
    _resolver,
)

URL_CERRAR = "/api/caja/cerrar"


def _url_reporte(caja_id):
    return f"/api/caja/cierres/{caja_id}/reporte"


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    monkeypatch.setattr(timeutils, "ahora_utc", lambda: RELOJ_HOY)


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


@pytest.fixture(scope="module")
def empresa(S):
    s = S()
    e = Empresa(nombre="Reporte cierre Test", nit=f"TEST-RC-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.commit()
    eid = e.id
    s.close()
    return eid


@pytest.fixture
def tienda(S, empresa):
    """Tienda sin impresora con caja de hoy abierta (fondo Q500)."""
    return _crear_tienda(S, empresa)


def _billetes(**cantidades):
    """_billetes(b200=2, b100=1, m0_25=4) -> líneas de arqueo."""
    lineas = []
    for clave, cantidad in cantidades.items():
        tipo = "billete" if clave[0] == "b" else "moneda"
        lineas.append({"tipo": tipo, "denominacion": clave[1:].replace("_", "."), "cantidad": cantidad})
    return lineas


def _dia_con_movimientos(api, S, t):
    """Q500 de fondo; una venta de Q95 pagada con Q100 (vuelto Q5 entregado);
    otra de Q60 exacta; un gasto de Q20. Esperado: 500 + 160 - 5 - 20 = 635."""
    a = _orden(S, t, t["vendedor"], 95, recibido=100, vuelto=5)
    b = _orden(S, t, t["vendedor"], 60, recibido=60, vuelto=0)
    eid = _entregar(api, t["vendedor"], [a, b], 160).json()["id"]
    assert _resolver(api, t["resp"], eid).status_code == 200
    assert api.put(f"{URL_VUELTOS}/{a}/preparado-manual", headers=_auth(t["resp"])).status_code == 200
    assert api.put(f"/api/ordenes/{a}/vuelto-entregado", headers=_auth(t["cocinero"])).status_code == 200
    r = api.post("/api/gastos", json={"categoria": "insumos", "descripcion": "Carbón", "monto": 20},
                 headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    _inventario_cierre(S, t, t["caja"])
    return a, b, eid


# 635 = 3×200 + 1×20 + 1×10 + 1×5
ARQUEO_635 = _billetes(b200=3, b20=1, b10=1, b5=1)


def _leer_caja(S, caja_id):
    s = S()
    try:
        c = s.get(CajaDiaria, caja_id)
        s.expunge(c)
        return c
    finally:
        s.close()


def _arqueo_guardado(S, caja_id):
    s = S()
    try:
        return [(a.tipo, Decimal(str(a.denominacion)), a.cantidad) for a in s.execute(
            select(ArqueoCaja).where(ArqueoCaja.caja_id == caja_id).order_by(ArqueoCaja.id)).scalars()]
    finally:
        s.close()


# ─── Arqueo y foto fija al cerrar ───

def test_cierre_con_arqueo_guarda_denominaciones_y_foto_fija(api, S, tienda):
    t = tienda
    a, b, eid = _dia_con_movimientos(api, S, t)
    arqueo = ARQUEO_635 + [{"tipo": "moneda", "denominacion": "0.50", "cantidad": 0}]  # cero: no se guarda
    r = api.post(URL_CERRAR, json={"arqueo": arqueo, "observacion": "  Todo en orden  "},
                 headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert r.json()["observacion_cierre"] == "Todo en orden"

    caja = _leer_caja(S, t["caja"])
    assert caja.efectivo_contado == Decimal("635.00")
    assert caja.efectivo_esperado == Decimal("635.00") and caja.descuadre == 0
    assert _arqueo_guardado(S, t["caja"]) == [
        ("billete", Decimal("200.00"), 3), ("billete", Decimal("20.00"), 1),
        ("billete", Decimal("10.00"), 1), ("billete", Decimal("5.00"), 1),
    ]

    foto = caja.cierre_detalle
    assert foto["efectivo_esperado"] == 635.0 and foto["fondo_inicial"] == 500.0
    assert foto["recibido_entregas"] == 160.0 and foto["vuelto_entregado"] == 5.0
    assert foto["ventas_efectivo"] == 155.0
    assert foto["total_gastos"] == 20.0
    assert [g["descripcion"] for g in foto["gastos"]] == ["Carbón"]
    (entrega,) = foto["entregas"]
    assert entrega["entrega_id"] == eid and entrega["recibido"] == 160.0
    assert {o["orden_id"]: (o["recibido"], o["vuelto_entregado"]) for o in entrega["ordenes"]} == {
        a: (100.0, 5.0), b: (60.0, 0.0)}

    log = S().execute(select(AuditLog).where(
        AuditLog.accion == "CERRAR_CAJA", AuditLog.entidad_id == str(t["caja"]))).scalar_one()
    assert log.detalle["con_arqueo"] is True and log.detalle["observacion"] == "Todo en orden"


def test_descuadre_con_arqueo(api, S, tienda):
    t = tienda
    _dia_con_movimientos(api, S, t)
    r = api.post(URL_CERRAR, json={"arqueo": _billetes(b200=3, b20=1, b10=1)}, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert float(r.json()["efectivo_contado"]) == 630 and float(r.json()["descuadre"]) == -5


def test_arqueo_con_monedas_y_billete_y_moneda_de_un_quetzal(api, S, tienda):
    t = tienda
    _dia_con_movimientos(api, S, t)
    # 600 + 20 + 10 + 2×1 (billete) + 2×1 (moneda) + 1×0.50 + 2×0.25 = 635
    arqueo = _billetes(b200=3, b20=1, b10=1, b1=2, m1=2, m0_50=1, m0_25=2)
    r = api.post(URL_CERRAR, json={"arqueo": arqueo, "efectivo_contado": 635}, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert float(r.json()["descuadre"]) == 0
    guardado = _arqueo_guardado(S, t["caja"])
    assert ("billete", Decimal("1.00"), 2) in guardado and ("moneda", Decimal("1.00"), 2) in guardado


def test_cierre_solo_con_monto_sigue_funcionando(api, S, tienda):
    """Clientes anteriores mandan solo efectivo_contado: cierra sin arqueo,
    pero igual guarda la foto fija."""
    t = tienda
    _dia_con_movimientos(api, S, t)
    r = api.post(URL_CERRAR, json={"efectivo_contado": 635}, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert _arqueo_guardado(S, t["caja"]) == []
    caja = _leer_caja(S, t["caja"])
    assert caja.cierre_detalle["efectivo_esperado"] == 635.0 and caja.observacion_cierre is None


@pytest.mark.parametrize("body", [
    {},
    {"arqueo": ARQUEO_635, "efectivo_contado": 600},  # no es la suma
    {"arqueo": _billetes(b0_50=1)},  # no hay billete de Q0.50
    {"arqueo": _billetes(m200=1)},  # no hay moneda de Q200
    {"arqueo": _billetes(b3=1)},  # no existe Q3
    {"arqueo": _billetes(b200=1) + _billetes(b200=2)},  # repetida
    {"arqueo": _billetes(b200=-1)},
    {"arqueo": ARQUEO_635, "observacion": "x" * 501},
])
def test_cierre_invalido_da_422_y_no_cierra(api, S, tienda, body):
    t = tienda
    _inventario_cierre(S, t, t["caja"])
    r = api.post(URL_CERRAR, json=body, headers=_auth(t["resp"]))
    assert r.status_code == 422, r.text
    assert _leer_caja(S, t["caja"]).estado == "abierta"


def test_cierre_bloqueado_no_guarda_arqueo(api, S, tienda):
    """Sin inventario de cierre no se cierra, y el arqueo no queda guardado."""
    t = tienda
    r = api.post(URL_CERRAR, json={"arqueo": _billetes(b100=5)}, headers=_auth(t["resp"]))
    assert r.status_code == 400
    assert _arqueo_guardado(S, t["caja"]) == []
    assert _leer_caja(S, t["caja"]).cierre_detalle is None


# ─── Reporte de un cierre ───

def _cerrar_dia_completo(api, S, t):
    a, b, eid = _dia_con_movimientos(api, S, t)
    tarjeta = _orden(S, t, t["vendedor"], 80, cobro="cobrada", metodo=MetodoPago.TARJETA)
    s = S()
    item = ItemInventario(nombre=f"Pollo RC {uuid.uuid4().hex[:6]}", tipo="vendible", unidad="unidad",
                          orden_conteo=1)
    s.add(item)
    s.flush()
    apertura = InventarioDiario(caja_id=t["caja"], punto_id=t["punto"], fecha=HOY, momento="apertura",
                                registrado_por=t["resp"]["user_id"], completado=True)
    s.add(apertura)
    s.flush()
    s.add(InventarioDetalle(inventario_id=apertura.id, item_id=item.id, cantidad=10))
    cierre = s.execute(select(InventarioDiario).where(
        InventarioDiario.caja_id == t["caja"], InventarioDiario.momento == "cierre")).scalar_one()
    s.add(InventarioDetalle(inventario_id=cierre.id, item_id=item.id, cantidad=4))
    s.add(AuditLog(usuario_id=t["resp"]["user_id"], punto_id=t["punto"], accion="ORDEN_CANCELADA",
                   entidad="orden", entidad_id="999999",
                   detalle={"numero_orden": "ORD-X-1", "motivo": "Cliente se fue"}))
    s.commit()
    item_id = item.id
    s.close()
    r = api.post(URL_CERRAR, json={"arqueo": ARQUEO_635, "observacion": "Sin novedad"},
                 headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    return {"a": a, "b": b, "tarjeta": tarjeta, "entrega": eid, "item": item_id}


def test_reporte_de_cierre_trae_todas_las_secciones(api, S, tienda):
    t = tienda
    d = _cerrar_dia_completo(api, S, t)
    r = api.get(_url_reporte(t["caja"]), headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    rep = r.json()

    caja = rep["caja"]
    assert caja["estado"] == "cerrada" and caja["punto_nombre"].startswith("Tienda entregas")
    assert caja["abierta_por_nombre"] and caja["cerrada_por_nombre"]
    assert caja["observacion_cierre"] == "Sin novedad"
    assert rep["reconstruido"] is False
    assert rep["cuadre"] == _leer_caja(S, t["caja"]).cierre_detalle
    assert rep["arqueo"]["total"] == 635.0
    assert [(x["tipo"], x["denominacion"], x["cantidad"], x["subtotal"]) for x in rep["arqueo"]["lineas"]] == [
        ("billete", 200.0, 3, 600.0), ("billete", 20.0, 1, 20.0), ("billete", 10.0, 1, 10.0), ("billete", 5.0, 1, 5.0)]

    ventas = rep["ventas"]
    assert {m["metodo"]: (m["ordenes"], m["total"]) for m in ventas["por_metodo"]} == {
        "efectivo": (2, 155.0), "tarjeta": (1, 80.0)}
    assert ventas["total"] == 235.0
    assert [o["orden_id"] for o in ventas["otros_metodos"]] == [d["tarjeta"]]

    inv = rep["inventario"]
    assert inv["apertura"]["completado"] and inv["cierre"]["completado"]
    (item,) = [i for i in inv["items"] if i["item_id"] == d["item"]]
    assert (item["apertura"], item["cierre"]) == (10.0, 4.0)
    assert (item["ingreso"], item["consumo"], item["desperdicio"], item["inv_teorico"], item["diferencia"]) == (
        0.0, 0.0, 0.0, 10.0, 6.0)

    (cancelada,) = rep["cancelaciones"]
    assert cancelada["numero_orden"] == "ORD-X-1" and cancelada["motivo"] == "Cliente se fue"
    assert cancelada["origen"] == "ordenes" and cancelada["cancelada_por"]


def test_inventario_del_reporte_va_en_el_orden_del_conteo(api, S, tienda):
    """Una sola lista por orden_conteo, como el Inventario Diario (migración
    022): antes se agrupaba por tipo en orden alfabético (desechable, insumo,
    vendible), distinto del conteo."""
    t = tienda
    _inventario_cierre(S, t, t["caja"])
    s = S()
    marca = uuid.uuid4().hex[:6]
    base = 9_000_000 + int(marca, 16) % 100_000 * 10
    items = [
        ItemInventario(nombre=f"Pollo orden {marca}", tipo="vendible", unidad="unidad", orden_conteo=base),
        ItemInventario(nombre=f"Caja orden {marca}", tipo="desechable", unidad="unidad", orden_conteo=base + 1),
        ItemInventario(nombre=f"Arroz orden {marca}", tipo="insumo", unidad="lb", orden_conteo=base + 2),
    ]
    s.add_all(items)
    s.flush()
    cierre = s.execute(select(InventarioDiario).where(
        InventarioDiario.caja_id == t["caja"], InventarioDiario.momento == "cierre")).scalar_one()
    for item in items:
        s.add(InventarioDetalle(inventario_id=cierre.id, item_id=item.id, cantidad=2))
    s.commit()
    ids = [i.id for i in items]
    s.close()
    _cerrar(api, t)

    rep = api.get(_url_reporte(t["caja"]), headers=_auth(t["resp"])).json()
    assert [i["item_id"] for i in rep["inventario"]["items"] if i["item_id"] in ids] == ids


def test_inventario_del_reporte_calcula_teorico_y_diferencia(api, S, tienda):
    """Inv. teórico = apertura + ingreso − consumo − desperdicio; diferencia =
    teórico − cierre. Ingreso y consumo vienen de las mismas fuentes que Stock
    en Vivo (pedidos de reabastecimiento entregados y receta de las ventas);
    los tres se cuentan mientras la caja estuvo abierta, sin órdenes
    canceladas."""
    t = tienda
    _inventario_cierre(S, t, t["caja"])
    ahora = datetime.utcnow()
    s = S()
    s.get(CajaDiaria, t["caja"]).created_at = ahora - timedelta(hours=2)
    marca = uuid.uuid4().hex[:6]
    pollo, vaso, salsa, plato = (
        ItemInventario(nombre=f"{n} {marca}", tipo=tipo, unidad="unidad", orden_conteo=k)
        for k, (n, tipo) in enumerate(
            [("Pollo RT", "vendible"), ("Vaso RT", "desechable"), ("Salsa RT", "insumo"), ("Plato RT", "desechable")],
            start=1)
    )
    s.add_all([pollo, vaso, salsa, plato])
    s.flush()
    apertura = InventarioDiario(caja_id=t["caja"], punto_id=t["punto"], fecha=HOY, momento="apertura",
                                registrado_por=t["resp"]["user_id"], completado=True)
    s.add(apertura)
    s.flush()
    cierre = s.execute(select(InventarioDiario).where(
        InventarioDiario.caja_id == t["caja"], InventarioDiario.momento == "cierre")).scalar_one()
    # Pollo: 10 al abrir, entran 5, se venden 3, se bota 1 y se cuentan 10.
    # Vaso: 8 al abrir, se cuenta solo al abrir (sin cierre). Salsa: solo al cerrar.
    for item, cant in ((pollo, 10), (vaso, 8), (plato, 4)):
        s.add(InventarioDetalle(inventario_id=apertura.id, item_id=item.id, cantidad=cant))
    for item, cant in ((pollo, 10), (salsa, 6), (plato, 3)):
        s.add(InventarioDetalle(inventario_id=cierre.id, item_id=item.id, cantidad=cant))

    pedido = PedidoReabastecimiento(punto_id=t["punto"], tipo="solicitud_central", estado="entregado",
                                    creado_por=t["resp"]["user_id"], confirmado_at=ahora - timedelta(hours=1))
    viejo = PedidoReabastecimiento(punto_id=t["punto"], tipo="solicitud_central", estado="entregado",
                                   creado_por=t["resp"]["user_id"], confirmado_at=ahora - timedelta(hours=3))
    s.add_all([pedido, viejo])
    s.flush()
    s.add(PedidoReabastecimientoItem(pedido_id=pedido.id, item_inventario_id=pollo.id,
                                     cantidad_solicitada=5, cantidad_recibida=5))
    # Antes de abrir la caja: ya está en el conteo de apertura.
    s.add(PedidoReabastecimientoItem(pedido_id=viejo.id, item_inventario_id=pollo.id,
                                     cantidad_solicitada=7, cantidad_recibida=7))
    for cant, cuando in ((1, ahora - timedelta(minutes=20)), (4, ahora - timedelta(hours=3))):
        s.add(Desperdicio(punto_id=t["punto"], item_inventario_id=pollo.id, cantidad=cant, unidad="unidad",
                          registrado_por=t["resp"]["user_id"], created_at=cuando))
    # Sin item de inventario: no cuenta.
    s.add(Desperdicio(punto_id=t["punto"], producto_id=1, cantidad=9, unidad="unidad",
                      registrado_por=t["resp"]["user_id"], created_at=ahora - timedelta(minutes=20)))
    s.commit()
    ids = {"pollo": pollo.id, "vaso": vaso.id, "salsa": salsa.id, "plato": plato.id}
    s.close()

    vendida = _orden(S, t, t["vendedor"], 50, cobro="cobrada", metodo=MetodoPago.TARJETA)
    cancelada = _orden(S, t, t["vendedor"], 50, cobro="cobrada", metodo=MetodoPago.TARJETA)
    s = S()
    s.get(Orden, cancelada).estado = OrdenEstado.CANCELADO
    for oid, cant in ((vendida, 3), (cancelada, 2)):
        tv = s.execute(select(TransaccionVenta).where(TransaccionVenta.orden_id == oid)).scalar_one()
        s.add(TransaccionComponente(transaccion_id=tv.id, item_inventario_id=ids["pollo"], cantidad=cant,
                                    tipo_origen="fijo", created_at=ahora - timedelta(minutes=30)))
    tv = s.execute(select(TransaccionVenta).where(TransaccionVenta.orden_id == vendida)).scalar_one()
    s.add(TransaccionComponente(transaccion_id=tv.id, item_inventario_id=ids["vaso"], cantidad=2,
                                tipo_origen="fijo", created_at=ahora - timedelta(minutes=30)))
    s.commit()
    s.close()

    # Stock en Vivo con la caja abierta: mismo cálculo (desde la apertura).
    en_vivo = _stock_en_vivo(api, t)
    assert _fila_stock(en_vivo[ids["pollo"]]) == (10.0, 5.0, 3.0, 1.0, 11.0, 10.0, 1.0)
    assert ids["salsa"] in en_vivo  # se cuenta al abrir: sale con apertura 0
    _cerrar(api, t)

    rep = api.get(_url_reporte(t["caja"]), headers=_auth(t["resp"])).json()
    filas = {i["item_id"]: i for i in rep["inventario"]["items"]}
    campos = ("apertura", "ingreso", "consumo", "desperdicio", "inv_teorico", "cierre", "diferencia")
    # Ya cerrada, Stock en Vivo sigue mostrando esa caja, con los mismos
    # números que el reporte (pedido de Jorge, 2026-12-17).
    en_vivo = _stock_en_vivo(api, t)
    for nombre in ("pollo", "vaso", "plato"):
        assert _fila_stock(en_vivo[ids[nombre]]) == tuple(
            0.0 if v is None and c == "apertura" else v for c, v in ((c, filas[ids[nombre]][c]) for c in campos)), nombre
    # Pollo: 10 + 5 − 3 − 1 = 11 teórico; contados 10: falta 1. El pedido y el
    # desperdicio de antes de abrir la caja y la orden cancelada no cuentan.
    assert tuple(filas[ids["pollo"]][c] for c in campos) == (10.0, 5.0, 3.0, 1.0, 11.0, 10.0, 1.0)
    # Vaso sin conteo de cierre: teórico sí, diferencia no; la fila sigue.
    assert tuple(filas[ids["vaso"]][c] for c in campos) == (8.0, 0.0, 2.0, 0.0, 6.0, None, None)
    # Salsa sin conteo de apertura: sin teórico ni diferencia.
    assert tuple(filas[ids["salsa"]][c] for c in campos) == (None, 0.0, 0.0, 0.0, None, 6.0, None)
    # Plato: 4 teórico, 3 contados: falta 1.
    assert tuple(filas[ids["plato"]][c] for c in campos) == (4.0, 0.0, 0.0, 0.0, 4.0, 3.0, 1.0)

    # El Excel lleva las mismas columnas y valores.
    r = api.get(f"{_url_reporte(t['caja'])}/excel", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    hoja = load_workbook(BytesIO(r.content))["Inventario"]
    (fila,) = [f for f in hoja.iter_rows(values_only=True) if f[0] == f"Pollo RT {marca}"]
    assert list(fila[3:]) == [10, 5, 0, 3, 1, 11, 10, 1]


def _stock_en_vivo(api, t):
    r = api.get("/api/stock/actual", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    return {x["item_id"]: x for x in r.json()}


def _fila_stock(x):
    return (x["cantidad_apertura"], x["cantidad_recibida"], x["consumo_teorico"], x["desperdicio"],
            x["stock_estimado"], x["cantidad_cierre"], x["diferencia"])


def test_stock_en_vivo_usa_la_caja_de_ayer_abierta(api, S, tienda):
    """Con la caja de ayer abierta (se cierra pasada la medianoche), Stock en
    Vivo toma su apertura y cuenta desde que se abrió; antes buscaba la
    apertura de hoy y salía todo en 0."""
    t = tienda
    ahora = datetime.utcnow()
    s = S()
    caja = s.get(CajaDiaria, t["caja"])
    caja.fecha = HOY - timedelta(days=1)
    caja.created_at = ahora - timedelta(hours=20)
    item = ItemInventario(nombre=f"Pollo ayer {uuid.uuid4().hex[:6]}", tipo="vendible", unidad="unidad",
                          orden_conteo=1)
    s.add(item)
    s.flush()
    apertura = InventarioDiario(caja_id=t["caja"], punto_id=t["punto"], fecha=HOY - timedelta(days=1),
                                momento="apertura", registrado_por=t["resp"]["user_id"], completado=True)
    s.add(apertura)
    s.flush()
    s.add(InventarioDetalle(inventario_id=apertura.id, item_id=item.id, cantidad=30))
    s.add(Desperdicio(punto_id=t["punto"], item_inventario_id=item.id, cantidad=2, unidad="unidad",
                      registrado_por=t["resp"]["user_id"], created_at=ahora - timedelta(hours=1)))
    s.commit()
    item_id = item.id
    s.close()
    oid = _orden(S, t, t["vendedor"], 50, cobro="cobrada", metodo=MetodoPago.TARJETA)
    s = S()
    tv = s.execute(select(TransaccionVenta).where(TransaccionVenta.orden_id == oid)).scalar_one()
    s.add(TransaccionComponente(transaccion_id=tv.id, item_inventario_id=item_id, cantidad=4,
                                tipo_origen="fijo", created_at=ahora - timedelta(hours=2)))
    s.commit()
    s.close()

    fila = _stock_en_vivo(api, t)[item_id]
    assert fila["caja_id"] == t["caja"]
    assert _fila_stock(fila) == (30.0, 0.0, 4.0, 2.0, 24.0, None, None)


def test_estado_de_stock_en_vivo_para_el_responsable(api, S, tienda):
    """Estado de cada item (2026-12-17), en cada fila y para el responsable
    (antes solo gerencia lo tenía; al responsable le salía todo OK): con
    regla, por su mínimo, como Abastecimiento; sin regla, por los días que
    alcanza con el consumo promedio de 7 días, sin órdenes canceladas; sin
    regla ni consumo, SIN_DATOS (antes OK, en verde, aunque estuviera en 0)."""
    t = tienda
    marca = uuid.uuid4().hex[:6]
    s = S()
    nombres = ("regla tienda", "regla general", "consumo", "sin datos")
    items = [ItemInventario(nombre=f"Estado {n} {marca}", tipo="desechable", unidad="unidad", orden_conteo=k)
             for k, n in enumerate(nombres, start=1)]
    s.add_all(items)
    s.flush()
    apertura = InventarioDiario(caja_id=t["caja"], punto_id=t["punto"], fecha=HOY, momento="apertura",
                                registrado_por=t["resp"]["user_id"], completado=True)
    s.add(apertura)
    s.flush()
    for item, cant in zip(items, (8, 8, 9, 0)):
        s.add(InventarioDetalle(inventario_id=apertura.id, item_id=item.id, cantidad=cant))
    s.add_all([
        # La de la tienda gana a la general del mismo item.
        ReglaReabastecimiento(item_inventario_id=items[0].id, punto_venta_id=t["punto"], stock_minimo=20,
                              stock_maximo=60),
        ReglaReabastecimiento(item_inventario_id=items[0].id, punto_venta_id=None, stock_minimo=5, stock_maximo=9),
        ReglaReabastecimiento(item_inventario_id=items[1].id, punto_venta_id=None, stock_minimo=10, stock_maximo=30),
    ])
    s.commit()
    ids = [i.id for i in items]
    s.close()
    vendida = _orden(S, t, t["vendedor"], 50, cobro="cobrada", metodo=MetodoPago.TARJETA)
    cancelada = _orden(S, t, t["vendedor"], 50, cobro="cobrada", metodo=MetodoPago.TARJETA)
    s = S()
    s.get(Orden, cancelada).estado = OrdenEstado.CANCELADO
    for oid, cant in ((vendida, 14), (cancelada, 70)):
        tv = s.execute(select(TransaccionVenta).where(TransaccionVenta.orden_id == oid)).scalar_one()
        s.add(TransaccionComponente(transaccion_id=tv.id, item_inventario_id=ids[2], cantidad=cant,
                                    tipo_origen="fijo", created_at=VENTA_AYER))
    s.commit()
    s.close()

    filas = _stock_en_vivo(api, t)
    estado = {i: (filas[i]["estado"], filas[i]["criterio"]) for i in ids}
    # 8 bajo la mitad del mínimo de la tienda (20): urgente.
    assert estado[ids[0]] == ("URGENTE", "regla")
    assert (filas[ids[0]]["stock_minimo"], filas[ids[0]]["stock_maximo"]) == (20.0, 60.0)
    # 8 bajo el mínimo general (10), sobre la mitad: por pedir.
    assert estado[ids[1]] == ("NORMAL", "regla")
    # 14 en 7 días = 2 por día; 9 alcanzan 4.5 días. Con la cancelada (84)
    # serían 0.75 días: urgente.
    assert estado[ids[2]] == ("NORMAL", "consumo")
    assert (filas[ids[2]]["consumo_diario_promedio"], filas[ids[2]]["dias_disponibles"]) == (2.0, 4.5)
    assert estado[ids[3]] == ("SIN_DATOS", "sin_datos")

    # Gerencia ve lo mismo en su dashboard, y la sugerencia con regla es la
    # de Abastecimiento: hasta el mínimo, sin pasar del máximo.
    r = api.get("/api/gerencia/dashboard", params={"punto_id": t["punto"]}, headers=_auth(t["gerente_general"]))
    assert r.status_code == 200, r.text
    d = r.json()
    assert {x["item_id"]: x["estado"] for x in d["stock"] if x["item_id"] in ids} == {
        i: e for i, (e, _) in estado.items()}
    rec = {x["item_id"]: x for x in d["recomendaciones"] if x["item_id"] in ids}
    assert rec[ids[0]]["cantidad_sugerida"] == 12.0
    assert rec[ids[3]]["recomendacion"] == "SIN_DATOS"


def test_consumo_del_dia_expone_desperdicio_e_inv_teorico(api, S, tienda):
    """GET /inventario/consumo (solo API): inv_teorico = apertura + recibido −
    consumo_teorico − desperdicio y diferencia_inventario = inv_teorico −
    cierre, con signo; nula sin conteo de cierre. consumo_real sigue igual
    (ya resta el desperdicio)."""
    t = tienda
    marca = uuid.uuid4().hex[:6]
    s = S()
    contado = ItemInventario(nombre=f"Costilla CD {marca}", tipo="vendible", unidad="lb", orden_conteo=1)
    sin_cierre = ItemInventario(nombre=f"Pepsi CD {marca}", tipo="vendible", unidad="unidad", orden_conteo=2)
    s.add_all([contado, sin_cierre])
    s.flush()
    apertura = InventarioDiario(caja_id=t["caja"], punto_id=t["punto"], fecha=HOY, momento="apertura",
                                registrado_por=t["resp"]["user_id"], completado=True)
    cierre = InventarioDiario(caja_id=t["caja"], punto_id=t["punto"], fecha=HOY, momento="cierre",
                              registrado_por=t["resp"]["user_id"], completado=True)
    s.add_all([apertura, cierre])
    s.flush()
    s.add(InventarioDetalle(inventario_id=apertura.id, item_id=contado.id, cantidad=10))
    s.add(InventarioDetalle(inventario_id=apertura.id, item_id=sin_cierre.id, cantidad=5))
    s.add(InventarioDetalle(inventario_id=cierre.id, item_id=contado.id, cantidad=6))
    s.add(Desperdicio(punto_id=t["punto"], item_inventario_id=contado.id, cantidad=1, unidad="lb",
                      registrado_por=t["resp"]["user_id"], created_at=VENTA_HOY))
    s.add(TransaccionVenta(punto_id=t["punto"], precio_venta=100, metodo_pago="tarjeta", estado="completada",
                           created_at=VENTA_HOY, items_json=[{"nombre": contado.nombre, "cantidad": 2}]))
    s.commit()
    ids = (contado.id, sin_cierre.id)
    s.close()

    r = api.get("/api/inventario/consumo", params={"fecha": HOY.isoformat(), "punto_id": t["punto"]},
                headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    filas = {c["item_id"]: c for c in r.json()["items"]}
    c = filas[ids[0]]
    assert (c["desperdicio"], c["consumo_teorico"], c["consumo_real"]) == (1.0, 2.0, 3.0)
    assert (c["inv_teorico"], c["diferencia_inventario"]) == (7.0, 1.0)
    assert (filas[ids[1]]["inv_teorico"], filas[ids[1]]["diferencia_inventario"]) == (5.0, None)


def test_reporte_usa_la_foto_fija_aunque_cambien_los_datos(api, S, tienda):
    """Un gasto agregado después del cierre no cambia el reporte."""
    t = tienda
    _cerrar_dia_completo(api, S, t)
    s = S()
    s.add(Gasto(caja_id=t["caja"], punto_id=t["punto"], categoria="otros", descripcion="Tardío",
                monto=99, registrado_por=t["resp"]["user_id"]))
    s.commit()
    s.close()
    cuadre = api.get(_url_reporte(t["caja"]), headers=_auth(t["resp"])).json()["cuadre"]
    assert cuadre["total_gastos"] == 20.0 and cuadre["efectivo_esperado"] == 635.0


def test_reporte_de_caja_cerrada_antes_de_la_020_se_reconstruye(api, S, tienda):
    t = tienda
    s = S()
    c = s.get(CajaDiaria, t["caja"])
    c.estado, c.efectivo_esperado, c.efectivo_contado, c.descuadre = "cerrada", 500, 500, 0
    c.cerrada_por, c.cerrada_at = t["resp"]["user_id"], datetime.utcnow()
    s.commit()
    s.close()
    rep = api.get(_url_reporte(t["caja"]), headers=_auth(t["resp"])).json()
    assert rep["reconstruido"] is True and rep["arqueo"] is None
    assert rep["cuadre"]["efectivo_esperado"] == 500.0


def test_reporte_de_caja_abierta_da_409(api, tienda):
    r = api.get(_url_reporte(tienda["caja"]), headers=_auth(tienda["resp"]))
    assert r.status_code == 409


def test_reporte_inexistente_da_404(api, tienda):
    assert api.get(_url_reporte(99999999), headers=_auth(tienda["resp"])).status_code == 404


def test_reporte_permisos(api, S, empresa, tienda):
    t = tienda
    _cerrar_dia_completo(api, S, t)
    otra = _crear_tienda(S, empresa)
    assert api.get(_url_reporte(t["caja"]), headers=_auth(t["gerente_general"])).status_code == 200
    assert api.get(_url_reporte(t["caja"]), headers=_auth(otra["admin"])).status_code == 200
    assert api.get(_url_reporte(t["caja"]), headers=_auth(otra["resp"])).status_code == 403
    for quien in ("vendedor", "cocinero", "gerente_punto"):
        assert api.get(_url_reporte(t["caja"]), headers=_auth(t[quien])).status_code == 403, quien


# ─── Ventas por producto del menú ───

def _items(S, orden_id, *items):
    """items: (producto, cantidad, precio_unitario[, tipo])."""
    s = S()
    for it in items:
        producto, cantidad, precio = it[:3]
        tipo = it[3] if len(it) > 3 else "producto"
        s.add(OrdenItem(orden_id=orden_id, producto=producto, cantidad=cantidad, precio_unitario=precio,
                        subtotal=cantidad * precio, tipo=tipo))
    s.commit()
    s.close()


@pytest.fixture
def menu(S):
    """Dos categorías nuevas (posición 1 y 2) con productos de nombre único."""
    s = S()
    suf = uuid.uuid4().hex[:6]
    combos = CategoriaMenu(clave=f"rcc_{suf}", nombre="Combos RC", posicion=1)
    bebidas = CategoriaMenu(clave=f"rcb_{suf}", nombre="Bebidas RC", posicion=2)
    s.add_all([combos, bebidas])
    s.flush()
    m = {
        "combo": f"Combo Familiar {suf}",
        "super": f"Super Combo {suf}",
        "pepsi": f"Pepsi {suf}",
        "combos": combos.clave,
        "bebidas": bebidas.clave,
    }
    s.add_all([
        ProductoMenu(nombre=m["combo"], precio=95, categoria=combos.clave),
        ProductoMenu(nombre=m["super"], precio=130, categoria=combos.clave),
        ProductoMenu(nombre=m["pepsi"], precio=10, categoria=bebidas.clave),
    ])
    s.commit()
    s.close()
    return m


def _cerrar(api, t):
    r = api.post(URL_CERRAR, json={"efectivo_contado": 500}, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text


def test_ventas_por_producto_agrupa_por_categoria_y_precio_pagado(api, S, tienda, menu):
    t, m = tienda, menu
    _inventario_cierre(S, t, t["caja"])
    # Tarjeta (cobrada): un combo personalizado y dos Pepsi.
    a = _orden(S, t, t["vendedor"], 210, cobro="cobrada", metodo=MetodoPago.TARJETA)
    _items(S, a, (f"{m['combo']} (Pepsi 1.75L, 2x Arroz (porción))", 1, 95.0),
           (m["pepsi"], 2, 10.0), (m["super"], 1, 95.0))
    # Transferencia: el mismo combo con otra personalización, a otro precio,
    # un producto que ya no está en el menú y un cargo de entrega.
    b = _orden(S, t, t["vendedor"], 225, cobro="cobrada", metodo=MetodoPago.TRANSFERENCIA)
    _items(S, b, (f"{m['combo']} (Coca 1.5L, Ensalada (porción))", 1, 95.0),
           (m["combo"], 1, 90.0), ("Producto viejo (grande)", 1, 15.0),
           ("Cargo de entrega", 1, 25.0, "entrega"))
    # Cancelada: no cuenta.
    c = _orden(S, t, t["vendedor"], 95, cobro="cobrada", metodo=MetodoPago.TARJETA,
               estado=OrdenEstado.CANCELADO)
    _items(S, c, (m["combo"], 1, 95.0))
    _cerrar(api, t)

    r = api.get(_url_reporte(t["caja"]), headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    pp = r.json()["ventas"]["por_producto"]
    resumen = [(c["clave"], c["unidades"], c["total"],
                [(p["producto"], p["cantidad"], p["precio"], p["total"]) for p in c["productos"]])
               for c in pp["categorias"]]
    assert resumen == [
        (m["combos"], 4, 375.0, [
            (m["combo"], 1, 90.0, 90.0),
            (m["combo"], 2, 95.0, 190.0),
            (m["super"], 1, 95.0, 95.0),
        ]),
        (m["bebidas"], 2, 20.0, [(m["pepsi"], 2, 10.0, 20.0)]),
        ("sin_categoria", 1, 15.0, [("Producto viejo", 1, 15.0, 15.0)]),
    ]
    assert pp["categorias"][0]["nombre"] == "Combos RC"
    assert pp["categorias"][-1]["nombre"] == "Sin categoría"
    assert pp["unidades"] == 7
    assert pp["total_productos"] == 410.0
    assert pp["cargos_entrega"] == {"cantidad": 1, "total": 25.0}
    assert pp["total"] == 435.0


def test_ventas_de_la_caja_van_desde_el_cierre_anterior(api, S, tienda, menu):
    """Una caja abierta varios días cuenta las ventas desde el cierre de la
    caja anterior de la tienda, no solo las del día de su fecha."""
    t, m = tienda, menu
    s = S()
    s.add(CajaDiaria(punto_id=t["punto"], fecha=date(2026, 4, 13), fondo_inicial=500, estado="cerrada",
                     abierta_por=t["resp"]["user_id"], cerrada_por=t["resp"]["user_id"],
                     created_at=datetime(2026, 4, 13, 14, 0), cerrada_at=datetime(2026, 4, 14, 4, 0)))
    s.commit()
    s.close()
    _inventario_cierre(S, t, t["caja"])
    antes = _orden(S, t, t["vendedor"], 10, cobro="cobrada", metodo=MetodoPago.TARJETA,
                   venta_at=datetime(2026, 4, 14, 3, 0))
    _items(S, antes, (m["pepsi"], 1, 10.0))
    ayer = _orden(S, t, t["vendedor"], 95, cobro="cobrada", metodo=MetodoPago.TARJETA, venta_at=VENTA_AYER)
    _items(S, ayer, (m["combo"], 1, 95.0))
    _cerrar(api, t)

    ventas = api.get(_url_reporte(t["caja"]), headers=_auth(t["resp"])).json()["ventas"]
    assert ventas["desde"] == "2026-04-14T04:00:00"
    assert [o["orden_id"] for o in ventas["otros_metodos"]] == [ayer]
    (cat,) = ventas["por_producto"]["categorias"]
    assert [(p["producto"], p["cantidad"]) for p in cat["productos"]] == [(m["combo"], 1)]


def test_ventas_por_producto_vacio(api, S, tienda):
    t = tienda
    _inventario_cierre(S, t, t["caja"])
    _cerrar(api, t)
    pp = api.get(_url_reporte(t["caja"]), headers=_auth(t["resp"])).json()["ventas"]["por_producto"]
    assert pp == {"categorias": [], "unidades": 0, "total_productos": 0.0, "cargos_entrega": None, "total": 0.0}
