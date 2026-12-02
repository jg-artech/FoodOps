"""La caja en la que se guarda es la misma que se lee.

Caso real (local, 2026-12-02): la tienda tenía cajas abiertas de días
anteriores y la de hoy. Gastos e inventario se guardaban en "la primera
caja abierta" (una de julio), mientras Caja, el reporte y Ver Stock Hoy
leían la de hoy: todo aparecía en Q0.00.

Además: no se abre caja mientras siga abierta la de un día anterior, y esa
caja se puede terminar de operar y cerrar pasada la medianoche.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.api.router_caja import _calcular_efectivo_esperado
from foodops.core.auth import create_access_token, hash_password
from foodops.db.models import (
    Empresa,
    MetodoPago,
    Orden,
    OrdenEstado,
    PuntoVenta,
    TransaccionVenta,
    Usuario,
    UserRol,
)
from foodops.db.models_caja import CajaDiaria, Gasto, InventarioDiario, ItemInventario
from foodops.utils import timeutils

HOY = date(2026, 4, 15)
AYER = HOY - timedelta(days=1)
JULIO = HOY - timedelta(days=60)
# Guatemala = UTC-6, en UTC naive.
RELOJ_HOY_15H = datetime(2026, 4, 15, 21, 0)
RELOJ_AYER_20H = datetime(2026, 4, 15, 2, 0)
RELOJ_HOY_0030 = datetime(2026, 4, 15, 6, 30)
VENTA_HOY_UTC = datetime(2026, 4, 15, 20, 30)


def _auth(u):
    return {"Authorization": f"Bearer {create_access_token(data=u)}"}


@pytest.fixture
def reloj(monkeypatch):
    def fijar(ahora):
        monkeypatch.setattr(timeutils, "ahora_utc", lambda: ahora)
    return fijar


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


def _usuario(s, empresa_id, punto_id, rol):
    u = Usuario(empresa_id=empresa_id, punto_id=punto_id, username=f"cc_{uuid.uuid4().hex[:10]}",
                email=f"{uuid.uuid4().hex[:10]}@test.gt", password_hash=hash_password("x"), rol=rol)
    s.add(u)
    s.flush()
    return {"user_id": u.id, "username": u.username, "punto_id": punto_id,
            "rol": u.rol.value, "empresa_id": empresa_id}


def _tienda(s, empresa_id):
    p = PuntoVenta(empresa_id=empresa_id, nombre=f"Tienda caja {uuid.uuid4().hex[:6]}")
    s.add(p)
    s.flush()
    return p.id


@pytest.fixture(scope="module")
def datos(S):
    s = S()
    e = Empresa(nombre="Caja en curso Test", nit=f"TEST-CC-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.flush()
    out = {"empresa": e.id, "punto": _tienda(s, e.id), "punto_b": _tienda(s, e.id)}
    out["resp"] = _usuario(s, e.id, out["punto"], UserRol.RESP_TIENDA)
    out["resp_b"] = _usuario(s, e.id, out["punto_b"], UserRol.RESP_TIENDA)
    out["gerente"] = _usuario(s, e.id, None, UserRol.GERENTE_GENERAL)

    item = ItemInventario(nombre=f"Pollo caja {uuid.uuid4().hex[:6]}", tipo="vendible",
                          unidad="unidad", orden_conteo=1)
    s.add(item)
    s.flush()
    out["item"] = item.id

    # Estado heredado de la tienda A: una caja vieja abierta y la de hoy,
    # cada una con su inventario de apertura vacío (como lo deja abrir_caja).
    for clave, fecha, fondo in [("caja_julio", JULIO, 1500), ("caja_hoy", HOY, 2900)]:
        c = CajaDiaria(punto_id=out["punto"], fecha=fecha, fondo_inicial=fondo, estado="abierta",
                       abierta_por=out["resp"]["user_id"])
        s.add(c)
        s.flush()
        s.add(InventarioDiario(caja_id=c.id, punto_id=out["punto"], fecha=fecha, momento="apertura",
                               registrado_por=out["resp"]["user_id"], completado=False))
        out[clave] = c.id

    # Una venta en efectivo de hoy, ya cobrada.
    o = Orden(punto_id=out["punto"], numero_orden=f"CC-{uuid.uuid4().hex[:8]}",
              metodo_pago=MetodoPago.EFECTIVO, total=95, estado=OrdenEstado.ENTREGADO,
              estado_cobro="cobrada", cliente_nombre="Cliente", created_at=VENTA_HOY_UTC,
              tomada_por=out["resp"]["user_id"])
    s.add(o)
    s.flush()
    s.add(TransaccionVenta(punto_id=out["punto"], orden_id=o.id, precio_venta=95,
                           metodo_pago="efectivo", estado="completada", created_at=VENTA_HOY_UTC))
    s.commit()
    s.close()
    return out


def _apertura_en_stock(filas, item_id):
    return next(f for f in filas if f["item_id"] == item_id)["cantidad_apertura"]


def test_venta_gasto_e_inventario_de_hoy_aparecen_en_caja_reporte_y_stock(api, datos, S, reloj):
    reloj(RELOJ_HOY_15H)
    resp = _auth(datos["resp"])

    r = api.post("/api/gastos", json={"categoria": "servicios", "descripcion": "Luz", "monto": 300},
                 headers=resp)
    assert r.status_code == 200, r.text
    assert r.json()["caja_id"] == datos["caja_hoy"]

    r = api.post("/api/inventario/diario/apertura",
                 json={"items": [{"item_id": datos["item"], "cantidad": 12}]}, headers=resp)
    assert r.status_code == 200, r.text
    assert r.json()["caja_id"] == datos["caja_hoy"]
    assert r.json()["fecha"] == HOY.isoformat()

    # Pantalla de Caja.
    r = api.get("/api/caja/actual", headers=resp)
    assert r.status_code == 200, r.text
    actual = r.json()
    assert actual["id"] == datos["caja_hoy"]
    assert actual["es_de_hoy"] is True
    assert actual["fondo_inicial"] == 2900
    assert actual["ventas_efectivo"] == 95
    assert actual["gastos_hoy"] == 300

    # Inventario de apertura, leído como lo lee la pantalla de conteo.
    r = api.get("/api/inventario/diario/apertura", headers=resp)
    assert r.status_code == 200, r.text
    assert r.json()["completado"] is True
    assert r.json()["caja_id"] == datos["caja_hoy"]

    # Reporte de cierre del día.
    r = api.get("/api/caja/reporte-cierre", params={"fecha": HOY.isoformat()}, headers=resp)
    assert r.status_code == 200, r.text
    assert r.json()["resumen"]["total_ventas"] == 95
    assert r.json()["resumen"]["total_gastos"] == 300

    # Ver Stock Hoy y dashboard de gerencia.
    r = api.get("/api/stock/actual", headers=resp)
    assert r.status_code == 200, r.text
    assert _apertura_en_stock(r.json(), datos["item"]) == 12
    r = api.get("/api/gerencia/dashboard", params={"punto_id": datos["punto"]},
                headers=_auth(datos["gerente"]))
    assert r.status_code == 200, r.text
    assert _apertura_en_stock(r.json()["stock"], datos["item"]) == 12

    # Cuadre: fondo + ventas cobradas - gastos.
    s = S()
    try:
        caja = s.get(CajaDiaria, datos["caja_hoy"])
        assert float(_calcular_efectivo_esperado(s, caja)) == 2900 + 95 - 300
        # Nada fue a parar a la caja vieja.
        assert s.execute(select(Gasto).where(Gasto.caja_id == datos["caja_julio"])).first() is None
        inv_julio = s.execute(select(InventarioDiario).where(
            InventarioDiario.caja_id == datos["caja_julio"])).scalars().one()
        assert inv_julio.completado is False
    finally:
        s.close()


def test_no_se_abre_caja_con_la_de_un_dia_anterior_abierta(api, datos, S, reloj):
    resp = _auth(datos["resp_b"])

    reloj(RELOJ_AYER_20H)
    r = api.post("/api/caja/abrir", json={"fondo_inicial": 500}, headers=resp)
    assert r.status_code == 200, r.text
    caja_ayer = r.json()["id"]

    # Pasada la medianoche, la caja de ayer sigue abierta.
    reloj(RELOJ_HOY_0030)
    r = api.post("/api/caja/abrir", json={"fondo_inicial": 600}, headers=resp)
    assert r.status_code == 409, r.text
    assert AYER.strftime("%d/%m/%Y") in r.json()["detail"]

    # La pantalla de Caja muestra la de ayer, y se sigue operando sobre ella.
    r = api.get("/api/caja/actual", headers=resp)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == caja_ayer
    assert r.json()["es_de_hoy"] is False
    assert r.json()["fecha"] == AYER.isoformat()
    r = api.post("/api/gastos", json={"categoria": "insumos", "descripcion": "Hielo", "monto": 20},
                 headers=resp)
    assert r.status_code == 200, r.text
    assert r.json()["caja_id"] == caja_ayer

    # Se cierra con su inventario de cierre, que queda con la fecha de la caja.
    r = api.post("/api/inventario/diario/cierre",
                 json={"items": [{"item_id": datos["item"], "cantidad": 3}]}, headers=resp)
    assert r.status_code == 200, r.text
    assert r.json()["caja_id"] == caja_ayer
    assert r.json()["fecha"] == AYER.isoformat()
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 480}, headers=resp)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == caja_ayer

    # Ahora sí se abre la de hoy.
    r = api.post("/api/caja/abrir", json={"fondo_inicial": 600}, headers=resp)
    assert r.status_code == 200, r.text
    s = S()
    try:
        assert s.get(CajaDiaria, r.json()["id"]).fecha == HOY
        assert s.get(CajaDiaria, caja_ayer).estado == "cerrada"
    finally:
        s.close()
