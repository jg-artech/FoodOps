"""Exportación a Excel del reporte de un cierre y del historial de cierres.

Trabaja sobre los diccionarios que ya devuelve la API (router_caja:
_armar_reporte y el historial), para que el Excel y la pantalla muestren lo
mismo. Montos con formato Q#,##0.00 y horas en hora de Guatemala.
"""
from datetime import datetime, timezone
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from foodops.utils.timeutils import ZONA_LOCAL

FORMATO_Q = '"Q"#,##0.00;-"Q"#,##0.00'
FORMATO_FECHA_HORA = "dd/mm/yyyy hh:mm"
_NEGRITA = Font(bold=True)
_TITULO = Font(bold=True, size=14)
_ENCABEZADO = PatternFill("solid", fgColor="FDE7D3")


def hora_local(iso):
    """ISO en UTC sin zona (como lo guarda el backend) -> datetime local sin
    zona, para que Excel lo muestre tal cual. None si no hay valor."""
    if not iso:
        return None
    d = datetime.fromisoformat(str(iso).replace(" ", "T"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(ZONA_LOCAL).replace(tzinfo=None)


class _Hoja:
    """Escribe filas en una hoja y recuerda qué columnas son montos."""

    def __init__(self, ws):
        self.ws = ws
        self.fila = 1

    def titulo(self, texto):
        self.ws.cell(self.fila, 1, texto).font = _TITULO
        self.fila += 2

    def subtitulo(self, texto):
        self.ws.cell(self.fila, 1, texto).font = _NEGRITA
        self.fila += 1

    def encabezado(self, *columnas):
        for i, c in enumerate(columnas, 1):
            celda = self.ws.cell(self.fila, i, c)
            celda.font = _NEGRITA
            celda.fill = _ENCABEZADO
        self.fila += 1

    def renglon(self, *valores, montos=(), fechas=(), negrita=False):
        """montos y fechas: índices (desde 0) de las columnas con ese formato."""
        for i, v in enumerate(valores):
            celda = self.ws.cell(self.fila, i + 1, v)
            if i in montos and v is not None:
                celda.number_format = FORMATO_Q
            if i in fechas and v is not None:
                celda.number_format = FORMATO_FECHA_HORA
            if negrita:
                celda.font = _NEGRITA
        self.fila += 1

    def vacio(self):
        self.fila += 1

    def anchos(self, *anchos):
        for i, a in enumerate(anchos, 1):
            self.ws.column_dimensions[get_column_letter(i)].width = a


def _nuevo_libro():
    wb = Workbook()
    wb.remove(wb.active)
    return wb


def _bytes(wb) -> bytes:
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _si_no(v):
    return "Sí" if v else "No"


def libro_reporte_cierre(rep: dict) -> bytes:
    """Un cierre: resumen y cuadre, arqueo, ventas en efectivo, ventas por
    producto, ventas por método, gastos, fondos, inventario y cancelaciones."""
    wb = _nuevo_libro()
    caja, cuadre = rep["caja"], rep["cuadre"]

    # Resumen
    h = _Hoja(wb.create_sheet("Resumen"))
    h.titulo(f"Cierre de caja · {caja['punto_nombre']} · {caja['fecha']}")
    h.renglon("Abierta por", caja.get("abierta_por_nombre"))
    h.renglon("Apertura", hora_local(caja.get("created_at")), fechas=(1,))
    h.renglon("Cerrada por", caja.get("cerrada_por_nombre"))
    h.renglon("Cierre", hora_local(caja.get("cerrada_at")), fechas=(1,))
    h.renglon("Observación del cierre", caja.get("observacion_cierre") or "")
    h.renglon("Revisado por gerencia", _si_no(caja.get("revisada_at")))
    if caja.get("revisada_at"):
        h.renglon("Revisado por", caja.get("revisada_por_nombre"))
        h.renglon("Fecha de revisión", hora_local(caja.get("revisada_at")), fechas=(1,))
        h.renglon("Observación de gerencia", caja.get("observacion_gerente") or "")
    if rep.get("reconstruido"):
        h.renglon("Nota", "Cierre anterior a la foto fija: desglose reconstruido con los datos actuales.")
    h.vacio()
    h.renglon("Efectivo esperado", caja.get("efectivo_esperado"), montos=(1,), negrita=True)
    h.renglon("Efectivo contado", caja.get("efectivo_contado"), montos=(1,), negrita=True)
    h.renglon("Descuadre", caja.get("descuadre"), montos=(1,), negrita=True)
    h.vacio()
    h.subtitulo("Cómo se calculó el efectivo esperado")
    h.renglon("Fondo inicial", cuadre["fondo_inicial"], montos=(1,))
    h.renglon("Recibido en entregas confirmadas", cuadre["recibido_entregas"], montos=(1,))
    h.renglon("Vuelto entregado a clientes", -cuadre["vuelto_entregado"], montos=(1,))
    if cuadre.get("cobro_por_orden_sin_entrega"):
        h.renglon("Cobrado por orden (antes de la entrega por lote)", cuadre["cobro_por_orden_sin_entrega"],
                  montos=(1,))
    h.renglon("Gastos", -cuadre["total_gastos"], montos=(1,))
    if cuadre.get("total_fondos_pendientes"):
        h.renglon("Fondos de repartidor sin liquidar", -cuadre["total_fondos_pendientes"], montos=(1,))
    if cuadre.get("total_fondos_liquidados"):
        h.renglon("Fondos de repartidor liquidados", cuadre["total_fondos_liquidados"], montos=(1,))
    h.renglon("Efectivo esperado", cuadre["efectivo_esperado"], montos=(1,), negrita=True)
    h.vacio()
    h.subtitulo("Arqueo (billetes y monedas contados)")
    if rep.get("arqueo"):
        h.encabezado("Denominación", "Cantidad", "Subtotal")
        for l in rep["arqueo"]["lineas"]:
            tipo = "Billete" if l["tipo"] == "billete" else "Moneda"
            h.renglon(f"{tipo} de Q{l['denominacion']:,.2f}", l["cantidad"], l["subtotal"], montos=(2,))
        h.renglon("Total", None, rep["arqueo"]["total"], montos=(2,), negrita=True)
    else:
        h.renglon("Sin arqueo por denominación: se registró solo el total contado.")
    h.anchos(46, 22, 16)

    # Ventas en efectivo (entregas y sus órdenes)
    h = _Hoja(wb.create_sheet("Ventas efectivo"))
    h.encabezado("Entrega", "Vendedor", "Cajero", "Confirmada", "Orden", "Cliente", "Total orden",
                 "Recibido", "Vuelto entregado", "Cancelada")
    for e in cuadre["entregas"]:
        confirmada = hora_local(e.get("confirmado_at"))
        if not e["ordenes"]:
            h.renglon(e["entrega_id"], e.get("vendedor"), e.get("cajero"), confirmada,
                      "(sin órdenes, anterior a la entrega por lote)", None, None, e.get("monto_declarado"), None,
                      None, montos=(7,), fechas=(3,))
        for o in e["ordenes"]:
            h.renglon(e["entrega_id"], e.get("vendedor"), e.get("cajero"), confirmada, o["numero_orden"],
                      o.get("cliente_nombre"), o["total"], o["recibido"], o["vuelto_entregado"],
                      _si_no(o.get("cancelada")), montos=(6, 7, 8), fechas=(3,))
    h.renglon("Total", None, None, None, None, None, None, cuadre["recibido_entregas"], cuadre["vuelto_entregado"],
              montos=(7, 8), negrita=True)
    h.anchos(10, 22, 22, 18, 26, 22, 14, 14, 16, 11)

    # Ventas por producto
    pp = rep["ventas"]["por_producto"]
    h = _Hoja(wb.create_sheet("Ventas por producto"))
    h.renglon(f"Del {hora_local(rep['ventas']['desde']):%d/%m/%Y %H:%M} "
              f"al {hora_local(rep['ventas']['hasta']):%d/%m/%Y %H:%M}. Todos los métodos de pago, sin canceladas.")
    h.vacio()
    h.encabezado("Categoría", "Producto", "Cantidad", "Precio pagado", "Monto total")
    for c in pp["categorias"]:
        for p in c["productos"]:
            h.renglon(c["nombre"], p["producto"], p["cantidad"], p["precio"], p["total"], montos=(3, 4))
        h.renglon(f"Total {c['nombre']}", None, c["unidades"], None, c["total"], montos=(4,), negrita=True)
    if pp.get("cargos_entrega"):
        h.renglon("Cargos de entrega", None, pp["cargos_entrega"]["cantidad"], None, pp["cargos_entrega"]["total"],
                  montos=(4,))
    h.renglon("Total vendido", None, pp["unidades"], None, pp["total"], montos=(4,), negrita=True)
    h.anchos(22, 40, 10, 15, 15)

    # Ventas por método
    v = rep["ventas"]
    h = _Hoja(wb.create_sheet("Ventas por método"))
    h.encabezado("Método", "Órdenes", "Total")
    for m in v["por_metodo"]:
        h.renglon(m["metodo"], m["ordenes"], m["total"], montos=(2,))
    h.renglon("Total", None, v["total"], montos=(2,), negrita=True)
    if v["otros_metodos"]:
        h.vacio()
        h.subtitulo("Órdenes con tarjeta o transferencia")
        h.encabezado("Orden", "Cliente", "Método", "Estado del cobro", "Fecha", "Total")
        for o in v["otros_metodos"]:
            h.renglon(o["numero_orden"], o.get("cliente_nombre"), o["metodo"], o.get("estado_cobro"),
                      hora_local(o.get("created_at")), o["total"], montos=(5,), fechas=(4,))
    h.anchos(26, 22, 14, 16, 18, 14)

    # Gastos
    h = _Hoja(wb.create_sheet("Gastos"))
    h.encabezado("Descripción", "Categoría", "Registrado por", "Fecha", "Monto")
    for g in cuadre["gastos"]:
        h.renglon(g["descripcion"], g["categoria"], g.get("registrado_por"), hora_local(g.get("created_at")),
                  g["monto"], montos=(4,), fechas=(3,))
    h.renglon("Total", None, None, None, cuadre["total_gastos"], montos=(4,), negrita=True)
    h.anchos(40, 16, 22, 18, 14)

    # Fondos de repartidor
    h = _Hoja(wb.create_sheet("Fondos repartidor"))
    h.encabezado("Repartidor", "Estado", "Entregado", "Liquidado", "Fecha entrega", "Fecha liquidación")
    for f in cuadre["fondos_pendientes"] + cuadre["fondos_liquidados"]:
        h.renglon(f.get("repartidor"), f.get("estado"), f["monto_entregado"], f.get("monto_liquidado"),
                  hora_local(f.get("entregado_at")), hora_local(f.get("liquidado_at")),
                  montos=(2, 3), fechas=(4, 5))
    h.anchos(22, 14, 14, 14, 18, 18)

    # Inventario
    # Mismas columnas que la pantalla: Inv. teórico = apertura + ingreso −
    # salida − consumo − desperdicio; diferencia = teórico − cierre
    # (positiva: falta).
    inv = rep["inventario"]
    h = _Hoja(wb.create_sheet("Inventario"))
    h.encabezado("Item", "Tipo", "Unidad", "Apertura", "Ingreso", "Salida", "Consumo", "Desperdicio",
                 "Inv. teórico", "Cierre", "Diferencia")
    for i in inv["items"]:
        h.renglon(i["nombre"], i.get("tipo"), i.get("unidad"), i.get("apertura"), i.get("ingreso"),
                  i.get("salida"), i.get("consumo"), i.get("desperdicio"), i.get("inv_teorico"), i.get("cierre"),
                  i.get("diferencia"))
    h.anchos(30, 12, 10, 10, 10, 10, 10, 12, 12, 10, 12)

    # Cancelaciones
    h = _Hoja(wb.create_sheet("Cancelaciones"))
    h.encabezado("Orden", "Motivo", "Desde", "Cancelada por", "Fecha")
    for c in rep["cancelaciones"]:
        h.renglon(c.get("numero_orden"), c.get("motivo"), c.get("origen"), c.get("cancelada_por"),
                  hora_local(c.get("created_at")), fechas=(4,))
    h.anchos(26, 40, 10, 22, 18)

    for ws in wb.worksheets:
        for fila in ws.iter_rows():
            for celda in fila:
                if isinstance(celda.value, str) and len(celda.value) > 40:
                    celda.alignment = Alignment(wrap_text=True, vertical="top")
    return _bytes(wb)


def libro_historial(cierres: list, resumen: dict, filtros: str) -> bytes:
    """Historial de cierres: una fila por cierre, con totales al final."""
    wb = _nuevo_libro()
    h = _Hoja(wb.create_sheet("Cierres"))
    h.titulo("Historial de cierres de caja")
    h.renglon(filtros)
    h.vacio()
    h.encabezado("Tienda", "Fecha caja", "Apertura", "Cierre", "Cerrada por", "Fondo inicial", "Esperado",
                 "Contado", "Descuadre", "Fuera de margen", "Arqueo", "Observación del cierre", "Revisado",
                 "Revisado por", "Observación de gerencia")
    primera = h.fila
    for c in cierres:
        h.renglon(c["punto_nombre"], c["fecha"], hora_local(c.get("abierta_at")), hora_local(c.get("cerrada_at")),
                  c.get("cerrada_por_nombre"), c.get("fondo_inicial"), c.get("efectivo_esperado"),
                  c.get("efectivo_contado"), c.get("descuadre"), _si_no(c.get("fuera_de_margen")),
                  _si_no(c.get("con_arqueo")), c.get("observacion_cierre") or "", _si_no(c.get("revisada")),
                  c.get("revisada_por_nombre") or "", c.get("observacion_gerente") or "",
                  montos=(5, 6, 7, 8), fechas=(2, 3))
    h.renglon("Total", f"{resumen['cierres']} cierre(s)", None, None, None, None, resumen["total_esperado"],
              resumen["total_contado"], resumen["total_descuadre"], resumen["fuera_de_margen"], None, None,
              f"{resumen['sin_revisar']} sin revisar", montos=(6, 7, 8), negrita=True)
    h.ws.freeze_panes = h.ws.cell(primera, 1)
    h.anchos(24, 12, 17, 17, 20, 14, 14, 14, 13, 15, 9, 36, 10, 20, 36)
    return _bytes(wb)
