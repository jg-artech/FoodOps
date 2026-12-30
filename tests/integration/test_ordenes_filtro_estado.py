"""GET /api/ordenes/?estado=...: Cocina pide solo sus órdenes.

Sin filtro, el listado trae todas las órdenes de la tienda desde el
principio. El 2026-12-29 eran 3,656 (~4 MB) y Cocina las pedía cada 2
segundos: el servidor se quedó sin memoria y la API dejó de responder.
Con ?estado=pendiente&estado=preparando la respuesta trae solo esas, y los
items de cada orden se cargan en una sola consulta.
"""

import uuid

import pytest
from sqlalchemy.orm import sessionmaker

from foodops.core.auth import create_access_token, hash_password
from foodops.db.models import (
    Empresa, MetodoPago, Orden, OrdenEstado, OrdenItem, PuntoVenta, Usuario, UserRol,
)


def _auth(u):
    return {"Authorization": f"Bearer {create_access_token(data=u)}"}


@pytest.fixture(scope="module")
def datos(engine):
    s = sessionmaker(bind=engine)()
    e = Empresa(nombre="Filtro estado", nit=f"TEST-FE-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.flush()
    p = PuntoVenta(empresa_id=e.id, nombre=f"Tienda filtro {uuid.uuid4().hex[:6]}")
    s.add(p)
    s.flush()
    out = {}
    for rol in (UserRol.COCINERO, UserRol.RESP_TIENDA):
        u = Usuario(empresa_id=e.id, punto_id=p.id, username=f"fe_{uuid.uuid4().hex[:10]}",
                    email=f"{uuid.uuid4().hex[:10]}@test.gt", password_hash=hash_password("x"), rol=rol)
        s.add(u)
        s.flush()
        out[rol.value] = {"user_id": u.id, "username": u.username, "punto_id": p.id,
                          "rol": rol.value, "empresa_id": e.id}
    for estado in (OrdenEstado.PENDIENTE, OrdenEstado.PREPARANDO, OrdenEstado.LISTO,
                   OrdenEstado.ENTREGADO, OrdenEstado.CANCELADO):
        o = Orden(punto_id=p.id, numero_orden=f"FE-{estado.value}-{uuid.uuid4().hex[:8]}",
                  metodo_pago=MetodoPago.TARJETA, total=30, estado=estado,
                  estado_cobro="cobrada", cliente_nombre="Cliente",
                  tomada_por=out["resp_tienda"]["user_id"])
        s.add(o)
        s.flush()
        for nombre in (f"Uno {estado.value}", f"Dos {estado.value}"):
            s.add(OrdenItem(orden_id=o.id, producto=nombre, cantidad=1,
                            precio_unitario=15, subtotal=15))
        out[estado.value] = o.id
    s.commit()
    s.close()
    return out


def _get(api, usuario, query=""):
    r = api.get(f"/api/ordenes/{query}", headers=_auth(usuario))
    assert r.status_code == 200, r.text
    return r.json()


def test_cocina_pide_solo_pendientes_y_en_preparacion(api, datos):
    ordenes = _get(api, datos["cocinero"], "?estado=pendiente&estado=preparando")
    assert {o["id"] for o in ordenes} == {datos["pendiente"], datos["preparando"]}


def test_cada_orden_trae_sus_propios_items(api, datos):
    ordenes = _get(api, datos["cocinero"], "?estado=pendiente&estado=preparando")
    for o in ordenes:
        nombres = [i["producto"] for i in o["items"]]
        assert nombres == [f"Uno {o['estado']}", f"Dos {o['estado']}"]


def test_un_solo_estado(api, datos):
    ordenes = _get(api, datos["resp_tienda"], "?estado=listo")
    assert {o["id"] for o in ordenes} == {datos["listo"]}


def test_sin_filtro_trae_todas(api, datos):
    ids = {o["id"] for o in _get(api, datos["resp_tienda"])}
    assert {datos[e.value] for e in (OrdenEstado.PENDIENTE, OrdenEstado.PREPARANDO,
                                     OrdenEstado.LISTO, OrdenEstado.ENTREGADO,
                                     OrdenEstado.CANCELADO)} <= ids


def test_estado_desconocido_es_422(api, datos):
    r = api.get("/api/ordenes/?estado=pendiente&estado=volando", headers=_auth(datos["cocinero"]))
    assert r.status_code == 422, r.text
