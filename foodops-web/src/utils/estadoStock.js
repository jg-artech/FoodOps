// Estado de cada item de Stock en Vivo (2026-12-17). Lo calcula el servidor
// (domain/reabastecimiento.py) y viene en cada fila para todos los roles:
// con regla, por su mínimo; sin regla, por los días que alcanza el stock con
// el consumo promedio; sin regla ni consumo, SIN_DATOS (gris, no verde).

export const ESTADOS = [
  { clave: 'URGENTE', etiqueta: 'urgentes', punto: 'bg-red-500' },
  { clave: 'NORMAL', etiqueta: 'por pedir', punto: 'bg-yellow-400' },
  { clave: 'OK', etiqueta: 'OK', punto: 'bg-green-500' },
  { clave: 'SIN_DATOS', etiqueta: 'sin datos', punto: 'bg-gray-300' },
]

export function colorEstado(estado) {
  return ESTADOS.find((e) => e.clave === estado)?.punto || 'bg-gray-300'
}

function numero(n) {
  return Number.isInteger(n) ? String(n) : Number(n).toFixed(1)
}

// Texto al pasar el puntero: por qué tiene ese estado.
export function motivoEstado(item) {
  if (!item?.estado) return ''
  if (item.criterio === 'regla') {
    return `${item.estado}: regla mínimo ${numero(item.stock_minimo)}, máximo ${numero(item.stock_maximo)}`
  }
  if (item.criterio === 'consumo') {
    return `${item.estado}: alcanza ${numero(item.dias_disponibles)} días `
      + `(consumo promedio ${numero(item.consumo_diario_promedio)} por día)`
  }
  return 'Sin datos: no tiene regla ni consumo en los últimos 7 días'
}

// Cuántos items hay en cada estado, para las tarjetas de arriba.
export function resumenEstados(items) {
  const cuenta = Object.fromEntries(ESTADOS.map((e) => [e.clave, 0]))
  for (const i of items || []) {
    if (i.estado in cuenta) cuenta[i.estado] += 1
  }
  return cuenta
}
