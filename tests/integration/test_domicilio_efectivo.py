"""Domicilio en efectivo (2026-12-15): el piloto cobra al entregar.

Caso de Centro: Cocina prepara la orden a domicilio, pero no podía marcarla
LISTO porque el efectivo no llega hasta que el piloto vuelve con el pago.

- Una orden a domicilio en efectivo pasa a LISTO y a ENTREGADO sin cobro
  confirmado. Para llevar no cambia (409).
- Al marcarla LISTO sin cobro, el vuelto queda fijo (el cajero se lo da al
  piloto antes de salir y lo marca preparado a mano en Caja). No se imprime
  nada (2026-12-19, decisión de Jorge): el ticket lo imprime quien tomó la
  orden. Antes salía un papel con motivo salida_domicilio y el responsable
  lo veía repetido.
- ENTREGADO sigue exigiendo el vuelto entregado.
- El cierre de caja sigue bloqueado mientras la orden esté pendiente de
  recibir. Al confirmar después la entrega del efectivo no sale otro papel,
  y el cuadre da recibido menos vuelto.
"""
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.api.router_caja import _efectivo_de_entregas
from foodops.db.models import (
    AuditLog,
    Empresa,
    MetodoPago,
    Orden,
    OrdenEstado,
    TrabajoImpresion,
    TransaccionVenta,
)
from foodops.db.models_caja import CajaDiaria
from foodops.utils import timeutils
from tests.integration.test_entregas_efectivo import (
    RELOJ_HOY,
    URL_VUELTOS,
    VENTA_HOY,
    _auth,
    _crear_tienda,
    _entregar,
    _leer,
    _pendientes_agente,
    _resolver,
    _resultado,
)


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    monkeypatch.setattr(timeutils, "ahora_utc", lambda: RELOJ_HOY)


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


