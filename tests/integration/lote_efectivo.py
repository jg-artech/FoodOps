"""Ayudas de prueba para cobrar órdenes en efectivo por entrega en lote
(migración 019): el vendedor entrega sus órdenes y el cajero confirma.
Reemplazan a POST /api/ordenes/{id}/confirmar-cobro, que ahora da 409."""

from foodops.core.auth import create_access_token


def auth(usuario: dict) -> dict:
    return {"Authorization": f"Bearer {create_access_token(data=usuario)}"}


def abrir_caja(api, cajero: dict, fondo=0):
    """Abre la caja de hoy de la tienda del cajero (si ya está abierta, sigue)."""
    r = api.post("/api/caja/abrir", json={"fondo_inicial": fondo}, headers=auth(cajero))
    assert r.status_code == 200 or "Ya existe" in r.text, r.text
    return r


def por_entregar(api, vendedor: dict) -> list:
    r = api.get("/api/caja/ordenes-por-entregar", headers=auth(vendedor))
    assert r.status_code == 200, r.text
    return r.json()["ordenes"]


def entregar(api, vendedor: dict, orden_ids, monto=None):
    """POST de la entrega. Sin monto, declara la suma de recibido."""
    if monto is None:
        recibidos = {o["id"]: o["recibido"] for o in por_entregar(api, vendedor)}
        monto = round(sum(recibidos[i] for i in orden_ids), 2)
    return api.post(
        "/api/caja/entregas-efectivo",
        json={"orden_ids": list(orden_ids), "monto_declarado": monto},
        headers=auth(vendedor),
    )


def resolver(api, cajero: dict, entrega_id: int, accion="confirmar", **extra):
    return api.put(
        f"/api/caja/entregas-efectivo/{entrega_id}/confirmar",
        json={"accion": accion, **extra},
        headers=auth(cajero),
    )


def cobrar_por_lote(api, vendedor: dict, cajero: dict, orden_ids) -> dict:
    """Entrega y confirma; devuelve la entrega confirmada."""
    r = entregar(api, vendedor, orden_ids)
    assert r.status_code == 200, r.text
    r = resolver(api, cajero, r.json()["id"])
    assert r.status_code == 200, r.text
    return r.json()
