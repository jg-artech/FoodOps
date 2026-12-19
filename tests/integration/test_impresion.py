"""Impresión por agente de tienda + apertura de cajón (docs/DISENO_IMPRESION.md).

Todo corre contra la BD de prueba y nunca habla con una impresora: el
"agente" aquí son llamadas HTTP con su token a los endpoints del backend.
El agente real (tools/agente_impresion) se prueba aparte con un transporte
mock (tests/unit/test_agente_impresion.py).

Cada grupo de pruebas usa su propia tienda para que la cola de trabajos de
una no interfiera con otra (el agente se lleva TODOS los pendientes de su
tienda en cada poll).
"""

import hashlib
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from foodops.core.auth import create_access_token, hash_password
from tests.integration import lote_efectivo as lote
from foodops.db.models import (
    AuditLog,
    Empresa,
    MetodoPago,
    Orden,
    OrdenEstado,
    OrdenItem,
    PuntoVenta,
    TokenAgente,
    TrabajoImpresion,
    Usuario,
    UserRol,
)

ROLES_TODOS = [r.value for r in UserRol]
ROLES_TICKET = {"tomador_orden", "resp_tienda", "gerente_punto", "gerente_general", "admin"}
ROLES_CAJON = {"resp_tienda", "gerente_punto", "gerente_general", "admin"}
ROLES_TOKEN = {"gerente_general", "admin"}
# Roles que en la BD pueden existir sin tienda; aquí todos llevan tienda
# salvo gerente_central, para ejercitar también ese caso.
ROLES_SIN_TIENDA = {"gerente_central"}


def _auth(usuario: dict) -> dict:
    return {"Authorization": f"Bearer {create_access_token(data=usuario)}"}


def _agente(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def ctx(engine):
    Session = sessionmaker(bind=engine)
    s = Session()

    empresa = Empresa(nombre="Impresion Test", nit=f"TEST-IMP-{uuid.uuid4().hex[:6]}")
    s.add(empresa)
    s.flush()

    def tienda(nombre, impresora=True, cajon=True):
        p = PuntoVenta(
            empresa_id=empresa.id,
            nombre=nombre,
            impresora_activa=impresora,
            cajon_activo=cajon,
        )
        s.add(p)
        s.flush()
        return p

    tiendas = {
        "matriz": tienda("IMP Matriz"),           # matriz de roles
        "token": tienda("IMP Token"),             # matriz de regenerar token
        "agente": tienda("IMP Agente"),           # flujo del agente
        "agente2": tienda("IMP Agente 2"),        # otra tienda con agente
        "sin_cajon": tienda("IMP Sin cajon", cajon=False),
        "sin_impresora": tienda("IMP Sin impresora", impresora=False, cajon=False),
    }

    def usuario(rol: str, punto):
        u = Usuario(
            empresa_id=empresa.id,
            punto_id=None if rol in ROLES_SIN_TIENDA else punto.id,
            username=f"imp_{rol}_{punto.id}_{uuid.uuid4().hex[:4]}",
            email=f"imp_{rol}_{uuid.uuid4().hex[:8]}@test.gt",
            password_hash=hash_password("secreta123"),
            rol=UserRol(rol),
        )
        s.add(u)
        s.flush()
        return {
            "user_id": u.id,
            "username": u.username,
            "punto_id": u.punto_id,
            "rol": u.rol.value,
            "empresa_id": u.empresa_id,
        }

    out = {"tiendas": {k: v.id for k, v in tiendas.items()}, "empresa_id": empresa.id}
    out["roles"] = {rol: usuario(rol, tiendas["matriz"]) for rol in ROLES_TODOS}
    for clave in ("agente", "agente2", "sin_cajon", "sin_impresora"):
        out[f"resp_{clave}"] = usuario("resp_tienda", tiendas[clave])
    out["tomador_agente"] = usuario("tomador_orden", tiendas["agente"])
    out["tomador_sin_cajon"] = usuario("tomador_orden", tiendas["sin_cajon"])
    out["tomador_sin_impresora"] = usuario("tomador_orden", tiendas["sin_impresora"])
    out["admin"] = out["roles"]["admin"]
    s.commit()
    s.close()
    yield out


@pytest.fixture
def S(engine):
    Session = sessionmaker(bind=engine)
    s = Session()
    yield s
    s.close()


def _insertar_orden(engine, punto_id, *, metodo_pago=MetodoPago.EFECTIVO,
                    estado_cobro="pendiente_recibir", total=100.0, tomada_por=None,
                    dinero_recibido=None, vuelto=0) -> int:
    Session = sessionmaker(bind=engine)
    s = Session()
    o = Orden(
        punto_id=punto_id,
        numero_orden=f"TEST-{uuid.uuid4().hex[:12]}",
        metodo_pago=metodo_pago,
        total=total,
        dinero_recibido=total if dinero_recibido is None else dinero_recibido,
        vuelto=vuelto,
        estado=OrdenEstado.PENDIENTE,
        estado_cobro=estado_cobro,
        tomada_por=tomada_por,
    )
    s.add(o)
    s.flush()
    s.add(OrdenItem(orden_id=o.id, producto="1/4 Pollo", cantidad=1,
                    precio_unitario=total, subtotal=total))
    s.commit()
    orden_id = o.id
    s.close()
    return orden_id


def _insertar_trabajo(engine, punto_id, solicitado_por, *, tipo="ticket", estado="pendiente",
                      orden_id=None, tomado_at=None, created_at=None) -> int:
    Session = sessionmaker(bind=engine)
    s = Session()
    t = TrabajoImpresion(
        punto_id=punto_id, tipo=tipo, payload={}, estado=estado,
        solicitado_por=solicitado_por, orden_id=orden_id, tomado_at=tomado_at,
        motivo="prueba manual" if tipo == "abrir_cajon" else None,
        created_at=created_at or datetime.utcnow(),
    )
    s.add(t)
    s.commit()
    tid = t.id
    s.close()
    return tid


def _regenerar_token(api, ctx, tienda: str) -> str:
    r = api.post(
        f"/api/puntos-venta/{ctx['tiendas'][tienda]}/regenerar-token-agente",
        headers=_auth(ctx["admin"]),
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _orden_de_vendedor(engine, ctx, clave, **kw) -> int:
    """Orden en efectivo pendiente de recibir, tomada por el vendedor de la
    tienda `clave` (agente, sin_cajon o sin_impresora)."""
    return _insertar_orden(engine, ctx["tiendas"][clave], tomada_por=ctx[f"tomador_{clave}"]["user_id"], **kw)


def _cobrar(api, ctx, clave, orden_ids) -> dict:
    """Cobra por lote (migración 019): el vendedor entrega y el responsable
    confirma. Abre la caja de la tienda si hace falta."""
    lote.abrir_caja(api, ctx[f"resp_{clave}"])
    return lote.cobrar_por_lote(api, ctx[f"tomador_{clave}"], ctx[f"resp_{clave}"], orden_ids)


def _cajones_de_entrega(S, entrega_id):
    return S.execute(
        select(TrabajoImpresion).where(
            TrabajoImpresion.entrega_id == entrega_id, TrabajoImpresion.tipo == "abrir_cajon"
        )
    ).scalars().all()


def _cajones_de_orden(S, orden_id):
    return S.execute(
        select(TrabajoImpresion).where(
            TrabajoImpresion.orden_id == orden_id, TrabajoImpresion.tipo == "abrir_cajon"
        )
    ).scalars().all()


def _trabajos_de_ordenes(S, orden_ids):
    S.expire_all()
    return S.execute(
        select(TrabajoImpresion).where(TrabajoImpresion.orden_id.in_(orden_ids)).order_by(TrabajoImpresion.id)
    ).scalars().all()


@pytest.fixture(scope="module")
def token_agente(api, ctx):
    return _regenerar_token(api, ctx, "agente")


def _vaciar_cola(api, token):
    """Deja la cola de la tienda del agente sin pendientes (los marca ok)."""
    for t in api.get("/api/impresion/agente/pendientes", headers=_agente(token)).json():
        api.post(f"/api/impresion/agente/trabajos/{t['id']}/resultado",
                 json={"estado": "ok"}, headers=_agente(token))


# ---------------------------------------------------------------------------
# Matriz de roles contra cada endpoint nuevo
# ---------------------------------------------------------------------------


def _esperado(rol, permitidos, ok):
    return ok if rol in permitidos else 403


@pytest.mark.parametrize("rol", ROLES_TODOS)
def test_matriz_ticket(api, ctx, engine, rol):
    orden_id = _insertar_orden(engine, ctx["tiendas"]["matriz"], estado_cobro="cobrada")
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["roles"][rol]))
    assert r.status_code == _esperado(rol, ROLES_TICKET, 201), r.text


