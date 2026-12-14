"""Pydantic schemas para Módulo D: Caja y Tienda"""

import enum
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, List, Literal, Optional

from pydantic import field_validator, model_validator, BaseModel, Field
from pydantic_core import PydanticCustomError

# Reusable annotated types (same limits as domain/schemas.py)
Monto = Annotated[Decimal, Field(ge=Decimal("0"), max_digits=10, decimal_places=2)]
MontoPositivo = Annotated[Decimal, Field(gt=Decimal("0"), max_digits=10, decimal_places=2)]
Cantidad = Annotated[float, Field(ge=0, le=9999)]
CantidadPositiva = Annotated[float, Field(gt=0, le=9999)]
DescripcionStr = Annotated[str, Field(max_length=200)]
MotivoStr = Annotated[str, Field(max_length=200)]
NombreStr = Annotated[str, Field(max_length=100)]
UnidadStr = Annotated[str, Field(max_length=20)]


class CategoriaGasto(str, enum.Enum):
    INSUMOS = "insumos"
    SERVICIOS = "servicios"
    SUELDOS = "sueldos"
    TRANSPORTE = "transporte"
    PUBLICIDAD = "publicidad"
    OTROS = "otros"


class TipoItemInventario(str, enum.Enum):
    VENDIBLE = "vendible"
    DESECHABLE = "desechable"
    INSUMO = "insumo"


class MomentoInventario(str, enum.Enum):
    APERTURA = "apertura"
    CIERRE = "cierre"


# ---------------------------------------------------------------------------
# Caja diaria
# ---------------------------------------------------------------------------


class CajaDiariaCreate(BaseModel):
    fondo_inicial: Monto


# Billetes y monedas de quetzal que se cuentan en el arqueo (migración 020).
# El Q1 existe como billete y como moneda: se cuentan por separado.
DENOMINACIONES_ARQUEO = {
    "billete": tuple(Decimal(v) for v in ("200", "100", "50", "20", "10", "5", "1")),
    "moneda": tuple(Decimal(v) for v in ("1", "0.50", "0.25", "0.10", "0.05", "0.01")),
}


class ArqueoLinea(BaseModel):
    tipo: Literal["billete", "moneda"]
    denominacion: Decimal = Field(gt=Decimal("0"), max_digits=10, decimal_places=2)
    cantidad: int = Field(ge=0, le=100000)

    @model_validator(mode="after")
    def _denominacion_valida(self):
        if self.denominacion not in DENOMINACIONES_ARQUEO[self.tipo]:
            raise PydanticCustomError(
                "denominacion_invalida",
                "No existe {tipo} de Q{denominacion}",
                {"tipo": self.tipo, "denominacion": str(self.denominacion)},
            )
        return self


class RevisionCierreRequest(BaseModel):
    """Revisión de gerencia de un cierre (migración 021). La observación es
    opcional."""
    observacion: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("observacion")
    @classmethod
    def _limpiar(cls, v):
        v = (v or "").strip()
        return v or None


class CajaDiariaCerrarRequest(BaseModel):
    """Cierre con arqueo por denominación (migración 020) o, para clientes
    anteriores, solo con el monto contado. Con arqueo, efectivo_contado es
    su suma: si también viene, tiene que coincidir."""

    efectivo_contado: Optional[Monto] = None
    arqueo: Optional[List[ArqueoLinea]] = Field(default=None, max_length=20)
    observacion: Optional[str] = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _contado_y_arqueo(self):
        if self.observacion is not None:
            self.observacion = self.observacion.strip() or None
        if self.arqueo is None:
            if self.efectivo_contado is None:
                raise PydanticCustomError("sin_conteo", "Indica el efectivo contado o el arqueo por denominación")
            return self
        claves = [(a.tipo, a.denominacion) for a in self.arqueo]
        if len(claves) != len(set(claves)):
            raise PydanticCustomError("arqueo_repetido", "Cada denominación va una sola vez en el arqueo")
        total = sum((a.denominacion * a.cantidad for a in self.arqueo), Decimal("0"))
        if self.efectivo_contado is not None and self.efectivo_contado != total:
            raise PydanticCustomError(
                "arqueo_no_cuadra",
                "El efectivo contado (Q{contado}) no es la suma del arqueo (Q{total})",
                {"contado": str(self.efectivo_contado), "total": str(total)},
            )
        self.efectivo_contado = total
        return self


