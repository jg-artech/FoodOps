"""Fase 2 del reporte de cierre: historial de cierres, revisión de gerencia
(migración 021) y exportación a Excel.

GET /api/caja/cierres: responsable, su tienda; gerente general y admin,
todas o la que elijan. PUT /api/caja/cierres/{id}/revision: solo gerente
general y admin. Excel del historial y de un cierre, con los mismos permisos
que su pantalla.
"""

import uuid
from datetime import timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.db.models import AuditLog, Empresa
from foodops.db.models_caja import CajaDiaria
from foodops.utils import timeutils
from tests.integration.test_entregas_efectivo import (
    HOY,
    RELOJ_HOY,
    _auth,
    _crear_tienda,
    _inventario_cierre,
)
from tests.integration.test_reporte_cierre import (
    ARQUEO_635,
    URL_CERRAR,
    _dia_con_movimientos,
)

URL = "/api/caja/cierres"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
RANGO = {"desde": str(HOY), "hasta": str(HOY)}


def _revision(caja_id):
    return f"{URL}/{caja_id}/revision"


@pytest.fixture(autouse=True)
def reloj(monkeypatch):
    monkeypatch.setattr(timeutils, "ahora_utc", lambda: RELOJ_HOY)


@pytest.fixture(scope="module")
def S(engine):
    return sessionmaker(bind=engine)


@pytest.fixture
def empresa(S):
    """Empresa propia por prueba: el historial de gerencia no ve cierres de
    otras pruebas."""
    s = S()
    e = Empresa(nombre="Historial cierres Test", nit=f"TEST-HC-{uuid.uuid4().hex[:6]}")
    s.add(e)
    s.commit()
    eid = e.id
    s.close()
    return eid


@pytest.fixture
def dos_tiendas(api, S, empresa):
    """Tienda A cerrada con arqueo que cuadra (Q635) y movimientos; tienda B
    cerrada con Q480 contados de Q500 (descuadre -20, fuera de margen)."""
    a = _crear_tienda(S, empresa)
    _dia_con_movimientos(api, S, a)
    r = api.post(URL_CERRAR, json={"arqueo": ARQUEO_635, "observacion": "Todo bien"}, headers=_auth(a["resp"]))
    assert r.status_code == 200, r.text
    b = _crear_tienda(S, empresa)
    _inventario_cierre(S, b, b["caja"])
    r = api.post(URL_CERRAR, json={"efectivo_contado": 480}, headers=_auth(b["resp"]))
    assert r.status_code == 200, r.text
    return a, b


# ─── Historial ───

def test_gerencia_ve_los_cierres_de_todas_las_tiendas(api, dos_tiendas):
    a, b = dos_tiendas
    r = api.get(URL, params=RANGO, headers=_auth(a["gerente_general"]))
    assert r.status_code == 200, r.text
    data = r.json()
    por_caja = {c["id"]: c for c in data["cierres"]}
    assert set(por_caja) == {a["caja"], b["caja"]}
    ca, cb = por_caja[a["caja"]], por_caja[b["caja"]]
    assert (ca["efectivo_esperado"], ca["efectivo_contado"], ca["descuadre"]) == (635.0, 635.0, 0.0)
    assert ca["con_arqueo"] is True and ca["fuera_de_margen"] is False
    assert ca["observacion_cierre"] == "Todo bien" and ca["cerrada_por_nombre"]
    assert (cb["descuadre"], cb["fuera_de_margen"], cb["con_arqueo"]) == (-20.0, True, False)
    assert ca["revisada"] is False and cb["revisada"] is False
    assert data["resumen"] == {"cierres": 2, "total_esperado": 1135.0, "total_contado": 1115.0,
                               "total_descuadre": -20.0, "fuera_de_margen": 1, "sin_revisar": 2}
    assert data["filtros"]["tienda"] == "Todas las tiendas"


def test_gerencia_filtra_por_tienda(api, dos_tiendas):
    a, b = dos_tiendas
    r = api.get(URL, params={**RANGO, "punto_id": b["punto"]}, headers=_auth(a["admin"]))
    assert r.status_code == 200, r.text
    assert [c["id"] for c in r.json()["cierres"]] == [b["caja"]]


