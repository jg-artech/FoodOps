"""Ingresos de inventario por tienda (migración 024; pedido de Jorge,
2026-12-17).

La tienda registra lo que recibe (origen: centro de distribución, otra
tienda u otro) de los items que se cuentan en apertura y cierre, con la caja
abierta. Suma en la columna Ingreso de Stock en Vivo y del reporte de cierre.
Se anula con motivo mientras la caja siga abierta.
"""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.db.models import Empresa, MetodoPago, PuntoVenta, TransaccionVenta
from foodops.db.models_caja import CajaDiaria, InventarioDetalle, InventarioDiario, ItemInventario
from foodops.db.models_stock import (
    Bodega,
    PedidoReabastecimiento,
    PedidoReabastecimientoItem,
    ReglaReabastecimiento,
    TransaccionComponente,
)
from foodops.utils import timeutils
from tests.integration.test_entregas_efectivo import (
    HOY,
    RELOJ_HOY,
    VENTA_AYER,
    _auditoria,
    _auth,
    _crear_tienda,
    _inventario_cierre,
    _orden,
)

URL = "/api/ingresos"


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    monkeypatch.setattr(timeutils, "ahora_utc", lambda: RELOJ_HOY)


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


@pytest.fixture(scope="module")
def empresa(S):
    s = S()
    e = Empresa(nombre="Ingresos Test", nit=f"TEST-IN-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.commit()
    eid = e.id
    s.close()
    return eid


@pytest.fixture(scope="module")
def bodega(S):
    s = S()
    b = Bodega(nombre=f"Centro de distribución {uuid.uuid4().hex[:6]}")
    s.add(b)
    s.commit()
    datos = {"id": b.id, "nombre": b.nombre}
    s.close()
    return datos


@pytest.fixture
def tienda(S, empresa):
    return _crear_tienda(S, empresa)


@pytest.fixture
def otra(S, empresa):
    return _crear_tienda(S, empresa)


@pytest.fixture
def items(S):
    """Pollo y costilla se cuentan en apertura y cierre; la salsa solo al
    abrir y el vaso viejo está inactivo: esos dos no se reciben."""
    marca = uuid.uuid4().hex[:6]
    s = S()
    filas = {
        "pollo": ItemInventario(nombre=f"Pollo IN {marca}", tipo="vendible", unidad="unidad", orden_conteo=1),
        "costilla": ItemInventario(nombre=f"Costilla IN {marca}", tipo="vendible", unidad="lb", orden_conteo=2),
        "salsa": ItemInventario(nombre=f"Salsa IN {marca}", tipo="insumo", unidad="unidad", orden_conteo=3,
                                contar_cierre=False),
        "vaso": ItemInventario(nombre=f"Vaso IN {marca}", tipo="desechable", unidad="unidad", orden_conteo=4,
                               activo=False),
    }
    s.add_all(filas.values())
    s.commit()
    ids = {k: v.id for k, v in filas.items()}
    s.close()
    return ids


def _registrar(api, quien, **body):
    return api.post(URL, json=body, headers=_auth(quien))


def _desde_bodega(bodega, lineas, **extra):
    return {"origen_tipo": "bodega", "origen_bodega_id": bodega["id"],
            "items": [{"item_id": i, "cantidad": c} for i, c in lineas], **extra}


def _stock(api, t):
    r = api.get("/api/stock/actual", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    return {x["item_id"]: x for x in r.json()}


def _en_curso(api, t):
    r = api.get(f"{URL}/en-curso", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    return r.json()


def test_registrar_ingreso_desde_el_centro_de_distribucion(api, S, tienda, bodega, items):
    t = tienda
    r = _registrar(api, t["resp"], **_desde_bodega(bodega, [(items["pollo"], 40), (items["costilla"], 25.5)],
                                                   observacion="  Llegó en la mañana  "))
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["origen_tipo"] == "bodega" and d["origen_nombre"] == bodega["nombre"]
    assert d["observacion"] == "Llegó en la mañana"
    assert d["caja_id"] == t["caja"] and d["anulado"] is False and d["registrado_por"]
    assert [(i["item_id"], i["cantidad"]) for i in d["items"]] == [(items["pollo"], 40.0), (items["costilla"], 25.5)]

    # Suma en el Ingreso de Stock en Vivo (y en el teórico).
    stock = _stock(api, t)
    assert stock[items["pollo"]]["cantidad_recibida"] == 40.0
    assert stock[items["pollo"]]["stock_estimado"] == 40.0
    assert stock[items["costilla"]]["cantidad_recibida"] == 25.5

    lista = _en_curso(api, t)
    assert lista["caja"]["id"] == t["caja"] and lista["puede_registrar"] is True
    assert [i["id"] for i in lista["ingresos"]] == [d["id"]]

    (audit,) = _auditoria(S, "REGISTRAR_INGRESO", d["id"])
    assert audit.detalle["origen"] == bodega["nombre"] and len(audit.detalle["items"]) == 2

    # No aparece en Pedidos de reabastecimiento: tiene su propia pantalla.
    r = api.get("/api/pedidos-reabastecimiento", headers=_auth(t["resp"]))
    assert r.status_code == 200 and d["id"] not in [p["id"] for p in r.json()]


def test_ingreso_desde_otra_tienda_o_de_otro_origen(api, tienda, otra, items):
    t = tienda
    linea = [{"item_id": items["pollo"], "cantidad": 6}]
    r = _registrar(api, t["resp"], origen_tipo="tienda", origen_punto_id=otra["punto"], items=linea)
    assert r.status_code == 201, r.text
    assert r.json()["origen_nombre"].startswith("Tienda entregas")

    # No de la misma tienda.
    r = _registrar(api, t["resp"], origen_tipo="tienda", origen_punto_id=t["punto"], items=linea)
    assert r.status_code == 422, r.text

    # Otro: con detalle.
    r = _registrar(api, t["resp"], origen_tipo="otro", items=linea)
    assert r.status_code == 422
    r = _registrar(api, t["resp"], origen_tipo="otro", origen_detalle=" Compra en el mercado ", items=linea)
    assert r.status_code == 201, r.text
    assert r.json()["origen_nombre"] == "Compra en el mercado"

    # Las opciones traen los items contables y las demás tiendas.
    r = api.get(f"{URL}/opciones", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    op = r.json()
    ids = {i["id"] for i in op["items"]}
    assert items["pollo"] in ids and items["salsa"] not in ids and items["vaso"] not in ids
    tiendas = {x["id"] for x in op["tiendas"]}
    assert otra["punto"] in tiendas and t["punto"] not in tiendas
    assert op["bodegas"]

    assert _stock(api, t)[items["pollo"]]["cantidad_recibida"] == 12.0


@pytest.mark.parametrize("body, texto", [
    ({"origen_tipo": "bodega", "items": [{"item_id": 1, "cantidad": 1}]}, "bodega"),
    ({"origen_tipo": "nube", "origen_detalle": "x", "items": [{"item_id": 1, "cantidad": 1}]}, None),
    ({"origen_tipo": "otro", "origen_detalle": "Mercado", "items": []}, None),
    ({"origen_tipo": "otro", "origen_detalle": "Mercado", "items": [{"item_id": 1, "cantidad": 0}]}, None),
])
def test_ingreso_invalido_da_422(api, tienda, body, texto):
    r = _registrar(api, tienda["resp"], **body)
    assert r.status_code == 422, r.text
    if texto:
        assert texto in r.text


def test_solo_items_contables_y_sin_repetir(api, S, tienda, bodega, items):
    t = tienda
    for nombre in ("salsa", "vaso"):
        r = _registrar(api, t["resp"], **_desde_bodega(bodega, [(items["pollo"], 1), (items[nombre], 2)]))
        assert r.status_code == 422, r.text
        assert "se cuentan en apertura y cierre" in r.json()["detail"]
    r = _registrar(api, t["resp"], **_desde_bodega(bodega, [(items["pollo"], 1), (items["pollo"], 2)]))
    assert r.status_code == 422
    s = S()
    assert s.execute(select(PedidoReabastecimiento).where(
        PedidoReabastecimiento.punto_id == t["punto"])).first() is None
    s.close()


def test_sin_caja_abierta_no_se_registra(api, S, empresa, bodega, items):
    t = _crear_tienda(S, empresa, caja=False)
    r = _registrar(api, t["resp"], **_desde_bodega(bodega, [(items["pollo"], 5)]))
    assert r.status_code == 409, r.text
    assert "Abre la caja" in r.json()["detail"]
    assert _en_curso(api, t) == {"caja": None, "ingresos": [], "puede_registrar": False, "pedidos_por_recibir": []}


def test_permisos(api, tienda, otra, bodega, items):
    t = tienda
    body = _desde_bodega(bodega, [(items["pollo"], 5)])
    assert _registrar(api, t["vendedor"], **body).status_code == 403
    # Gerencia sin tienda no registra: el ingreso es de una tienda (400,
    # como Gastos).
    r = _registrar(api, t["gerente_general"], **body)
    assert r.status_code == 400 and "no tiene una tienda" in r.json()["detail"]
    r = _registrar(api, t["resp"], **body)
    assert r.status_code == 201
    iid = r.json()["id"]
    # El responsable de otra tienda no lo anula.
    r = api.post(f"{URL}/{iid}/anular", json={"motivo": "No es mío"}, headers=_auth(otra["resp"]))
    assert r.status_code == 403
    # Gerencia lo ve con ?punto_id=.
    r = api.get(f"{URL}/en-curso", params={"punto_id": t["punto"]}, headers=_auth(t["gerente_general"]))
    assert r.status_code == 200 and [i["id"] for i in r.json()["ingresos"]] == [iid]


def test_anular_deja_de_sumar_y_solo_con_la_caja_abierta(api, S, tienda, bodega, items):
    t = tienda
    malo = _registrar(api, t["resp"], **_desde_bodega(bodega, [(items["pollo"], 100)])).json()
    bueno = _registrar(api, t["resp"], **_desde_bodega(bodega, [(items["pollo"], 10)])).json()
    assert _stock(api, t)[items["pollo"]]["cantidad_recibida"] == 110.0

    r = api.post(f"{URL}/{malo['id']}/anular", json={"motivo": "  "}, headers=_auth(t["resp"]))
    assert r.status_code == 422
    r = api.post(f"{URL}/{malo['id']}/anular", json={"motivo": "Eran 10, no 100"}, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["anulado"] is True and d["motivo_anulacion"] == "Eran 10, no 100" and d["anulado_por"]
    assert _stock(api, t)[items["pollo"]]["cantidad_recibida"] == 10.0
    r = api.post(f"{URL}/{malo['id']}/anular", json={"motivo": "Otra vez"}, headers=_auth(t["resp"]))
    assert r.status_code == 409
    (audit,) = _auditoria(S, "ANULAR_INGRESO", malo["id"])
    assert audit.detalle["motivo"] == "Eran 10, no 100" and audit.detalle["antes"]["anulado"] is False

    # Sigue en la lista, marcado como anulado.
    assert {i["id"]: i["anulado"] for i in _en_curso(api, t)["ingresos"]} == {malo["id"]: True, bueno["id"]: False}

    # Con la caja cerrada ya no se anula.
    _inventario_cierre(S, t, t["caja"])
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 500}, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    r = api.post(f"{URL}/{bueno['id']}/anular", json={"motivo": "Tarde"}, headers=_auth(t["resp"]))
    assert r.status_code == 409 and "cerrada" in r.json()["detail"]


def test_el_ingreso_suma_en_el_reporte_de_cierre(api, S, tienda, bodega, items):
    t = tienda
    _inventario_cierre(S, t, t["caja"])
    s = S()
    apertura = InventarioDiario(caja_id=t["caja"], punto_id=t["punto"], fecha=HOY, momento="apertura",
                                registrado_por=t["resp"]["user_id"], completado=True)
    s.add(apertura)
    s.flush()
    cierre = s.execute(select(InventarioDiario).where(
        InventarioDiario.caja_id == t["caja"], InventarioDiario.momento == "cierre")).scalar_one()
    s.add(InventarioDetalle(inventario_id=apertura.id, item_id=items["pollo"], cantidad=20))
    s.add(InventarioDetalle(inventario_id=cierre.id, item_id=items["pollo"], cantidad=55))
    s.commit()
    s.close()
    assert _registrar(api, t["resp"], **_desde_bodega(bodega, [(items["pollo"], 40)])).status_code == 201
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 500}, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text

    rep = api.get(f"/api/caja/cierres/{t['caja']}/reporte", headers=_auth(t["resp"])).json()
    (fila,) = [i for i in rep["inventario"]["items"] if i["item_id"] == items["pollo"]]
    # 20 + 40 − 0 − 0 = 60 teórico; contados 55: faltan 5.
    assert (fila["apertura"], fila["ingreso"], fila["inv_teorico"], fila["cierre"], fila["diferencia"]) == (
        20.0, 40.0, 60.0, 55.0, 5.0)


def test_abastecimiento_sigue_sugiriendo_y_descuenta_lo_ya_recibido(api, S, tienda, bodega):
    """Abastecimiento propone cuánto enviar con el stock de Stock en Vivo, que
    ya suma los ingresos: lo que la tienda anotó como recibido baja la
    sugerencia. Su pedido sigue su camino (crear, enviar, la tienda lo recibe
    en Pedidos de reabastecimiento) y no se mezcla con los ingresos."""
    t = tienda
    s = S()
    pollo = ItemInventario(nombre=f"Pollo AB {uuid.uuid4().hex[:6]}", tipo="vendible", unidad="unidad",
                           orden_conteo=1, responsable_abastecimiento="POLLO")
    s.add(pollo)
    s.flush()
    pid = pollo.id
    s.add(ReglaReabastecimiento(item_inventario_id=pid, punto_venta_id=t["punto"], stock_minimo=20, stock_maximo=60))
    apertura = InventarioDiario(caja_id=t["caja"], punto_id=t["punto"], fecha=HOY, momento="apertura",
                                registrado_por=t["resp"]["user_id"], completado=True)
    s.add(apertura)
    s.flush()
    s.add(InventarioDetalle(inventario_id=apertura.id, item_id=pid, cantidad=10))
    s.commit()
    s.close()
    # Ayer se vendieron 12: es la base de la sugerencia.
    oid = _orden(S, t, t["vendedor"], 50, cobro="cobrada", metodo=MetodoPago.TARJETA)
    s = S()
    tv = s.execute(select(TransaccionVenta).where(TransaccionVenta.orden_id == oid)).scalar_one()
    s.add(TransaccionComponente(transaccion_id=tv.id, item_inventario_id=pid, cantidad=12,
                                tipo_origen="fijo", created_at=VENTA_AYER))
    s.commit()
    s.close()

    central = t["gerente_general"]

    def sugerencia():
        r = api.get("/api/abastecimiento/sugerencias", params={"responsable_tipo": "POLLO", "fecha": str(HOY)},
                    headers=_auth(central))
        assert r.status_code == 200, r.text
        (punto,) = [p for p in r.json()["puntos"] if p["punto_id"] == t["punto"]]
        (fila,) = [i for i in punto["items"] if i["item_id"] == pid]
        return fila["stock_actual"], fila["cantidad_sugerida"], fila["urgencia"]

    # Stock 10, mínimo 20 y 12 de consumo: 20 − 10 + 6 = 16.
    assert sugerencia() == (10.0, 16.0, "NORMAL")

    # La tienda anota 5 que le llegaron: el stock sube y la sugerencia baja.
    r = _registrar(api, t["resp"], **_desde_bodega(bodega, [(pid, 5)]))
    assert r.status_code == 201, r.text
    ingreso_id = r.json()["id"]
    assert sugerencia() == (15.0, 11.0, "NORMAL")

    # Abastecimiento manda lo sugerido; la tienda lo recibe como siempre.
    r = api.post("/api/abastecimiento/pedido/crear", headers=_auth(central), json={
        "responsable_tipo": "POLLO", "items": [{"punto_venta_id": t["punto"], "item_id": pid, "cantidad_final": 11}]})
    assert r.status_code == 201, r.text
    (pedido_id,) = r.json()["pedido_ids"]
    assert api.post(f"/api/abastecimiento/pedido/{pedido_id}/enviar", headers=_auth(central)).status_code == 200

    # Mientras no lo reciba, Ingresos avisa del pedido para no registrarlo dos veces.
    (aviso,) = _en_curso(api, t)["pedidos_por_recibir"]
    assert (aviso["id"], aviso["responsable_tipo"], aviso["fecha_envio"]) == (pedido_id, "POLLO", str(HOY))
    assert [(i["item_id"], i["cantidad"]) for i in aviso["items"]] == [(pid, 11.0)]

    r = api.get("/api/abastecimiento/pedidos", params={"responsable_tipo": "POLLO"}, headers=_auth(central))
    ids = [p["id"] for p in r.json()["pedidos"]]
    assert pedido_id in ids and ingreso_id not in ids
    r = api.get("/api/pedidos-reabastecimiento", headers=_auth(t["resp"]))
    assert [p["id"] for p in r.json()] == [pedido_id]

    r = api.post(f"/api/pedidos-reabastecimiento/{pedido_id}/recibir", headers=_auth(t["resp"]),
                 json={"items_recibidos": [{"item_id": pid, "cantidad": 11}]})
    assert r.status_code == 200, r.text

    # Recibido, el aviso desaparece.
    assert _en_curso(api, t)["pedidos_por_recibir"] == []
    # Suman los dos, una vez cada uno: 10 + 5 + 11 = 26, ya sobre el mínimo.
    assert _stock(api, t)[pid]["cantidad_recibida"] == 16.0
    assert sugerencia() == (26.0, 0.0, "OK")


def test_el_aviso_solo_muestra_pedidos_confirmados_de_la_tienda(api, S, tienda, otra, items):
    """Una solicitud aún sin confirmar, un pedido ya recibido o el de otra
    tienda no salen en el aviso de Ingresos."""
    t = tienda
    s = S()
    pedidos = {}
    for nombre, punto, estado in (("confirmado", t["punto"], "confirmado"), ("pendiente", t["punto"], "pendiente"),
                                  ("entregado", t["punto"], "entregado"), ("otra", otra["punto"], "confirmado")):
        p = PedidoReabastecimiento(punto_id=punto, tipo="solicitud_central", estado=estado,
                                   creado_por=t["resp"]["user_id"])
        s.add(p)
        s.flush()
        s.add(PedidoReabastecimientoItem(pedido_id=p.id, item_inventario_id=items["costilla"], cantidad_solicitada=8))
        pedidos[nombre] = p.id
    s.commit()
    s.close()
    (aviso,) = _en_curso(api, t)["pedidos_por_recibir"]
    assert aviso["id"] == pedidos["confirmado"] and aviso["responsable_tipo"] is None
    assert [(i["nombre"].startswith("Costilla IN"), i["cantidad"], i["unidad"]) for i in aviso["items"]] == [
        (True, 8.0, "lb")]
