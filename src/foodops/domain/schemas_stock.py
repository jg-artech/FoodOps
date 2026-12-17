"""Pydantic schemas para Etapa 2.5: stock en vivo, recetas y reabastecimiento"""

import enum
from datetime import datetime
from decimal import Decimal
from typing import Annotated, List, Optional

from pydantic import BaseModel, Field, model_validator

Monto = Annotated[Decimal, Field(ge=Decimal("0"), max_digits=10, decimal_places=2)]
Cantidad = Annotated[float, Field(gt=0, le=9999)]
RazonStr = Annotated[str, Field(max_length=100)]


class TipoPedidoReabastecimiento(str, enum.Enum):
    COMPRA_PROVEEDOR = "compra_proveedor"
    SOLICITUD_CENTRAL = "solicitud_central"


class EstadoPedidoReabastecimiento(str, enum.Enum):
    PENDIENTE = "pendiente"
    CONFIRMADO = "confirmado"
    ENTREGADO = "entregado"
    CANCELADO = "cancelado"


class RazonSolicitud(str, enum.Enum):
    STOCK_BAJO = "stock_bajo"
    PROYECCION_DEMANDA = "proyeccion_demanda"
    FUGA_DETECTADA = "fuga_detectada"
    OTRO = "otro"


class TransaccionComponenteResponse(BaseModel):
    id: int
    transaccion_id: int
    item_inventario_id: int
    cantidad: Decimal
    tipo_origen: str
    created_at: datetime

    class Config:
        from_attributes = True


class StockActualResponse(BaseModel):
    item_id: int
    nombre: str
    unidad: str
    tipo: str
    cantidad_apertura: Decimal
    cantidad_recibida: Decimal
    salida: Decimal = Decimal("0")  # enviado a otra tienda (migración 025)
    caja_id: Optional[int] = None
    consumo_teorico: Decimal
    desperdicio: Decimal
    stock_estimado: Decimal  # apertura + recibida − salida − consumo − desperdicio
    cantidad_cierre: Optional[Decimal] = None
    diferencia: Optional[Decimal] = None  # stock_estimado − cierre
    fuga_detectada: Optional[Decimal] = None  # igual a diferencia (nombre anterior)


class ProyeccionItemResponse(BaseModel):
    item_id: int
    nombre: str
    consumo_promedio_diario: Decimal
    stock_proyectado: Decimal


class RecomendacionReabastecimientoResponse(BaseModel):
    item_id: int
    nombre: str
    stock_actual: Decimal
    consumo_diario_promedio: Decimal
    dias_disponibles: Optional[Decimal] = None
    recomendacion: str
    cantidad_sugerida: Decimal


class PedidoReabastecimientoItemCreate(BaseModel):
    item_id: int
    cantidad: Cantidad
    razon: Optional[RazonSolicitud] = None


class PedidoReabastecimientoCreate(BaseModel):
    tipo: TipoPedidoReabastecimiento = TipoPedidoReabastecimiento.SOLICITUD_CENTRAL
    items: List[PedidoReabastecimientoItemCreate]


class PedidoReabastecimientoItemResponse(BaseModel):
    id: int
    item_inventario_id: int
    nombre: Optional[str] = None
    cantidad_solicitada: Decimal
    cantidad_recibida: Optional[Decimal] = None
    precio_unitario: Optional[Decimal] = None
    costo_total: Optional[Decimal] = None
    razon_solicitud: Optional[str] = None

    class Config:
        from_attributes = True


class PedidoReabastecimientoResponse(BaseModel):
    id: int
    punto_id: int
    tipo: str
    estado: str
    total_estimado: Optional[Decimal] = None
    creado_por: int
    confirmado_por: Optional[int] = None
    created_at: datetime
    confirmado_at: Optional[datetime] = None
    items: List[PedidoReabastecimientoItemResponse] = []

    class Config:
        from_attributes = True


class RecibirPedidoItem(BaseModel):
    item_id: int
    cantidad: Annotated[float, Field(ge=0, le=9999)]


class RecibirPedidoRequest(BaseModel):
    items_recibidos: List[RecibirPedidoItem]


class DashboardGerenteResponse(BaseModel):
    punto_id: int
    stock: List[StockActualResponse]
    recomendaciones: List[RecomendacionReabastecimientoResponse]
    pedidos_pendientes: List[PedidoReabastecimientoResponse]
    resumen: dict


# ---------------------------------------------------------------------------
# CRUD de productos_menu + su receta, desde ConfigView
# ---------------------------------------------------------------------------


