"""APIs de autenticación"""
import logging
from datetime import datetime, timedelta

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from foodops.core.audit import registrar_auditoria
from foodops.core.auth import (
    ROLES_MULTI_TIENDA,
    exigir_punto_propio,
    TokenData,
    create_access_token,
    get_current_user,
    hash_password,
    oauth2_scheme,
    requiere_rol,
    resolver_punto_id,
    usuario_ve_todas_las_tiendas,
    verify_password,
    verify_token,
)
from foodops.core.config import settings
from foodops.db.models import PuntoVenta, Usuario, UserRol
from foodops.domain import autorizacion_cargo
from foodops.domain.schemas import (
    AutorizarCargoEntregaRequest,
    LoginRequest,
    TokenResponse,
    UsuarioCreate,
    UsuarioUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

engine = create_engine(settings.DATABASE_SYNC_URL)
Session = sessionmaker(bind=engine)

_MAX_INTENTOS = 5
_BLOQUEO_MINUTOS = 15


def verificar_password_con_bloqueo(usuario: Usuario, password: str) -> Optional[str]:
    """Contraseña de un usuario con el mismo bloqueo que /login: mismos
    contadores (intentos_fallidos, bloqueado_hasta), mismo máximo y misma
    duración. Devuelve None si es correcta (y reinicia los contadores, como
    el login); si no, "bloqueado" o "password_incorrecto". No hace commit:
    lo hace quien llama, también cuando falla, para que el intento cuente."""
    if usuario.bloqueado_hasta and usuario.bloqueado_hasta > datetime.utcnow():
        return "bloqueado"
    if not verify_password(password, usuario.password_hash):
        usuario.intentos_fallidos = (usuario.intentos_fallidos or 0) + 1
        if usuario.intentos_fallidos >= _MAX_INTENTOS:
            usuario.bloqueado_hasta = datetime.utcnow() + timedelta(minutes=_BLOQUEO_MINUTOS)
        return "password_incorrecto"
    usuario.intentos_fallidos = 0
    usuario.bloqueado_hasta = None
    return None

# Crear/editar usuarios es más sensible que solo listarlos (GET /usuarios
# además deja entrar a resp_tienda, para que pueda ver sus repartidores).
_ROLES_GESTION_USUARIOS = ("admin", "gerente_general")


def _bloqueado(u: Usuario) -> bool:
    """Bloqueado por intentos fallidos (login o contraseña personal)."""
    return bool(u.bloqueado_hasta and u.bloqueado_hasta > datetime.utcnow())


def _usuario_dict(u: Usuario, punto_nombre: Optional[str] = None) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "email": u.email,
        "nombre_completo": u.nombre_completo,
        "rol": u.rol.value,
        "punto_id": u.punto_id,
        "punto_nombre": punto_nombre,
        "activo": u.activo,
        # Mientras dura, el login responde "Credenciales inválidas" aunque
        # la clave sea correcta; cambiarle la clave desde aquí lo quita.
        "bloqueado": _bloqueado(u),
    }


