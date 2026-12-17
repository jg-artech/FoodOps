// Transferencias entre tiendas (migración 025, 2026-12-17). La que manda
// registra la salida (resta ya en su columna Salida) y la que recibe confirma
// lo que llegó (suma en su Ingreso). Cada una lo cuenta en su propia caja.

import { cantidadDe, lineasIngreso } from './ingresos.js'

export const ESTADOS_TRANSFERENCIA = {
  en_camino: { etiqueta: '🚚 En camino', clase: 'bg-amber-100 text-amber-800' },
  recibida: { etiqueta: '✅ Recibida', clase: 'bg-green-100 text-green-800' },
  anulada: { etiqueta: 'Anulada', clase: 'bg-gray-200 text-gray-600' },
}

export function estadoTransferencia(estado) {
  return ESTADOS_TRANSFERENCIA[estado] || { etiqueta: estado, clase: 'bg-gray-100 text-gray-600' }
}

// --- Salida (la tienda que manda) ---

export function errorSalida(form, items) {
  if (!form?.destino_punto_id) return 'Elige a qué tienda va'
  const lineas = lineasIngreso(items, form.cantidades)
  const mala = lineas.find((l) => Number.isNaN(l.cantidad) || l.cantidad > 99999)
  if (mala) return `Cantidad inválida en ${mala.item.nombre}`
  if (!lineas.length) return 'Anota la cantidad de al menos un item'
  return ''
}

export function cuerpoSalida(form, items) {
  const cuerpo = {
    destino_punto_id: form.destino_punto_id,
    items: lineasIngreso(items, form.cantidades).map((l) => ({ item_id: l.item.id, cantidad: l.cantidad })),
  }
  const obs = String(form.observacion || '').trim()
  if (obs) cuerpo.observacion = obs
  return cuerpo
}

export function resumenSalida(destinoNombre, items, cantidades) {
  const lineas = lineasIngreso(items, cantidades).map((l) => `• ${l.item.nombre}: ${l.cantidad} ${l.item.unidad}`)
  return [
    `Salida a ${destinoNombre}:`, ...lineas, '',
    'Resta ya en el inventario de esta tienda; la otra tienda la suma cuando la reciba.', '', '¿Registrarla?',
  ].join('\n')
}

// --- Recepción (la tienda que recibe) ---

// Se prellena con lo enviado: se corrige solo lo que llegó distinto.
export function cantidadesIniciales(transferencia) {
  return Object.fromEntries((transferencia?.items || []).map((i) => [i.item_id, String(i.enviado)]))
}

export function errorRecepcion(transferencia, cantidades) {
  for (const i of transferencia?.items || []) {
    const texto = String(cantidades?.[i.item_id] ?? '').trim()
    if (texto === '') return `Anota cuánto llegó de ${i.nombre} (0 si no llegó)`
    const n = cantidadDe(texto)
    if (Number.isNaN(n) || n > 99999) return `Cantidad inválida en ${i.nombre}`
  }
  return ''
}

export function cuerpoRecepcion(transferencia, cantidades, enApertura = false) {
  return {
    items: (transferencia?.items || []).map((i) => ({ item_id: i.item_id, cantidad: cantidadDe(cantidades?.[i.item_id]) })),
    en_apertura: !!enApertura,
  }
}

export function diferenciasRecepcion(transferencia, cantidades) {
  return (transferencia?.items || [])
    .map((i) => ({ nombre: i.nombre, unidad: i.unidad, enviado: i.enviado, recibido: cantidadDe(cantidades?.[i.item_id]) }))
    .filter((d) => d.recibido !== d.enviado)
}

// La salida se registró antes de abrir la caja de la que recibe: pudo llegar
// con la caja cerrada e ir en el conteo de apertura.
export function salioAntesDeAbrir(transferencia, caja) {
  if (!transferencia?.enviado_at || !caja?.abierta_at) return false
  const utc = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`).getTime()
  return utc(transferencia.enviado_at) < utc(caja.abierta_at)
}

export function resumenRecepcion(transferencia, cantidades, enApertura = false) {
  const lineas = (transferencia?.items || []).map(
    (i) => `• ${i.nombre}: ${cantidadDe(cantidades?.[i.item_id])} ${i.unidad}`,
  )
  const difs = diferenciasRecepcion(transferencia, cantidades).map(
    (d) => `⚠️ ${d.nombre}: mandaron ${d.enviado}, llegó ${d.recibido}.`,
  )
  const efecto = enApertura
    ? 'Ya va en el conteo de apertura: queda recibida sin sumar como ingreso.'
    : 'Suma como ingreso en el inventario de esta caja.'
  return [
    `Recibir de ${transferencia?.origen_nombre}:`, ...lineas, '', ...difs, ...(difs.length ? [''] : []),
    efecto, '', '¿Confirmar?',
  ].join('\n')
}

// Ingreso manual "de otra tienda" mientras esa tienda tiene una salida en
// camino hacia aquí: lo más probable es que sea la misma.
export function avisoIngresoDeTienda(form, porRecibir) {
  if (form?.origen_tipo !== 'tienda' || !form.origen_punto_id) return ''
  const ids = (porRecibir || []).filter((t) => t.origen_punto_id === form.origen_punto_id).map((t) => `#${t.id}`)
  if (!ids.length) return ''
  return `⚠️ Esa tienda registró la salida ${ids.join(', ')} hacia aquí. Si es lo mismo, cancela y recíbela en "Por recibir de otras tiendas": anotarla aquí la sumaría dos veces.`
}
