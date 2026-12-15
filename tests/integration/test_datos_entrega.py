"""Datos de entrega (2026-12-15): corregir teléfono y dirección.

Pedido de Centro: no había forma de corregir un error en la dirección o el
teléfono de una orden a domicilio o de un cliente que pasa a recoger.

- PUT /api/ordenes/{id}/datos-entrega: teléfono obligatorio; dirección
  obligatoria en domicilio y no admitida fuera de domicilio (422).
- El vendedor corrige las que tomó; el responsable, cualquiera de su tienda.
- Solo órdenes con datos de entrega (409 para llevar) y hasta que se
  entregan o cancelan (409). Auditoría EDITAR_DATOS_ENTREGA con antes y
  después; la copia de la transacción también cambia.
"""
import uuid
from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.db.models import AuditLog, Empresa, MetodoPago, Orden, OrdenEstado, TransaccionVenta
from tests.integration.test_entregas_efectivo import _auth, _crear_tienda, _leer


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


@pytest.fixture(scope="module")
def empresa(S):
    s = S()
    e = Empresa(nombre="Datos entrega Test", nit=f"TEST-DT-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.commit()
    eid = e.id
    s.close()
    return eid


@pytest.fixture
def tienda(S, empresa):
    return _crear_tienda(S, empresa)


def _orden(S, t, *, domicilio=True, estado=OrdenEstado.PENDIENTE, quien="vendedor", enviada=False):
    s = S()
    o = Orden(punto_id=t["punto"], numero_orden=f"DT-{uuid.uuid4().hex[:10]}", metodo_pago=MetodoPago.TARJETA,
              total=100, estado=estado, estado_cobro="cobrada", es_domicilio=domicilio,
              cliente_nombre="Rosa", cliente_telefono="11112222",
              cliente_direccion="zona 1" if domicilio else None, tomada_por=t[quien]["user_id"])
    if enviada:
        o.enviada_cocina_at = datetime.utcnow()
    s.add(o)
    s.flush()
    s.add(TransaccionVenta(punto_id=t["punto"], orden_id=o.id, precio_venta=100, metodo_pago="tarjeta",
                           cliente_telefono="11112222", cliente_direccion=o.cliente_direccion,
                           estado="completada"))
    s.commit()
    oid = o.id
    s.close()
    return oid


def _editar(api, quien, orden_id, telefono, direccion=None):
    body = {"cliente_telefono": telefono}
    if direccion is not None:
        body["cliente_direccion"] = direccion
    return api.put(f"/api/ordenes/{orden_id}/datos-entrega", json=body, headers=_auth(quien))


def test_corrige_telefono_y_direccion_de_domicilio(api, S, tienda):
    t = tienda
    oid = _orden(S, t)
    r = _editar(api, t["vendedor"], oid, " 33334444 ", "zona 18, colonia El Limón")
    assert r.status_code == 200, r.text
    assert (r.json()["cliente_telefono"], r.json()["cliente_direccion"]) == ("33334444", "zona 18, colonia El Limón")

    s = S()
    try:
        tx = s.execute(select(TransaccionVenta).where(TransaccionVenta.orden_id == oid)).scalar_one()
        audit = s.execute(select(AuditLog).where(
            AuditLog.accion == "EDITAR_DATOS_ENTREGA", AuditLog.entidad_id == str(oid),
        )).scalar_one()
    finally:
        s.close()
    assert (tx.cliente_telefono, tx.cliente_direccion) == ("33334444", "zona 18, colonia El Limón")
    assert audit.detalle["antes"] == {"cliente_telefono": "11112222", "cliente_direccion": "zona 1"}
    assert audit.detalle["despues"] == {"cliente_telefono": "33334444", "cliente_direccion": "zona 18, colonia El Limón"}


def test_sin_cambios_no_audita(api, S, tienda):
    t = tienda
    oid = _orden(S, t)
    assert _editar(api, t["vendedor"], oid, "11112222", "zona 1").status_code == 200
    s = S()
    try:
        n = s.execute(select(AuditLog).where(
            AuditLog.accion == "EDITAR_DATOS_ENTREGA", AuditLog.entidad_id == str(oid),
        )).scalars().all()
    finally:
        s.close()
    assert n == []


def test_se_corrige_con_la_orden_lista_el_piloto_puede_ir_en_camino(api, S, tienda):
    t = tienda
    oid = _orden(S, t, estado=OrdenEstado.LISTO)
    assert _editar(api, t["vendedor"], oid, "55556666", "zona 2").status_code == 200


def test_permisos(api, S, tienda):
    t = tienda
    oid = _orden(S, t)
    for quien, esperado in ((t["vendedor2"], 403), (t["cocinero"], 403), (t["resp"], 200), (t["gerente_punto"], 200)):
        r = _editar(api, quien, oid, "77778888", "zona 3")
        assert r.status_code == esperado, (quien["rol"], r.text)
    assert _leer(S, Orden, oid).cliente_telefono == "77778888"


@pytest.mark.parametrize("estado", [OrdenEstado.ENTREGADO, OrdenEstado.CANCELADO])
def test_no_se_corrige_entregada_ni_cancelada(api, S, tienda, estado):
    t = tienda
    oid = _orden(S, t, estado=estado)
    r = _editar(api, t["resp"], oid, "77778888", "zona 3")
    assert r.status_code == 409, r.text
    assert _leer(S, Orden, oid).cliente_telefono == "11112222"


def test_para_llevar_no_tiene_datos_de_entrega(api, S, tienda):
    t = tienda
    oid = _orden(S, t, domicilio=False)
    r = _editar(api, t["vendedor"], oid, "77778888")
    assert r.status_code == 409, r.text


def test_pasa_a_recoger_corrige_solo_el_telefono(api, S, tienda):
    t = tienda
    en_espera = _orden(S, t, domicilio=False, estado=OrdenEstado.EN_ESPERA)
    enviada = _orden(S, t, domicilio=False, enviada=True)
    for oid in (en_espera, enviada):
        assert _editar(api, t["vendedor"], oid, "99990000").status_code == 200
        r = _editar(api, t["vendedor"], oid, "99990000", "zona 4")
        assert r.status_code == 422, r.text
        assert _leer(S, Orden, oid).cliente_direccion is None


@pytest.mark.parametrize("telefono, direccion, mensaje", [
    ("", "zona 1", "teléfono es obligatorio"),
    ("   ", "zona 1", "teléfono es obligatorio"),
    ("11112222", "  ", "dirección es obligatoria"),
])
def test_validaciones(api, S, tienda, telefono, direccion, mensaje):
    t = tienda
    oid = _orden(S, t)
    r = _editar(api, t["vendedor"], oid, telefono, direccion)
    assert r.status_code == 422, r.text
    assert mensaje in r.text
