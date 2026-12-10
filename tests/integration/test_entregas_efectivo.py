"""Entregas de efectivo del vendedor al cajero y efectivo por vendedor
(migración 018).

El vendedor registra una entrega pendiente; el cajero (ROLES_CONFIRMAR_COBRO)
la confirma o la rechaza en el momento. El neto de cada orden es recibido −
vuelto. La base del vendedor son sus órdenes en efectivo de la caja,
PENDIENTE_RECIBIR y COBRADA: confirmar el cobro de una orden no cambia la
diferencia.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.core.auth import create_access_token, hash_password
from foodops.db.models import (
    AuditLog,
    Empresa,
    MetodoPago,
    Orden,
    OrdenEstado,
    PuntoVenta,
    TransaccionVenta,
    Usuario,
    UserRol,
)
from foodops.db.models_caja import CajaDiaria, EntregaEfectivo
from foodops.utils import timeutils

HOY = date(2026, 4, 15)
# 15:00 en Guatemala (UTC-6), en UTC naive.
RELOJ_HOY = datetime(2026, 4, 15, 21, 0)
VENTA_HOY = datetime(2026, 4, 15, 18, 0)
VENTA_AYER = datetime(2026, 4, 14, 18, 0)

URL = "/api/caja/entregas-efectivo"
URL_EFECTIVO = "/api/caja/efectivo-por-vendedor"


def _auth(u):
    return {"Authorization": f"Bearer {create_access_token(data=u)}"}


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    monkeypatch.setattr(timeutils, "ahora_utc", lambda: RELOJ_HOY)


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


@pytest.fixture(scope="module")
def empresa(S):
    s = S()
    e = Empresa(nombre="Entregas efectivo Test", nit=f"TEST-EE-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.commit()
    eid = e.id
    s.close()
    return eid


def _usuario(s, empresa_id, punto_id, rol):
    u = Usuario(empresa_id=empresa_id, punto_id=punto_id, username=f"ee_{uuid.uuid4().hex[:10]}",
                email=f"{uuid.uuid4().hex[:10]}@test.gt", password_hash=hash_password("x"),
                nombre_completo=f"{rol.value} {uuid.uuid4().hex[:4]}", rol=rol)
    s.add(u)
    s.flush()
    return {"user_id": u.id, "username": u.username, "punto_id": punto_id,
            "rol": u.rol.value, "empresa_id": empresa_id}


@pytest.fixture
def tienda(S, empresa):
    """Tienda nueva por prueba, con caja de hoy abierta (fondo Q500)."""
    s = S()
    p = PuntoVenta(empresa_id=empresa, nombre=f"Tienda entregas {uuid.uuid4().hex[:6]}")
    s.add(p)
    s.flush()
    t = {"punto": p.id}
    t["vendedor"] = _usuario(s, empresa, p.id, UserRol.TOMADOR_ORDEN)
    t["vendedor2"] = _usuario(s, empresa, p.id, UserRol.TOMADOR_ORDEN)
    t["resp"] = _usuario(s, empresa, p.id, UserRol.RESP_TIENDA)
    t["gerente_punto"] = _usuario(s, empresa, p.id, UserRol.GERENTE_PUNTO)
    caja = CajaDiaria(punto_id=p.id, fecha=HOY, fondo_inicial=500, estado="abierta",
                      abierta_por=t["resp"]["user_id"])
    s.add(caja)
    s.commit()
    t["caja"] = caja.id
    s.close()
    return t


def _orden(S, tienda, vendedor, total, recibido=None, vuelto=None, *, cobro="pendiente_recibir",
           estado=OrdenEstado.PENDIENTE, venta_at=VENTA_HOY, metodo=MetodoPago.EFECTIVO,
           monto_recibido=None, vuelto_entregado=None):
    s = S()
    o = Orden(punto_id=tienda["punto"], numero_orden=f"EE-{uuid.uuid4().hex[:10]}", metodo_pago=metodo,
              total=total, dinero_recibido=recibido, vuelto=vuelto, estado=estado, estado_cobro=cobro,
              monto_recibido=monto_recibido, vuelto_entregado=vuelto_entregado,
              cliente_nombre="Cliente", tomada_por=vendedor["user_id"], created_at=venta_at)
    s.add(o)
    s.flush()
    s.add(TransaccionVenta(punto_id=tienda["punto"], orden_id=o.id, precio_venta=total,
                           metodo_pago=metodo.value, estado="completada", created_at=venta_at))
    s.commit()
    oid = o.id
    s.close()
    return oid


def _fila(api, quien, vendedor):
    r = api.get(URL_EFECTIVO, headers=_auth(quien))
    assert r.status_code == 200, r.text
    return next(f for f in r.json()["vendedores"] if f["vendedor_id"] == vendedor["user_id"])


def _entregar(api, vendedor, monto):
    return api.post(URL, json={"monto": monto}, headers=_auth(vendedor))


def _resolver(api, quien, entrega_id, **body):
    body.setdefault("accion", "confirmar")
    return api.put(f"{URL}/{entrega_id}/confirmar", json=body, headers=_auth(quien))


# ─── Registro ───

def test_vendedor_registra_entrega(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=150, vuelto=50)
    r = _entregar(api, tienda["vendedor"], 100)
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["estado"] == "pendiente"
    assert e["monto"] == 100
    assert e["vendedor_id"] == tienda["vendedor"]["user_id"]
    assert e["caja_id"] == tienda["caja"]
    assert e["cajero_id"] is None and e["confirmado_at"] is None

    fila = _fila(api, tienda["resp"], tienda["vendedor"])
    assert fila["pendiente_confirmar"] == 100
    assert fila["en_mano"] == 0

    with S() as s:
        audit = s.execute(select(AuditLog).where(AuditLog.accion == "REGISTRAR_ENTREGA_EFECTIVO",
                                                 AuditLog.entidad_id == str(e["id"]))).scalar_one()
        assert audit.usuario_id == tienda["vendedor"]["user_id"]


def test_monto_mayor_al_neto_pendiente_da_422(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    assert _entregar(api, tienda["vendedor"], 100.01).status_code == 422
    # Con una entrega pendiente, el tope baja.
    assert _entregar(api, tienda["vendedor"], 60).status_code == 200
    r = _entregar(api, tienda["vendedor"], 41)
    assert r.status_code == 422
    assert "Q40.00" in r.json()["detail"]
    assert _entregar(api, tienda["vendedor"], 40).status_code == 200


def test_vendedor_sin_efectivo_no_registra_entrega(api, tienda):
    assert _entregar(api, tienda["vendedor"], 1).status_code == 422


def test_monto_cero_o_negativo_da_422(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    assert _entregar(api, tienda["vendedor"], 0).status_code == 422
    assert _entregar(api, tienda["vendedor"], -5).status_code == 422


def test_no_se_registra_entrega_sin_caja_abierta(api, S, tienda):
    with S() as s:
        s.get(CajaDiaria, tienda["caja"]).estado = "cerrada"
        s.commit()
    assert _entregar(api, tienda["vendedor"], 10).status_code == 400


def test_no_se_acepta_otro_vendedor_en_el_cuerpo(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    r = api.post(URL, json={"monto": 10, "vendedor_id": tienda["vendedor2"]["user_id"]},
                 headers=_auth(tienda["vendedor"]))
    assert r.status_code == 422


# ─── Confirmación y rechazo ───

def test_cajero_confirma_entrega(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], 100).json()["id"]
    r = _resolver(api, tienda["resp"], eid)
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["estado"] == "confirmada"
    assert e["cajero_id"] == tienda["resp"]["user_id"]
    assert e["confirmado_at"] is not None
    assert e["monto"] == 100

    fila = _fila(api, tienda["resp"], tienda["vendedor"])
    assert (fila["entregado_confirmado"], fila["pendiente_confirmar"], fila["en_mano"], fila["diferencia"]) == (100, 0, 0, 0)

    with S() as s:
        audit = s.execute(select(AuditLog).where(AuditLog.accion == "CONFIRMAR_ENTREGA_EFECTIVO",
                                                 AuditLog.entidad_id == str(eid))).scalar_one()
        assert audit.detalle["antes"] == {"estado": "pendiente"}
        assert audit.detalle["despues"] == {"estado": "confirmada"}


def test_gerente_punto_tambien_confirma(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], 50).json()["id"]
    assert _resolver(api, tienda["gerente_punto"], eid).status_code == 200


def test_vendedor_intenta_confirmar_da_403(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], 100).json()["id"]
    assert _resolver(api, tienda["vendedor"], eid).status_code == 403
    assert _resolver(api, tienda["vendedor2"], eid).status_code == 403
    with S() as s:
        assert s.get(EntregaEfectivo, eid).estado == "pendiente"


def test_quien_registro_la_entrega_no_la_confirma(api, S, tienda):
    # El responsable también toma órdenes: no confirma su propia entrega.
    _orden(S, tienda, tienda["resp"], 80, recibido=100, vuelto=20)
    eid = _entregar(api, tienda["resp"], 80).json()["id"]
    assert _resolver(api, tienda["resp"], eid).status_code == 403
    assert _resolver(api, tienda["resp"], eid, accion="rechazar", observacion="x").status_code == 403
    assert _resolver(api, tienda["gerente_punto"], eid).status_code == 200


def test_cajero_de_otra_tienda_no_confirma(api, S, tienda, empresa):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], 100).json()["id"]
    with S() as s:
        otra = PuntoVenta(empresa_id=empresa, nombre=f"Otra {uuid.uuid4().hex[:6]}")
        s.add(otra)
        s.flush()
        resp_otra = _usuario(s, empresa, otra.id, UserRol.RESP_TIENDA)
        s.commit()
    assert _resolver(api, resp_otra, eid).status_code == 403


def test_entrega_confirmada_no_se_puede_editar(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], 100).json()["id"]
    assert _resolver(api, tienda["resp"], eid).status_code == 200
    assert _resolver(api, tienda["gerente_punto"], eid).status_code == 409
    assert _resolver(api, tienda["gerente_punto"], eid, accion="rechazar", observacion="otra vez").status_code == 409
    # No hay ruta para editar ni borrar.
    assert api.delete(f"{URL}/{eid}", headers=_auth(tienda["resp"])).status_code in (404, 405)
    assert api.put(f"{URL}/{eid}", json={"monto": 1}, headers=_auth(tienda["resp"])).status_code in (404, 405)
    with S() as s:
        e = s.get(EntregaEfectivo, eid)
        assert (e.estado, float(e.monto), e.cajero_id) == ("confirmada", 100, tienda["resp"]["user_id"])


def test_rechazo_exige_observacion(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], 100).json()["id"]
    assert _resolver(api, tienda["resp"], eid, accion="rechazar").status_code == 422
    assert _resolver(api, tienda["resp"], eid, accion="rechazar", observacion="   ").status_code == 422
    # monto_contado solo va en el rechazo.
    assert _resolver(api, tienda["resp"], eid, monto_contado=90).status_code == 422
    with S() as s:
        assert s.get(EntregaEfectivo, eid).estado == "pendiente"


def test_rechazo_guarda_monto_contado_sin_editar_el_monto(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], 100).json()["id"]
    r = _resolver(api, tienda["resp"], eid, accion="rechazar", observacion="Faltan Q10", monto_contado=90)
    assert r.status_code == 200, r.text
    e = r.json()
    assert (e["estado"], e["monto"], e["monto_contado"], e["observacion"]) == ("rechazada", 100, 90, "Faltan Q10")

    # Rechazada no cuenta como entregada: el efectivo vuelve a estar en mano.
    fila = _fila(api, tienda["resp"], tienda["vendedor"])
    assert (fila["en_mano"], fila["diferencia"], fila["rechazado"]) == (100, 100, 100)
    # Corrección = entrega nueva.
    nueva = _entregar(api, tienda["vendedor"], 90).json()["id"]
    assert _resolver(api, tienda["resp"], nueva).status_code == 200
    fila = _fila(api, tienda["resp"], tienda["vendedor"])
    assert (fila["entregado_confirmado"], fila["diferencia"]) == (90, 10)

    with S() as s:
        audit = s.execute(select(AuditLog).where(AuditLog.accion == "RECHAZAR_ENTREGA_EFECTIVO",
                                                 AuditLog.entidad_id == str(eid))).scalar_one()
        assert audit.detalle["monto_contado"] == 90


# ─── Efectivo por vendedor ───

def test_vuelto_se_descuenta_del_neto(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=200, vuelto=100)
    # Vuelto mal dado: el vendedor devolvió Q10 de más.
    _orden(S, tienda, tienda["vendedor"], 50, recibido=100, vuelto=60)
    # Sin recibido registrado: cuenta el total.
    _orden(S, tienda, tienda["vendedor"], 30)
    fila = _fila(api, tienda["resp"], tienda["vendedor"])
    assert fila["ordenes"] == 3
    assert fila["neto_cobrado"] == 100 + 40 + 30
    assert fila["en_mano"] == 170


def test_orden_cobrada_usa_lo_confirmado_y_la_diferencia_no_cambia(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], 100).json()["id"]
    assert _resolver(api, tienda["resp"], eid).status_code == 200
    antes = _fila(api, tienda["resp"], tienda["vendedor"])
    assert antes["diferencia"] == 0

    r = api.post(f"/api/ordenes/{oid}/confirmar-cobro", json={"monto_recibido": 100, "vuelto_entregado": 0},
                 headers=_auth(tienda["resp"]))
    assert r.status_code == 200, r.text
    despues = _fila(api, tienda["resp"], tienda["vendedor"])
    assert (despues["neto_cobrado"], despues["diferencia"], despues["en_mano"]) == (100, 0, 0)


def test_canceladas_y_otros_metodos_no_cuentan(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    _orden(S, tienda, tienda["vendedor"], 70, recibido=70, vuelto=0, estado=OrdenEstado.CANCELADO)
    _orden(S, tienda, tienda["vendedor"], 40, cobro="cobrada", metodo=MetodoPago.TARJETA)
    assert _fila(api, tienda["resp"], tienda["vendedor"])["neto_cobrado"] == 100


def test_cobro_de_otra_caja_no_cuenta_para_la_caja_de_hoy(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    _orden(S, tienda, tienda["vendedor"], 999, recibido=999, vuelto=0, venta_at=VENTA_AYER)
    fila = _fila(api, tienda["resp"], tienda["vendedor"])
    assert (fila["neto_cobrado"], fila["ordenes"]) == (100, 1)
    assert _entregar(api, tienda["vendedor"], 101).status_code == 422


def test_vendedor_solo_ve_su_efectivo(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    _orden(S, tienda, tienda["vendedor2"], 60, recibido=60, vuelto=0)
    _entregar(api, tienda["vendedor2"], 60)

    r = api.get(URL_EFECTIVO, headers=_auth(tienda["vendedor"]))
    assert r.status_code == 200
    filas = r.json()["vendedores"]
    assert [f["vendedor_id"] for f in filas] == [tienda["vendedor"]["user_id"]]
    assert filas[0]["neto_cobrado"] == 100

    entregas = api.get(URL, headers=_auth(tienda["vendedor"])).json()["entregas"]
    assert entregas == []

    r = api.get(URL_EFECTIVO, headers=_auth(tienda["resp"]))
    ids = {f["vendedor_id"] for f in r.json()["vendedores"]}
    assert ids == {tienda["vendedor"]["user_id"], tienda["vendedor2"]["user_id"]}
    assert len(api.get(URL, headers=_auth(tienda["resp"])).json()["entregas"]) == 1


def test_listado_muestra_pendientes_primero(api, S, tienda):
    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    primera = _entregar(api, tienda["vendedor"], 30).json()["id"]
    segunda = _entregar(api, tienda["vendedor"], 20).json()["id"]
    _resolver(api, tienda["resp"], segunda)
    tercera = _entregar(api, tienda["vendedor"], 10).json()["id"]
    entregas = api.get(URL, headers=_auth(tienda["resp"])).json()["entregas"]
    assert [e["id"] for e in entregas][:2] == sorted([primera, tercera], reverse=True)
    assert entregas[-1]["id"] == segunda
    assert entregas[0]["vendedor_nombre"]


# ─── Cierre de caja ───

def test_cierre_bloqueado_con_entrega_pendiente(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], 100).json()["id"]
    api.post(f"/api/ordenes/{oid}/confirmar-cobro", json={"monto_recibido": 100, "vuelto_entregado": 0},
             headers=_auth(tienda["resp"]))
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 600}, headers=_auth(tienda["resp"]))
    assert r.status_code == 409
    assert "entrega" in r.json()["detail"]

    assert _resolver(api, tienda["gerente_punto"], eid).status_code == 200
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 600}, headers=_auth(tienda["resp"]))
    # Ya no la bloquea la entrega (sigue faltando el inventario de cierre).
    assert r.status_code == 400
    assert "inventario" in r.json()["detail"]


def test_entregas_no_cambian_el_cuadre(api, S, tienda):
    from foodops.api.router_caja import _calcular_efectivo_esperado
    oid = _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    api.post(f"/api/ordenes/{oid}/confirmar-cobro", json={"monto_recibido": 100, "vuelto_entregado": 0},
             headers=_auth(tienda["resp"]))
    with S() as s:
        antes = _calcular_efectivo_esperado(s, s.get(CajaDiaria, tienda["caja"]))
    eid = _entregar(api, tienda["vendedor"], 100).json()["id"]
    _resolver(api, tienda["resp"], eid)
    with S() as s:
        assert _calcular_efectivo_esperado(s, s.get(CajaDiaria, tienda["caja"])) == antes == 600


# ─── Gerente de punto: sin Caja, con entregas en Cobros pendientes ───

def test_gerente_punto_no_entra_a_caja_y_ve_las_entregas_pendientes(api, S, tienda):
    gp = tienda["gerente_punto"]
    # La API de Caja (pantalla /caja) sigue cerrada para gerente_punto.
    assert api.get("/api/caja/actual", headers=_auth(gp)).status_code == 403
    assert api.get("/api/gastos", headers=_auth(gp)).status_code == 403

    _orden(S, tienda, tienda["vendedor"], 100, recibido=100, vuelto=0)
    pendiente = _entregar(api, tienda["vendedor"], 60).json()["id"]
    confirmada = _entregar(api, tienda["vendedor"], 40).json()["id"]
    assert _resolver(api, tienda["resp"], confirmada).status_code == 200

    # Lo que pide Cobros pendientes: solo las pendientes de su tienda.
    r = api.get(URL, params={"estado": "pendiente"}, headers=_auth(gp))
    assert r.status_code == 200, r.text
    assert [e["id"] for e in r.json()["entregas"]] == [pendiente]
    assert r.json()["entregas"][0]["vendedor_nombre"]

    # Y las resuelve con la misma API.
    assert _resolver(api, gp, pendiente, accion="rechazar", observacion="No cuadra").status_code == 200
    assert api.get(URL, params={"estado": "pendiente"}, headers=_auth(gp)).json()["entregas"] == []