def test_responsable_solo_ve_su_tienda(api, dos_tiendas):
    a, b = dos_tiendas
    r = api.get(URL, params=RANGO, headers=_auth(a["resp"]))
    assert r.status_code == 200, r.text
    assert [c["id"] for c in r.json()["cierres"]] == [a["caja"]]
    r = api.get(URL, params={**RANGO, "punto_id": b["punto"]}, headers=_auth(a["resp"]))
    assert r.status_code == 403


@pytest.mark.parametrize("rol", ["vendedor", "cocinero", "gerente_punto"])
def test_historial_sin_permiso(api, dos_tiendas, rol):
    a, _ = dos_tiendas
    assert api.get(URL, params=RANGO, headers=_auth(a[rol])).status_code == 403
    assert api.get(f"{URL}/excel", params=RANGO, headers=_auth(a[rol])).status_code == 403


def test_historial_por_defecto_ultimos_30_dias_y_sin_cajas_abiertas(api, S, empresa):
    t = _crear_tienda(S, empresa)  # caja de HOY abierta: no sale
    s = S()
    viejas = [
        CajaDiaria(punto_id=t["punto"], fecha=HOY - timedelta(days=d), fondo_inicial=100, estado="cerrada",
                   abierta_por=t["resp"]["user_id"], cerrada_por=t["resp"]["user_id"], efectivo_esperado=100,
                   efectivo_contado=100, descuadre=0)
        for d in (5, 30, 31)
    ]
    s.add_all(viejas)
    s.commit()
    ids = [c.id for c in viejas]
    s.close()
    r = api.get(URL, headers=_auth(t["resp"]))
    assert r.status_code == 200, r.text
    data = r.json()
    assert [c["id"] for c in data["cierres"]] == ids[:2]
    assert (data["filtros"]["desde"], data["filtros"]["hasta"]) == (str(HOY - timedelta(days=30)), str(HOY))


@pytest.mark.parametrize("params", [
    {"desde": "2026-04-15", "hasta": "2026-04-01"},
    {"desde": "2025-01-01", "hasta": "2026-04-15"},
    {"revision": "otra"},
])
def test_historial_filtros_invalidos_dan_422(api, S, empresa, params):
    t = _crear_tienda(S, empresa)
    assert api.get(URL, params=params, headers=_auth(t["resp"])).status_code == 422


# ─── Revisión de gerencia ───

def test_gerencia_revisa_un_cierre_y_queda_en_auditoria(api, S, dos_tiendas):
    a, b = dos_tiendas
    r = api.put(_revision(b["caja"]), json={"observacion": "  Faltante de Q20 descontado al responsable  "},
                headers=_auth(a["gerente_general"]))
    assert r.status_code == 200, r.text
    assert r.json()["observacion_gerente"] == "Faltante de Q20 descontado al responsable"
    assert r.json()["revisada_por_nombre"]

    data = api.get(URL, params=RANGO, headers=_auth(a["admin"])).json()
    cb = next(c for c in data["cierres"] if c["id"] == b["caja"])
    assert cb["revisada"] is True and cb["revisada_por_nombre"]
    assert data["resumen"]["sin_revisar"] == 1

    pend = api.get(URL, params={**RANGO, "revision": "pendientes"}, headers=_auth(a["admin"])).json()
    assert [c["id"] for c in pend["cierres"]] == [a["caja"]]
    rev = api.get(URL, params={**RANGO, "revision": "revisadas"}, headers=_auth(a["admin"])).json()
    assert [c["id"] for c in rev["cierres"]] == [b["caja"]]

    rep = api.get(f"{URL}/{b['caja']}/reporte", headers=_auth(b["resp"])).json()
    assert rep["caja"]["observacion_gerente"] == "Faltante de Q20 descontado al responsable"
    assert rep["caja"]["revisada_por_nombre"] and rep["caja"]["revisada_at"]

    # Se puede volver a guardar, sin observación.
    r = api.put(_revision(b["caja"]), json={}, headers=_auth(a["admin"]))
    assert r.status_code == 200 and r.json()["observacion_gerente"] is None

    s = S()
    logs = s.execute(select(AuditLog).where(
        AuditLog.accion == "CIERRE_REVISADO", AuditLog.entidad_id == str(b["caja"])
    ).order_by(AuditLog.id)).scalars().all()
    assert len(logs) == 2
    assert logs[0].detalle["antes"]["revisada_at"] is None
    assert logs[1].detalle["antes"]["observacion"] == "Faltante de Q20 descontado al responsable"
    assert logs[1].detalle["despues"] == {"observacion": None}
    s.close()


