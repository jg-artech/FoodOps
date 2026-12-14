"""En qué conteo del Inventario Diario sale cada item (migración 022).

Pedido de Centro (2026-12-14): en apertura y cierre solo se cuentan
productos específicos, en un orden propio.

- items_inventario.contar_apertura / contar_cierre, true por defecto; se
  definen al crear el item y se cambian con PUT (auditado).
- El conteo guarda solo los items que se cuentan en ese momento; el resto
  se ignora.
- La apertura se prellena con el cierre de ayer solo para los items que se
  cuentan en apertura.
- El stock en vivo parte de la apertura: no lista items que no se cuentan
  al abrir. El consumo real (apertura + recibido - cierre) solo lista los
  que se cuentan en los dos momentos.
"""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.api.router_caja import _calcular_consumo
from foodops.api.router_stock import _stock_actual
from foodops.core.auth import create_access_token, hash_password
from foodops.db.models import AuditLog, Empresa, PuntoVenta, Usuario, UserRol
from foodops.db.models_caja import CajaDiaria, InventarioDetalle, InventarioDiario
from foodops.utils.timeutils import hoy_local

URL = "/api/inventario/items"
_HASH = hash_password("Clave-conteo-1")


def _auth(u):
    return {"Authorization": f"Bearer {create_access_token(data=u)}"}


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