@pytest.mark.parametrize("rol", ROLES_TODOS)
def test_matriz_abrir_cajon(api, ctx, rol):
    r = api.post("/api/impresion/abrir-cajon", json={"motivo": "faltó cambio"},
                 headers=_auth(ctx["roles"][rol]))
    assert r.status_code == _esperado(rol, ROLES_CAJON, 201), r.text


@pytest.mark.parametrize("rol", ROLES_TODOS)
def test_matriz_listar_trabajos(api, ctx, rol):
    r = api.get("/api/impresion/trabajos", headers=_auth(ctx["roles"][rol]))
    assert r.status_code == _esperado(rol, ROLES_TICKET, 200), r.text


@pytest.mark.parametrize("rol", ROLES_TODOS)
def test_matriz_reintentar(api, ctx, engine, rol):
    """Trabajo TICKET en error creado por resp_tienda: lo reintenta la
    gerencia de la tienda; el tomador_orden no (no es suyo)."""
    tid = _insertar_trabajo(engine, ctx["tiendas"]["matriz"],
                            ctx["roles"]["resp_tienda"]["user_id"], estado="error")
    r = api.post(f"/api/impresion/trabajos/{tid}/reintentar", headers=_auth(ctx["roles"][rol]))
    assert r.status_code == _esperado(rol, ROLES_CAJON, 200), r.text


@pytest.mark.parametrize("rol", ROLES_TODOS)
def test_matriz_estado_agente(api, ctx, rol):
    r = api.get("/api/impresion/agente/estado", headers=_auth(ctx["roles"][rol]))
    assert r.status_code == _esperado(rol, ROLES_CAJON, 200), r.text


@pytest.mark.parametrize("rol", ROLES_TODOS)
def test_matriz_regenerar_token(api, ctx, rol):
    r = api.post(f"/api/puntos-venta/{ctx['tiendas']['token']}/regenerar-token-agente",
                 headers=_auth(ctx["roles"][rol]))
    assert r.status_code == _esperado(rol, ROLES_TOKEN, 200), r.text


@pytest.mark.parametrize("rol", ROLES_TODOS)
@pytest.mark.parametrize("metodo,ruta", [
    ("get", "/api/impresion/agente/pendientes"),
    ("post", "/api/impresion/agente/trabajos/1/resultado"),
])
def test_matriz_endpoints_agente_rechazan_jwt_de_usuario(api, ctx, rol, metodo, ruta):
    """Ningún rol de usuario entra a los endpoints del agente: su JWT no es
    un token de agente."""
    kwargs = {"headers": _auth(ctx["roles"][rol])}
    if metodo == "post":
        kwargs["json"] = {"estado": "ok"}
    r = getattr(api, metodo)(ruta, **kwargs)
    assert r.status_code == 401, r.text


# ---------------------------------------------------------------------------
# Abrir cajón manual
# ---------------------------------------------------------------------------


def test_tomador_abrir_cajon_403_y_audit_log(api, ctx, S):
    tomador = ctx["roles"]["tomador_orden"]
    r = api.post("/api/impresion/abrir-cajon", json={"motivo": "quiero abrir"},
                 headers=_auth(tomador))
    assert r.status_code == 403
    logs = S.execute(
        select(AuditLog).where(
            AuditLog.accion == "INTENTO_ABRIR_CAJON_DENEGADO",
            AuditLog.usuario_id == tomador["user_id"],
        )
    ).scalars().all()
    assert len(logs) >= 1
    assert logs[-1].punto_id == ctx["tiendas"]["matriz"]
    # Y no se encoló nada a nombre del tomador.
    assert not S.execute(
        select(TrabajoImpresion).where(TrabajoImpresion.solicitado_por == tomador["user_id"],
                                       TrabajoImpresion.tipo == "abrir_cajon")
    ).first()


def test_tomador_con_motivo_corto_igual_recibe_403(api, ctx):
    r = api.post("/api/impresion/abrir-cajon", json={"motivo": "x"},
                 headers=_auth(ctx["roles"]["tomador_orden"]))
    assert r.status_code == 403


def test_abrir_cajon_motivo_menor_a_5_caracteres(api, ctx):
    r = api.post("/api/impresion/abrir-cajon", json={"motivo": "  abc  "},
                 headers=_auth(ctx["roles"]["resp_tienda"]))
    assert r.status_code == 422


def test_abrir_cajon_manual_registra_audit_y_motivo(api, ctx, S):
    r = api.post("/api/impresion/abrir-cajon", json={"motivo": "cambio de billete"},
                 headers=_auth(ctx["roles"]["gerente_punto"]))
    assert r.status_code == 201
    body = r.json()
    assert body["tipo"] == "abrir_cajon" and body["estado"] == "pendiente"
    assert body["motivo"] == "cambio de billete" and body["orden_id"] is None
    log = S.execute(
        select(AuditLog).where(AuditLog.accion == "ABRIR_CAJON_MANUAL",
                               AuditLog.entidad_id == str(body["id"]))
    ).scalar_one()
    assert log.usuario_id == ctx["roles"]["gerente_punto"]["user_id"]


def test_abrir_cajon_tienda_con_cajon_inactivo_409(api, ctx):
    r = api.post("/api/impresion/abrir-cajon", json={"motivo": "cambio de billete"},
                 headers=_auth(ctx["resp_sin_cajon"]))
    assert r.status_code == 409


def test_resp_tienda_no_abre_cajon_de_otra_tienda(api, ctx):
    r = api.post("/api/impresion/abrir-cajon",
                 json={"motivo": "cambio de billete", "punto_id": ctx["tiendas"]["agente"]},
                 headers=_auth(ctx["roles"]["resp_tienda"]))
    assert r.status_code == 403


def test_gerente_punto_sigue_sin_poder_abrir_caja_financiera(api, ctx):
    """El permiso de cajón no amplía _ROLES_TIENDA (decisión 1 de §11)."""
    r = api.post("/api/caja/abrir", json={"fondo_inicial": 100},
                 headers=_auth(ctx["roles"]["gerente_punto"]))
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# Token del agente
# ---------------------------------------------------------------------------


def test_agente_sin_token_401(api):
    assert api.get("/api/impresion/agente/pendientes").status_code == 401


def test_agente_token_invalido_401(api):
    r = api.get("/api/impresion/agente/pendientes", headers=_agente("no-es-un-token"))
    assert r.status_code == 401