class ComponenteProductoCreate(BaseModel):
    item_inventario_id: int
    cantidad: Annotated[Decimal, Field(gt=Decimal("0"), max_digits=8, decimal_places=2)]
    elegible: bool = False
    # Solo tienen sentido si elegible=True: agrupan varios componentes del mismo
    # producto en un "elige 1" independiente (p.ej. grupo 1 "Pieza de Pollo",
    # grupo 2 "Guarnición"). Se normalizan a None si elegible=False.
    grupo_elegible: Optional[Annotated[int, Field(ge=1, le=50)]] = None
    nombre_grupo: Optional[Annotated[str, Field(max_length=100)]] = None
    # Cuántas opciones del grupo debe/puede elegir el cliente (1/1 = radio, el
    # comportamiento previo). Solo tienen sentido si elegible=True.
    cantidad_elegible_minima: Annotated[int, Field(ge=1, le=20)] = 1
    cantidad_elegible_maxima: Annotated[int, Field(ge=1, le=20)] = 1

    @model_validator(mode="after")
    def _normalizar_grupo(self) -> "ComponenteProductoCreate":
        if not self.elegible:
            self.grupo_elegible = None
            self.nombre_grupo = None
            self.cantidad_elegible_minima = 1
            self.cantidad_elegible_maxima = 1
        elif self.grupo_elegible is not None and not (self.nombre_grupo or "").strip():
            raise ValueError("nombre_grupo es requerido cuando se asigna grupo_elegible")
        if self.cantidad_elegible_maxima < self.cantidad_elegible_minima:
            raise ValueError("cantidad_elegible_maxima no puede ser menor que cantidad_elegible_minima")
        return self


class ProductoConComponentesCreate(BaseModel):
    nombre: Annotated[str, Field(max_length=100)]
    precio: Monto
    # Categoría real del catálogo (pollos|costillas|combos|guarniciones|extras|...) -
    # el usuario puede crear categorías nuevas libremente desde ConfigView, así que
    # esto es un string libre (con límite de longitud), no el enum productos|combos
    # de dos valores que traía la spec original.
    categoria: Annotated[str, Field(max_length=30)]
    unidad: Annotated[str, Field(max_length=20)]
    # Campo único de texto del producto. descripcion ya no existe: si llega en
    # el body, Pydantic la ignora (extra="ignore" por defecto), sin error.
    contenido: Optional[Annotated[str, Field(max_length=500)]] = None
    # La spec pedía min_items=1, pero ya existen productos reales sin receta
    # mapeable (Papa al vapor, Ensalada Rusa, Porción Extra - ver
    # project-stock-reabastecimiento) porque no hay item_inventario equivalente.
    # Exigir mínimo 1 aquí bloquearía crear ese mismo tipo de producto vía UI.
    componentes: Annotated[List[ComponenteProductoCreate], Field(max_length=20)] = []


class ProductoConComponentesUpdate(ProductoConComponentesCreate):
    pass


class ComponenteProductoResponse(BaseModel):
    item_id: int
    item_nombre: str
    cantidad: Decimal
    elegible: bool
    grupo_elegible: Optional[int] = None
    nombre_grupo: Optional[str] = None
    cantidad_elegible_minima: int = 1
    cantidad_elegible_maxima: int = 1


class ProductoConComponentesResponse(BaseModel):
    id: int
    nombre: str
    precio: Decimal
    categoria: str
    tipo: str
    unidad: str
    contenido: Optional[str] = None
    activo: bool
    componentes: List[ComponenteProductoResponse] = []


# ---------------------------------------------------------------------------
# Módulo D: abastecimiento inteligente (reglas min/máx + sugerencias por día)
# ---------------------------------------------------------------------------


class ResponsableAbastecimiento(str, enum.Enum):
    POLLO = "POLLO"
    VEGETAL = "VEGETAL"
    DESECHABLE_SALSA = "DESECHABLE_SALSA"


FactorDia = Annotated[Decimal, Field(gt=Decimal("0"), le=Decimal("9.99"), max_digits=3, decimal_places=2)]
StockRegla = Annotated[Decimal, Field(ge=Decimal("0"), max_digits=10, decimal_places=2)]


class ReglaReabastecimientoCreate(BaseModel):
    item_inventario_id: int
    punto_venta_id: Optional[int] = None
    stock_minimo: StockRegla
    stock_maximo: StockRegla
    consumo_diario_base: Optional[StockRegla] = None
    factor_sabado: FactorDia = Decimal("1.30")
    factor_domingo: FactorDia = Decimal("1.50")
    cantidad_fija_diaria: Optional[StockRegla] = None
    activo: bool = True

    @model_validator(mode="after")
    def _validar_rango(self) -> "ReglaReabastecimientoCreate":
        if self.stock_maximo < self.stock_minimo:
            raise ValueError("stock_maximo no puede ser menor que stock_minimo")
        return self


class ReglaReabastecimientoUpdate(BaseModel):
    stock_minimo: Optional[StockRegla] = None
    stock_maximo: Optional[StockRegla] = None
    consumo_diario_base: Optional[StockRegla] = None
    factor_sabado: Optional[FactorDia] = None
    factor_domingo: Optional[FactorDia] = None
    cantidad_fija_diaria: Optional[StockRegla] = None
    activo: Optional[bool] = None


