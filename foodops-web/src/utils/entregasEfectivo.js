// Presentación de las entregas de efectivo por lote y del vuelto por orden
// (migración 019): POS, Caja, Cobros pendientes, Cocina y Órdenes.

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

// Diferencia por vendedor: recibido de clientes que aún no entra a la caja
// (en mano + por confirmar). Cero (al centavo) es "al día".
export function hayDiferencia(fila) {
  return Math.abs(Number(fila?.diferencia) || 0) >= 0.005
}

// Suma de recibido de las órdenes elegidas, al centavo: es el monto que se
// declara en la entrega (el backend exige que coincida).
export function sumaRecibido(ordenes) {
  const centavos = (ordenes || []).reduce((acc, o) => acc + Math.round(Number(o.recibido || 0) * 100), 0)
  return centavos / 100
}

export function sumaVuelto(ordenes) {
  const centavos = (ordenes || []).reduce((acc, o) => acc + Math.round(Number(o.vuelto || 0) * 100), 0)
  return centavos / 100
}

// Número de orden corto para listas: el sello de hora final (HHMMSS) basta
// para distinguirlas dentro del día.
export function numeroCorto(numero) {
  const m = /-(\d{8})(\d{6})$/.exec(numero || '')
  return m ? `#${m[2]}` : numero || ''
}

// Vuelto por orden: qué mostrar y si se puede marcar entregado.
const VUELTO = {
  preparado: { texto: 'Vuelto preparado', clase: 'bg-blue-100 text-blue-800' },
  preparado_manual: { texto: 'Vuelto preparado', clase: 'bg-blue-100 text-blue-800' },
  entregado: { texto: 'Vuelto entregado', clase: 'bg-green-100 text-green-800' },
}

export function estadoVuelto(orden) {
  if (!orden?.vuelto_pendiente_entregar && orden?.vuelto_estado !== 'entregado') return null
  if (orden.vuelto_estado && VUELTO[orden.vuelto_estado]) return VUELTO[orden.vuelto_estado]
  // Sin preparar: pendiente de recibir o el ticket aún no sale.
  return { texto: 'Vuelto por preparar', clase: 'bg-amber-100 text-amber-800' }
}

export function puedeEntregarVuelto(orden) {
  return orden?.vuelto_estado === 'preparado' || orden?.vuelto_estado === 'preparado_manual'
}

// Monto del vuelto de la orden: el fijado al confirmar la entrega, o el que
// calculó el vendedor mientras la orden está pendiente de recibir.
export function montoVuelto(orden) {
  return Number(orden?.vuelto_monto ?? orden?.vuelto ?? 0)
}

// "Efectivo en mano" es del usuario conectado. Para el cajero (responsable o
// gerente de punto, que también venden) la API devuelve las entregas y las
// filas de todos los vendedores de la caja: la tarjeta se queda con las
// suyas. Sin user_id se confía en la API, que al vendedor ya le filtra.
export function entregasPropias(entregas, userId) {
  if (userId == null) return entregas || []
  return (entregas || []).filter((e) => e.vendedor_id === userId)
}

export function filaPropia(vendedores, userId) {
  const filas = vendedores || []
  if (userId == null) return filas.length === 1 ? filas[0] : null
  return filas.find((f) => f.vendedor_id === userId) || null
}

// Entregas rechazadas que aún piden algo al vendedor: alguna de sus órdenes
// sigue en su lista por entregar. Si ya las volvió a entregar o se
// cancelaron, el rechazo queda solo en el historial (pedido de Centro,
// 2026-12-13).
export function rechazosPorAtender(entregas, ordenesPorEntregar) {
  const pendientes = new Set((ordenesPorEntregar || []).map((o) => o.id))
  return (entregas || []).filter((e) => e.estado === 'rechazada'
    && (e.ordenes || []).some((o) => pendientes.has(o.id)))
}

// Una entrega con una orden cancelada no se confirma (409): se rechaza y el
// vendedor entrega de nuevo lo demás. Desde el 2026-12-16 ya no se cancela
// una orden dentro de una entrega pendiente, pero quedan las de antes (la
// 677 de Centro).
export function conOrdenCancelada(entrega) {
  return (entrega?.ordenes || []).some((o) => o.estado === 'cancelado')
}

// Entregas pendientes agrupadas por vendedor (pedido de Centro, 2026-12-14):
// el vendedor suele entregar cada venta por separado y el cajero recibe el
// dinero junto; así ve el total que debe contar. Los grupos quedan en el
// orden en que aparece cada vendedor en la lista; dentro de cada grupo, las
// entregas de la más antigua a la más nueva.
export function agruparPorVendedor(entregas) {
  const grupos = new Map()
  for (const e of entregas || []) {
    if (!grupos.has(e.vendedor_id)) {
      grupos.set(e.vendedor_id, {
        vendedor_id: e.vendedor_id,
        vendedor_nombre: e.vendedor_nombre,
        entregas: [],
      })
    }
    grupos.get(e.vendedor_id).entregas.push(e)
  }
  return [...grupos.values()].map((g) => {
    const lista = [...g.entregas].sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)) || a.id - b.id)
    const ordenes = lista.flatMap((e) => e.ordenes || [])
    return {
      ...g,
      entregas: lista,
      ordenes,
      total: Math.round(lista.reduce((s, e) => s + Number(e.monto_declarado || 0), 0) * 100) / 100,
      vuelto: sumaVuelto(ordenes),
      conCancelada: lista.some(conOrdenCancelada),
    }
  })
}