@pytest.mark.parametrize("rol", ["resp", "gerente_punto", "vendedor", "cocinero"])
def test_solo_gerencia_revisa(api, dos_tiendas, rol):
    a, _ = dos_tiendas
    assert api.put(_revision(a["caja"]), json={}, headers=_auth(a[rol])).status_code == 403


def test_revision_de_caja_abierta_da_409_y_de_otra_empresa_404(api, S, empresa):
    t = _crear_tienda(S, empresa)
    assert api.put(_revision(t["caja"]), json={}, headers=_auth(t["admin"])).status_code == 409
    s = S()
    otra = Empresa(nombre="Otra empresa HC", nit=f"TEST-HC2-{uuid.uuid4().hex[:6]}")
    s.add(otra)
    s.commit()
    otra_id = otra.id
    s.close()
    ajena = _crear_tienda(S, otra_id)
    assert api.put(_revision(ajena["caja"]), json={}, headers=_auth(t["gerente_general"])).status_code == 404


def test_revision_observacion_demasiado_larga_da_422(api, dos_tiendas):
    a, _ = dos_tiendas
    r = api.put(_revision(a["caja"]), json={"observacion": "x" * 1001}, headers=_auth(a["admin"]))
    assert r.status_code == 422


# ─── Excel ───

def _libro(r):
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == XLSX
    assert r.headers["content-disposition"].startswith("attachment; filename=")
    return load_workbook(BytesIO(r.content))


def _valores(ws):
    return [[c for c in fila] for fila in ws.iter_rows(values_only=True)]


def test_excel_del_reporte_de_un_cierre(api, dos_tiendas):
    a, _ = dos_tiendas
    wb = _libro(api.get(f"{URL}/{a['caja']}/reporte/excel", headers=_auth(a["resp"])))
    assert wb.sheetnames == ["Resumen", "Ventas efectivo", "Ventas por producto", "Ventas por método", "Gastos",
                             "Fondos repartidor", "Inventario", "Cancelaciones"]
    resumen = _valores(wb["Resumen"])
    planos = {f[0]: f[1] for f in resumen if f and f[0]}
    assert planos["Efectivo esperado"] == 635 and planos["Efectivo contado"] == 635
    assert planos["Observación del cierre"] == "Todo bien"
    assert ["Billete de Q200.00", 3, 600] in [list(f[:3]) for f in resumen]
    efectivo = _valores(wb["Ventas efectivo"])
    assert len([f for f in efectivo[1:] if f[0] and f[0] != "Total"]) == 2
    gastos = _valores(wb["Gastos"])
    assert gastos[1][0] == "Carbón" and gastos[1][4] == 20
    assert _valores(wb["Inventario"])[0] == [
        "Item", "Tipo", "Unidad", "Apertura", "Ingreso", "Salida", "Consumo", "Desperdicio", "Inv. teórico",
        "Cierre", "Diferencia"]


def test_excel_del_reporte_respeta_permisos(api, dos_tiendas):
    a, b = dos_tiendas
    assert api.get(f"{URL}/{b['caja']}/reporte/excel", headers=_auth(a["resp"])).status_code == 403
    assert api.get(f"{URL}/{a['caja']}/reporte/excel", headers=_auth(a["vendedor"])).status_code == 403
    _libro(api.get(f"{URL}/{b['caja']}/reporte/excel", headers=_auth(a["gerente_general"])))


def test_excel_del_historial(api, dos_tiendas):
    a, b = dos_tiendas
    wb = _libro(api.get(f"{URL}/excel", params=RANGO, headers=_auth(a["gerente_general"])))
    filas = _valores(wb["Cierres"])
    assert filas[0][0] == "Historial de cierres de caja"
    assert "Todas las tiendas" in filas[2][0]
    datos = [f for f in filas[5:] if f[0] and f[0] != "Total"]
    assert len(datos) == 2
    (total,) = [f for f in filas if f[0] == "Total"]
    assert (total[6], total[7], total[8]) == (1135, 1115, -20)