class CajaDiariaResponse(BaseModel):
    id: int
    punto_id: int
    fecha: date
    fondo_inicial: Decimal
    efectivo_esperado: Optional[Decimal] = None
    efectivo_contado: Optional[Decimal] = None
    descuadre: Optional[Decimal] = None
    estado: str
    abierta_por: int
    cerrada_por: Optional[int] = None
    observacion_gerente: Optional[str] = None
    created_at: datetime
    cerrada_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class CajaActualResponse(BaseModel):
    id: int
    fondo_inicial: Decimal
    gastos_hoy: Decimal
    fondos_entregados: Decimal
    estado: str


# ---------------------------------------------------------------------------
# Gastos
# ---------------------------------------------------------------------------


class GastoCreate(BaseModel):
    categoria: CategoriaGasto
    descripcion: DescripcionStr
    monto: MontoPositivo


class GastoResponse(BaseModel):
    id: int
    caja_id: int
    punto_id: int
    categoria: str
    descripcion: str
    monto: Decimal
    registrado_por: int
    created_at: datetime

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# Desperdicios
# ---------------------------------------------------------------------------


class DesperdicioCreate(BaseModel):
    item_inventario_id: Optional[int] = None
    producto_id: Optional[int] = None
    cantidad: CantidadPositiva
    unidad: UnidadStr
    motivo: Optional[MotivoStr] = None


class DesperdicioResponse(BaseModel):
    id: int
    punto_id: int
    producto_id: Optional[int] = None
    item_inventario_id: Optional[int] = None
    cantidad: Decimal
    unidad: str
    motivo: Optional[str] = None
    costo_estimado: Optional[Decimal] = None
    registrado_por: int
    created_at: datetime

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# Items de inventario
# ---------------------------------------------------------------------------


def _texto_item(v):
    if v is None:
        return v
    v = " ".join(v.split())
    if not v:
        raise ValueError("No puede quedar vacío")
    return v


class ItemInventarioCreate(BaseModel):
    nombre: NombreStr
    tipo: TipoItemInventario
    unidad: UnidadStr
    producto_menu_id: Optional[int] = None
    # Sin orden: queda al final del conteo.
    orden_conteo: Optional[Annotated[int, Field(ge=0, le=9999)]] = None
    # En qué conteo del Inventario Diario sale (migración 022).
    contar_apertura: bool = True
    contar_cierre: bool = True

    @field_validator("nombre", "unidad")
    @classmethod
    def _limpiar(cls, v):
        return _texto_item(v)


class ItemInventarioUpdate(BaseModel):
    nombre: Optional[NombreStr] = None
    tipo: Optional[TipoItemInventario] = None
    unidad: Optional[UnidadStr] = None
    producto_menu_id: Optional[int] = None
    orden_conteo: Optional[Annotated[int, Field(ge=0, le=9999)]] = None
    activo: Optional[bool] = None
    contar_apertura: Optional[bool] = None
    contar_cierre: Optional[bool] = None

    @field_validator("nombre", "unidad")
    @classmethod
    def _limpiar(cls, v):
        return _texto_item(v)


class ItemsInventarioOrdenRequest(BaseModel):
    # Todos los items (activos e inactivos, de todos los tipos), en el orden nuevo.
    ids: Annotated[list[int], Field(min_length=1)]


class ItemInventarioResponse(BaseModel):
    id: int
    punto_id: Optional[int] = None
    nombre: str
    tipo: str
    unidad: str
    producto_menu_id: Optional[int] = None
    orden_conteo: int
    activo: bool

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# Inventario diario
# ---------------------------------------------------------------------------


class InventarioDetalleItem(BaseModel):
    item_id: int
    cantidad: Cantidad


class InventarioDiarioSubmit(BaseModel):
    items: List[InventarioDetalleItem]


class InventarioDetalleResponse(BaseModel):
    item_id: int
    nombre: str
    unidad: str
    cantidad: Decimal

    class Config:
        from_attributes = True