@router.post("/login", response_model=TokenResponse)
def login(request: Request, body: LoginRequest):
    """Login de usuario con rate limiting por intentos fallidos."""
    session = Session()
    _GENERIC_ERROR = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Credenciales inválidas",
    )
    client_ip = request.client.host if request.client else None
    try:
        # Case-insensitive: teclados móviles auto-capitalizan la primera letra
        # de inputs de texto salvo que el HTML lo desactive explícitamente, y
        # no todos los teclados/webviews lo respetan - comparar exacto rompía
        # el login desde celular con las mismas credenciales que sí funcionan
        # en PC (usuario quedaba "Admin" en vez de "admin").
        stmt = select(Usuario).where(func.lower(Usuario.username) == body.username.lower())
        usuario = session.execute(stmt).scalars().first()

        if not usuario:
            registrar_auditoria(
                session,
                accion="LOGIN_FALLIDO",
                entidad="usuario",
                detalle={"username": body.username, "motivo": "usuario_no_existe"},
                ip=client_ip,
            )
            session.commit()
            raise _GENERIC_ERROR

        # Check block
        if usuario.bloqueado_hasta and usuario.bloqueado_hasta > datetime.utcnow():
            registrar_auditoria(
                session,
                accion="LOGIN_BLOQUEADO",
                entidad="usuario",
                entidad_id=usuario.id,
                usuario_id=usuario.id,
                punto_id=usuario.punto_id,
                detalle={"username": body.username},
                ip=client_ip,
            )
            session.commit()
            raise _GENERIC_ERROR

        if not verify_password(body.password, usuario.password_hash):
            usuario.intentos_fallidos = (usuario.intentos_fallidos or 0) + 1
            if usuario.intentos_fallidos >= _MAX_INTENTOS:
                usuario.bloqueado_hasta = datetime.utcnow() + timedelta(minutes=_BLOQUEO_MINUTOS)
            registrar_auditoria(
                session,
                accion="LOGIN_FALLIDO",
                entidad="usuario",
                entidad_id=usuario.id,
                usuario_id=usuario.id,
                punto_id=usuario.punto_id,
                detalle={"intentos": usuario.intentos_fallidos},
                ip=client_ip,
            )
            session.commit()
            raise _GENERIC_ERROR

        # Un rol de tienda sin tienda asignada no puede operar: antes entraba
        # con punto_id 0 y todas sus consultas devolvían listas vacías sin
        # ningún error, que es peor que no dejarlo entrar.
        if usuario.punto_id is None and usuario.rol.value not in ROLES_MULTI_TIENDA:
            registrar_auditoria(
                session,
                accion="LOGIN_SIN_TIENDA",
                entidad="usuario",
                entidad_id=usuario.id,
                usuario_id=usuario.id,
                detalle={"rol": usuario.rol.value},
                ip=client_ip,
            )
            session.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Su usuario no tiene una tienda asignada, contacte al administrador",
            )

        # Successful login: reset counters
        usuario.intentos_fallidos = 0
        usuario.bloqueado_hasta = None

        access_token = create_access_token(
            data={
                "user_id": usuario.id,
                "username": usuario.username,
                "punto_id": usuario.punto_id,
                "rol": usuario.rol.value,
                "empresa_id": usuario.empresa_id,
            },
            expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        )
        session.commit()
        return {"access_token": access_token, "token_type": "bearer"}
    except HTTPException:
        raise
    except Exception:
        session.rollback()
        logger.exception("Error inesperado en login")
        raise HTTPException(status_code=500, detail="Error interno del servidor")
    finally:
        session.close()


# Quien pide la autorización es quien va a crear la orden: los mismos roles
# que POST /api/ordenes/ (_ROLES_OPERACION de router_ordenes.py).
_ROLES_PIDEN_AUTORIZACION_CARGO = (
    "tomador_orden", "cocinero", "repartidor", "resp_tienda",
    "gerente_punto", "gerente_general", "admin",
)


@router.post("/autorizar-cargo-entrega")
def autorizar_cargo_entrega(
    request: Request,
    body: AutorizarCargoEntregaRequest,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_PIDEN_AUTORIZACION_CARGO)),
):
    """Un responsable autoriza, en la pantalla del vendedor, un cargo de
    entrega sobre el tope de la tienda. Devuelve un token de 5 minutos, de un
    solo uso, atado a la tienda del vendedor, al monto exacto y al
    responsable (ver domain/autorizacion_cargo.py).

    Mismo bloqueo por intentos fallidos que /login, y sobre los mismos
    contadores del responsable: equivocarse aquí también cuenta para su
    bloqueo. Los errores son 403 (no 401) para no cerrar la sesión del
    vendedor.
    """
    session = Session()
    client_ip = request.client.host if request.client else None
    punto_id = exigir_punto_propio(current_user)
    _NO = HTTPException(status_code=403, detail="Usuario o contraseña del responsable incorrectos")
    try:
        responsable = session.execute(
            select(Usuario).where(func.lower(Usuario.username) == body.username.lower())
        ).scalars().first()

        def fallo(motivo, usuario=None):
            registrar_auditoria(
                session,
                accion="AUTORIZACION_CARGO_FALLIDA",
                entidad="usuario",
                entidad_id=usuario.id if usuario else None,
                usuario_id=current_user.user_id,
                punto_id=punto_id,
                detalle={
                    "motivo": motivo,
                    "responsable": body.username,
                    "monto": autorizacion_cargo.monto_texto(body.monto),
                    "intentos": usuario.intentos_fallidos if usuario else None,
                },
                ip=client_ip,
            )
            session.commit()

        if responsable is None:
            fallo("usuario_no_existe")
            raise _NO
        # Mismo bloqueo y contadores que /login. Con la contraseña correcta
        # se reinician antes de revisar si además tiene permiso para autorizar.
        resultado = verificar_password_con_bloqueo(responsable, body.password)
        if resultado == "bloqueado":
            fallo("bloqueado", responsable)
            raise HTTPException(
                status_code=403,
                detail="El usuario del responsable está bloqueado temporalmente por intentos fallidos",
            )
        if resultado:
            fallo(resultado, responsable)
            raise _NO

        motivo = autorizacion_cargo.responsable_puede_autorizar(responsable, punto_id)
        if motivo:
            fallo(motivo, responsable)
            raise HTTPException(
                status_code=403,
                detail="Ese usuario no puede autorizar cargos de entrega en esta tienda",
            )

        emitida = autorizacion_cargo.emitir(
            responsable, punto_id=punto_id, monto=body.monto, solicitado_por=current_user.user_id
        )
        registrar_auditoria(
            session,
            accion="AUTORIZACION_CARGO_EMITIDA",
            entidad="usuario",
            entidad_id=responsable.id,
            usuario_id=responsable.id,
            punto_id=punto_id,
            detalle={
                "solicitado_por": current_user.user_id,
                "monto": autorizacion_cargo.monto_texto(body.monto),
                "jti": emitida["jti"],
                "expira_at": str(emitida["expira_at"]),
            },
            ip=client_ip,
        )
        session.commit()
        return {
            "autorizacion_cargo": emitida["token"],
            "expira_at": str(emitida["expira_at"]),
            "monto": autorizacion_cargo.monto_texto(body.monto),
            "autorizado_por": responsable.id,
            "autorizado_por_nombre": responsable.nombre_completo or responsable.username,
        }
    except HTTPException:
        raise
    except Exception:
        session.rollback()
        logger.exception("Error inesperado en autorizar-cargo-entrega")
        raise HTTPException(status_code=500, detail="Error interno del servidor")
    finally:
        session.close()


