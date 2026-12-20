// Pantalla del repartidor (2026-12-19, decisión de Jorge): entrega al
// responsable el efectivo de las órdenes a domicilio que ya entregó al
// cliente. Ve las de su tienda que ya salieron de cocina, las haya tomado
// quien sea, y ninguna viene marcada: marca solo aquellas cuyo efectivo trae.

// Al refrescar la lista se conservan las marcas de las órdenes que siguen en
// ella; las nuevas llegan sin marcar.
export function conservarElegidas(elegidas, ordenes) {
  const ids = new Set((ordenes || []).map((o) => o.id))
  return (elegidas || []).filter((id) => ids.has(id))
}

// Totales de "Mis entregas de esta caja" (pedido de Jorge, 2026-12-19):
// valor de las órdenes (total) y lo entregado (recibido), al centavo. Las
// entregas rechazadas no cuentan: sus órdenes vuelven a la lista y se
// entregan de nuevo.
export function totalesEntregas(entregas) {
  let ordenes = 0
  let total = 0
  let entregado = 0
  for (const e of entregas || []) {
    if (e.estado === 'rechazada') continue
    for (const o of e.ordenes || []) {
      ordenes += 1
      total += Math.round(Number(o.total || 0) * 100)
      entregado += Math.round(Number(o.recibido || 0) * 100)
    }
  }
  return { ordenes, total: total / 100, entregado: entregado / 100 }
}

// El detalle se abre solo mientras la lista es corta; si el repartidor lo
// abre o lo cierra, se respeta su elección.
export const MAX_ORDENES_DETALLE_ABIERTO = 5
export function detalleAbierto(eleccion, entregas) {
  if (eleccion === true || eleccion === false) return eleccion
  const n = (entregas || []).reduce((acc, e) => acc + (e.ordenes || []).length, 0)
  return n <= MAX_ORDENES_DETALLE_ABIERTO
}

// Motivo del aviso cuando la pantalla no logra cargar (2026-12-20, pedido de
// Jorge): antes el error se tragaba y el piloto veía "No hay órdenes" o la
// lista vieja sin saberlo. El 401 no llega aquí como aviso: el cliente de la
// API cierra la sesión y lleva al login.
export function motivoErrorCarga(err) {
  const status = err?.response?.status
  if (!status) return 'sin conexión con el sistema'
  const detalle = err.response.data?.detail
  if (typeof detalle === 'string' && detalle && status < 500) return detalle
  if (status >= 500) return `el sistema no respondió (error ${status})`
  return `error ${status}`
}

// Marcar o desmarcar una orden (botón de la fila).
export function alternarElegida(elegidas, id) {
  return (elegidas || []).includes(id) ? elegidas.filter((x) => x !== id) : [...(elegidas || []), id]
}