def test_regenerar_token_revoca_el_viejo_y_el_nuevo_funciona(api, ctx, S):
    viejo = _regenerar_token(api, ctx, "agente2")
    assert api.get("/api/impresion/agente/pendientes", headers=_agente(viejo)).status_code == 200

    r = api.post(f"/api/puntos-venta/{ctx['tiendas']['agente2']}/regenerar-token-agente",
                 headers=_auth(ctx["admin"]))
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-store"
    nuevo = r.json()["token"]
    assert nuevo != viejo

    # Revocado -> 401; nuevo -> 200.
    assert api.get("/api/impresion/agente/pendientes", headers=_agente(viejo)).status_code == 401
    assert api.get("/api/impresion/agente/pendientes", headers=_agente(nuevo)).status_code == 200

    tokens = S.execute(
        select(TokenAgente).where(TokenAgente.punto_id == ctx["tiendas"]["agente2"])
        .order_by(TokenAgente.id)
    ).scalars().all()
    assert [t.activo for t in tokens] == [False, True]
    assert tokens[0].revocado_at is not None
    # En la BD solo queda el sha256, nunca el token en claro.
    assert tokens[1].token_hash == hashlib.sha256(nuevo.encode()).hexdigest()
    assert all(t.token_hash not in (viejo, nuevo) for t in tokens)
    # Y tampoco en el audit_log.
    for log in S.execute(
        select(AuditLog).where(AuditLog.accion == "REGENERAR_TOKEN_AGENTE",
                               AuditLog.punto_id == ctx["tiendas"]["agente2"])
    ).scalars():
        assert viejo not in str(log.detalle) and nuevo not in str(log.detalle)


def test_token_de_una_tienda_no_ve_trabajos_de_otra(api, ctx, engine, token_agente):
    otro = _regenerar_token(api, ctx, "agente2")
    tid = _insertar_trabajo(engine, ctx["tiendas"]["agente"], ctx["resp_agente"]["user_id"])
    ids = [t["id"] for t in api.get("/api/impresion/agente/pendientes",
                                    headers=_agente(otro)).json()]
    assert tid not in ids
    # Tampoco puede reportar su resultado: 404.
    r = api.post(f"/api/impresion/agente/trabajos/{tid}/resultado",
                 json={"estado": "ok"}, headers=_agente(otro))
    assert r.status_code == 404
    _vaciar_cola(api, token_agente)


def test_heartbeat_estado_agente(api, ctx, S, token_agente):
    api.get("/api/impresion/agente/pendientes", headers=_agente(token_agente))
    r = api.get("/api/impresion/agente/estado", headers=_auth(ctx["resp_agente"]))
    assert r.status_code == 200
    assert r.json()["conectado"] is True and r.json()["tiene_token"] is True

    tok = S.execute(select(TokenAgente).where(
        TokenAgente.punto_id == ctx["tiendas"]["agente"], TokenAgente.activo.is_(True))
    ).scalar_one()
    tok.ultima_conexion_at = datetime.utcnow() - timedelta(seconds=31)
    S.commit()
    assert api.get("/api/impresion/agente/estado",
                   headers=_auth(ctx["resp_agente"])).json()["conectado"] is False


# ---------------------------------------------------------------------------
# Disparador al confirmar una entrega por lote (migración 019)
# ---------------------------------------------------------------------------


def test_confirmar_entrega_crea_un_abrir_cajon(api, ctx, engine, S):
    ordenes = [_orden_de_vendedor(engine, ctx, "agente") for _ in range(2)]
    entrega = _cobrar(api, ctx, "agente", ordenes)
    cajones = _cajones_de_entrega(S, entrega["id"])
    assert len(cajones) == 1  # uno por entrega, no uno por orden
    c = cajones[0]
    assert c.estado == "pendiente" and c.motivo == "entrega_efectivo" and c.orden_id is None
    assert c.solicitado_por == ctx["resp_agente"]["user_id"]
    assert all(_cajones_de_orden(S, o) == [] for o in ordenes)
    assert S.execute(select(AuditLog).where(
        AuditLog.accion == "ABRIR_CAJON_AUTOMATICO", AuditLog.entidad_id == str(c.id))
    ).scalar_one()


def test_entrega_resuelta_dos_veces_409_y_un_solo_abrir_cajon(api, ctx, engine, S):
    entrega = _cobrar(api, ctx, "agente", [_orden_de_vendedor(engine, ctx, "agente")])
    r2 = lote.resolver(api, ctx["resp_agente"], entrega["id"])
    assert r2.status_code == 409
    assert len(_cajones_de_entrega(S, entrega["id"])) == 1


def test_confirmar_entrega_con_cajon_inactivo_no_crea_abrir_cajon(api, ctx, engine, S):
    orden_id = _orden_de_vendedor(engine, ctx, "sin_cajon")
    entrega = _cobrar(api, ctx, "sin_cajon", [orden_id])
    assert entrega["ordenes"][0]["estado_cobro"] == "cobrada"
    assert _cajones_de_entrega(S, entrega["id"]) == []


def test_confirmar_entrega_no_depende_de_la_impresion(api, ctx, engine, S, monkeypatch):
    """§8: si encolar el ABRIR_CAJON, el ticket detallado o el ticket de
    vuelto revienta, la entrega se confirma igual, las órdenes quedan
    cobradas y el vuelto queda pendiente de preparar."""
    import foodops.api.router_entregas_efectivo as entregas
    import foodops.domain.impresion as impresion

    def explota(*a, **k):
        raise RuntimeError("fallo simulado al encolar")

    monkeypatch.setattr(impresion, "registrar_auditoria", explota)
    monkeypatch.setattr(entregas, "encolar_ticket_vuelto", explota)
    monkeypatch.setattr(entregas, "encolar_ticket_orden", explota)
    orden_id = _orden_de_vendedor(engine, ctx, "agente", total=85, dinero_recibido=100, vuelto=15)
    sin_vuelto = _orden_de_vendedor(engine, ctx, "agente", total=40)
    entrega = _cobrar(api, ctx, "agente", [orden_id, sin_vuelto])
    assert entrega["estado"] == "confirmada"
    S.expire_all()
    orden = S.get(Orden, orden_id)
    assert orden.estado_cobro == "cobrada"
    assert S.get(Orden, sin_vuelto).estado_cobro == "cobrada"
    assert orden.vuelto_monto == 15 and orden.vuelto_estado is None
    assert _cajones_de_entrega(S, entrega["id"]) == []
    # Ningún trabajo de las órdenes: ni ticket detallado ni ticket de vuelto.
    assert _trabajos_de_ordenes(S, [orden_id, sin_vuelto]) == []
    # El audit propio de la confirmación sí quedó.
    assert S.execute(select(AuditLog).where(
        AuditLog.accion == "CONFIRMAR_ENTREGA_EFECTIVO", AuditLog.entidad_id == str(entrega["id"]))
    ).scalar_one()


# ---------------------------------------------------------------------------
# Ticket detallado por orden al confirmar la entrega de efectivo
# ---------------------------------------------------------------------------


def test_confirmar_lote_encola_un_solo_ticket_por_orden(api, ctx, engine, S):
    """Un papel por orden (pedido de Centro, 2026-12-13): con vuelto, el
    ticket_vuelto lleva el detalle de la orden y el vuelto; sin vuelto, el
    ticket detallado."""
    con_vuelto = _orden_de_vendedor(engine, ctx, "agente", total=85, dinero_recibido=100, vuelto=15)
    sin_vuelto = _orden_de_vendedor(engine, ctx, "agente", total=60)
    entrega = _cobrar(api, ctx, "agente", [con_vuelto, sin_vuelto])

    trabajos = _trabajos_de_ordenes(S, [con_vuelto, sin_vuelto])
    assert sorted((t.orden_id, t.tipo) for t in trabajos) == sorted(
        [(con_vuelto, "ticket_vuelto"), (sin_vuelto, "ticket")])
    por_orden = {t.orden_id: t for t in trabajos}
    assert all(t.estado == "pendiente" and t.solicitado_por == ctx["resp_agente"]["user_id"]
               for t in trabajos)

    # El ticket ya lleva el cobro confirmado; el de vuelto, también su bloque.
    payload = por_orden[con_vuelto].payload
    o = payload["orden"]
    assert o["estado_cobro"] == "cobrada"
    assert o["monto_recibido"] == 100 and o["vuelto_entregado"] == 15 and o["vuelto_monto"] == 15
    assert o["items"] and "datos_factura" not in o
    assert payload["vuelto"]["vuelto"] == 15 and payload["vuelto"]["reimpresion"] is False
    payload = por_orden[sin_vuelto].payload
    assert "vuelto" not in payload
    o = payload["orden"]
    assert o["estado_cobro"] == "cobrada" and o["monto_recibido"] == 60 and o["vuelto_entregado"] == 0

    log = S.execute(select(AuditLog).where(
        AuditLog.accion == "CONFIRMAR_ENTREGA_EFECTIVO", AuditLog.entidad_id == str(entrega["id"]))
    ).scalar_one()
    assert log.detalle["tickets_orden"] == [por_orden[sin_vuelto].id]
    assert log.detalle["tickets_vuelto"] == [por_orden[con_vuelto].id]
    assert {d["id"]: (d["ticket_orden_id"], d["ticket_vuelto_id"]) for d in log.detalle["ordenes"]} == {
        con_vuelto: (None, por_orden[con_vuelto].id),
        sin_vuelto: (por_orden[sin_vuelto].id, None),
    }