@router.get("/me")
def get_me(current_user: TokenData = Depends(get_current_user)):
    """Usuario actual. Añade el nombre de su tienda y si ve todas, que es lo
    que el frontend usa para decidir si muestra el selector de tienda."""
    session = Session()
    try:
        punto = session.get(PuntoVenta, current_user.punto_id) if current_user.punto_id else None
        return {
            "user_id": current_user.user_id,
            "username": current_user.username,
            "punto_id": current_user.punto_id,
            "punto_nombre": punto.nombre if punto else None,
            "rol": current_user.rol,
            "ve_todas_las_tiendas": usuario_ve_todas_las_tiendas(current_user),
            # Para avisar en el POS si un cargo de entrega pedirá autorización.
            "tope_cargo_entrega": (
                str(punto.tope_cargo_entrega) if punto and punto.tope_cargo_entrega is not None else None
            ),
        }
    finally:
        session.close()


@router.get("/usuarios")
def listar_usuarios(
    rol: Optional[str] = Query(default=None),
    punto_id: Optional[int] = Query(default=None),
    activo: Optional[bool] = Query(default=None),
    current_user: TokenData = Depends(requiere_rol("resp_tienda", "gerente_general", "admin")),
):
    """Usuarios de la tienda del usuario autenticado.
    Gerencia puede pedir otra tienda con ?punto_id= u omitirlo para ver todas.
    Por defecto resp_tienda ve solo activos (uso operativo: elegir un
    repartidor); admin/gerente_general ven todos salvo que pasen ?activo=,
    porque la pantalla de gestión de usuarios también necesita ver a quién
    desactivó para poder reactivarlo."""
    session = Session()
    try:
        effective_punto_id = resolver_punto_id(session, current_user, punto_id, permitir_todas=True)
        stmt = select(Usuario)
        if activo is not None:
            stmt = stmt.where(Usuario.activo.is_(activo))
        elif current_user.rol == "resp_tienda":
            stmt = stmt.where(Usuario.activo.is_(True))
        if effective_punto_id is not None:
            stmt = stmt.where(Usuario.punto_id == effective_punto_id)
        if rol:
            stmt = stmt.where(Usuario.rol == rol)
        usuarios = session.execute(stmt.order_by(Usuario.id)).scalars().all()
        nombres_punto = {p.id: p.nombre for p in session.execute(select(PuntoVenta)).scalars()}
        return [_usuario_dict(u, nombres_punto.get(u.punto_id)) for u in usuarios]
    finally:
        session.close()


def _validar_rol_y_punto(session, rol_valor: str, punto_id: Optional[int]) -> UserRol:
    """Reglas compartidas por crear y actualizar usuario: rol válido, y
    punto_id presente+existente salvo que el rol sea de los que ven todas
    las tiendas (ver ROLES_MULTI_TIENDA en core.auth)."""
    rol_valores = {r.value: r for r in UserRol}
    if rol_valor not in rol_valores:
        raise HTTPException(status_code=400, detail=f"Rol inválido: '{rol_valor}'. Válidos: {', '.join(rol_valores)}")
    rol = rol_valores[rol_valor]

    if punto_id is not None:
        if session.get(PuntoVenta, punto_id) is None:
            raise HTTPException(status_code=404, detail="Punto de venta no encontrado")
    elif rol_valor not in ROLES_MULTI_TIENDA:
        raise HTTPException(
            status_code=400,
            detail=f"El rol '{rol_valor}' necesita una tienda asignada (no está entre los roles multitienda)",
        )
    return rol


