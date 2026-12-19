"""Entrega de efectivo por lote y vuelto por orden (migraciones 018 y 019).

El vendedor recibe el efectivo de cada orden (PENDIENTE_RECIBIR) y lo
entrega en lote al cajero (ROLES_CONFIRMAR_COBRO). monto_declarado iguala la
suma de recibido de las órdenes. Al confirmar, las órdenes pasan a COBRADA y
el cajero prepara el vuelto: ticket_vuelto con impresora (el ok del agente lo
marca preparado) o preparado_manual sin impresora. Quien entrega el paquete
marca el vuelto entregado; sin eso la orden no pasa a entregada.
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
    PersonalCocina,
    PuntoVenta,
    TrabajoImpresion,
    TransaccionVenta,
    Usuario,
    UserRol,
)
from foodops.db.models_caja import CajaDiaria, EntregaEfectivo, EntregaOrden, InventarioDiario
from foodops.utils import timeutils

HOY = date(2026, 4, 15)
# 15:00 en Guatemala (UTC-6), en UTC naive.
RELOJ_HOY = datetime(2026, 4, 15, 21, 0)
VENTA_HOY = datetime(2026, 4, 15, 18, 0)
VENTA_AYER = datetime(2026, 4, 14, 18, 0)

URL = "/api/caja/entregas-efectivo"
URL_EFECTIVO = "/api/caja/efectivo-por-vendedor"
URL_POR_ENTREGAR = "/api/caja/ordenes-por-entregar"
URL_VUELTOS = "/api/caja/vueltos"


def _auth(u):
    return {"Authorization": f"Bearer {create_access_token(data=u)}"}


def _agente(token):
    return {"Authorization": f"Bearer {token}"}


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


def _crear_tienda(S, empresa, *, impresora=False, cajon=False, caja=True):
    s = S()
    p = PuntoVenta(empresa_id=empresa, nombre=f"Tienda entregas {uuid.uuid4().hex[:6]}",
                   impresora_activa=impresora, cajon_activo=cajon)
    s.add(p)
    s.flush()
    t = {"punto": p.id}
    t["vendedor"] = _usuario(s, empresa, p.id, UserRol.TOMADOR_ORDEN)
    t["vendedor2"] = _usuario(s, empresa, p.id, UserRol.TOMADOR_ORDEN)
    t["resp"] = _usuario(s, empresa, p.id, UserRol.RESP_TIENDA)
    t["gerente_punto"] = _usuario(s, empresa, p.id, UserRol.GERENTE_PUNTO)
    t["cocinero"] = _usuario(s, empresa, p.id, UserRol.COCINERO)
    t["repartidor"] = _usuario(s, empresa, p.id, UserRol.REPARTIDOR)
    t["admin"] = _usuario(s, empresa, p.id, UserRol.ADMIN)
    t["gerente_general"] = _usuario(s, empresa, None, UserRol.GERENTE_GENERAL)
    pc = PersonalCocina(punto_id=p.id, nombre="Cocinera Ana")
    s.add(pc)
    s.flush()
    t["personal_cocina"] = pc.id
    if caja:
        c = CajaDiaria(punto_id=p.id, fecha=HOY, fondo_inicial=500, estado="abierta",
                       abierta_por=t["resp"]["user_id"])
        s.add(c)
        s.flush()
        t["caja"] = c.id
    s.commit()
    s.close()
    return t


@pytest.fixture
def tienda(S, empresa):
    """Tienda nueva por prueba, sin impresora, con caja de hoy abierta (Q500)."""
    return _crear_tienda(S, empresa)


@pytest.fixture
def tienda_imp(S, empresa, api):
    """Tienda con impresora y cajón activos y token de agente."""
    t = _crear_tienda(S, empresa, impresora=True, cajon=True)
    r = api.post(f"/api/puntos-venta/{t['punto']}/regenerar-token-agente", headers=_auth(t["admin"]))
    assert r.status_code == 200, r.text
    t["token"] = r.json()["token"]
    return t


def _orden(S, tienda, vendedor, total, recibido=None, vuelto=None, *, cobro="pendiente_recibir",
           estado=OrdenEstado.PENDIENTE, venta_at=VENTA_HOY, metodo=MetodoPago.EFECTIVO):
    s = S()
    o = Orden(punto_id=tienda["punto"], numero_orden=f"EE-{uuid.uuid4().hex[:10]}", metodo_pago=metodo,
              total=total, dinero_recibido=recibido, vuelto=vuelto, estado=estado, estado_cobro=cobro,
              cliente_nombre="Cliente", tomada_por=vendedor["user_id"], created_at=venta_at,
              responsable_cocina_id=tienda["personal_cocina"])
    s.add(o)
    s.flush()
    s.add(TransaccionVenta(punto_id=tienda["punto"], orden_id=o.id, precio_venta=total,
                           metodo_pago=metodo.value, estado="completada", created_at=venta_at))
    s.commit()
    oid = o.id
    s.close()
    return oid


def _leer(S, modelo, id_):
    s = S()
    try:
        obj = s.get(modelo, id_)
        s.expunge(obj)
        return obj
    finally:
        s.close()


def _fila(api, quien, vendedor):
    r = api.get(URL_EFECTIVO, headers=_auth(quien))
    assert r.status_code == 200, r.text
    return next(f for f in r.json()["vendedores"] if f["vendedor_id"] == vendedor["user_id"])


def _entregar(api, vendedor, orden_ids, monto):
    return api.post(URL, json={"orden_ids": orden_ids, "monto_declarado": monto}, headers=_auth(vendedor))


def _resolver(api, quien, entrega_id, **body):
    body.setdefault("accion", "confirmar")
    return api.put(f"{URL}/{entrega_id}/confirmar", json=body, headers=_auth(quien))


def _caso_q200(S, tienda):
    """Q95 pagada con Q100 (vuelto Q5) y Q60 pagada con Q100 (vuelto Q40)."""
    a = _orden(S, tienda, tienda["vendedor"], 95, recibido=100, vuelto=5)
    b = _orden(S, tienda, tienda["vendedor"], 60, recibido=100, vuelto=40)
    return a, b


def _vueltos_ticket(S, orden_id):
    s = S()
    try:
        return s.execute(select(TrabajoImpresion).where(
            TrabajoImpresion.orden_id == orden_id, TrabajoImpresion.tipo == "ticket_vuelto",
        ).order_by(TrabajoImpresion.id)).scalars().all()
    finally:
        s.close()


def _auditoria(S, accion, entidad_id):
    s = S()
    try:
        return s.execute(select(AuditLog).where(
            AuditLog.accion == accion, AuditLog.entidad_id == str(entidad_id))).scalars().all()
    finally:
        s.close()


# ─── Efectivo en mano y registro ───

def test_caso_q95_y_q60_pagadas_con_q100_dan_q200_en_mano(api, S, tienda):
    a, b = _caso_q200(S, tienda)
    r = api.get(URL_POR_ENTREGAR, headers=_auth(tienda["vendedor"]))
    assert r.status_code == 200, r.text
    assert r.json()["en_mano"] == 200
    assert {o["id"]: (o["recibido"], o["vuelto"]) for o in r.json()["ordenes"]} == {a: (100, 5), b: (100, 40)}
    fila = _fila(api, tienda["resp"], tienda["vendedor"])
    assert fila["en_mano"] == 200 and fila["ordenes_en_mano"] == 2 and fila["diferencia"] == 200


def test_vendedor_registra_entrega_por_lote(api, S, tienda):
    a, b = _caso_q200(S, tienda)
    r = _entregar(api, tienda["vendedor"], [a, b], 200)
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["estado"] == "pendiente" and e["monto_declarado"] == 200
    assert e["vendedor_id"] == tienda["vendedor"]["user_id"] and e["caja_id"] == tienda["caja"]
    assert sorted(o["id"] for o in e["ordenes"]) == sorted([a, b])
    fila = _fila(api, tienda["vendedor"], tienda["vendedor"])
    assert fila["en_mano"] == 0 and fila["pendiente_confirmar"] == 200 and fila["diferencia"] == 200
    # Las órdenes siguen pendientes de recibir hasta que el cajero confirme.
    assert _leer(S, Orden, a).estado_cobro == "pendiente_recibir"
    log = _auditoria(S, "REGISTRAR_ENTREGA_EFECTIVO", e["id"])[0]
    assert log.detalle["monto_declarado"] == 200 and len(log.detalle["ordenes"]) == 2


def test_monto_declarado_distinto_de_lo_recibido_da_422(api, S, tienda):
    a, b = _caso_q200(S, tienda)
    r = _entregar(api, tienda["vendedor"], [a, b], 190)
    assert r.status_code == 422
    assert "Q200.00" in r.json()["detail"]


def test_sin_recibido_cuenta_el_total_y_vuelto_cero(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 75)
    assert _entregar(api, tienda["vendedor"], [oid], 75).status_code == 200


@pytest.mark.parametrize("body", [
    {"orden_ids": [], "monto_declarado": 10},
    {"orden_ids": [1, 1], "monto_declarado": 10},
    {"orden_ids": [1], "monto_declarado": 0},
    {"orden_ids": [1], "monto_declarado": 10, "vendedor_id": 1},
])
def test_cuerpo_invalido_da_422(api, tienda, body):
    assert api.post(URL, json=body, headers=_auth(tienda["vendedor"])).status_code == 422


def test_no_entrega_orden_ajena_ni_de_otra_tienda(api, S, tienda, empresa):
    ajena = _orden(S, tienda, tienda["vendedor2"], 50, recibido=50, vuelto=0)
    assert _entregar(api, tienda["vendedor"], [ajena], 50).status_code == 403
    otra = _crear_tienda(S, empresa)
    de_otra = _orden(S, otra, otra["vendedor"], 50, recibido=50, vuelto=0)
    assert _entregar(api, tienda["vendedor"], [de_otra], 50).status_code == 404


def test_orden_cobrada_cancelada_o_ya_entregada_da_409(api, S, tienda):
    cobrada = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0, cobro="cobrada")
    cancelada = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0, estado=OrdenEstado.CANCELADO)
    libre = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    assert _entregar(api, tienda["vendedor"], [cobrada], 50).status_code == 409
    assert _entregar(api, tienda["vendedor"], [cancelada], 50).status_code == 409
    assert _entregar(api, tienda["vendedor"], [libre], 50).status_code == 200
    r = _entregar(api, tienda["vendedor"], [libre], 50)
    assert r.status_code == 409 and "otra entrega" in r.json()["detail"]


def test_no_se_acepta_tarjeta_en_una_entrega(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, metodo=MetodoPago.TARJETA, cobro="cobrada")
    assert _entregar(api, tienda["vendedor"], [oid], 50).status_code == 422


def test_no_se_registra_entrega_sin_caja_abierta(api, S, empresa):
    t = _crear_tienda(S, empresa, caja=False)
    oid = _orden(S, t, t["vendedor"], 50, recibido=50, vuelto=0)
    r = _entregar(api, t["vendedor"], [oid], 50)
    assert r.status_code == 400 and "caja abierta" in r.json()["detail"]


def test_en_mano_no_depende_de_la_fecha(api, S, tienda):
    """Efectivo en mano por caja: una orden de ayer aún no entregada sigue en
    la mano del vendedor y se puede entregar en la caja abierta."""
    ayer = _orden(S, tienda, tienda["vendedor"], 30, recibido=30, vuelto=0, venta_at=VENTA_AYER)
    assert _fila(api, tienda["vendedor"], tienda["vendedor"])["en_mano"] == 30
    assert _entregar(api, tienda["vendedor"], [ayer], 30).status_code == 200


# ─── Confirmar y rechazar ───

def test_cajero_confirma_el_lote_y_las_ordenes_pasan_a_cobrada(api, S, tienda):
    a, b = _caso_q200(S, tienda)
    eid = _entregar(api, tienda["vendedor"], [a, b], 200).json()["id"]
    r = _resolver(api, tienda["resp"], eid)
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "confirmada" and r.json()["cajero_id"] == tienda["resp"]["user_id"]
    for oid, recibido, vuelto in ((a, 100, 5), (b, 100, 40)):
        o = _leer(S, Orden, oid)
        assert o.estado_cobro == "cobrada"
        assert o.monto_recibido == recibido and o.vuelto_entregado == vuelto
        assert o.confirmado_por == tienda["resp"]["user_id"]
        assert float(o.vuelto_monto) == vuelto and o.vuelto_estado is None
    fila = _fila(api, tienda["resp"], tienda["vendedor"])
    assert fila["entregado_confirmado"] == 200 and fila["diferencia"] == 0
    log = _auditoria(S, "CONFIRMAR_ENTREGA_EFECTIVO", eid)[0]
    assert log.detalle["antes"] == {"estado": "pendiente"} and log.detalle["despues"] == {"estado": "confirmada"}
    assert sorted(o["vuelto"] for o in log.detalle["ordenes"]) == [5, 40]


def test_gerente_punto_tambien_confirma(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], [oid], 50).json()["id"]
    assert _resolver(api, tienda["gerente_punto"], eid).status_code == 200


def test_vendedor_no_confirma_entregas(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], [oid], 50).json()["id"]
    assert _resolver(api, tienda["vendedor"], eid).status_code == 403
    assert _resolver(api, tienda["vendedor2"], eid).status_code == 403


def test_quien_registro_la_entrega_no_la_confirma_ni_rechaza(api, S, tienda):
    oid = _orden(S, tienda, tienda["resp"], 50, recibido=50, vuelto=0)
    eid = _entregar(api, tienda["resp"], [oid], 50).json()["id"]
    assert _resolver(api, tienda["resp"], eid).status_code == 403
    assert _resolver(api, tienda["resp"], eid, accion="rechazar", observacion="x").status_code == 403
    assert _resolver(api, tienda["gerente_punto"], eid).status_code == 200


def test_cajero_de_otra_tienda_no_confirma(api, S, tienda, empresa):
    otra = _crear_tienda(S, empresa)
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], [oid], 50).json()["id"]
    assert _resolver(api, otra["resp"], eid).status_code == 403


def test_entrega_resuelta_no_se_modifica(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], [oid], 50).json()["id"]
    assert _resolver(api, tienda["resp"], eid).status_code == 200
    assert _resolver(api, tienda["gerente_punto"], eid).status_code == 409
    assert _resolver(api, tienda["gerente_punto"], eid, accion="rechazar", observacion="x").status_code == 409
    assert api.delete(f"{URL}/{eid}", headers=_auth(tienda["resp"])).status_code in (404, 405)


def test_confirmar_con_una_orden_cancelada_da_409(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], [oid], 50).json()["id"]
    s = S()
    s.get(Orden, oid).estado = OrdenEstado.CANCELADO
    s.commit()
    s.close()
    r = _resolver(api, tienda["resp"], eid)
    assert r.status_code == 409 and "rechaza la entrega" in r.json()["detail"]
    assert _leer(S, EntregaEfectivo, eid).estado == "pendiente"


def _cancelar(api, quien, orden_id, ruta="cancelar"):
    return api.post(f"/api/ordenes/{orden_id}/{ruta}",
                    json={"motivo": "El cliente ya no la quiere", "password": "x"}, headers=_auth(quien))


def test_no_se_cancela_una_orden_en_una_entrega_pendiente(api, S, tienda):
    """Caso de Centro (2026-12-16): la orden #182011 se canceló estando en la
    entrega 677, que quedó sin poder confirmarse y bloqueó el cierre."""
    t = tienda
    a, b = _caso_q200(S, t)
    eid = _entregar(api, t["vendedor"], [a, b], 200).json()["id"]
    for ruta in ("cancelar", "cancelar-cocina"):
        r = _cancelar(api, t["resp"], a, ruta)
        assert r.status_code == 409, r.text
        assert "entrega de efectivo pendiente" in r.json()["detail"]
        assert "rechaza esa entrega" in r.json()["detail"]
    assert _leer(S, Orden, a).estado == OrdenEstado.PENDIENTE
    # No gastó un intento de contraseña.
    assert _leer(S, Usuario, t["resp"]["user_id"]).intentos_fallidos in (0, None)

    # Rechazada la entrega, sí se cancela; el vendedor entrega de nuevo lo demás.
    r = _resolver(api, t["resp"], eid, accion="rechazar", observacion="Se cancela la orden del cliente")
    assert r.status_code == 200, r.text
    r = _cancelar(api, t["resp"], a)
    assert r.status_code == 200, r.text
    assert _leer(S, Orden, a).estado == OrdenEstado.CANCELADO
    r = _entregar(api, t["vendedor"], [b], 100)
    assert r.status_code == 200, r.text
    assert _resolver(api, t["resp"], r.json()["id"]).status_code == 200


def test_entrega_con_una_orden_ya_cancelada_se_ve_y_se_rechaza(api, S, tienda):
    """Las entregas que quedaron con una orden cancelada antes de esta regla
    (como la 677) traen el estado de cada orden para que Caja lo muestre, y
    se resuelven rechazándolas."""
    t = tienda
    oid = _orden(S, t, t["vendedor"], 100, recibido=100, vuelto=0)
    eid = _entregar(api, t["vendedor"], [oid], 100).json()["id"]
    s = S()
    s.get(Orden, oid).estado = OrdenEstado.CANCELADO
    s.commit()
    s.close()
    r = api.get(URL, params={"estado": "pendiente"}, headers=_auth(t["resp"]))
    [e] = [x for x in r.json()["entregas"] if x["id"] == eid]
    assert [o["estado"] for o in e["ordenes"]] == ["cancelado"]
    assert _resolver(api, t["resp"], eid).status_code == 409
    r = _resolver(api, t["resp"], eid, accion="rechazar", observacion="Orden de prueba cancelada")
    assert r.status_code == 200, r.text
    codigos = {b["codigo"] for b in _bloqueos(api, t["resp"]).json()["bloqueos"]}
    assert "ENTREGAS_PENDIENTES" not in codigos


def test_rechazo_sin_observacion_da_422(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], [oid], 50).json()["id"]
    assert _resolver(api, tienda["resp"], eid, accion="rechazar").status_code == 422
    assert _resolver(api, tienda["resp"], eid, accion="rechazar", observacion="   ").status_code == 422
    assert _resolver(api, tienda["resp"], eid, monto_contado=40).status_code == 422


def test_rechazo_no_cambia_ordenes_y_las_libera(api, S, tienda):
    a, b = _caso_q200(S, tienda)
    eid = _entregar(api, tienda["vendedor"], [a, b], 200).json()["id"]
    r = _resolver(api, tienda["resp"], eid, accion="rechazar", observacion="Faltan Q10", monto_contado=190)
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "rechazada"
    assert r.json()["monto_declarado"] == 200 and r.json()["monto_contado"] == 190
    for oid in (a, b):
        o = _leer(S, Orden, oid)
        assert o.estado_cobro == "pendiente_recibir" and o.vuelto_monto is None
    s = S()
    assert all(not f.activa for f in s.execute(select(EntregaOrden).where(EntregaOrden.entrega_id == eid)).scalars())
    s.close()
    # Vuelven a la mano y se entregan de nuevo.
    fila = _fila(api, tienda["vendedor"], tienda["vendedor"])
    assert fila["en_mano"] == 200 and fila["rechazado"] == 200
    assert _entregar(api, tienda["vendedor"], [a, b], 200).status_code == 200


def test_listado_trae_las_ordenes_y_las_pendientes_primero(api, S, tienda):
    o1 = _orden(S, tienda, tienda["vendedor"], 10, recibido=10, vuelto=0)
    o2 = _orden(S, tienda, tienda["vendedor"], 20, recibido=20, vuelto=0)
    confirmada = _entregar(api, tienda["vendedor"], [o1], 10).json()["id"]
    assert _resolver(api, tienda["resp"], confirmada).status_code == 200
    pendiente = _entregar(api, tienda["vendedor"], [o2], 20).json()["id"]
    entregas = api.get(URL, headers=_auth(tienda["resp"])).json()["entregas"]
    assert [e["id"] for e in entregas] == [pendiente, confirmada]
    assert entregas[0]["ordenes"][0]["id"] == o2


def test_vendedor_solo_ve_lo_suyo(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor2"], 40, recibido=40, vuelto=0)
    _entregar(api, tienda["vendedor2"], [oid], 40)
    assert api.get(URL, headers=_auth(tienda["vendedor"])).json()["entregas"] == []
    filas = api.get(URL_EFECTIVO, headers=_auth(tienda["vendedor"])).json()["vendedores"]
    assert [f["vendedor_id"] for f in filas] == [tienda["vendedor"]["user_id"]]
    assert api.get(URL_POR_ENTREGAR, headers=_auth(tienda["vendedor"])).json()["ordenes"] == []


def test_gerente_punto_no_entra_a_caja_y_ve_las_entregas_pendientes(api, S, tienda):
    gp = tienda["gerente_punto"]
    assert api.get("/api/caja/actual", headers=_auth(gp)).status_code == 403
    assert api.get("/api/gastos", headers=_auth(gp)).status_code == 403

    o1 = _orden(S, tienda, tienda["vendedor"], 60, recibido=60, vuelto=0)
    o2 = _orden(S, tienda, tienda["vendedor"], 40, recibido=40, vuelto=0)
    pendiente = _entregar(api, tienda["vendedor"], [o1], 60).json()["id"]
    confirmada = _entregar(api, tienda["vendedor"], [o2], 40).json()["id"]
    assert _resolver(api, tienda["resp"], confirmada).status_code == 200

    r = api.get(URL, params={"estado": "pendiente"}, headers=_auth(gp))
    assert r.status_code == 200, r.text
    assert [e["id"] for e in r.json()["entregas"]] == [pendiente]
    assert _resolver(api, gp, pendiente, accion="rechazar", observacion="No cuadra").status_code == 200


# ─── Usuarios sin cobro en efectivo ───

@pytest.mark.parametrize("rol", ["admin", "gerente_general"])
def test_admin_y_gerente_general_no_cobran_en_efectivo(api, tienda, rol):
    body = {"cliente_nombre": "Cliente", "metodo_pago": "efectivo", "dinero_recibido": 100, "vuelto": 5,
            "items": [{"producto": "1/4 Pollo", "cantidad": 1, "precio_unitario": 95}]}
    r = api.post("/api/ordenes/", json=body, headers=_auth(tienda[rol]))
    # 422 tenga o no tienda (admin con tienda, gerente_general sin ella).
    assert r.status_code == 422, r.text
    assert "no cobra en efectivo" in r.json()["detail"]


def test_efectivo_por_vendedor_excluye_admin_y_gerente_general(api, S, tienda):
    _orden(S, tienda, tienda["admin"], 50, recibido=50, vuelto=0)  # dato anterior a la regla
    _orden(S, tienda, tienda["vendedor"], 30, recibido=30, vuelto=0)
    ids = [f["vendedor_id"] for f in api.get(URL_EFECTIVO, headers=_auth(tienda["resp"])).json()["vendedores"]]
    assert ids == [tienda["vendedor"]["user_id"]]


# ─── Vuelto: ticket, preparado y entregado ───

def _pendientes_agente(api, t):
    return api.get("/api/impresion/agente/pendientes", headers=_agente(t["token"])).json()


def _resultado(api, t, trabajo_id, estado, error=None):
    body = {"estado": estado}
    if error:
        body["error"] = error
    r = api.post(f"/api/impresion/agente/trabajos/{trabajo_id}/resultado", json=body, headers=_agente(t["token"]))
    assert r.status_code == 200, r.text


def _cobrar(api, t, orden_ids, monto):
    eid = _entregar(api, t["vendedor"], orden_ids, monto).json()["id"]
    r = _resolver(api, t["resp"], eid)
    assert r.status_code == 200, r.text
    return eid


def test_ticket_vuelto_solo_para_ordenes_con_vuelto(api, S, tienda_imp):
    t = tienda_imp
    a, b = _caso_q200(S, t)
    exacta = _orden(S, t, t["vendedor"], 50, recibido=50, vuelto=0)
    eid = _cobrar(api, t, [a, b, exacta], 250)
    assert len(_vueltos_ticket(S, a)) == 1 and len(_vueltos_ticket(S, b)) == 1
    assert _vueltos_ticket(S, exacta) == []
    assert _leer(S, Orden, exacta).vuelto_monto is None
    # Un solo cajón por la entrega.
    s = S()
    cajones = s.execute(select(TrabajoImpresion).where(
        TrabajoImpresion.entrega_id == eid, TrabajoImpresion.tipo == "abrir_cajon")).scalars().all()
    s.close()
    assert len(cajones) == 1 and cajones[0].motivo == "entrega_efectivo"


def test_ticket_vuelto_lleva_recibido_y_vuelto(api, S, tienda_imp):
    t = tienda_imp
    a, _ = _caso_q200(S, t)
    _cobrar(api, t, [a], 100)
    payload = _vueltos_ticket(S, a)[0].payload["vuelto"]
    assert payload["numero_orden"].startswith("EE-") and payload["cliente_nombre"] == "Cliente"
    assert (payload["total"], payload["recibido"], payload["vuelto"]) == (95, 100, 5)
    assert payload["reimpresion"] is False


def test_resultado_ok_marca_preparado_y_error_deja_pendiente(api, S, tienda_imp):
    t = tienda_imp
    a, b = _caso_q200(S, t)
    _cobrar(api, t, [a, b], 200)
    trabajos = {x["orden_id"]: x for x in _pendientes_agente(api, t) if x["tipo"] == "ticket_vuelto"}
    _resultado(api, t, trabajos[a]["id"], "ok")
    _resultado(api, t, trabajos[b]["id"], "error", "sin papel")

    oa, ob = _leer(S, Orden, a), _leer(S, Orden, b)
    assert oa.vuelto_estado == "preparado" and oa.vuelto_preparado_at is not None
    assert ob.vuelto_estado is None
    assert _auditoria(S, "VUELTO_PREPARADO", a)

    r = api.get(URL_VUELTOS, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert r.json()["impresora_activa"] is True
    assert [v["id"] for v in r.json()["pendientes"]] == [b]
    assert r.json()["pendientes"][0]["ticket"]["estado"] == "error"
    assert [v["id"] for v in r.json()["preparados"]] == [a]


def test_trabajo_en_cola_sin_respuesta_deja_el_vuelto_pendiente(api, S, tienda_imp):
    t = tienda_imp
    a, _ = _caso_q200(S, t)
    _cobrar(api, t, [a], 100)
    assert _leer(S, Orden, a).vuelto_estado is None
    pendientes = api.get(URL_VUELTOS, headers=_auth(t["resp"])).json()["pendientes"]
    assert pendientes[0]["ticket"]["estado"] == "pendiente"
    # Con un ticket aún en cola, reintentar no duplica.
    assert api.post(f"{URL_VUELTOS}/{a}/reintentar", headers=_auth(t["resp"])).status_code == 409


def test_reintentar_crea_otro_ticket_y_su_ok_marca_preparado(api, S, tienda_imp):
    t = tienda_imp
    a, _ = _caso_q200(S, t)
    _cobrar(api, t, [a], 100)
    primero = next(x for x in _pendientes_agente(api, t) if x["orden_id"] == a and x["tipo"] == "ticket_vuelto")
    _resultado(api, t, primero["id"], "error", "atasco")

    r = api.post(f"{URL_VUELTOS}/{a}/reintentar", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert r.json()["trabajo_id"] != primero["id"]
    assert _auditoria(S, "REINTENTAR_TICKET_VUELTO", a)
    segundo = next(x for x in _pendientes_agente(api, t) if x["id"] == r.json()["trabajo_id"])
    _resultado(api, t, segundo["id"], "ok")
    assert _leer(S, Orden, a).vuelto_estado == "preparado"
    # Ya preparado, reintentar no aplica.
    assert api.post(f"{URL_VUELTOS}/{a}/reintentar", headers=_auth(t["resp"])).status_code == 409


def test_reimprimir_no_cambia_el_estado_y_queda_como_reimpreso(api, S, tienda_imp):
    t = tienda_imp
    a, _ = _caso_q200(S, t)
    _cobrar(api, t, [a], 100)
    # Antes de preparado no se reimprime.
    assert api.post(f"{URL_VUELTOS}/{a}/reimprimir", headers=_auth(t["resp"])).status_code == 409
    trabajo = next(x for x in _pendientes_agente(api, t) if x["orden_id"] == a and x["tipo"] == "ticket_vuelto")
    _resultado(api, t, trabajo["id"], "ok")
    preparado_at = _leer(S, Orden, a).vuelto_preparado_at

    r = api.post(f"{URL_VUELTOS}/{a}/reimprimir", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    reimpresion = next(x for x in _pendientes_agente(api, t) if x["id"] == r.json()["trabajo_id"])
    assert reimpresion["payload"]["vuelto"]["reimpresion"] is True
    _resultado(api, t, reimpresion["id"], "ok")
    o = _leer(S, Orden, a)
    assert o.vuelto_estado == "preparado" and o.vuelto_preparado_at == preparado_at
    log = _auditoria(S, "REIMPRIMIR_TICKET_VUELTO", a)[0]
    assert log.detalle["reimpreso"] is True


def test_tienda_sin_impresora_prepara_el_vuelto_a_mano(api, S, tienda):
    a, _ = _caso_q200(S, tienda)
    _cobrar(api, tienda, [a], 100)
    assert _vueltos_ticket(S, a) == []  # sin impresora no se encola nada
    assert api.post(f"{URL_VUELTOS}/{a}/reintentar", headers=_auth(tienda["resp"])).status_code == 409
    assert api.put(f"{URL_VUELTOS}/{a}/preparado-manual", headers=_auth(tienda["vendedor"])).status_code == 403
    r = api.put(f"{URL_VUELTOS}/{a}/preparado-manual", headers=_auth(tienda["resp"]))
    assert r.status_code == 200, r.text
    assert _leer(S, Orden, a).vuelto_estado == "preparado_manual"
    log = _auditoria(S, "VUELTO_PREPARADO_MANUAL", a)[0]
    assert log.detalle["despues"] == {"vuelto_estado": "preparado_manual"}
    assert api.put(f"{URL_VUELTOS}/{a}/preparado-manual", headers=_auth(tienda["resp"])).status_code == 409


def test_con_impresora_no_se_marca_preparado_a_mano(api, S, tienda_imp):
    t = tienda_imp
    a, _ = _caso_q200(S, t)
    _cobrar(api, t, [a], 100)
    assert api.put(f"{URL_VUELTOS}/{a}/preparado-manual", headers=_auth(t["resp"])).status_code == 409


def test_orden_con_vuelto_no_pasa_a_entregada_sin_vuelto_entregado(api, S, tienda):
    a, _ = _caso_q200(S, tienda)
    # Pendiente de recibir: la orden no se libera sin cobro (aún no hay vuelto preparado).
    r = api.put(f"/api/ordenes/{a}/status", json={"estado": "entregado"}, headers=_auth(tienda["cocinero"]))
    assert r.status_code == 409 and "no está cobrada" in r.json()["detail"]
    assert api.put(f"/api/ordenes/{a}/vuelto-entregado", headers=_auth(tienda["cocinero"])).status_code == 409

    _cobrar(api, tienda, [a], 100)
    r = api.put(f"/api/ordenes/{a}/status", json={"estado": "entregado"}, headers=_auth(tienda["cocinero"]))
    assert r.status_code == 409 and "Vuelto entregado" in r.json()["detail"]
    assert api.put(f"{URL_VUELTOS}/{a}/preparado-manual", headers=_auth(tienda["resp"])).status_code == 200

    # El vendedor no marca el vuelto entregado; quien entrega el paquete sí.
    assert api.put(f"/api/ordenes/{a}/vuelto-entregado", headers=_auth(tienda["vendedor"])).status_code == 403
    r = api.put(f"/api/ordenes/{a}/vuelto-entregado", headers=_auth(tienda["cocinero"]))
    assert r.status_code == 200, r.text
    assert r.json()["vuelto_estado"] == "entregado"
    log = _auditoria(S, "VUELTO_ENTREGADO", a)[0]
    assert log.detalle["responsable_cocina_id"] == tienda["personal_cocina"]
    assert log.usuario_id == tienda["cocinero"]["user_id"]
    assert api.put(f"/api/ordenes/{a}/vuelto-entregado", headers=_auth(tienda["cocinero"])).status_code == 409

    r = api.put(f"/api/ordenes/{a}/status", json={"estado": "entregado"}, headers=_auth(tienda["cocinero"]))
    assert r.status_code == 200, r.text


def test_orden_sin_vuelto_o_cobrada_antes_de_la_019_no_exige_vuelto(api, S, tienda):
    exacta = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    vieja = _orden(S, tienda, tienda["vendedor"], 95, recibido=100, vuelto=5, cobro="cobrada")
    _cobrar(api, tienda, [exacta], 50)  # sin cobro no se libera (ver más abajo)
    for oid in (exacta, vieja):
        r = api.put(f"/api/ordenes/{oid}/status", json={"estado": "entregado"}, headers=_auth(tienda["cocinero"]))
        assert r.status_code == 200, r.text


# ─── Sin cobro confirmado la orden no se libera (decisión del 2026-12-10) ───

def _status(api, quien, orden_id, estado):
    return api.put(f"/api/ordenes/{orden_id}/status", json={"estado": estado}, headers=_auth(quien))


@pytest.mark.parametrize("metodo", [MetodoPago.EFECTIVO, MetodoPago.TARJETA])
def test_listo_sin_cobro_da_409(api, S, tienda, metodo):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0,
                 estado=OrdenEstado.PREPARANDO, metodo=metodo)
    r = _status(api, tienda["cocinero"], oid, "listo")
    assert r.status_code == 409 and "no está cobrada" in r.json()["detail"]
    assert _leer(S, Orden, oid).estado == OrdenEstado.PREPARANDO


def test_preparando_sin_cobro_da_200(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    r = _status(api, tienda["cocinero"], oid, "preparando")
    assert r.status_code == 200, r.text
    o = _leer(S, Orden, oid)
    assert o.estado == OrdenEstado.PREPARANDO and o.estado_cobro == "pendiente_recibir"


def test_listo_con_cobro_confirmado_da_200(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0, estado=OrdenEstado.PREPARANDO)
    assert _status(api, tienda["cocinero"], oid, "listo").status_code == 409
    _cobrar(api, tienda, [oid], 50)
    r = _status(api, tienda["cocinero"], oid, "listo")
    assert r.status_code == 200, r.text
    assert _leer(S, Orden, oid).estado == OrdenEstado.LISTO


def test_entregado_sin_cobro_da_409(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0, estado=OrdenEstado.PREPARANDO)
    r = _status(api, tienda["cocinero"], oid, "entregado")
    assert r.status_code == 409 and "no está cobrada" in r.json()["detail"]
    assert _leer(S, Orden, oid).estado == OrdenEstado.PREPARANDO


# ─── Cuadre y cierre ───

def test_cuadre_es_fondo_mas_recibido_menos_vuelto_entregado(api, S, tienda):
    from foodops.api.router_caja import _calcular_efectivo_esperado

    a, b = _caso_q200(S, tienda)
    pendiente = _orden(S, tienda, tienda["vendedor"], 70, recibido=70, vuelto=0)

    def esperado():
        s = S()
        try:
            return _calcular_efectivo_esperado(s, s.get(CajaDiaria, tienda["caja"]))
        finally:
            s.close()

    assert esperado() == 500  # nada entregado todavía
    _entregar(api, tienda["vendedor"], [pendiente], 70)
    assert esperado() == 500  # entrega sin confirmar no cuenta
    _cobrar(api, tienda, [a, b], 200)
    assert esperado() == 700  # recibido entra; el vuelto aún está en la caja
    for oid in (a, b):
        assert api.put(f"{URL_VUELTOS}/{oid}/preparado-manual", headers=_auth(tienda["resp"])).status_code == 200
    assert esperado() == 700
    for oid in (a, b):
        assert api.put(f"/api/ordenes/{oid}/vuelto-entregado", headers=_auth(tienda["cocinero"])).status_code == 200
    assert esperado() == 655  # 500 + 200 − (5 + 40)
    assert api.get("/api/caja/actual", headers=_auth(tienda["resp"])).json()["ventas_efectivo"] == 155


def test_cierre_bloqueado_con_entrega_pendiente(api, S, tienda):
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    eid = _entregar(api, tienda["vendedor"], [oid], 50).json()["id"]
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 550}, headers=_auth(tienda["resp"]))
    assert r.status_code == 409 and "1 entrega(s)" in r.json()["detail"]
    assert _resolver(api, tienda["resp"], eid).status_code == 200
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 550}, headers=_auth(tienda["resp"]))
    assert "entrega" not in r.json()["detail"]  # sigue el inventario de cierre


def test_cierre_bloqueado_con_vuelto_preparado_sin_entregar(api, S, tienda):
    a = _orden(S, tienda, tienda["vendedor"], 95, recibido=100, vuelto=5)
    _cobrar(api, tienda, [a], 100)
    assert api.put(f"{URL_VUELTOS}/{a}/preparado-manual", headers=_auth(tienda["resp"])).status_code == 200
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 595}, headers=_auth(tienda["resp"]))
    assert r.status_code == 409 and "vuelto(s) preparado(s)" in r.json()["detail"]
    assert api.put(f"/api/ordenes/{a}/vuelto-entregado", headers=_auth(tienda["cocinero"])).status_code == 200
    r = api.post("/api/caja/cerrar", json={"efectivo_contado": 595}, headers=_auth(tienda["resp"]))
    assert "vuelto" not in r.json()["detail"]


def test_abrir_hoy_con_la_de_ayer_abierta_da_409_con_aviso(api, S, empresa):
    t = _crear_tienda(S, empresa, caja=False)
    s = S()
    s.add(CajaDiaria(punto_id=t["punto"], fecha=HOY - timedelta(days=1), fondo_inicial=0,
                     estado="abierta", abierta_por=t["resp"]["user_id"]))
    s.commit()
    s.close()
    r = api.post("/api/caja/abrir", json={"fondo_inicial": 100}, headers=_auth(t["resp"]))
    assert r.status_code == 409
    assert r.json()["detail"].startswith("Cierra la caja de ayer para abrir hoy")


# ---------------------------------------------------------------------------
# Cierre: cada bloqueo por separado, y el ciclo con la caja de ayer abierta
# ---------------------------------------------------------------------------


def _inventario_cierre(S, t, caja_id, fecha=HOY):
    """El cierre exige el inventario de cierre completado: se inserta directo."""
    s = S()
    s.add(InventarioDiario(caja_id=caja_id, punto_id=t["punto"], fecha=fecha, momento="cierre",
                           registrado_por=t["resp"]["user_id"], completado=True))
    s.commit()
    s.close()


def _cerrar(api, t, contado):
    return api.post("/api/caja/cerrar", json={"efectivo_contado": contado}, headers=_auth(t["resp"]))


def test_cierre_bloqueado_con_orden_pendiente_recibir(api, S, tienda):
    """Efectivo que el vendedor aún no entrega: no se cierra hasta entregarlo."""
    _inventario_cierre(S, tienda, tienda["caja"])
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    r = _cerrar(api, tienda, 550)
    assert r.status_code == 400 and "sin confirmar el cobro" in r.json()["detail"]
    _cobrar(api, tienda, [oid], 50)
    r = _cerrar(api, tienda, 550)
    assert r.status_code == 200, r.text
    assert float(r.json()["descuadre"]) == 0


def test_cierre_bloqueado_con_vuelto_pendiente_de_preparar(api, S, tienda):
    """Entrega confirmada en tienda sin impresora: el vuelto queda sin
    preparar hasta marcarlo a mano, y eso bloquea el cierre."""
    _inventario_cierre(S, tienda, tienda["caja"])
    a = _orden(S, tienda, tienda["vendedor"], 95, recibido=100, vuelto=5)
    _cobrar(api, tienda, [a], 100)
    r = _cerrar(api, tienda, 595)
    assert r.status_code == 409 and "1 vuelto(s) pendiente(s) de preparar" in r.json()["detail"]
    assert api.put(f"{URL_VUELTOS}/{a}/preparado-manual", headers=_auth(tienda["resp"])).status_code == 200
    r = _cerrar(api, tienda, 595)
    assert r.status_code == 409 and "preparado(s) sin entregar" in r.json()["detail"]
    assert api.put(f"/api/ordenes/{a}/vuelto-entregado", headers=_auth(tienda["cocinero"])).status_code == 200
    r = _cerrar(api, tienda, 595)
    assert r.status_code == 200, r.text
    assert float(r.json()["descuadre"]) == 0


def test_cierre_bloqueado_con_ticket_de_vuelto_en_error(api, S, tienda_imp):
    """Con impresora: si el ticket de vuelto falla, el vuelto sigue sin
    preparar y la caja no cierra; al reintentar con éxito, sí."""
    t = tienda_imp
    _inventario_cierre(S, t, t["caja"])
    a = _orden(S, t, t["vendedor"], 60, recibido=100, vuelto=40)
    _cobrar(api, t, [a], 100)
    trabajos = api.get("/api/impresion/agente/pendientes", headers=_agente(t["token"])).json()
    ticket = next(x for x in trabajos if x["tipo"] == "ticket_vuelto")
    _resultado(api, t, ticket["id"], "error", "sin papel")
    r = _cerrar(api, t, 600)
    assert r.status_code == 409 and "pendiente(s) de preparar" in r.json()["detail"]
    assert api.post(f"{URL_VUELTOS}/{a}/reintentar", headers=_auth(t["resp"])).status_code == 200
    trabajos = api.get("/api/impresion/agente/pendientes", headers=_agente(t["token"])).json()
    _resultado(api, t, next(x for x in trabajos if x["tipo"] == "ticket_vuelto")["id"], "ok")
    assert api.put(f"/api/ordenes/{a}/vuelto-entregado", headers=_auth(t["cocinero"])).status_code == 200
    r = _cerrar(api, t, 560)
    assert r.status_code == 200, r.text
    assert float(r.json()["descuadre"]) == 0


URL_BLOQUEOS = "/api/caja/bloqueos-cierre"


def _bloqueos(api, quien):
    return api.get(URL_BLOQUEOS, headers=_auth(quien))


def test_bloqueos_cierre_lista_todos_en_el_orden_del_cierre(api, S, tienda):
    """El endpoint lista todos los bloqueos, en el orden en que POST /cerrar
    los evalúa, y el cierre responde con el primero, mismo texto."""
    entregada = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    _entregar(api, tienda["vendedor"], [entregada], 50)  # entrega pendiente
    _orden(S, tienda, tienda["vendedor2"], 30, recibido=30, vuelto=0)  # sin entregar
    a = _orden(S, tienda, tienda["vendedor2"], 95, recibido=100, vuelto=5)
    b = _orden(S, tienda, tienda["vendedor2"], 60, recibido=100, vuelto=40)
    eid = _entregar(api, tienda["vendedor2"], [a, b], 200).json()["id"]
    assert _resolver(api, tienda["resp"], eid).status_code == 200  # 2 vueltos sin preparar
    assert api.put(f"{URL_VUELTOS}/{b}/preparado-manual", headers=_auth(tienda["resp"])).status_code == 200

    r = _bloqueos(api, tienda["resp"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["caja_id"] == tienda["caja"] and d["fecha"] == HOY.isoformat()
    assert d["puede_cerrar"] is False
    assert [(x["codigo"], x["cantidad"]) for x in d["bloqueos"]] == [
        ("ENTREGAS_PENDIENTES", 1),
        ("ORDENES_PENDIENTES_RECIBIR", 2),  # la de la entrega pendiente y la no entregada
        ("VUELTOS_SIN_PREPARAR", 1),
        ("VUELTOS_SIN_ENTREGAR", 1),
        ("INVENTARIO_CIERRE", 1),
    ]
    assert "status_code" not in d["bloqueos"][0]
    # Los vueltos sin entregar traen sus órdenes, para ir a marcar cada una.
    (sin_entregar,) = [x for x in d["bloqueos"] if x["codigo"] == "VUELTOS_SIN_ENTREGAR"]
    assert sin_entregar["ordenes"] == [
        {"id": b, "numero_orden": _leer(S, Orden, b).numero_orden, "cliente_nombre": "Cliente",
         "estado": "pendiente", "vuelto": 40.0}]
    assert all("ordenes" not in x for x in d["bloqueos"] if x["codigo"] != "VUELTOS_SIN_ENTREGAR")
    r = _cerrar(api, tienda, 500)
    assert r.status_code == 409 and r.json()["detail"] == d["bloqueos"][0]["mensaje"]


def test_orden_cancelada_sin_entregar_no_bloquea_el_cierre(api, S, tienda):
    """Caso de Centro del 2026-12-11: una orden en efectivo cancelada antes
    de entregarse conserva estado_cobro = pendiente_recibir y no bloquea."""
    _inventario_cierre(S, tienda, tienda["caja"])
    _orden(S, tienda, tienda["vendedor"], 105, recibido=105, vuelto=0, estado=OrdenEstado.CANCELADO)
    d = _bloqueos(api, tienda["resp"]).json()
    assert d == {"caja_id": tienda["caja"], "fecha": HOY.isoformat(), "puede_cerrar": True, "bloqueos": []}
    r = _cerrar(api, tienda, 500)
    assert r.status_code == 200, r.text
    assert float(r.json()["descuadre"]) == 0


def test_bloqueos_cierre_solo_inventario(api, S, tienda):
    d = _bloqueos(api, tienda["resp"]).json()
    assert [x["codigo"] for x in d["bloqueos"]] == ["INVENTARIO_CIERRE"]
    _inventario_cierre(S, tienda, tienda["caja"])
    assert _bloqueos(api, tienda["resp"]).json()["puede_cerrar"] is True


def test_bloqueos_cierre_permisos_y_sin_caja(api, S, empresa, tienda):
    """Mismos permisos que POST /cerrar: solo el responsable de la tienda
    (gerente_punto no entra a caja; admin y gerente general no operan efectivo)."""
    for quien in ("vendedor", "cocinero", "gerente_punto", "admin", "gerente_general"):
        assert _bloqueos(api, tienda[quien]).status_code == 403, quien
    sin_caja = _crear_tienda(S, empresa, caja=False)
    r = _bloqueos(api, sin_caja["resp"])
    assert r.status_code == 400 and "No hay caja abierta" in r.json()["detail"]


def test_ciclo_con_la_caja_de_ayer_abierta(api, S, empresa):
    """Regla 14 ajustada: con la caja de ayer abierta no se abre la de hoy,
    pero el vendedor sí entrega contra ella (órdenes de ayer), se cierra
    cuadrada y luego se abre la de hoy."""
    ayer = HOY - timedelta(days=1)
    t = _crear_tienda(S, empresa, caja=False)
    s = S()
    c = CajaDiaria(punto_id=t["punto"], fecha=ayer, fondo_inicial=500, estado="abierta",
                   abierta_por=t["resp"]["user_id"])
    s.add(c)
    s.commit()
    caja_ayer = c.id
    s.close()
    oid = _orden(S, t, t["vendedor"], 80, recibido=80, vuelto=0, venta_at=VENTA_AYER)

    r = api.post("/api/caja/abrir", json={"fondo_inicial": 300}, headers=_auth(t["resp"]))
    assert r.status_code == 409
    assert r.json()["detail"].startswith("Cierra la caja de ayer para abrir hoy")

    r = _entregar(api, t["vendedor"], [oid], 80)
    assert r.status_code == 200, r.text
    assert _leer(S, EntregaEfectivo, r.json()["id"]).caja_id == caja_ayer
    assert _resolver(api, t["resp"], r.json()["id"]).status_code == 200

    _inventario_cierre(S, t, caja_ayer, ayer)
    r = _cerrar(api, t, 580)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == caja_ayer
    assert float(r.json()["efectivo_esperado"]) == 580
    assert float(r.json()["descuadre"]) == 0

    r = api.post("/api/caja/abrir", json={"fondo_inicial": 300}, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert r.json()["fecha"] == HOY.isoformat()


# ---------------------------------------------------------------------------
# Quién opera el efectivo de una tienda: solo usuarios de esa tienda, nunca
# admin ni gerente general (tengan o no tienda).
# ---------------------------------------------------------------------------


def _admin_sin_tienda(S, empresa):
    s = S()
    u = _usuario(s, empresa, None, UserRol.ADMIN)
    s.commit()
    s.close()
    return u


def _entrega_pendiente(api, S, t):
    oid = _orden(S, t, t["vendedor"], 50, recibido=50, vuelto=0)
    r = _entregar(api, t["vendedor"], [oid], 50)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_admin_sin_tienda_no_confirma_ni_rechaza_entregas(api, S, empresa, tienda):
    admin = _admin_sin_tienda(S, empresa)
    eid = _entrega_pendiente(api, S, tienda)
    r = _resolver(api, admin, eid)
    assert r.status_code == 403
    assert "no operan efectivo" in r.json()["detail"]
    r = _resolver(api, admin, eid, accion="rechazar", observacion="prueba")
    assert r.status_code == 403
    assert _leer(S, EntregaEfectivo, eid).estado == "pendiente"
    assert _leer(S, EntregaEfectivo, eid).cajero_id is None


def test_gerente_general_sin_tienda_no_confirma_entregas(api, S, tienda):
    eid = _entrega_pendiente(api, S, tienda)
    assert _resolver(api, tienda["gerente_general"], eid).status_code == 403


def test_admin_con_tienda_asignada_tampoco_confirma(api, S, tienda):
    """Decisión: la regla 15 aplica tenga o no tienda; admin con punto_id de
    la tienda de la entrega también recibe 403."""
    eid = _entrega_pendiente(api, S, tienda)
    r = _resolver(api, tienda["admin"], eid)
    assert r.status_code == 403 and "no operan efectivo" in r.json()["detail"]


def test_gerente_punto_de_otra_tienda_no_confirma(api, S, empresa, tienda):
    otra = _crear_tienda(S, empresa)
    eid = _entrega_pendiente(api, S, tienda)
    r = _resolver(api, otra["gerente_punto"], eid)
    assert r.status_code == 403
    assert "tienda" in r.json()["detail"]
    assert _leer(S, EntregaEfectivo, eid).estado == "pendiente"


def test_responsable_y_gerente_punto_de_la_tienda_si_confirman(api, S, tienda):
    eid = _entrega_pendiente(api, S, tienda)
    r = _resolver(api, tienda["resp"], eid)
    assert r.status_code == 200, r.text
    assert _leer(S, EntregaEfectivo, eid).cajero_id == tienda["resp"]["user_id"]
    eid = _entrega_pendiente(api, S, tienda)
    assert _resolver(api, tienda["gerente_punto"], eid).status_code == 200


def test_admin_y_gerente_general_no_operan_efectivo_en_otros_endpoints(api, S, empresa, tienda):
    admin = _admin_sin_tienda(S, empresa)
    gg = tienda["gerente_general"]
    oid = _orden(S, tienda, tienda["vendedor"], 50, recibido=50, vuelto=0)
    # confirmar-cobro: 403 para ellos; el resto sigue recibiendo el 409 del lote.
    for quien in (admin, gg, tienda["admin"]):
        r = api.post(f"/api/ordenes/{oid}/confirmar-cobro", headers=_auth(quien))
        assert r.status_code == 403, quien["rol"]
    assert api.post(f"/api/ordenes/{oid}/confirmar-cobro", headers=_auth(tienda["resp"])).status_code == 409
    # Registrar una entrega.
    for quien in (admin, gg, tienda["admin"]):
        assert _entregar(api, quien, [oid], 50).status_code == 403, quien["rol"]
    # Vuelto preparado a mano.
    a = _orden(S, tienda, tienda["vendedor"], 95, recibido=100, vuelto=5)
    _cobrar(api, tienda, [a], 100)
    for quien in (admin, gg, tienda["admin"]):
        assert api.put(f"{URL_VUELTOS}/{a}/preparado-manual", headers=_auth(quien)).status_code == 403
    # Cierre de caja.
    for quien in (admin, gg, tienda["admin"]):
        r = api.post("/api/caja/cerrar", json={"efectivo_contado": 0}, headers=_auth(quien))
        assert r.status_code == 403, quien["rol"]