def test_confirmar_lote_sin_impresora_no_encola_nada(api, ctx, engine, S):
    ordenes = [
        _orden_de_vendedor(engine, ctx, "sin_impresora", total=85, dinero_recibido=100, vuelto=15),
        _orden_de_vendedor(engine, ctx, "sin_impresora", total=60),
    ]
    entrega = _cobrar(api, ctx, "sin_impresora", ordenes)
    assert entrega["estado"] == "confirmada"
    assert _trabajos_de_ordenes(S, ordenes) == []
    assert S.execute(select(TrabajoImpresion).where(TrabajoImpresion.entrega_id == entrega["id"])).first() is None
    log = S.execute(select(AuditLog).where(
        AuditLog.accion == "CONFIRMAR_ENTREGA_EFECTIVO", AuditLog.entidad_id == str(entrega["id"]))
    ).scalar_one()
    assert log.detalle["tickets_orden"] == []


def test_registrar_entrega_sin_confirmar_no_encola_nada(api, ctx, engine, S):
    lote.abrir_caja(api, ctx["resp_agente"])
    ordenes = [
        _orden_de_vendedor(engine, ctx, "agente", total=85, dinero_recibido=100, vuelto=15),
        _orden_de_vendedor(engine, ctx, "agente", total=60),
    ]
    r = lote.entregar(api, ctx["tomador_agente"], ordenes)
    assert r.status_code == 200, r.text
    assert _trabajos_de_ordenes(S, ordenes) == []
    assert S.execute(select(TrabajoImpresion).where(TrabajoImpresion.entrega_id == r.json()["id"])).first() is None
    # Se libera para no dejar la entrega pendiente a las pruebas que siguen.
    assert lote.resolver(api, ctx["resp_agente"], r.json()["id"], accion="rechazar",
                         observacion="prueba sin confirmar").status_code == 200


def test_fallo_del_ticket_de_una_orden_no_revierte_la_confirmacion(api, ctx, engine, S, monkeypatch):
    import foodops.api.router_entregas_efectivo as entregas

    falla = _orden_de_vendedor(engine, ctx, "agente", total=85, dinero_recibido=100, vuelto=15)
    sale = _orden_de_vendedor(engine, ctx, "agente", total=60)
    original = entregas.encolar_ticket_orden

    def falla_una(session, orden, *a, **k):
        if orden.id == falla:
            raise RuntimeError("fallo simulado al encolar el ticket")
        return original(session, orden, *a, **k)

    monkeypatch.setattr(entregas, "encolar_ticket_orden", falla_una)
    entrega = _cobrar(api, ctx, "agente", [falla, sale])
    assert entrega["estado"] == "confirmada"
    S.expire_all()
    assert S.get(Orden, falla).estado_cobro == "cobrada"
    assert S.get(Orden, sale).estado_cobro == "cobrada"
    trabajos = _trabajos_de_ordenes(S, [falla, sale])
    assert [t.orden_id for t in trabajos if t.tipo == "ticket"] == [sale]
    # El vuelto de la orden que falló no se ve afectado.
    assert [t.orden_id for t in trabajos if t.tipo == "ticket_vuelto"] == [falla]
    assert len(_cajones_de_entrega(S, entrega["id"])) == 1
    # Queda con reimpresión disponible.
    r = api.post("/api/impresion/ticket", json={"orden_id": falla}, headers=_auth(ctx["resp_agente"]))
    assert r.status_code == 201


def test_ticket_detallado_es_igual_al_de_la_reimpresion(api, ctx, engine, S):
    sin_vuelto = _orden_de_vendedor(engine, ctx, "agente", total=60)
    con_vuelto = _orden_de_vendedor(engine, ctx, "agente", total=85, dinero_recibido=100, vuelto=15)
    _cobrar(api, ctx, "agente", [sin_vuelto, con_vuelto])
    for orden_id in (sin_vuelto, con_vuelto):
        r = api.post("/api/impresion/ticket", json={"orden_id": orden_id}, headers=_auth(ctx["resp_agente"]))
        assert r.status_code == 201
    trabajos = _trabajos_de_ordenes(S, [sin_vuelto, con_vuelto])
    tickets = [t for t in trabajos if t.orden_id == sin_vuelto]
    assert [t.tipo for t in tickets] == ["ticket", "ticket"]
    assert tickets[0].payload == tickets[1].payload
    # Con vuelto, la parte "orden" del ticket único es la de la reimpresión.
    vuelto, reimpreso = [t for t in trabajos if t.orden_id == con_vuelto]
    assert (vuelto.tipo, reimpreso.tipo) == ("ticket_vuelto", "ticket")
    assert vuelto.payload["orden"] == reimpreso.payload["orden"]


# ---------------------------------------------------------------------------
# Ticket
# ---------------------------------------------------------------------------


def test_reimprimir_no_crea_abrir_cajon(api, ctx, engine, S):
    orden_id = _orden_de_vendedor(engine, ctx, "agente")
    entrega = _cobrar(api, ctx, "agente", [orden_id])
    for _ in range(3):
        r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                     headers=_auth(ctx["resp_agente"]))
        assert r.status_code == 201 and r.json()["tipo"] == "ticket"
    tickets = S.execute(select(TrabajoImpresion).where(
        TrabajoImpresion.orden_id == orden_id, TrabajoImpresion.tipo == "ticket")
    ).scalars().all()
    # 4 = el ticket detallado que encola la confirmación de la entrega + las 3 reimpresiones.
    assert len(tickets) == 4
    # Sigue habiendo exactamente el ABRIR_CAJON de la confirmación.
    assert len(_cajones_de_entrega(S, entrega["id"])) == 1
    assert _cajones_de_orden(S, orden_id) == []


def test_ticket_de_orden_con_tarjeta_nunca_crea_abrir_cajon(api, ctx, engine, S):
    orden_id = _insertar_orden(engine, ctx["tiendas"]["agente"],
                               metodo_pago=MetodoPago.TARJETA, estado_cobro="cobrada")
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["tomador_agente"]))
    assert r.status_code == 201
    assert _cajones_de_orden(S, orden_id) == []


def test_ticket_payload_es_json_no_html(api, ctx, engine, S):
    orden_id = _insertar_orden(engine, ctx["tiendas"]["agente"], estado_cobro="cobrada")
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["resp_agente"]))
    t = S.get(TrabajoImpresion, r.json()["id"])
    assert t.payload["version"] == 1
    assert t.payload["orden"]["id"] == orden_id
    assert t.payload["orden"]["items"][0]["producto"] == "1/4 Pollo"
    assert t.payload["orden"]["punto_nombre"] == "IMP Agente"
    assert "<" not in str(t.payload)


def test_ticket_tienda_sin_impresora_409(api, ctx, engine):
    orden_id = _insertar_orden(engine, ctx["tiendas"]["sin_impresora"], estado_cobro="cobrada")
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["resp_sin_impresora"]))
    assert r.status_code == 409


def test_ticket_de_orden_de_otra_tienda_403(api, ctx, engine):
    orden_id = _insertar_orden(engine, ctx["tiendas"]["agente"], estado_cobro="cobrada")
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["roles"]["tomador_orden"]))
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# Regla de venta (§8) y flujo del agente
# ---------------------------------------------------------------------------


