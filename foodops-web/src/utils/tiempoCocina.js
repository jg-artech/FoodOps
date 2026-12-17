// Tiempo de una orden en Cocina. El backend guarda en UTC sin 'Z': se agrega
// para leer la hora correcta (si ya trae zona, se respeta).
export function parseUtc(iso) {
  if (!iso) return null
  const texto = String(iso).replace(' ', 'T')
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(texto) ? texto : `${texto}Z`)
  return Number.isNaN(d.getTime()) ? null : d
}

// Minutos enteros desde iso hasta ahoraMs. ahoraMs tiene que venir de un
// reloj reactivo (KitchenView lo avanza cada segundo): un computed que solo
// lee Date.now() no se vuelve a calcular y el tiempo se queda fijo (con Vue
// 3.4+ se quedaba en 0 desde el 2026-12-15, reporte de Centro del 2026-12-17).
export function minutosDesde(iso, ahoraMs) {
  const d = parseUtc(iso)
  if (!d || !Number.isFinite(ahoraMs)) return 0
  return Math.max(0, Math.floor((ahoraMs - d.getTime()) / 60000))
}