@pytest.fixture(scope="module")
def empresa(S):
    s = S()
    e = Empresa(nombre="Domicilio efectivo Test", nit=f"TEST-DE-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.commit()
    eid = e.id
    s.close()
    return eid


@pytest.fixture
def tienda(S, empresa):
    """Sin impresora, con caja de hoy abierta."""
    return _crear_tienda(S, empresa)


@pytest.fixture
def tienda_imp(S, empresa, api):
    t = _crear_tienda(S, empresa, impresora=True)
    r = api.post(f"/api/puntos-venta/{t['punto']}/regenerar-token-agente", headers=_auth(t["admin"]))
    assert r.status_code == 200, r.text
    t["token"] = r.json()["token"]
    return t


def _orden(S, t, total, recibido=None, vuelto=None, *, domicilio=True, metodo=MetodoPago.EFECTIVO,
           cobro="pendiente_recibir", estado=OrdenEstado.PREPARANDO):
    s = S()
    o = Orden(punto_id=t["punto"], numero_orden=f"DE-{uuid.uuid4().hex[:10]}", metodo_pago=metodo,
              total=total, dinero_recibido=recibido, vuelto=vuelto, estado=estado, estado_cobro=cobro,
              es_domicilio=domicilio, cliente_nombre="Jose", cliente_telefono="50000000",
              cliente_direccion="zona 18", tomada_por=t["vendedor"]["user_id"], created_at=VENTA_HOY,
              responsable_cocina_id=t["personal_cocina"])
    s.add(o)
    s.flush()
    s.add(TransaccionVenta(punto_id=t["punto"], orden_id=o.id, precio_venta=total,
                           metodo_pago=metodo.value, estado="completada", created_at=VENTA_HOY))
    s.commit()
    oid = o.id
    s.close()
    return oid


def _estado(api, quien, orden_id, estado):
    return api.put(f"/api/ordenes/{orden_id}/status", json={"estado": estado}, headers=_auth(quien))


def _trabajos(S, orden_id):
    s = S()
    try:
        return s.execute(select(TrabajoImpresion).where(
            TrabajoImpresion.orden_id == orden_id, TrabajoImpresion.tipo != "abrir_cajon",
        ).order_by(TrabajoImpresion.id)).scalars().all()
    finally:
        s.close()


def _bloqueos(api, t):
    r = api.get("/api/caja/bloqueos-cierre", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    return {b["codigo"]: b["cantidad"] for b in r.json()["bloqueos"]}


def test_para_llevar_en_efectivo_sigue_sin_liberarse(api, S, tienda_imp):
    t = tienda_imp
    oid = _orden(S, t, 150, 200, 50, domicilio=False)
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 409
    assert _estado(api, t["resp"], oid, "entregado").status_code == 409
    assert _trabajos(S, oid) == []


def test_domicilio_con_tarjeta_sin_cobrar_no_se_libera(api, S, tienda_imp):
    t = tienda_imp
    oid = _orden(S, t, 150, metodo=MetodoPago.TARJETA)
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 409


def _ticket(api, quien, orden_id):
    return api.post("/api/impresion/ticket", json={"orden_id": orden_id}, headers=_auth(quien))


def test_domicilio_en_efectivo_pasa_a_listo_sin_imprimir(api, S, tienda_imp):
    """Decisión de Jorge (2026-12-19): quien tomó la orden imprime su ticket;
    Cocina, al marcarla LISTO, no imprime nada."""
    t = tienda_imp
    oid = _orden(S, t, 150, 200, 50)
    # El vendedor imprime su ticket antes del cobro, como siempre.
    r = _ticket(api, t["vendedor"], oid)
    assert r.status_code == 201, r.text
    assert [(x.tipo, x.motivo) for x in _trabajos(S, oid)] == [("ticket", None)]

    r = _estado(api, t["cocinero"], oid, "listo")
    assert r.status_code == 200, r.text
    o = _leer(S, Orden, oid)
    assert o.estado == OrdenEstado.LISTO and o.estado_cobro == "pendiente_recibir"
    assert float(o.vuelto_monto) == 50 and o.vuelto_estado is None
    # LISTO no agregó ningún papel.
    assert len(_trabajos(S, oid)) == 1
    s = S()
    auditoria = s.execute(select(AuditLog).where(
        AuditLog.accion == "LIBERAR_DOMICILIO_SIN_COBRO", AuditLog.entidad_id == str(oid))).scalars().all()
    s.close()
    assert len(auditoria) == 1 and auditoria[0].detalle["vuelto"] == 50
    # El cajero lo ve en Caja para darle el cambio al piloto, sin ticket.
    pendientes = api.get(URL_VUELTOS, headers=_auth(t["resp"])).json()["pendientes"]
    fila = next(v for v in pendientes if v["id"] == oid)
    assert fila["preparar_a_mano"] is True
    r = api.post(f"{URL_VUELTOS}/{oid}/reintentar", headers=_auth(t["resp"]))
    assert r.status_code == 409, r.text
    assert len(_trabajos(S, oid)) == 1


def test_ciclo_completo_entregado_sin_cobro_y_luego_el_efectivo(api, S, tienda_imp):
    t = tienda_imp
    oid = _orden(S, t, 150, 200, 50)
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 200
    # Sin el vuelto entregado no pasa a entregado.
    assert _estado(api, t["resp"], oid, "entregado").status_code == 409

    # El cajero prepara el cambio a mano (la tienda tiene impresora, pero el
    # vuelto de esta orden no imprime papel) y se lo da al piloto.
    r = api.put(f"{URL_VUELTOS}/{oid}/preparado-manual", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert _leer(S, Orden, oid).vuelto_estado == "preparado_manual"
    r = api.put(f"/api/ordenes/{oid}/vuelto-entregado", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text

    # El piloto deja la orden: entregada aunque el efectivo no haya llegado.
    r = _estado(api, t["resp"], oid, "entregado")
    assert r.status_code == 200, r.text
    assert _leer(S, Orden, oid).estado_cobro == "pendiente_recibir"
    assert _trabajos(S, oid) == []
    # La caja no cierra mientras el dinero no llegue.
    assert _bloqueos(api, t).get("ORDENES_PENDIENTES_RECIBIR") == 1

    # Vuelve el piloto: el repartidor entrega Q200 y el cajero confirma.
    eid = _entregar(api, t["repartidor"], [oid], 200).json()["id"]
    r = _resolver(api, t["resp"], eid)
    assert r.status_code == 200, r.text
    o = _leer(S, Orden, oid)
    assert o.estado_cobro == "cobrada" and o.vuelto_estado == "entregado"
    # Al confirmar no sale ningún papel: el ticket lo imprimió quien la tomó.
    assert _trabajos(S, oid) == []
    assert "ORDENES_PENDIENTES_RECIBIR" not in _bloqueos(api, t)
    # Cuadre: entraron Q200 y salieron Q50 de vuelto con el piloto.
    s = S()
    try:
        assert _efectivo_de_entregas(s, s.get(CajaDiaria, t["caja"])) == 150
    finally:
        s.close()
    # Ya cobrada, se reimprime como cualquiera.
    assert _ticket(api, t["vendedor"], oid).status_code == 201


def test_domicilio_sin_vuelto_no_imprime_al_listo_ni_al_confirmar(api, S, tienda_imp):
    t = tienda_imp
    oid = _orden(S, t, 150, 150, 0)
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 200
    assert _trabajos(S, oid) == []
    assert _leer(S, Orden, oid).vuelto_monto is None
    assert _estado(api, t["resp"], oid, "entregado").status_code == 200
    eid = _entregar(api, t["repartidor"], [oid], 150).json()["id"]
    assert _resolver(api, t["resp"], eid).status_code == 200
    assert _trabajos(S, oid) == []


def test_al_confirmar_la_entrega_del_repartidor_queda_entregada(api, S, tienda_imp):
    """Caso de la orden 211726 (prueba de Jorge, 2026-12-19): el cajero marcó
    el vuelto preparado, el repartidor entregó el efectivo y el responsable lo
    confirmó, pero la orden quedaba en LISTO con el vuelto en "Vueltos
    preparados" y bloqueaba el cierre. Ahora queda entregada."""
    t = tienda_imp
    oid = _orden(S, t, 35, 50, 15)
    assert _estado(api, t["resp"], oid, "listo").status_code == 200
    r = api.put(f"{URL_VUELTOS}/{oid}/preparado-manual", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    eid = _entregar(api, t["repartidor"], [oid], 50).json()["id"]
    assert _resolver(api, t["resp"], eid).status_code == 200
    o = _leer(S, Orden, oid)
    assert o.estado == OrdenEstado.ENTREGADO and o.estado_cobro == "cobrada"
    assert o.vuelto_estado == "entregado" and float(o.vuelto_monto) == 15
    vueltos = api.get(URL_VUELTOS, headers=_auth(t["resp"])).json()
    assert oid not in [v["id"] for v in vueltos["pendientes"] + vueltos["preparados"]]
    bloqueos = _bloqueos(api, t)
    assert "VUELTOS_SIN_ENTREGAR" not in bloqueos and "ORDENES_PENDIENTES_RECIBIR" not in bloqueos
    s = S()
    log = s.execute(select(AuditLog).where(
        AuditLog.accion == "ENTREGAR_DOMICILIO_REPARTIDOR", AuditLog.entidad_id == str(oid))).scalars().all()
    s.close()
    assert len(log) == 1
    assert log[0].detalle["antes"] == {"estado": "listo", "vuelto_estado": "preparado_manual"}
    assert log[0].detalle["despues"] == {"estado": "entregado", "vuelto_estado": "entregado"}
    assert log[0].usuario_id == t["resp"]["user_id"] and log[0].detalle["entrega_id"] == eid
    assert _trabajos(S, oid) == []


def test_rechazada_la_entrega_del_repartidor_la_orden_no_cambia(api, S, tienda_imp):
    t = tienda_imp
    oid = _orden(S, t, 35, 50, 15)
    assert _estado(api, t["resp"], oid, "listo").status_code == 200
    eid = _entregar(api, t["repartidor"], [oid], 50).json()["id"]
    r = _resolver(api, t["resp"], eid, accion="rechazar", observacion="Faltan Q10")
    assert r.status_code == 200, r.text
    o = _leer(S, Orden, oid)
    assert o.estado == OrdenEstado.LISTO and o.estado_cobro == "pendiente_recibir" and o.vuelto_estado is None


def test_la_entrega_de_un_vendedor_no_cambia_el_estado(api, S, tienda_imp):
    t = tienda_imp
    llevar = _orden(S, t, 60, 100, 40, domicilio=False, estado=OrdenEstado.PREPARANDO)
    eid = _entregar(api, t["vendedor"], [llevar], 100).json()["id"]
    assert _resolver(api, t["resp"], eid).status_code == 200
    o = _leer(S, Orden, llevar)
    assert o.estado == OrdenEstado.PREPARANDO and o.vuelto_estado != "entregado"


def test_liberada_antes_del_cambio_no_imprime_otra_vez_al_confirmar(api, S, tienda_imp):
    """Una orden liberada con la regla anterior ya tiene su papel
    salida_domicilio: al confirmar su efectivo no sale otro."""
    t = tienda_imp
    oid = _orden(S, t, 150, 150, 0, estado=OrdenEstado.LISTO)
    s = S()
    s.add(TrabajoImpresion(punto_id=t["punto"], tipo="ticket", payload={"version": 1}, estado="ok",
                           orden_id=oid, motivo="salida_domicilio", solicitado_por=t["resp"]["user_id"]))
    s.commit()
    s.close()
    eid = _entregar(api, t["repartidor"], [oid], 150).json()["id"]
    assert _resolver(api, t["resp"], eid).status_code == 200
    assert len(_trabajos(S, oid)) == 1


def test_volver_a_listo_no_imprime(api, S, tienda_imp):
    t = tienda_imp
    oid = _orden(S, t, 150, 200, 50)
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 200
    assert _estado(api, t["resp"], oid, "preparando").status_code == 200
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 200
    assert _trabajos(S, oid) == []
    assert float(_leer(S, Orden, oid).vuelto_monto) == 50


def test_el_efectivo_de_domicilio_lo_entrega_solo_el_repartidor(api, S, tienda_imp):
    """Decisión de Jorge (2026-12-19): el vendedor ya no entrega el efectivo
    de domicilio, y el repartidor solo el de las que ya salieron de cocina."""
    t = tienda_imp
    oid = _orden(S, t, 150, 200, 50)
    r = _entregar(api, t["vendedor"], [oid], 200)
    assert r.status_code == 409, r.text
    assert "repartidor" in r.json()["detail"]
    # Todavía en cocina: el piloto no pudo haberla entregado.
    r = _entregar(api, t["repartidor"], [oid], 200)
    assert r.status_code == 409, r.text
    assert "no sale de cocina" in r.json()["detail"]
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 200
    r = _entregar(api, t["repartidor"], [oid], 200)
    assert r.status_code == 200, r.text
    assert r.json()["vendedor_id"] == t["repartidor"]["user_id"]
    # Registrar la entrega no cambia la orden.
    assert _leer(S, Orden, oid).estado == OrdenEstado.LISTO
    # Nadie resuelve su propia entrega; el responsable la confirma.
    assert _resolver(api, t["resp"], r.json()["id"]).status_code == 200
    o = _leer(S, Orden, oid)
    # El piloto volvió con el efectivo: la orden y el vuelto ya se entregaron
    # (aunque el cajero no hubiera marcado el vuelto preparado).
    assert o.estado_cobro == "cobrada" and o.estado == OrdenEstado.ENTREGADO
    assert o.vuelto_estado == "entregado" and o.vuelto_entregado_at is not None
    # Salió sin cobro: al confirmar no sale papel.
    assert _trabajos(S, oid) == []


def test_el_repartidor_solo_entrega_domicilio(api, S, tienda):
    t = tienda
    llevar = _orden(S, t, 60, 60, 0, domicilio=False, estado=OrdenEstado.LISTO)
    r = _entregar(api, t["repartidor"], [llevar], 60)
    assert r.status_code == 403, r.text
    # Quien la tomó la entrega como siempre.
    assert _entregar(api, t["vendedor"], [llevar], 60).status_code == 200


def test_sin_impresora_el_vuelto_se_prepara_a_mano(api, S, tienda):
    t = tienda
    oid = _orden(S, t, 150, 200, 50)
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 200
    assert _trabajos(S, oid) == []
    assert float(_leer(S, Orden, oid).vuelto_monto) == 50
    r = api.get(URL_VUELTOS, headers=_auth(t["resp"]))
    assert oid in [v["id"] for v in r.json()["pendientes"]]
    r = api.put(f"{URL_VUELTOS}/{oid}/preparado-manual", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert _bloqueos(api, t).get("VUELTOS_SIN_ENTREGAR") == 1


def test_el_repartidor_ve_las_de_domicilio_de_todos_y_el_vendedor_no(api, S, tienda):
    """El repartidor ve las órdenes a domicilio que ya salieron de cocina,
    las haya tomado quien sea; el vendedor ya no las ve en su efectivo."""
    t = tienda
    dom = _orden(S, t, 150, 200, 50, estado=OrdenEstado.LISTO)
    entregada = _orden(S, t, 90, 100, 10, estado=OrdenEstado.ENTREGADO)
    en_cocina = _orden(S, t, 80, 100, 20)
    llevar = _orden(S, t, 60, 60, 0, domicilio=False)
    s = S()
    ajena = s.get(Orden, entregada)
    ajena.tomada_por = t["vendedor2"]["user_id"]
    s.commit()
    s.close()

    r = api.get("/api/caja/ordenes-por-entregar", headers=_auth(t["vendedor"]))
    assert r.status_code == 200, r.text
    assert [o["id"] for o in r.json()["ordenes"]] == [llevar]
    assert r.json()["en_mano"] == 60

    r = api.get("/api/caja/ordenes-por-entregar", headers=_auth(t["repartidor"]))
    assert r.status_code == 200, r.text
    por_id = {o["id"]: o for o in r.json()["ordenes"]}
    assert set(por_id) == {dom, entregada}
    assert en_cocina not in por_id
    assert por_id[dom]["cliente_direccion"] == "zona 18"
    assert por_id[dom]["recibido"] == 200 and por_id[dom]["vuelto"] == 50
    assert por_id[entregada]["tomada_por"] == t["vendedor2"]["user_id"]
    assert por_id[entregada]["tomada_por_nombre"]
    assert r.json()["en_mano"] == 300

    # El cajero ve ese efectivo aparte, en la calle, hasta que el repartidor
    # lo entrega.
    filas = api.get("/api/caja/efectivo-por-vendedor", headers=_auth(t["resp"])).json()["vendedores"]
    calle = [f for f in filas if f.get("en_la_calle")]
    assert len(calle) == 1 and calle[0]["en_mano"] == 300 and calle[0]["ordenes_en_mano"] == 2
    vendedor = next(f for f in filas if f["vendedor_id"] == t["vendedor"]["user_id"])
    assert vendedor["en_mano"] == 60
    assert _entregar(api, t["repartidor"], [dom, entregada], 300).status_code == 200
    filas = api.get("/api/caja/efectivo-por-vendedor", headers=_auth(t["resp"])).json()["vendedores"]
    assert not [f for f in filas if f.get("en_la_calle")]
    rep = next(f for f in filas if f["vendedor_id"] == t["repartidor"]["user_id"])
    assert rep["pendiente_confirmar"] == 300
    # Ya en una entrega, el repartidor no las vuelve a ver.
    r = api.get("/api/caja/ordenes-por-entregar", headers=_auth(t["repartidor"]))
    assert r.json()["ordenes"] == []