class InventarioDiarioResponse(BaseModel):
    id: int
    caja_id: int
    punto_id: int
    fecha: date
    momento: str
    completado: bool
    detalle: List[InventarioDetalleResponse] = []

    class Config:
        from_attributes = True


class ConsumoItemResponse(BaseModel):
    item_id: int
    nombre: str
    apertura: Decimal
    recibido_envios: Decimal
    cierre: Decimal
    desperdicio: Decimal
    consumo_real: Decimal
    consumo_teorico: Decimal
    diferencia: Decimal


# ---------------------------------------------------------------------------
# Fondos de repartidor
# ---------------------------------------------------------------------------


class FondoRepartidorCreate(BaseModel):
    repartidor_id: int
    monto_entregado: MontoPositivo


class FondoRepartidorLiquidarRequest(BaseModel):
    monto_liquidado: Monto


class FondoRepartidorResponse(BaseModel):
    id: int
    caja_id: int
    repartidor_id: int
    monto_entregado: Decimal
    monto_liquidado: Optional[Decimal] = None
    diferencia: Optional[Decimal] = None
    estado: str
    entregado_at: datetime
    liquidado_at: Optional[datetime] = None

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# Transacciones de pedidos (compras / envíos entre tienda y central)
# ---------------------------------------------------------------------------


class ItemPedido(BaseModel):
    item_id: int
    nombre: NombreStr
    cantidad: CantidadPositiva
    unidad: UnidadStr


class TransaccionPedidoCreate(BaseModel):
    tipo: Annotated[str, Field(max_length=30)]
    items: List[ItemPedido]


class TransaccionPedidoResponse(BaseModel):
    id: int
    punto_id: int
    tipo: str
    items_json: list
    estado: str
    creado_por: int
    completado_por: Optional[int] = None
    created_at: datetime
    completado_at: Optional[datetime] = None

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# Reporte de cierre
# ---------------------------------------------------------------------------


class ReporteCierreResponse(BaseModel):
    caja: CajaDiariaResponse
    gastos: List[GastoResponse]
    desperdicios: List[DesperdicioResponse]
    fondos_repartidor: List[FondoRepartidorResponse]
    consumo: List[ConsumoItemResponse]
    resumen: dict


class ReporteConsumoResponse(BaseModel):
    fecha: date
    items: List[ConsumoItemResponse]


# ---------------------------------------------------------------------------
# Entregas de efectivo del vendedor al cajero (migración 018)
# ---------------------------------------------------------------------------


class EntregaEfectivoCreate(BaseModel):
    """El vendedor entrega un lote de sus órdenes en efectivo. monto_declarado
    debe igualar la suma de recibido de esas órdenes. Vendedor, tienda y caja
    salen de la sesión, no del cuerpo."""
    model_config = {"extra": "forbid"}
    orden_ids: list[int] = Field(min_length=1, max_length=200)
    monto_declarado: MontoPositivo

    @field_validator("orden_ids")
    @classmethod
    def _sin_repetidas(cls, v):
        if len(set(v)) != len(v):
            raise PydanticCustomError("ordenes_repetidas", "Una orden va una sola vez en la entrega")
        return v


class EntregaEfectivoResolver(BaseModel):
    """Confirmar o rechazar una entrega pendiente. El monto declarado no se
    edita: monto_contado (solo en el rechazo) es informativo."""
    model_config = {"extra": "forbid"}
    accion: Literal["confirmar", "rechazar"]
    observacion: Optional[MotivoStr] = None
    monto_contado: Optional[Monto] = None

    @field_validator("observacion")
    @classmethod
    def _limpiar_observacion(cls, v):
        if v is None:
            return None
        v = v.strip()
        return v or None

    @model_validator(mode="after")
    def _reglas_por_accion(self):
        if self.accion == "rechazar" and not self.observacion:
            raise PydanticCustomError("rechazo_sin_observacion", "Para rechazar una entrega escribe una observación")
        if self.accion == "confirmar" and self.monto_contado is not None:
            raise PydanticCustomError(
                "monto_contado_en_confirmacion", "monto_contado solo se registra al rechazar una entrega"
            )
        return self
