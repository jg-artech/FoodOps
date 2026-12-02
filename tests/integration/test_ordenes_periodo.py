"""Pantalla de Órdenes: órdenes de hoy o de todas las fechas.

GET /api/ordenes/?periodo=hoy filtra por el día de Guatemala para
cualquier rol. ?periodo=todas es solo para responsable, gerentes y admin;
el resto recibe 403. Sin periodo el listado no cambia: Cocina y Cobros
siguen viendo órdenes abiertas de días anteriores.
"""

import uuid
from datetime import datetime

import pytest
from sqlalchemy.orm import sessionmaker

from foodops.core.auth import create_access_token, hash_password
from foodops.db.models import Empresa, MetodoPago, Orden, OrdenEstado, PuntoVenta, Usuario, UserRol
from foodops.utils import timeutils

# 15:00 del 2026-05-20 en Guatemala (UTC-6), en UTC naive.
RELOJ = datetime(2026, 5, 20, 21, 0)
CREADA_HOY = datetime(2026, 5, 20, 20, 0)
CREADA_HACE_10_DIAS = datetime(2026, 5, 10, 20, 0)


def _auth(u):
    return {"Authorization": f"Bearer {create_access_token(data=u)}"}


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    monkeypatch.setattr(timeutils, "ahora_utc", lambda: RELOJ)


@pytest.fixture(scope="module")
def datos(engine):
    s = sessionmaker(bind=engine)()
    e = Empresa(nombre="Periodo Test", nit=f"TEST-PER-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.flush()
    p = PuntoVenta(empresa_id=e.id, nombre=f"Tienda periodo {uuid.uuid4().hex[:6]}")
    s.add(p)
    s.flush()
    out = {"punto": p.id}
    for rol in UserRol:
        con_tienda = rol not in (UserRol.GERENTE_GENERAL, UserRol.ADMIN, UserRol.GERENTE_CENTRAL)
        u = Usuario(empresa_id=e.id, punto_id=p.id if con_tienda else None,
                    username=f"per_{uuid.uuid4().hex[:10]}", email=f"{uuid.uuid4().hex[:10]}@test.gt",
                    password_hash=hash_password("x"), rol=rol)
        s.add(u)
        s.flush()
        out[rol.value] = {"user_id": u.id, "username": u.username, "punto_id": u.punto_id,
                          "rol": rol.value, "empresa_id": e.id}
    for clave, creada in [("hoy", CREADA_HOY), ("vieja", CREADA_HACE_10_DIAS)]:
        o = Orden(punto_id=p.id, numero_orden=f"PER-{clave}-{uuid.uuid4().hex[:8]}",
                  metodo_pago=MetodoPago.EFECTIVO, total=50, estado=OrdenEstado.PENDIENTE,
                  estado_cobro="cobrada", cliente_nombre="Cliente", created_at=creada,
                  tomada_por=out["resp_tienda"]["user_id"])
        s.add(o)
        s.flush()
        out[f"orden_{clave}"] = o.id
    s.commit()
    s.close()
    return out


def _ids(api, usuario, **params):
    r = api.get("/api/ordenes/", params=params, headers=_auth(usuario))
    assert r.status_code == 200, r.text
    return {o["id"] for o in r.json()}


@pytest.mark.parametrize("rol", ["resp_tienda", "gerente_punto", "gerente_general", "admin"])
def test_gerencia_y_responsable_eligen_hoy_o_todas(api, datos, rol):
    hoy = _ids(api, datos[rol], periodo="hoy")
    assert datos["orden_hoy"] in hoy
    assert datos["orden_vieja"] not in hoy

    todas = _ids(api, datos[rol], periodo="todas")
    assert {datos["orden_hoy"], datos["orden_vieja"]} <= todas


@pytest.mark.parametrize("rol", ["tomador_orden", "cocinero", "repartidor", "bodeguero", "gerente_central"])
def test_los_demas_roles_no_piden_todas_las_fechas(api, datos, rol):
    r = api.get("/api/ordenes/", params={"periodo": "todas"}, headers=_auth(datos[rol]))
    assert r.status_code == 403, r.text


@pytest.mark.parametrize("rol", ["tomador_orden", "cocinero", "repartidor"])
def test_los_demas_roles_ven_las_de_hoy(api, datos, rol):
    hoy = _ids(api, datos[rol], periodo="hoy")
    assert datos["orden_hoy"] in hoy
    assert datos["orden_vieja"] not in hoy


def test_periodo_invalido_es_422(api, datos):
    r = api.get("/api/ordenes/", params={"periodo": "ayer"}, headers=_auth(datos["admin"]))
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("rol", ["cocinero", "resp_tienda"])
def test_sin_periodo_cocina_y_cobros_siguen_viendo_ordenes_viejas(api, datos, rol):
    assert {datos["orden_hoy"], datos["orden_vieja"]} <= _ids(api, datos[rol])


def test_sin_periodo_el_vendedor_sigue_limitado_a_hoy(api, datos):
    ids = _ids(api, datos["tomador_orden"])
    assert datos["orden_hoy"] in ids
    assert datos["orden_vieja"] not in ids
