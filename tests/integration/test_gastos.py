"""Pantalla de Gastos (2026-12-13, pedido de Centro).

- GET /api/gastos/en-curso: solo los gastos de la caja en curso (antes la
  pantalla pedía GET /api/gastos sin filtro y salían los de todos los días).
- DELETE /api/gastos/{id}: eliminar un gasto registrado por error mientras
  su caja siga abierta, con auditoría ELIMINAR_GASTO.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.core.auth import create_access_token, hash_password
from foodops.db.models import AuditLog, Empresa, PuntoVenta, Usuario, UserRol
from foodops.db.models_caja import CajaDiaria, Gasto
from foodops.utils import timeutils

HOY = date(2026, 4, 15)
AYER = HOY - timedelta(days=1)
# 15:00 en Guatemala (UTC-6), en UTC naive.
RELOJ_HOY_15H = datetime(2026, 4, 15, 21, 0)
# 00:30 del día siguiente a AYER, en Guatemala.
RELOJ_HOY_0030 = datetime(2026, 4, 15, 6, 30)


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
    u = Usuario(empresa_id=empresa_id, punto_id=punto_id, username=f"gs_{uuid.uuid4().hex[:10]}",
                email=f"{uuid.uuid4().hex[:10]}@test.gt", password_hash=hash_password("x"), rol=rol)
    s.add(u)
    s.flush()
    return {"user_id": u.id, "username": u.username, "punto_id": punto_id,
            "rol": u.rol.value, "empresa_id": empresa_id}


def _tienda(s, empresa_id):
    p = PuntoVenta(empresa_id=empresa_id, nombre=f"Tienda gastos {uuid.uuid4().hex[:6]}")
    s.add(p)
    s.flush()
    return p.id


def _caja(s, punto_id, fecha, estado, abierta_por):
    c = CajaDiaria(punto_id=punto_id, fecha=fecha, fondo_inicial=500, estado=estado, abierta_por=abierta_por)
    s.add(c)
    s.flush()
    return c.id


def _gasto(s, caja_id, punto_id, usuario_id, descripcion, monto):
    g = Gasto(caja_id=caja_id, punto_id=punto_id, categoria="insumos", descripcion=descripcion,
              monto=monto, registrado_por=usuario_id)
    s.add(g)
    s.flush()
    return g.id


@pytest.fixture
def tienda(S):
    """Tienda con la caja de ayer cerrada (con un gasto) y la de hoy
    abierta; otra tienda con su responsable."""
    s = S()
    e = Empresa(nombre="Gastos Test", nit=f"TEST-GS-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.flush()
    t = {"punto": _tienda(s, e.id), "punto_b": _tienda(s, e.id)}
    t["resp"] = _usuario(s, e.id, t["punto"], UserRol.RESP_TIENDA)
    t["resp_b"] = _usuario(s, e.id, t["punto_b"], UserRol.RESP_TIENDA)
    t["gerente"] = _usuario(s, e.id, None, UserRol.GERENTE_GENERAL)
    t["vendedor"] = _usuario(s, e.id, t["punto"], UserRol.TOMADOR_ORDEN)
    uid = t["resp"]["user_id"]
    t["caja_ayer"] = _caja(s, t["punto"], AYER, "cerrada", uid)
    t["gasto_ayer"] = _gasto(s, t["caja_ayer"], t["punto"], uid, "Carbón de ayer", 40)
    s.commit()
    s.close()
    return t


def _abrir_hoy(S, t):
    s = S()
    caja = _caja(s, t["punto"], HOY, "abierta", t["resp"]["user_id"])
    s.commit()
    s.close()
    return caja


def test_lista_solo_los_gastos_de_la_caja_en_curso(api, S, tienda, reloj):
    reloj(RELOJ_HOY_15H)
    t = tienda
    caja_hoy = _abrir_hoy(S, t)
    resp = _auth(t["resp"])

    # Hoy todavía no hay gastos: no salen los de la caja de ayer.
    r = api.get("/api/gastos/en-curso", headers=resp)
    assert r.status_code == 200, r.text
    assert r.json() == {"caja": {"id": caja_hoy, "fecha": HOY.isoformat(), "estado": "abierta"},
                        "gastos": [], "total": 0.0, "puede_eliminar": True}

    for descripcion, monto in [("Hielo", 20), ("Gas", 35.5)]:
        r = api.post("/api/gastos", json={"categoria": "insumos", "descripcion": descripcion, "monto": monto},
                     headers=resp)
        assert r.status_code == 200, r.text
    r = api.get("/api/gastos/en-curso", headers=resp)
    datos = r.json()
    assert [g["descripcion"] for g in datos["gastos"]] == ["Gas", "Hielo"]
    assert datos["total"] == 55.5 and all(g["caja_id"] == caja_hoy for g in datos["gastos"])


def test_caja_de_ayer_abierta_muestra_sus_gastos(api, S, tienda, reloj):
    """Pasada la medianoche con la caja de ayer abierta, los gastos se
    guardan en esa caja y la pantalla muestra los suyos."""
    t = tienda
    s = S()
    caja = s.get(CajaDiaria, t["caja_ayer"])
    caja.estado = "abierta"
    s.commit()
    s.close()
    reloj(RELOJ_HOY_0030)
    r = api.get("/api/gastos/en-curso", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert r.json()["caja"]["fecha"] == AYER.isoformat()
    assert [g["id"] for g in r.json()["gastos"]] == [t["gasto_ayer"]]


def test_sin_caja_no_hay_gastos(api, tienda, reloj):
    reloj(RELOJ_HOY_15H)
    r = api.get("/api/gastos/en-curso", headers=_auth(tienda["resp"]))
    assert r.status_code == 200, r.text
    assert r.json() == {"caja": None, "gastos": [], "total": 0.0, "puede_eliminar": False}


def test_gerencia_elige_tienda_y_el_vendedor_no_entra(api, S, tienda, reloj):
    reloj(RELOJ_HOY_15H)
    t = tienda
    caja_hoy = _abrir_hoy(S, t)
    gerente = _auth(t["gerente"])
    assert api.get("/api/gastos/en-curso", headers=gerente).status_code == 400
    r = api.get("/api/gastos/en-curso", params={"punto_id": t["punto"]}, headers=gerente)
    assert r.status_code == 200 and r.json()["caja"]["id"] == caja_hoy
    assert api.get("/api/gastos/en-curso", headers=_auth(t["vendedor"])).status_code == 403
    # El responsable de otra tienda no ve esta.
    r = api.get("/api/gastos/en-curso", params={"punto_id": t["punto"]}, headers=_auth(t["resp_b"]))
    assert r.status_code == 403


def test_eliminar_gasto_con_la_caja_abierta(api, S, tienda, reloj):
    reloj(RELOJ_HOY_15H)
    t = tienda
    _abrir_hoy(S, t)
    resp = _auth(t["resp"])
    gid = api.post("/api/gastos", json={"categoria": "insumos", "descripcion": "Error", "monto": 99},
                   headers=resp).json()["id"]

    r = api.delete(f"/api/gastos/{gid}", headers=resp)
    assert r.status_code == 200, r.text
    assert r.json() == {"id": gid, "eliminado": True}
    assert api.get("/api/gastos/en-curso", headers=resp).json()["gastos"] == []

    s = S()
    assert s.get(Gasto, gid) is None
    log = s.execute(select(AuditLog).where(AuditLog.accion == "ELIMINAR_GASTO",
                                           AuditLog.entidad_id == str(gid))).scalar_one()
    s.close()
    assert log.usuario_id == t["resp"]["user_id"] and log.punto_id == t["punto"]
    assert log.detalle["antes"]["descripcion"] == "Error" and log.detalle["antes"]["monto"] == 99
    assert api.delete(f"/api/gastos/{gid}", headers=resp).status_code == 404


def test_no_se_elimina_un_gasto_de_caja_cerrada(api, S, tienda, reloj):
    reloj(RELOJ_HOY_15H)
    t = tienda
    r = api.delete(f"/api/gastos/{t['gasto_ayer']}", headers=_auth(t["resp"]))
    assert r.status_code == 409, r.text
    s = S()
    assert s.get(Gasto, t["gasto_ayer"]) is not None
    s.close()


def test_eliminar_respeta_tienda_y_rol(api, S, tienda, reloj):
    reloj(RELOJ_HOY_15H)
    t = tienda
    _abrir_hoy(S, t)
    gid = api.post("/api/gastos", json={"categoria": "insumos", "descripcion": "Pan", "monto": 10},
                   headers=_auth(t["resp"])).json()["id"]
    assert api.delete(f"/api/gastos/{gid}", headers=_auth(t["resp_b"])).status_code == 403
    assert api.delete(f"/api/gastos/{gid}", headers=_auth(t["vendedor"])).status_code == 403
    # Gerencia ve todas las tiendas.
    assert api.delete(f"/api/gastos/{gid}", headers=_auth(t["gerente"])).status_code == 200