class ReglaReabastecimientoResponse(BaseModel):
    id: int
    item_inventario_id: int
    item_nombre: str
    punto_venta_id: Optional[int] = None
    stock_minimo: Decimal
    stock_maximo: Decimal
    consumo_diario_base: Optional[Decimal] = None
    factor_sabado: Decimal
    factor_domingo: Decimal
    cantidad_fija_diaria: Optional[Decimal] = None
    activo: bool


class SugerenciaItemResponse(BaseModel):
    item_id: int
    item_nombre: str
    stock_actual: float
    consumo_ayer: float
    cantidad_sugerida: float
    urgencia: str


class SugerenciaPuntoResponse(BaseModel):
    punto_id: int
    punto_nombre: str
    items: List[SugerenciaItemResponse]


class SugerenciasAbastecimientoResponse(BaseModel):
    fecha: str
    factor_dia: float
    puntos: List[SugerenciaPuntoResponse]


class PedidoAbastecimientoItemIn(BaseModel):
    punto_venta_id: int
    item_id: int
    cantidad_final: Annotated[float, Field(gt=0, le=99999)]


class PedidoAbastecimientoCrearRequest(BaseModel):
    responsable_tipo: ResponsableAbastecimiento
    items: Annotated[List[PedidoAbastecimientoItemIn], Field(min_length=1, max_length=200)]


# ---------------------------------------------------------------------------
# Ingresos de inventario por tienda (migración 024)
# ---------------------------------------------------------------------------


class IngresoItem(BaseModel):
    model_config = {"extra": "forbid"}

    item_id: int
    cantidad: Annotated[Decimal, Field(gt=0, le=99999, max_digits=8, decimal_places=2)]


def _texto(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    v = v.strip()
    return v or None


class IngresoCreate(BaseModel):
    """Lo que recibió la tienda: origen y cantidades de los items que se
    cuentan en apertura y cierre. Origen bodega (el centro de distribución),
    tienda (otra tienda) u otro (con detalle: compra, proveedor...)."""

    model_config = {"extra": "forbid"}

    origen_tipo: Annotated[str, Field(pattern="^(bodega|tienda|otro)$")]
    origen_bodega_id: Optional[int] = None
    origen_punto_id: Optional[int] = None
    origen_detalle: Annotated[Optional[str], Field(default=None, max_length=100)]
    observacion: Annotated[Optional[str], Field(default=None, max_length=300)]
    items: Annotated[List[IngresoItem], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def _coherente(self):
        self.origen_detalle = _texto(self.origen_detalle)
        self.observacion = _texto(self.observacion)
        if self.origen_tipo == "bodega":
            if self.origen_bodega_id is None or self.origen_punto_id is not None:
                raise ValueError("Elige la bodega de donde viene")
        elif self.origen_tipo == "tienda":
            if self.origen_punto_id is None or self.origen_bodega_id is not None:
                raise ValueError("Elige la tienda de donde viene")
        else:
            if self.origen_bodega_id is not None or self.origen_punto_id is not None:
                raise ValueError("Con origen 'otro' no se elige bodega ni tienda")
            if not self.origen_detalle or len(self.origen_detalle) < 3:
                raise ValueError("Escribe de dónde viene (al menos 3 letras)")
        if self.origen_tipo != "otro":
            self.origen_detalle = None
        ids = [i.item_id for i in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("Un item aparece dos veces: súmalo en una sola línea")
        return self


class AnularIngresoRequest(BaseModel):
    model_config = {"extra": "forbid"}

    motivo: Annotated[str, Field(min_length=3, max_length=200)]

    @model_validator(mode="after")
    def _motivo(self):
        self.motivo = self.motivo.strip()
        if len(self.motivo) < 3:
            raise ValueError("Escribe el motivo (al menos 3 letras)")
        return self


# ---------------------------------------------------------------------------
# Transferencias entre tiendas (migración 025)
# ---------------------------------------------------------------------------


class TransferenciaCreate(BaseModel):
    """Salida a otra tienda: a dónde va y cuánto de cada item que se cuenta
    en apertura y cierre."""

    model_config = {"extra": "forbid"}

    destino_punto_id: int
    observacion: Annotated[Optional[str], Field(default=None, max_length=300)]
    items: Annotated[List[IngresoItem], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def _coherente(self):
        self.observacion = _texto(self.observacion)
        ids = [i.item_id for i in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("Un item aparece dos veces: súmalo en una sola línea")
        return self


class RecibidoItem(BaseModel):
    model_config = {"extra": "forbid"}

    item_id: int
    cantidad: Annotated[Decimal, Field(ge=0, le=99999, max_digits=8, decimal_places=2)]


class RecibirTransferenciaRequest(BaseModel):
    """Lo que de verdad llegó de cada item de la transferencia (0 si no
    llegó). en_apertura: llegó con la caja cerrada y ya va en el conteo de
    apertura; queda recibida sin sumar como ingreso."""

    model_config = {"extra": "forbid"}

    items: Annotated[List[RecibidoItem], Field(min_length=1, max_length=100)]
    en_apertura: bool = False

    @model_validator(mode="after")
    def _sin_repetir(self):
        ids = [i.item_id for i in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("Un item aparece dos veces")
        return self