def test_agente_apagado_venta_guardada_y_trabajos_pendientes(api, ctx, S, token_agente):
    """Sin que el agente haga poll: la orden se crea, se entrega, se confirma
    y se encola todo en PENDIENTE; nada se bloquea."""
    _vaciar_cola(api, token_agente)
    lote.abrir_caja(api, ctx["resp_agente"])
    r = api.post(
        "/api/ordenes/",
        # cliente_nombre explícito: desde la fase 1 de facturación es obligatorio al cobrar (422 sin él).
        json={"cliente_nombre": "Cliente prueba",
              "metodo_pago": "efectivo", "dinero_recibido": 100, "vuelto": 15,
              "items": [{"producto": "1/4 Pollo", "cantidad": 1, "precio_unitario": 85}]},
        headers=_auth(ctx["tomador_agente"]),
    )
    assert r.status_code == 200, r.text
    orden_id = r.json()["id"]

    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["tomador_agente"]))
    assert r.status_code == 201  # el ticket de venta sale desde que se crea la orden
    ticket_creacion = r.json()["id"]
    entrega = lote.cobrar_por_lote(api, ctx["tomador_agente"], ctx["resp_agente"], [orden_id])

    S.expire_all()
    assert S.get(Orden, orden_id).estado_cobro == "cobrada"
    trabajos = S.execute(select(TrabajoImpresion).where(
        (TrabajoImpresion.orden_id == orden_id) | (TrabajoImpresion.entrega_id == entrega["id"]))
    ).scalars().all()
    # El ticket de venta, que pidió el vendedor al crear la orden; el único
    # ticket de la confirmación de la entrega (con vuelto: ticket_vuelto con
    # el detalle), a nombre del cajero, y el cajón de la entrega.
    assert sorted(t.tipo for t in trabajos) == ["abrir_cajon", "ticket", "ticket_vuelto"]
    (ticket,) = [t for t in trabajos if t.tipo == "ticket"]
    assert ticket.id == ticket_creacion
    assert ticket.solicitado_por == ctx["tomador_agente"]["user_id"]
    (ticket_confirmacion,) = [t for t in trabajos if t.tipo == "ticket_vuelto"]
    assert ticket_confirmacion.solicitado_por == ctx["resp_agente"]["user_id"]
    assert ticket_confirmacion.payload["orden"]["id"] == orden_id
    assert all(t.estado == "pendiente" and t.tomado_at is None for t in trabajos)

    # Cuando el agente vuelve, los recoge.
    ids = {t["id"] for t in api.get("/api/impresion/agente/pendientes",
                                    headers=_agente(token_agente)).json()}
    assert {t.id for t in trabajos} <= ids
    _vaciar_cola(api, token_agente)


@pytest.mark.parametrize("res_ticket,res_cajon", [("error", "ok"), ("ok", "error")])
def test_cada_trabajo_reporta_su_propio_estado(api, ctx, engine, S, token_agente,
                                              res_ticket, res_cajon):
    _vaciar_cola(api, token_agente)
    orden_id = _orden_de_vendedor(engine, ctx, "agente")
    entrega = _cobrar(api, ctx, "agente", [orden_id])
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["resp_agente"]))
    # La misma orden tiene dos "ticket" (el detallado de la confirmación y
    # este reimpreso): cada trabajo se identifica por su id, no por su tipo.
    ticket_id = r.json()["id"]
    (cajon,) = _cajones_de_entrega(S, entrega["id"])
    (ticket_confirmacion,) = [t.id for t in _trabajos_de_ordenes(S, [orden_id])
                              if t.tipo == "ticket" and t.id != ticket_id]

    pendientes = {t["id"]: t for t in api.get(
        "/api/impresion/agente/pendientes", headers=_agente(token_agente)).json()}
    assert {ticket_id, cajon.id, ticket_confirmacion} <= set(pendientes)
    assert all(pendientes[i]["estado"] == "imprimiendo" for i in (ticket_id, cajon.id, ticket_confirmacion))

    for trabajo_id, res in ((ticket_id, res_ticket), (cajon.id, res_cajon), (ticket_confirmacion, "ok")):
        body = {"estado": res}
        if res == "error":
            body["error"] = "sin papel"
        r = api.post(f"/api/impresion/agente/trabajos/{trabajo_id}/resultado",
                     json=body, headers=_agente(token_agente))
        assert r.status_code == 200

    estados = {t["id"]: t for t in api.get(
        f"/api/impresion/trabajos?punto_id={ctx['tiendas']['agente']}", headers=_auth(ctx["resp_agente"])
    ).json()}
    assert estados[ticket_id]["estado"] == res_ticket
    assert estados[cajon.id]["estado"] == res_cajon
    assert estados[ticket_confirmacion]["estado"] == "ok"
    fallido = estados[ticket_id] if res_ticket == "error" else estados[cajon.id]
    assert fallido["error"] == "sin papel"
    assert S.execute(select(AuditLog).where(
        AuditLog.accion == "FALLO_IMPRESION", AuditLog.entidad_id == str(fallido["id"]))
    ).scalar_one()


def test_resultado_dos_veces_409(api, ctx, engine, token_agente):
    _vaciar_cola(api, token_agente)
    tid = _insertar_trabajo(engine, ctx["tiendas"]["agente"], ctx["resp_agente"]["user_id"])
    api.get("/api/impresion/agente/pendientes", headers=_agente(token_agente))
    url = f"/api/impresion/agente/trabajos/{tid}/resultado"
    assert api.post(url, json={"estado": "ok"}, headers=_agente(token_agente)).status_code == 200
    assert api.post(url, json={"estado": "ok"}, headers=_agente(token_agente)).status_code == 409


def test_timeout_30s_reencola_imprimiendo(api, ctx, engine, token_agente):
    _vaciar_cola(api, token_agente)
    resp = ctx["resp_agente"]["user_id"]
    tienda = ctx["tiendas"]["agente"]
    vencido = _insertar_trabajo(engine, tienda, resp, estado="imprimiendo",
                                tomado_at=datetime.utcnow() - timedelta(seconds=31))
    reciente = _insertar_trabajo(engine, tienda, resp, estado="imprimiendo",
                                 tomado_at=datetime.utcnow() - timedelta(seconds=10))

    ids = [t["id"] for t in api.get("/api/impresion/agente/pendientes",
                                    headers=_agente(token_agente)).json()]
    assert vencido in ids
    assert reciente not in ids
    # Y el vencido vuelve a quedar tomado (no se entrega dos veces seguidas).
    ids2 = [t["id"] for t in api.get("/api/impresion/agente/pendientes",
                                     headers=_agente(token_agente)).json()]
    assert vencido not in ids2
    for tid in (vencido, reciente):
        api.post(f"/api/impresion/agente/trabajos/{tid}/resultado",
                 json={"estado": "ok"}, headers=_agente(token_agente))


# ---------------------------------------------------------------------------
# Reintentar
# ---------------------------------------------------------------------------


def test_reintentar_vuelve_a_pendiente_mismo_id(api, ctx, engine, S):
    tid = _insertar_trabajo(engine, ctx["tiendas"]["matriz"],
                            ctx["roles"]["tomador_orden"]["user_id"], estado="error")
    # El tomador sí reintenta su propio ticket.
    r = api.post(f"/api/impresion/trabajos/{tid}/reintentar",
                 headers=_auth(ctx["roles"]["tomador_orden"]))
    assert r.status_code == 200
    assert r.json()["id"] == tid and r.json()["estado"] == "pendiente"
    assert r.json()["error"] is None
    # Ya no está en error: un segundo reintento es 409.
    r2 = api.post(f"/api/impresion/trabajos/{tid}/reintentar",
                  headers=_auth(ctx["roles"]["tomador_orden"]))
    assert r2.status_code == 409


