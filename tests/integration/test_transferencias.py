"""Transferencias de producto entre tiendas (migración 025; pedido de Jorge,
2026-12-17).

La tienda que manda registra la salida (resta en su columna Salida desde ese
momento) y la que recibe confirma lo que llegó (suma en su Ingreso). Cada una
lo cuenta en su propia caja.
"""

import uuid
from datetime import datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy.orm import sessionmaker

from foodops.db.models import Empresa
from foodops.db.models_caja import CajaDiaria, InventarioDetalle, InventarioDiario, ItemInventario
from foodops.utils import timeutils
from tests.integration.test_entregas_efectivo import (
    HOY,
    RELOJ_HOY,
    _auditoria,
    _auth,
    _crear_tienda,
    _inventario_cierre,
)

URL = "/api/transferencias"


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    monkeypatch.setattr(timeutils, "ahora_utc", lambda: RELOJ_HOY)


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


@pytest.fixture(scope="module")
def empresa(S):
    s = S()
    e = Empresa(nombre="Transferencias Test", nit=f"TEST-TR-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.commit()
    eid = e.id
    s.close()
    return eid


@pytest.fixture
def manda(S, empresa):
    return _crear_tienda(S, empresa)


@pytest.fixture
def recibe(S, empresa):
    return _crear_tienda(S, empresa)


@pytest.fixture
def items(S):
    marca = uuid.uuid4().hex[:6]
    s = S()
    filas = {
        "pollo": ItemInventario(nombre=f"Pollo TR {marca}", tipo="vendible", unidad="unidad", orden_conteo=1),
        "costilla": ItemInventario(nombre=f"Costilla TR {marca}", tipo="vendible", unidad="lb", orden_conteo=2),
        "salsa": ItemInventario(nombre=f"Salsa TR {marca}", tipo="insumo", unidad="unidad", orden_conteo=3,
                                contar_cierre=False),
    }
    s.add_all(filas.values())
    s.commit()
    ids = {k: v.id for k, v in filas.items()}
    s.close()
    return ids


def _apertura(S, t, caja_id, cantidades):
    s = S()
    inv = InventarioDiario(caja_id=caja_id, punto_id=t["punto"], fecha=HOY, momento="apertura",
                           registrado_por=t["resp"]["user_id"], completado=True)
    s.add(inv)
    s.flush()
    for item_id, cantidad in cantidades.items():
        s.add(InventarioDetalle(inventario_id=inv.id, item_id=item_id, cantidad=cantidad))
    s.commit()
    s.close()


def _salida(api, t, destino, lineas, **extra):
    return api.post(URL, headers=_auth(t["resp"]), json={
        "destino_punto_id": destino["punto"], "items": [{"item_id": i, "cantidad": c} for i, c in lineas], **extra})


def _recibir(api, t, tid, lineas, en_apertura=False, quien="resp"):
    return api.post(f"{URL}/{tid}/recibir", headers=_auth(t[quien]), json={
        "items": [{"item_id": i, "cantidad": c} for i, c in lineas], "en_apertura": en_apertura})


def _en_curso(api, t):
    r = api.get(f"{URL}/en-curso", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    return r.json()


def _stock(api, t):
    r = api.get("/api/stock/actual", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    return {x["item_id"]: x for x in r.json()}


def _cerrar(api, S, t):
    _inventario_cierre(S, t, t["caja"])
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 500}, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text


def test_salida_resta_en_la_que_manda_y_suma_al_recibir(api, S, manda, recibe, items):
    pollo, costilla = items["pollo"], items["costilla"]
    _apertura(S, manda, manda["caja"], {pollo: 30, costilla: 12})
    _apertura(S, recibe, recibe["caja"], {pollo: 5, costilla: 0})

    r = _salida(api, manda, recibe, [(pollo, 10), (costilla, 4)], observacion=" Sobró del día ")
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["estado"] == "en_camino" and t["observacion"] == "Sobró del día"
    assert (t["origen_punto_id"], t["destino_punto_id"], t["caja_origen_id"]) == (
        manda["punto"], recibe["punto"], manda["caja"])
    assert [(i["item_id"], i["enviado"], i["recibido"]) for i in t["items"]] == [(pollo, 10.0, None), (costilla, 4.0, None)]

    # Resta ya en la que manda; en la que recibe todavía no suma.
    sm = _stock(api, manda)
    assert (sm[pollo]["salida"], sm[pollo]["stock_estimado"]) == (10.0, 20.0)
    assert (sm[costilla]["salida"], sm[costilla]["stock_estimado"]) == (4.0, 8.0)
    sr = _stock(api, recibe)
    assert (sr[pollo]["cantidad_recibida"], sr[pollo]["stock_estimado"]) == (0.0, 5.0)

    assert [x["id"] for x in _en_curso(api, manda)["salidas"]] == [t["id"]]
    vista = _en_curso(api, recibe)
    assert [x["id"] for x in vista["por_recibir"]] == [t["id"]] and vista["recibidas"] == []
    # No se mezcla con los pedidos de reabastecimiento.
    r = api.get("/api/pedidos-reabastecimiento", headers=_auth(recibe["resp"]))
    assert t["id"] not in [p["id"] for p in r.json()]

    # Llegaron 9 pollos y las 4 libras.
    r = _recibir(api, recibe, t["id"], [(pollo, 9), (costilla, 4)])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["estado"] == "recibida" and d["recibido_por"] and d["caja_destino_id"] == recibe["caja"]
    assert d["con_diferencia"] is True and d["recibido_en_apertura"] is False
    assert [(i["enviado"], i["recibido"]) for i in d["items"]] == [(10.0, 9.0), (4.0, 4.0)]

    sr = _stock(api, recibe)
    assert (sr[pollo]["cantidad_recibida"], sr[pollo]["salida"], sr[pollo]["stock_estimado"]) == (9.0, 0.0, 14.0)
    assert _stock(api, manda)[pollo]["salida"] == 10.0
    vista = _en_curso(api, recibe)
    assert vista["por_recibir"] == [] and [x["id"] for x in vista["recibidas"]] == [t["id"]]
    assert _en_curso(api, manda)["salidas"][0]["estado"] == "recibida"
    assert _recibir(api, recibe, t["id"], [(pollo, 9), (costilla, 4)]).status_code == 409

    (a1,) = _auditoria(S, "REGISTRAR_SALIDA_TRANSFERENCIA", t["id"])
    assert a1.detalle["destino_punto_id"] == recibe["punto"]
    (a2,) = _auditoria(S, "RECIBIR_TRANSFERENCIA", t["id"])
    assert a2.detalle["items"][0]["enviado"] == 10.0 and a2.detalle["items"][0]["recibido"] == 9.0

    # Reporte de cierre de cada una: la columna Salida en la que manda y el
    # Ingreso en la que recibe, en pantalla y en Excel.
    for t_, esperado in ((manda, (30.0, 0.0, 10.0, 20.0)), (recibe, (5.0, 9.0, 0.0, 14.0))):
        _cerrar(api, S, t_)
        rep = api.get(f"/api/caja/cierres/{t_['caja']}/reporte", headers=_auth(t_["resp"])).json()
        (fila,) = [i for i in rep["inventario"]["items"] if i["item_id"] == pollo]
        assert (fila["apertura"], fila["ingreso"], fila["salida"], fila["inv_teorico"]) == esperado
        r = api.get(f"/api/caja/cierres/{t_['caja']}/reporte/excel", headers=_auth(t_["resp"]))
        hoja = load_workbook(BytesIO(r.content))["Inventario"]
        filas = list(hoja.iter_rows(values_only=True))
        assert filas[0][3:9] == ("Apertura", "Ingreso", "Salida", "Consumo", "Desperdicio", "Inv. teórico")
        (excel,) = [f for f in filas if f[0] == fila["nombre"]]
        assert (excel[3], excel[4], excel[5], excel[8]) == esperado


def test_validaciones_de_la_salida(api, S, empresa, manda, recibe, items):
    pollo = items["pollo"]
    assert _salida(api, manda, manda, [(pollo, 1)]).status_code == 422
    otra_empresa = S()
    e = Empresa(nombre="Otra", nit=f"TEST-TR2-{uuid.uuid4().hex[:6]}")
    otra_empresa.add(e)
    otra_empresa.commit()
    eid = e.id
    otra_empresa.close()
    ajena = _crear_tienda(S, eid)
    assert _salida(api, manda, ajena, [(pollo, 1)]).status_code == 422
    r = _salida(api, manda, recibe, [(items["salsa"], 1)])
    assert r.status_code == 422 and "apertura y cierre" in r.json()["detail"]
    assert _salida(api, manda, recibe, [(pollo, 1), (pollo, 2)]).status_code == 422
    assert _salida(api, manda, recibe, [(pollo, 0)]).status_code == 422
    r = api.post(URL, headers=_auth(manda["vendedor"]),
                 json={"destino_punto_id": recibe["punto"], "items": [{"item_id": pollo, "cantidad": 1}]})
    assert r.status_code == 403
    r = api.post(URL, headers=_auth(manda["gerente_general"]),
                 json={"destino_punto_id": recibe["punto"], "items": [{"item_id": pollo, "cantidad": 1}]})
    assert r.status_code == 400
    sin_caja = _crear_tienda(S, empresa, caja=False)
    r = _salida(api, sin_caja, recibe, [(pollo, 1)])
    assert r.status_code == 409 and "Abre la caja" in r.json()["detail"]
    assert _en_curso(api, manda)["salidas"] == []


def test_validaciones_de_la_recepcion(api, S, empresa, manda, recibe, items):
    pollo, costilla = items["pollo"], items["costilla"]
    tid = _salida(api, manda, recibe, [(pollo, 10), (costilla, 2)]).json()["id"]
    # Solo la tienda a la que va.
    assert _recibir(api, manda, tid, [(pollo, 10), (costilla, 2)]).status_code == 403
    tercera = _crear_tienda(S, empresa)
    assert _recibir(api, tercera, tid, [(pollo, 10), (costilla, 2)]).status_code == 403
    # Todos los items de la transferencia, ni más ni menos.
    assert _recibir(api, recibe, tid, [(pollo, 10)]).status_code == 422
    assert _recibir(api, recibe, tid, [(pollo, 10), (costilla, 2), (items["salsa"], 1)]).status_code == 422
    # Salió con la caja de la que recibe ya abierta: no pudo ir en la apertura.
    r = _recibir(api, recibe, tid, [(pollo, 10), (costilla, 2)], en_apertura=True)
    assert r.status_code == 422 and "apertura" in r.json()["detail"]
    # 0 de un item que no llegó vale.
    r = _recibir(api, recibe, tid, [(pollo, 10), (costilla, 0)])
    assert r.status_code == 200 and r.json()["con_diferencia"] is True


def test_llego_con_la_caja_cerrada_y_va_en_la_apertura(api, S, empresa, manda, items):
    """La que recibe ya había cerrado: lo cuenta en la apertura del día
    siguiente y lo recibe marcándolo así, sin sumarlo dos veces."""
    pollo = items["pollo"]
    recibe = _crear_tienda(S, empresa, caja=False)
    tid = _salida(api, manda, recibe, [(pollo, 8)]).json()["id"]

    r = _recibir(api, recibe, tid, [(pollo, 8)])
    assert r.status_code == 409 and "Abre la caja" in r.json()["detail"]

    s = S()
    caja = CajaDiaria(punto_id=recibe["punto"], fecha=HOY, fondo_inicial=500, estado="abierta",
                      abierta_por=recibe["resp"]["user_id"], created_at=datetime.utcnow() + timedelta(seconds=1))
    s.add(caja)
    s.commit()
    recibe["caja"] = caja.id
    s.close()
    _apertura(S, recibe, recibe["caja"], {pollo: 8})
    assert _en_curso(api, recibe)["caja"]["abierta_at"]

    r = _recibir(api, recibe, tid, [(pollo, 8)], en_apertura=True)
    assert r.status_code == 200, r.text
    assert r.json()["recibido_en_apertura"] is True and r.json()["estado"] == "recibida"
    fila = _stock(api, recibe)[pollo]
    assert (fila["cantidad_apertura"], fila["cantidad_recibida"], fila["stock_estimado"]) == (8.0, 0.0, 8.0)


def test_anular_la_salida(api, S, empresa, manda, recibe, items):
    pollo = items["pollo"]
    _apertura(S, manda, manda["caja"], {pollo: 30})
    tid = _salida(api, manda, recibe, [(pollo, 10)]).json()["id"]

    # Solo la tienda que la mandó (o gerencia).
    r = api.post(f"{URL}/{tid}/anular", json={"motivo": "No es mía"}, headers=_auth(recibe["resp"]))
    assert r.status_code == 403
    assert api.post(f"{URL}/{tid}/anular", json={"motivo": " "}, headers=_auth(manda["resp"])).status_code == 422
    r = api.post(f"{URL}/{tid}/anular", json={"motivo": "Se quedó en la tienda"}, headers=_auth(manda["resp"]))
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "anulada" and r.json()["motivo_anulacion"] == "Se quedó en la tienda"
    assert _stock(api, manda)[pollo]["salida"] == 0.0
    assert _en_curso(api, recibe)["por_recibir"] == []
    r = _recibir(api, recibe, tid, [(pollo, 10)])
    assert r.status_code == 409 and "anuló" in r.json()["detail"]
    (audit,) = _auditoria(S, "ANULAR_TRANSFERENCIA", tid)
    assert audit.detalle["antes"]["estado"] == "en_camino"

    # Ya recibida, no se anula.
    tid2 = _salida(api, manda, recibe, [(pollo, 5)]).json()["id"]
    assert _recibir(api, recibe, tid2, [(pollo, 5)]).status_code == 200
    r = api.post(f"{URL}/{tid2}/anular", json={"motivo": "Tarde"}, headers=_auth(manda["resp"]))
    assert r.status_code == 409 and "ya la recibió" in r.json()["detail"]

    # Con la caja de la salida cerrada, tampoco.
    tid3 = _salida(api, manda, recibe, [(pollo, 3)]).json()["id"]
    _cerrar(api, S, manda)
    r = api.post(f"{URL}/{tid3}/anular", json={"motivo": "Tarde"}, headers=_auth(manda["resp"]))
    assert r.status_code == 409 and "cerrada" in r.json()["detail"]
    # Pero la otra tienda la sigue pudiendo recibir.
    assert _recibir(api, recibe, tid3, [(pollo, 3)]).status_code == 200