@pytest.fixture(scope="module")
def datos(S):
    s = S()
    e = Empresa(nombre="Conteo por momento Test", nit=f"TEST-CM-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.flush()

    def tienda():
        p = PuntoVenta(empresa_id=e.id, nombre=f"Tienda CM {uuid.uuid4().hex[:6]}")
        s.add(p)
        s.flush()
        return p.id

    def usuario(rol, punto_id):
        u = Usuario(empresa_id=e.id, punto_id=punto_id, username=f"cm_{uuid.uuid4().hex[:10]}",
                    email=f"{uuid.uuid4().hex[:10]}@test.gt", password_hash=_HASH, rol=rol)
        s.add(u)
        s.flush()
        return {"user_id": u.id, "username": u.username, "punto_id": u.punto_id,
                "rol": u.rol.value, "empresa_id": u.empresa_id}

    p1, p2 = tienda(), tienda()
    out = {
        "admin": usuario(UserRol.ADMIN, None),
        "resp1": usuario(UserRol.RESP_TIENDA, p1),
        "resp2": usuario(UserRol.RESP_TIENDA, p2),
        "p1": p1,
        "p2": p2,
    }
    s.commit()
    s.close()
    return out


def _crear(api, datos, **extra):
    body = {"nombre": f"Item CM {uuid.uuid4().hex[:8]}", "tipo": "vendible", "unidad": "unidad", **extra}
    r = api.post(URL, json=body, headers=_auth(datos["admin"]))
    assert r.status_code == 201, r.text
    return r.json()


def _detalle(api, resp, momento):
    r = api.get(f"/api/inventario/diario/{momento}", headers=_auth(resp))
    assert r.status_code == 200, r.text
    return {d["item_id"]: d["cantidad"] for d in r.json()["detalle"]}


def test_se_cuenta_en_los_dos_por_defecto_y_se_define_al_crear(api, datos):
    item = _crear(api, datos)
    assert item["contar_apertura"] is True and item["contar_cierre"] is True
    solo_cierre = _crear(api, datos, contar_apertura=False)
    assert solo_cierre["contar_apertura"] is False and solo_cierre["contar_cierre"] is True
    listado = {i["id"]: i for i in api.get(URL, headers=_auth(datos["resp1"])).json()}
    assert listado[solo_cierre["id"]]["contar_apertura"] is False


def test_cambiar_el_conteo_queda_auditado(api, datos, S):
    item = _crear(api, datos)
    r = api.put(f"{URL}/{item['id']}", json={"contar_cierre": False}, headers=_auth(datos["admin"]))
    assert r.status_code == 200, r.text
    assert r.json()["contar_cierre"] is False and r.json()["contar_apertura"] is True
    # Un null no cambia nada.
    r = api.put(f"{URL}/{item['id']}", json={"contar_cierre": None}, headers=_auth(datos["admin"]))
    assert r.json()["contar_cierre"] is False
    s = S()
    try:
        fila = s.execute(
            select(AuditLog).where(AuditLog.accion == "INVENTARIO_ITEM_ACTUALIZADO",
                                   AuditLog.entidad_id == str(item["id"])).order_by(AuditLog.id.desc())
        ).scalars().first()
    finally:
        s.close()
    assert fila.detalle["antes"]["contar_cierre"] is True
    assert fila.detalle["despues"]["contar_cierre"] is False


def test_la_tienda_no_cambia_el_conteo(api, datos):
    item = _crear(api, datos)
    r = api.put(f"{URL}/{item['id']}", json={"contar_apertura": False}, headers=_auth(datos["resp1"]))
    assert r.status_code == 403


def test_el_conteo_guarda_solo_los_items_de_ese_momento(api, datos):
    ambos = _crear(api, datos)
    solo_apertura = _crear(api, datos, contar_cierre=False)
    solo_cierre = _crear(api, datos, contar_apertura=False)
    resp = datos["resp1"]
    r = api.post("/api/caja/abrir", json={"fondo_inicial": 500}, headers=_auth(resp))
    assert r.status_code == 200, r.text

    enviados = [{"item_id": i["id"], "cantidad": 7} for i in (ambos, solo_apertura, solo_cierre)]
    r = api.post("/api/inventario/diario/apertura", json={"items": enviados}, headers=_auth(resp))
    assert r.status_code == 200, r.text
    apertura = _detalle(api, resp, "apertura")
    assert ambos["id"] in apertura and solo_apertura["id"] in apertura
    assert solo_cierre["id"] not in apertura

    r = api.post("/api/inventario/diario/cierre", json={"items": enviados}, headers=_auth(resp))
    assert r.status_code == 200, r.text
    cierre = _detalle(api, resp, "cierre")
    assert ambos["id"] in cierre and solo_cierre["id"] in cierre
    assert solo_apertura["id"] not in cierre


def test_stock_y_consumo_solo_con_los_items_que_tienen_su_conteo(api, datos, S):
    ambos = _crear(api, datos)
    solo_apertura = _crear(api, datos, contar_cierre=False)
    solo_cierre = _crear(api, datos, contar_apertura=False)
    s = S()
    try:
        stock = {x["item_id"] for x in _stock_actual(s, datos["p1"], hoy_local())}
        consumo = {x["item_id"] for x in _calcular_consumo(s, datos["p1"], hoy_local())}
    finally:
        s.close()
    assert ambos["id"] in stock and solo_apertura["id"] in stock
    assert solo_cierre["id"] not in stock
    assert ambos["id"] in consumo
    assert solo_apertura["id"] not in consumo and solo_cierre["id"] not in consumo


def test_la_apertura_se_prellena_solo_con_items_de_apertura(api, datos, S):
    ambos = _crear(api, datos)
    solo_cierre = _crear(api, datos, contar_apertura=False)
    resp = datos["resp2"]
    ayer = hoy_local() - timedelta(days=1)
    s = S()
    try:
        caja = CajaDiaria(punto_id=datos["p2"], fecha=ayer, fondo_inicial=500, estado="cerrada",
                          abierta_por=resp["user_id"], cerrada_por=resp["user_id"])
        s.add(caja)
        s.flush()
        inv = InventarioDiario(caja_id=caja.id, punto_id=datos["p2"], fecha=ayer, momento="cierre",
                               registrado_por=resp["user_id"], completado=True)
        s.add(inv)
        s.flush()
        s.add_all([
            InventarioDetalle(inventario_id=inv.id, item_id=ambos["id"], cantidad=12),
            InventarioDetalle(inventario_id=inv.id, item_id=solo_cierre["id"], cantidad=4),
        ])
        s.commit()
    finally:
        s.close()

    r = api.post("/api/caja/abrir", json={"fondo_inicial": 500}, headers=_auth(resp))
    assert r.status_code == 200, r.text
    apertura = _detalle(api, resp, "apertura")
    assert apertura.get(ambos["id"]) == 12
    assert solo_cierre["id"] not in apertura
