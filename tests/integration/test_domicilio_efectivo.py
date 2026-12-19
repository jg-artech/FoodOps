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

    # Vuelve el piloto: el vendedor entrega Q200 y el cajero confirma.
    eid = _entregar(api, t["vendedor"], [oid], 200).json()["id"]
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
    eid = _entregar(api, t["vendedor"], [oid], 150).json()["id"]
    assert _resolver(api, t["resp"], eid).status_code == 200
    assert _trabajos(S, oid) == []


def test_vuelto_sin_preparar_al_confirmar_se_marca_a_mano(api, S, tienda_imp):
    """Si el efectivo se confirma antes de que el cajero marque el vuelto,
    tampoco sale papel: el vuelto sigue en Caja para marcarlo a mano."""
    t = tienda_imp
    oid = _orden(S, t, 150, 200, 50)
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 200
    eid = _entregar(api, t["vendedor"], [oid], 200).json()["id"]
    assert _resolver(api, t["resp"], eid).status_code == 200
    assert _trabajos(S, oid) == []
    o = _leer(S, Orden, oid)
    assert o.estado_cobro == "cobrada" and o.vuelto_estado is None
    pendientes = api.get(URL_VUELTOS, headers=_auth(t["resp"])).json()["pendientes"]
    assert next(v for v in pendientes if v["id"] == oid)["preparar_a_mano"] is True
    assert api.post(f"{URL_VUELTOS}/{oid}/reintentar", headers=_auth(t["resp"])).status_code == 409
    r = api.put(f"{URL_VUELTOS}/{oid}/preparado-manual", headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    assert _trabajos(S, oid) == []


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
    eid = _entregar(api, t["vendedor"], [oid], 150).json()["id"]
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


def test_domicilio_ya_cobrado_sigue_el_flujo_normal(api, S, tienda_imp):
    t = tienda_imp
    oid = _orden(S, t, 150, 200, 50)
    eid = _entregar(api, t["vendedor"], [oid], 200).json()["id"]
    assert _resolver(api, t["resp"], eid).status_code == 200
    # El papel sale al confirmar, como siempre; LISTO no imprime otro.
    assert [x.motivo for x in _trabajos(S, oid)] == [None]
    assert _estado(api, t["cocinero"], oid, "listo").status_code == 200
    assert len(_trabajos(S, oid)) == 1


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


def test_efectivo_en_mano_marca_el_domicilio(api, S, tienda):
    t = tienda
    dom = _orden(S, t, 150, 200, 50)
    llevar = _orden(S, t, 60, 60, 0, domicilio=False)
    r = api.get("/api/caja/ordenes-por-entregar", headers=_auth(t["vendedor"]))
    assert r.status_code == 200, r.text
    por_id = {o["id"]: o for o in r.json()["ordenes"]}
    assert por_id[dom]["es_domicilio"] is True and por_id[llevar]["es_domicilio"] is False