@router.post("/usuarios", status_code=status.HTTP_201_CREATED)
def crear_usuario(
    body: UsuarioCreate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_GESTION_USUARIOS)),
):
    """Crea un usuario. Hasta ahora la única vía era scripts/crear_usuario.py
    a mano en el servidor; esto es lo mismo expuesto para el panel."""
    session = Session()
    try:
        rol = _validar_rol_y_punto(session, body.rol, body.punto_id)

        if session.execute(select(Usuario).where(Usuario.username == body.username)).scalars().first():
            raise HTTPException(status_code=400, detail=f"Ya existe un usuario con username '{body.username}'")
        if session.execute(select(Usuario).where(Usuario.email == body.email)).scalars().first():
            raise HTTPException(status_code=400, detail=f"Ya existe un usuario con email '{body.email}'")

        # empresa_id del usuario que crea, no del token: así un token emitido
        # antes del campo empresa_id (que queda None) no rompe esto.
        creador = session.get(Usuario, current_user.user_id)

        nuevo = Usuario(
            empresa_id=creador.empresa_id,
            punto_id=body.punto_id,
            username=body.username,
            email=body.email,
            password_hash=hash_password(body.password),
            nombre_completo=body.nombre_completo or body.username,
            rol=rol,
            activo=True,
        )
        session.add(nuevo)
        session.flush()

        punto = session.get(PuntoVenta, nuevo.punto_id) if nuevo.punto_id else None
        registrar_auditoria(
            session,
            accion="CREAR_USUARIO",
            entidad="usuario",
            entidad_id=nuevo.id,
            usuario_id=current_user.user_id,
            punto_id=nuevo.punto_id,
            detalle={"username": nuevo.username, "rol": rol.value},
        )
        session.commit()
        return _usuario_dict(nuevo, punto.nombre if punto else None)
    except HTTPException:
        session.rollback()
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()


@router.patch("/usuarios/{usuario_id}")
def actualizar_usuario(
    usuario_id: int,
    body: UsuarioUpdate,
    current_user: TokenData = Depends(requiere_rol(*_ROLES_GESTION_USUARIOS)),
):
    """Edita rol/tienda/estado/nombre, y opcionalmente resetea la contraseña
    (no hay pantalla de "cambiar mi contraseña" todavía, así que esta es la
    única vía si alguien se queda fuera)."""
    session = Session()
    try:
        usuario = session.get(Usuario, usuario_id)
        if not usuario:
            raise HTTPException(status_code=404, detail="Usuario no encontrado")

        updates = body.model_dump(exclude_unset=True, exclude={"password"})

        if usuario_id == current_user.user_id and updates.get("activo") is False:
            raise HTTPException(status_code=400, detail="No puede desactivar su propio usuario")

        # rol y punto_id se validan juntos: si solo viene uno de los dos, se
        # completa con el valor actual para no dejar una combinación rota
        # (ej. cambiar el rol a uno de tienda sin tocar punto_id, cuando el
        # usuario no tenía tienda porque antes era gerente_general).
        rol_valor = updates.get("rol", usuario.rol.value)
        punto_id = updates["punto_id"] if "punto_id" in updates else usuario.punto_id
        if "rol" in updates or "punto_id" in updates:
            rol = _validar_rol_y_punto(session, rol_valor, punto_id)
            usuario.rol = rol
            usuario.punto_id = punto_id

        if "nombre_completo" in updates:
            usuario.nombre_completo = updates["nombre_completo"]
        if "activo" in updates:
            usuario.activo = updates["activo"]
        desbloqueo = {}
        if body.password:
            usuario.password_hash = hash_password(body.password)
            # Quien se quedó fuera suele estar bloqueado por los intentos
            # fallidos: con la clave nueva, el bloqueo y el contador se
            # quitan. Si no, el login seguía respondiendo "Credenciales
            # inválidas" con la clave correcta (domicilio1, 2026-12-16), y el
            # contador sin reiniciar lo volvía a bloquear al primer error.
            desbloqueo = {
                "desbloqueado": _bloqueado(usuario),
                "intentos_fallidos_previos": usuario.intentos_fallidos or 0,
            }
            usuario.intentos_fallidos = 0
            usuario.bloqueado_hasta = None

        punto = session.get(PuntoVenta, usuario.punto_id) if usuario.punto_id else None
        registrar_auditoria(
            session,
            accion="ACTUALIZAR_USUARIO",
            entidad="usuario",
            entidad_id=usuario.id,
            usuario_id=current_user.user_id,
            punto_id=usuario.punto_id,
            detalle={k: v for k, v in updates.items()}
            | ({"password_cambiada": True, **desbloqueo} if body.password else {}),
        )
        session.commit()
        return _usuario_dict(usuario, punto.nombre if punto else None)
    except HTTPException:
        session.rollback()
        raise
    except Exception as e:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        session.close()