def test_tomador_no_reintenta_abrir_cajon(api, ctx, engine):
    tid = _insertar_trabajo(engine, ctx["tiendas"]["matriz"],
                            ctx["roles"]["tomador_orden"]["user_id"],
                            tipo="abrir_cajon", estado="error")
    r = api.post(f"/api/impresion/trabajos/{tid}/reintentar",
                 headers=_auth(ctx["roles"]["tomador_orden"]))
    assert r.status_code == 403


def test_reintentar_trabajo_de_otra_tienda_403(api, ctx, engine):
    tid = _insertar_trabajo(engine, ctx["tiendas"]["agente"],
                            ctx["resp_agente"]["user_id"], estado="error")
    r = api.post(f"/api/impresion/trabajos/{tid}/reintentar",
                 headers=_auth(ctx["roles"]["resp_tienda"]))
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# Índice único parcial: un ABRIR_CAJON por orden, TICKET sin límite
# ---------------------------------------------------------------------------


def test_indice_cajon_es_parcial(engine):
    from sqlalchemy import text

    with engine.connect() as c:
        indexdef = c.execute(text(
            "SELECT indexdef FROM pg_indexes "
            "WHERE indexname = 'ux_trabajos_impresion_cajon_por_orden'"
        )).scalar_one()
    assert "UNIQUE" in indexdef
    assert "WHERE" in indexdef and "'abrir_cajon'" in indexdef


def test_orden_admite_ticket_y_reimpresiones_pero_un_solo_abrir_cajon(api, ctx, engine, S):
    from sqlalchemy.exc import IntegrityError

    orden_id = _orden_de_vendedor(engine, ctx, "agente")
    entrega = _cobrar(api, ctx, "agente", [orden_id])
    for _ in range(4):  # ticket + 3 reimpresiones
        r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                     headers=_auth(ctx["resp_agente"]))
        assert r.status_code == 201
    tipos = [t.tipo for t in S.execute(
        select(TrabajoImpresion).where(TrabajoImpresion.orden_id == orden_id)).scalars()]
    # 5 = el ticket detallado que encola la confirmación de la entrega + los 4 pedidos aquí.
    assert tipos.count("ticket") == 5 and tipos.count("abrir_cajon") == 0
    assert len(_cajones_de_entrega(S, entrega["id"])) == 1

    # Un segundo ABRIR_CAJON para la misma orden lo rechaza la propia BD
    # (cajones por orden anteriores a la 019).
    _insertar_trabajo(engine, ctx["tiendas"]["agente"], ctx["resp_agente"]["user_id"],
                      tipo="abrir_cajon", orden_id=orden_id)
    with pytest.raises(IntegrityError):
        _insertar_trabajo(engine, ctx["tiendas"]["agente"], ctx["resp_agente"]["user_id"],
                          tipo="abrir_cajon", orden_id=orden_id)

    # Los ABRIR_CAJON manuales (orden_id NULL) no chocan entre sí.
    for _ in range(2):
        _insertar_trabajo(engine, ctx["tiendas"]["agente"], ctx["resp_agente"]["user_id"],
                          tipo="abrir_cajon", estado="ok")


# ---------------------------------------------------------------------------
# Caducidad del ABRIR_CAJON (120s)
# ---------------------------------------------------------------------------


class _ImpresoraMock:
    def __init__(self):
        self.enviados = []

    def enviar(self, datos):
        self.enviados.append(datos)


