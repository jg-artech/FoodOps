// Arqueo de caja por denominación (migración 020). Mismas denominaciones que
// DENOMINACIONES_ARQUEO del backend (domain/schemas_caja.py). El Q1 existe
// como billete y como moneda: se cuentan por separado.
export const DENOMINACIONES = [
  { tipo: 'billete', valor: '200' },
  { tipo: 'billete', valor: '100' },
  { tipo: 'billete', valor: '50' },
  { tipo: 'billete', valor: '20' },
  { tipo: 'billete', valor: '10' },
  { tipo: 'billete', valor: '5' },
  { tipo: 'billete', valor: '1' },
  { tipo: 'moneda', valor: '1' },
  { tipo: 'moneda', valor: '0.50' },
  { tipo: 'moneda', valor: '0.25' },
  { tipo: 'moneda', valor: '0.10' },
  { tipo: 'moneda', valor: '0.05' },
  { tipo: 'moneda', valor: '0.01' },
]

export function claveDenominacion(d) {
  return `${d.tipo}-${d.valor}`
}

// Total en centavos enteros, para no arrastrar errores de punto flotante.
function centavos(valor) {
  return Math.round(Number(valor) * 100)
}

export function cantidadValida(cantidad) {
  const n = Number(cantidad)
  return cantidad === '' || cantidad === null || cantidad === undefined || (Number.isInteger(n) && n >= 0)
}

export function subtotalCentavos(d, cantidad) {
  return centavos(d.valor) * (Number(cantidad) || 0)
}

export function totalArqueo(cantidades) {
  const c = DENOMINACIONES.reduce((suma, d) => suma + subtotalCentavos(d, cantidades[claveDenominacion(d)]), 0)
  return c / 100
}

// Líneas para POST /api/caja/cerrar: solo las denominaciones con cantidad.
export function lineasArqueo(cantidades) {
  return DENOMINACIONES
    .map((d) => ({ tipo: d.tipo, denominacion: d.valor, cantidad: Number(cantidades[claveDenominacion(d)]) || 0 }))
    .filter((l) => l.cantidad > 0)
}
