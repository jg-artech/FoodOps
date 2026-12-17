// Ingresos de inventario por tienda (migración 024, 2026-12-17). La tienda
// anota lo que recibe y de dónde viene (centro de distribución, otra tienda
// u otro); solo items que se cuentan en apertura y cierre. Suma en el
// Ingreso de Stock en Vivo y del reporte de cierre.

export const ORIGENES = [
  { clave: 'bodega', icono: '🏭', etiqueta: 'Centro de distribución' },
  { clave: 'tienda', icono: '🏪', etiqueta: 'Otra tienda' },
  { clave: 'otro', icono: '📦', etiqueta: 'Otro' },
]

export function iconoOrigen(tipo) {
  return ORIGENES.find((o) => o.clave === tipo)?.icono || '📦'
}

// "12", "12.5" y "12,5" valen; vacío es 0; lo demás, NaN.
export function cantidadDe(valor) {
  if (valor === null || valor === undefined) return 0
  const texto = String(valor).trim().replace(',', '.')
  if (texto === '') return 0
  if (!/^\d+(\.\d{1,2})?$/.test(texto)) return Number.NaN
  return Number(texto)
}

// Líneas con cantidad, en el orden de los items.
export function lineasIngreso(items, cantidades) {
  return (items || [])
    .map((i) => ({ item: i, cantidad: cantidadDe(cantidades?.[i.id]) }))
    .filter((l) => Number.isNaN(l.cantidad) || l.cantidad > 0)
}

// Primer problema del formulario, o '' si se puede registrar.
export function errorIngreso(form, items) {
  if (!form?.origen_tipo) return 'Elige de dónde viene'
  if (form.origen_tipo === 'bodega' && !form.origen_bodega_id) return 'Elige la bodega'
  if (form.origen_tipo === 'tienda' && !form.origen_punto_id) return 'Elige la tienda de donde viene'
  if (form.origen_tipo === 'otro' && String(form.origen_detalle || '').trim().length < 3) {
    return 'Escribe de dónde viene (al menos 3 letras)'
  }
  const lineas = lineasIngreso(items, form.cantidades)
  const mala = lineas.find((l) => Number.isNaN(l.cantidad) || l.cantidad > 99999)
  if (mala) return `Cantidad inválida en ${mala.item.nombre}`
  if (!lineas.length) return 'Anota la cantidad de al menos un item'
  return ''
}

// Cuerpo de POST /api/ingresos.
export function cuerpoIngreso(form, items) {
  const cuerpo = {
    origen_tipo: form.origen_tipo,
    items: lineasIngreso(items, form.cantidades).map((l) => ({ item_id: l.item.id, cantidad: l.cantidad })),
  }
  if (form.origen_tipo === 'bodega') cuerpo.origen_bodega_id = form.origen_bodega_id
  if (form.origen_tipo === 'tienda') cuerpo.origen_punto_id = form.origen_punto_id
  if (form.origen_tipo === 'otro') cuerpo.origen_detalle = String(form.origen_detalle || '').trim()
  const obs = String(form.observacion || '').trim()
  if (obs) cuerpo.observacion = obs
  return cuerpo
}

const RESPONSABLES = { POLLO: 'pollo', VEGETAL: 'verduras', DESECHABLE_SALSA: 'desechables y salsas' }

// Pedido de reabastecimiento confirmado que la tienda aún no recibe (los de
// Abastecimiento traen responsable_tipo y, ya enviados, fecha_envio).
export function tituloPedido(p) {
  const de = p.responsable_tipo ? ` de Abastecimiento (${RESPONSABLES[p.responsable_tipo] || p.responsable_tipo})` : ''
  const enviado = p.fecha_envio ? ` · enviado el ${p.fecha_envio}` : ''
  return `Pedido #${p.id}${de}${enviado}`
}

// Items del ingreso que vienen en un pedido por recibir: [{ nombre, pedidos: [ids] }].
export function itemsEnPedidos(pedidos, items, cantidades) {
  return lineasIngreso(items, cantidades)
    .map((l) => ({
      nombre: l.item.nombre,
      pedidos: (pedidos || []).filter((p) => (p.items || []).some((i) => i.item_id === l.item.id)).map((p) => p.id),
    }))
    .filter((c) => c.pedidos.length)
}

// Texto para confirmar antes de registrar: un error de dedo (100 en vez de
// 10) infla el inventario teórico hasta que se anule. Si un item viene en un
// pedido por recibir, avisa: recibirlo aquí y en el pedido lo sumaría dos veces.
// extra: otros avisos (por ejemplo, una transferencia en camino de esa tienda).
export function resumenIngreso(origenNombre, items, cantidades, pedidos = [], extra = []) {
  const lineas = lineasIngreso(items, cantidades).map((l) => `• ${l.item.nombre}: ${l.cantidad} ${l.item.unidad}`)
  const avisos = [...extra.filter(Boolean), ...itemsEnPedidos(pedidos, items, cantidades).map(
    (c) => `⚠️ ${c.nombre} viene en el pedido ${c.pedidos.map((id) => `#${id}`).join(', ')} por recibir.`,
  )]
  if (avisos.length > extra.filter(Boolean).length) {
    avisos.push('Si es lo mismo, cancela y recíbelo en Pedidos de reabastecimiento: anotarlo aquí lo sumaría dos veces.')
  }
  return [`Ingreso desde ${origenNombre}:`, ...lineas, '', ...avisos, ...(avisos.length ? [''] : []), '¿Registrarlo?']
    .join('\n')
}