def _agente_real(api, token, tmp_path):
    """Lógica real del agente (tools/agente_impresion) hablando con el
    backend por TestClient, con impresora mock."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    from agente_impresion.agente import Agente, Config

    h = _agente(token)

    class ApiTestClient:
        def pendientes(self):
            r = api.get("/api/impresion/agente/pendientes", headers=h)
            assert r.status_code == 200
            return r.json()

        def reportar(self, tid, estado, error=None):
            body = {"estado": estado, **({"error": error} if error else {})}
            assert api.post(f"/api/impresion/agente/trabajos/{tid}/resultado",
                            json=body, headers=h).status_code == 200

    impresora = _ImpresoraMock()
    config = Config(api_url="http://test", token=token, impresora_ip="127.0.0.1",
                    archivo_impresos=str(tmp_path / "impresos.json"))
    return Agente(config, ApiTestClient(), impresora), impresora


PULSO = bytes([0x1B, 0x70, 0x00, 0x19, 0xFA])


def test_cajon_de_hace_5_minutos_caduca_y_no_envia_pulso(api, ctx, engine, S, token_agente,
                                                          tmp_path):
    _vaciar_cola(api, token_agente)
    tid = _insertar_trabajo(engine, ctx["tiendas"]["agente"], ctx["resp_agente"]["user_id"],
                            tipo="abrir_cajon",
                            created_at=datetime.utcnow() - timedelta(minutes=5))
    agente, impresora = _agente_real(api, token_agente, tmp_path)
    agente.ciclo()

    assert not any(PULSO in d for d in impresora.enviados)
    t = S.get(TrabajoImpresion, tid)
    assert t.estado == "error" and t.error == "caducado" and t.completado_at is not None
    assert S.execute(select(AuditLog).where(
        AuditLog.accion == "ABRIR_CAJON_CADUCADO", AuditLog.entidad_id == str(tid))
    ).scalar_one()


def test_cajon_reciente_si_se_ejecuta(api, ctx, engine, S, token_agente, tmp_path):
    _vaciar_cola(api, token_agente)
    tid = _insertar_trabajo(engine, ctx["tiendas"]["agente"], ctx["resp_agente"]["user_id"],
                            tipo="abrir_cajon",
                            created_at=datetime.utcnow() - timedelta(seconds=60))
    agente, impresora = _agente_real(api, token_agente, tmp_path)
    agente.ciclo()
    assert impresora.enviados == [b"\x1b@" + PULSO]
    assert S.get(TrabajoImpresion, tid).estado == "ok"


def test_cajon_imprimiendo_vencido_y_caducado_no_se_reentrega(api, ctx, engine, S, token_agente):
    """Agente caído a mitad: a los 30s se reentregaría, pero si ya pasaron
    120s desde que se creó, caduca en vez de abrir el cajón tarde."""
    _vaciar_cola(api, token_agente)
    tid = _insertar_trabajo(engine, ctx["tiendas"]["agente"], ctx["resp_agente"]["user_id"],
                            tipo="abrir_cajon", estado="imprimiendo",
                            created_at=datetime.utcnow() - timedelta(seconds=150),
                            tomado_at=datetime.utcnow() - timedelta(seconds=40))
    ids = [t["id"] for t in api.get("/api/impresion/agente/pendientes",
                                    headers=_agente(token_agente)).json()]
    assert tid not in ids
    t = S.get(TrabajoImpresion, tid)
    assert t.estado == "error" and t.error == "caducado"


def test_ticket_viejo_no_caduca(api, ctx, engine, S, token_agente):
    _vaciar_cola(api, token_agente)
    tid = _insertar_trabajo(engine, ctx["tiendas"]["agente"], ctx["resp_agente"]["user_id"],
                            created_at=datetime.utcnow() - timedelta(hours=3))
    ids = [t["id"] for t in api.get("/api/impresion/agente/pendientes",
                                    headers=_agente(token_agente)).json()]
    assert tid in ids
    _vaciar_cola(api, token_agente)


def test_reintentar_cajon_caducado_409(api, ctx, engine):
    tid = _insertar_trabajo(engine, ctx["tiendas"]["matriz"],
                            ctx["roles"]["resp_tienda"]["user_id"], tipo="abrir_cajon",
                            estado="error", created_at=datetime.utcnow() - timedelta(minutes=5))
    r = api.post(f"/api/impresion/trabajos/{tid}/reintentar",
                 headers=_auth(ctx["roles"]["resp_tienda"]))
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# Ticket de efectivo pendiente de recibir
# ---------------------------------------------------------------------------


def test_ticket_efectivo_pendiente_se_imprime_desde_que_se_crea(api, ctx, engine, S):
    """Migración 019: el cobro en efectivo se confirma después, por lote; el
    ticket de venta sale desde que se crea la orden y no abre el cajón."""
    orden_id = _insertar_orden(engine, ctx["tiendas"]["agente"])  # efectivo, pendiente_recibir
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["tomador_agente"]))
    assert r.status_code == 201, r.text
    assert r.json()["tipo"] == "ticket"
    assert _cajones_de_orden(S, orden_id) == []


@pytest.mark.parametrize("metodo", [MetodoPago.TARJETA, MetodoPago.TRANSFERENCIA])
def test_ticket_tarjeta_y_transferencia_al_cobrar(api, ctx, engine, metodo):
    """Nacen cobrada: el ticket se imprime de inmediato, sin confirmar."""
    orden_id = _insertar_orden(engine, ctx["tiendas"]["agente"], metodo_pago=metodo,
                               estado_cobro="cobrada")
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["tomador_agente"]))
    assert r.status_code == 201


# ---------------------------------------------------------------------------
# Códigos de los 409 de POST /ticket y orden de las revisiones
# ---------------------------------------------------------------------------


def test_ticket_sin_impresora_y_efectivo_pendiente_da_imprimir_inactiva(api, ctx, engine):
    """Tienda sin agente: aunque la orden en efectivo siga pendiente, el
    código es IMPRIMIR_INACTIVA, así el frontend usa window.print() como hoy."""
    orden_id = _insertar_orden(engine, ctx["tiendas"]["sin_impresora"])  # pendiente_recibir
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["resp_sin_impresora"]))
    assert r.status_code == 409
    assert r.json()["detail"]["codigo"] == "IMPRIMIR_INACTIVA"
    assert r.json()["detail"]["mensaje"]


def test_ticket_con_impresora_y_orden_cobrada_201(api, ctx, engine):
    orden_id = _insertar_orden(engine, ctx["tiendas"]["agente"], estado_cobro="cobrada")
    r = api.post("/api/impresion/ticket", json={"orden_id": orden_id},
                 headers=_auth(ctx["tomador_agente"]))
    assert r.status_code == 201
    assert r.json()["tipo"] == "ticket" and r.json()["estado"] == "pendiente"


# ---------------------------------------------------------------------------
# Detalle de componentes en el ticket, como la tarjeta de Cocina (2026-12-13)
# ---------------------------------------------------------------------------


def test_ticket_detalla_componentes_como_cocina(engine, ctx):
    from foodops.db.models_caja import ItemInventario
    from foodops.db.models_stock import ProductoComponente, ProductoMenu
    from foodops.domain.impresion import payload_ticket

    sufijo = uuid.uuid4().hex[:8]
    s = sessionmaker(bind=engine)()
    try:
        def item(nombre, n):
            i = ItemInventario(nombre=f"{nombre} {sufijo}", tipo="insumo", unidad="porción", orden_conteo=n)
            s.add(i)
            s.flush()
            return i

        pollo, chirmol, arroz = item("Pollo Entero", 1), item("Chirmol", 2), item("Arroz", 3)
        combo = ProductoMenu(nombre=f"Combo Prueba {sufijo}", precio=95, categoria="combos")
        # Inactivo con el mismo nombre que un producto viejo: no se usa.
        viejo = ProductoMenu(nombre=f"Viejo {sufijo}", precio=10, categoria="combos", activo=False)
        s.add_all([combo, viejo])
        s.flush()
        s.add_all([
            ProductoComponente(producto_menu_id=combo.id, item_inventario_id=pollo.id, cantidad=1),
            ProductoComponente(producto_menu_id=combo.id, item_inventario_id=chirmol.id, cantidad=0.5),
            ProductoComponente(producto_menu_id=combo.id, item_inventario_id=arroz.id, cantidad=1,
                               elegible=True, grupo_elegible=1, nombre_grupo="Guarnición"),
            ProductoComponente(producto_menu_id=viejo.id, item_inventario_id=pollo.id, cantidad=1),
        ])
        punto = s.get(PuntoVenta, ctx["tiendas"]["agente"])
        orden = Orden(punto_id=punto.id, numero_orden=f"TEST-{sufijo}", metodo_pago=MetodoPago.EFECTIVO,
                      total=230, estado=OrdenEstado.PENDIENTE, estado_cobro="pendiente_recibir")
        s.add(orden)
        s.flush()
        elegido = f"{combo.nombre} (2x Arroz {sufijo} (porción), Frijoles {sufijo} (porción))"
        s.add_all([
            OrdenItem(orden_id=orden.id, producto=elegido, cantidad=2, precio_unitario=95, subtotal=190),
            OrdenItem(orden_id=orden.id, producto=f"Viejo {sufijo}", cantidad=1, precio_unitario=10, subtotal=10),
            OrdenItem(orden_id=orden.id, producto="Cargo de entrega", cantidad=1, precio_unitario=30,
                      subtotal=30, tipo="entrega"),
        ])
        s.flush()

        items = payload_ticket(s, orden, punto)["orden"]["items"]
        combo_d, viejo_d, cargo_d = items
        # Nombre completo intacto (lo usa el ticket del navegador y un agente viejo).
        assert combo_d["producto"] == elegido
        assert combo_d["producto_base"] == combo.nombre
        # Fijos de la receta (no el elegible) y luego lo elegido, por 2 unidades.
        assert combo_d["componentes"] == [
            {"nombre": f"Pollo Entero {sufijo}", "cantidad": "2"},
            {"nombre": f"Chirmol {sufijo}", "cantidad": "1"},
            {"nombre": f"Arroz {sufijo}", "cantidad": "4"},
            {"nombre": f"Frijoles {sufijo}", "cantidad": "2"},
        ]
        # Sin producto activo en el menú, ni cargo de entrega: sin detalle.
        assert "componentes" not in viejo_d and "producto_base" not in viejo_d
        assert "componentes" not in cargo_d
    finally:
        s.rollback()
        s.close()


def test_ticket_no_repite_el_producto_entre_sus_componentes(engine, ctx):
    """Pedido de Jorge (2026-12-17): "1x ½ Lb Costilla" imprimía debajo
    "1 1/2 Lb Costilla", que es el mismo producto. El ticket lo omite, sea
    fijo de la receta o elegido; la receta queda igual (el inventario se
    descuenta de ella al vender, no del ticket)."""
    from foodops.db.models_caja import ItemInventario
    from foodops.db.models_stock import ProductoComponente, ProductoMenu
    from foodops.domain.impresion import payload_ticket

    sufijo = uuid.uuid4().hex[:8]
    s = sessionmaker(bind=engine)()
    try:
        def item(nombre, n):
            i = ItemInventario(nombre=nombre, tipo="vendible", unidad="porción", orden_conteo=n)
            s.add(i)
            s.flush()
            return i

        chirmol = item(f"Chirmol {sufijo}", 1)
        costilla = item(f"1/2 Lb Costilla {sufijo}", 2)
        frijol = item(f"Frijol {sufijo}", 3)
        doble = item(f"Pollo Doble {sufijo}", 4)
        media = ProductoMenu(nombre=f"½ Lb Costilla {sufijo}", precio=30, categoria="costillas")
        # Mismo nombre pero 2 por unidad: no es "el mismo producto", se imprime.
        pollo_doble = ProductoMenu(nombre=f"Pollo Doble {sufijo}", precio=60, categoria="pollos")
        s.add_all([media, pollo_doble])
        s.flush()
        s.add_all([
            ProductoComponente(producto_menu_id=media.id, item_inventario_id=chirmol.id, cantidad=1),
            ProductoComponente(producto_menu_id=media.id, item_inventario_id=costilla.id, cantidad=1),
            ProductoComponente(producto_menu_id=media.id, item_inventario_id=frijol.id, cantidad=1,
                               elegible=True, grupo_elegible=1, nombre_grupo="Guarnición"),
            ProductoComponente(producto_menu_id=pollo_doble.id, item_inventario_id=doble.id, cantidad=2),
        ])
        punto = s.get(PuntoVenta, ctx["tiendas"]["agente"])
        orden = Orden(punto_id=punto.id, numero_orden=f"TEST-{sufijo}", metodo_pago=MetodoPago.EFECTIVO,
                      total=180, estado=OrdenEstado.PENDIENTE, estado_cobro="pendiente_recibir")
        s.add(orden)
        s.flush()
        s.add_all([
            OrdenItem(orden_id=orden.id, producto=f"{media.nombre} (Frijol {sufijo} (porción))", cantidad=2,
                      precio_unitario=30, subtotal=60),
            # Elegido con el mismo nombre del producto: tampoco se repite.
            OrdenItem(orden_id=orden.id, producto=f"{media.nombre} (1/2 Lb Costilla {sufijo})", cantidad=1,
                      precio_unitario=60, subtotal=60),
            OrdenItem(orden_id=orden.id, producto=pollo_doble.nombre, cantidad=1, precio_unitario=60, subtotal=60),
        ])
        s.flush()

        items = payload_ticket(s, orden, punto)["orden"]["items"]
        media_d, media_eligio_d, doble_d = items
        assert media_d["producto_base"] == media.nombre
        assert media_d["componentes"] == [
            {"nombre": f"Chirmol {sufijo}", "cantidad": "2"},
            {"nombre": f"Frijol {sufijo}", "cantidad": "2"},
        ]
        assert media_eligio_d["componentes"] == [{"nombre": f"Chirmol {sufijo}", "cantidad": "1"}]
        assert doble_d["componentes"] == [{"nombre": f"Pollo Doble {sufijo}", "cantidad": "2"}]
        # La receta no cambia: la costilla se sigue descontando al vender.
        receta = {c.item_inventario_id for c in s.execute(
            select(ProductoComponente).where(ProductoComponente.producto_menu_id == media.id)).scalars()}
        assert costilla.id in receta
    finally:
        s.rollback()
        s.close()


def test_ticket_de_medio_pollo_no_repite_su_pollo(engine, ctx):
    """Orden 173447 de Centro (2026-12-19): "1x 1/2 de Pollo" imprimía debajo
    "1 1/2 Pollo". Al comparar los nombres no cuentan "de" ni "del"."""
    from foodops.db.models_caja import ItemInventario
    from foodops.db.models_stock import ProductoComponente, ProductoMenu
    from foodops.domain.impresion import payload_ticket

    sufijo = uuid.uuid4().hex[:8]
    s = sessionmaker(bind=engine)()
    try:
        def item(nombre, n):
            i = ItemInventario(nombre=nombre, tipo="vendible", unidad="porción", orden_conteo=n)
            s.add(i)
            s.flush()
            return i

        chirmol = item(f"Chirmol {sufijo}", 1)
        pollo = item(f"1/2 Pollo {sufijo}", 2)
        rusa = item(f"Rusa {sufijo}", 3)
        combo = ProductoMenu(nombre=f"1/2 de Pollo {sufijo}", precio=50, categoria="combos")
        s.add(combo)
        s.flush()
        s.add_all([
            ProductoComponente(producto_menu_id=combo.id, item_inventario_id=chirmol.id, cantidad=1),
            ProductoComponente(producto_menu_id=combo.id, item_inventario_id=pollo.id, cantidad=1),
            ProductoComponente(producto_menu_id=combo.id, item_inventario_id=rusa.id, cantidad=1,
                               elegible=True, grupo_elegible=1, nombre_grupo="Guarnición"),
        ])
        punto = s.get(PuntoVenta, ctx["tiendas"]["agente"])
        orden = Orden(punto_id=punto.id, numero_orden=f"TEST-{sufijo}", metodo_pago=MetodoPago.EFECTIVO,
                      total=50, estado=OrdenEstado.PENDIENTE, estado_cobro="pendiente_recibir")
        s.add(orden)
        s.flush()
        s.add(OrdenItem(orden_id=orden.id, producto=f"{combo.nombre} (Rusa {sufijo} (porción))", cantidad=1,
                        precio_unitario=50, subtotal=50))
        s.flush()

        (combo_d,) = payload_ticket(s, orden, punto)["orden"]["items"]
        assert combo_d["componentes"] == [
            {"nombre": f"Chirmol {sufijo}", "cantidad": "1"},
            {"nombre": f"Rusa {sufijo}", "cantidad": "1"},
        ]
    finally:
        s.rollback()
        s.close()


def test_ticket_junta_el_mismo_combo_con_elecciones_distintas(engine, ctx):
    """Pedido de Centro (2026-12-14): dos líneas del mismo combo, con bebida
    y guarniciones distintas, salen en el ticket como una sola línea con la
    cantidad, el subtotal y los componentes sumados."""
    from foodops.db.models_caja import ItemInventario
    from foodops.db.models_stock import ProductoComponente, ProductoMenu
    from foodops.domain.impresion import payload_ticket

    sufijo = uuid.uuid4().hex[:8]
    s = sessionmaker(bind=engine)()
    try:
        pollo = ItemInventario(nombre=f"Pollo Entero {sufijo}", tipo="insumo", unidad="unidad", orden_conteo=1)
        s.add(pollo)
        s.flush()
        combo = ProductoMenu(nombre=f"Combo Familiar {sufijo}", precio=95, categoria="combos")
        bebida = ProductoMenu(nombre=f"Agua {sufijo}", precio=10, categoria="bebidas")
        s.add_all([combo, bebida])
        s.flush()
        s.add(ProductoComponente(producto_menu_id=combo.id, item_inventario_id=pollo.id, cantidad=1))
        punto = s.get(PuntoVenta, ctx["tiendas"]["agente"])
        orden = Orden(punto_id=punto.id, numero_orden=f"TEST-{sufijo}", metodo_pago=MetodoPago.EFECTIVO,
                      total=315, estado=OrdenEstado.PENDIENTE, estado_cobro="pendiente_recibir")
        s.add(orden)
        s.flush()
        con_pepsi = f"{combo.nombre} (Pepsi {sufijo}, Arroz {sufijo} (porción), Ensalada {sufijo} (porción))"
        con_mirinda = f"{combo.nombre} (Mirinda {sufijo}, 2x Arroz {sufijo} (porción))"
        s.add_all([
            OrdenItem(orden_id=orden.id, producto=con_pepsi, cantidad=1, precio_unitario=95, subtotal=95),
            OrdenItem(orden_id=orden.id, producto=bebida.nombre, cantidad=1, precio_unitario=10, subtotal=10),
            OrdenItem(orden_id=orden.id, producto=con_mirinda, cantidad=2, precio_unitario=95, subtotal=190),
            OrdenItem(orden_id=orden.id, producto=bebida.nombre, cantidad=1, precio_unitario=10, subtotal=10),
            OrdenItem(orden_id=orden.id, producto="Cargo de entrega", cantidad=1, precio_unitario=10,
                      subtotal=10, tipo="entrega"),
        ])
        s.flush()

        items = payload_ticket(s, orden, punto)["orden"]["items"]
        assert [(i["producto"], i["cantidad"], i["subtotal"]) for i in items] == [
            (combo.nombre, 3, 285.0),
            (bebida.nombre, 2, 20.0),
            ("Cargo de entrega", 1, 10.0),
        ]
        assert items[0]["producto_base"] == combo.nombre
        assert items[0]["componentes"] == [
            {"nombre": f"Pollo Entero {sufijo}", "cantidad": "3"},
            {"nombre": f"Pepsi {sufijo}", "cantidad": "1"},
            {"nombre": f"Arroz {sufijo}", "cantidad": "5"},
            {"nombre": f"Ensalada {sufijo}", "cantidad": "1"},
            {"nombre": f"Mirinda {sufijo}", "cantidad": "2"},
        ]
    finally:
        s.rollback()
        s.close()
