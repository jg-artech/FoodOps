// Presentación de las entregas de efectivo (POS y Caja).

const ETIQUETAS = { pendiente: 'Por confirmar', confirmada: 'Confirmada', rechazada: 'Rechazada' }
const CLASES = {
  pendiente: 'bg-amber-100 text-amber-800',
  confirmada: 'bg-green-100 text-green-800',
  rechazada: 'bg-red-100 text-red-700',
}

export function etiquetaEstado(estado) {
  return ETIQUETAS[estado] || estado
}

export function claseEstado(estado) {
  return CLASES[estado] || 'bg-gray-100 text-gray-700'
}

// El backend guarda en UTC sin 'Z': se agrega para mostrar la hora local.
export function hora(iso) {
  if (!iso) return ''
  const d = new Date(String(iso).replace(' ', 'T') + (/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? '' : 'Z'))
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleTimeString('es-GT', { hour: '2-digit', minute: '2-digit' })
}

// Diferencia por vendedor: neto cobrado − entregado confirmado. Cero (al
// centavo) es "al día".
export function hayDiferencia(fila) {
  return Math.abs(Number(fila?.diferencia) || 0) >= 0.005
}
