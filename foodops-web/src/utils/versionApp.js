// Versión del frontend en el pie de página y en Cocina (pedido de Jorge,
// 2026-12-19): para ver de un vistazo qué versión corre cada celular,
// tablet o computadora y si coincide con la de producción. La inyecta
// vite.config.js al compilar (commit y su fecha); fuera de Vite, 'dev'.
/* global __APP_VERSION__, __APP_FECHA__ */
export const VERSION_APP = typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : 'dev'
export const FECHA_VERSION = typeof __APP_FECHA__ !== 'undefined' ? __APP_FECHA__ : ''

export function textoVersion(version = VERSION_APP, fecha = FECHA_VERSION) {
  return fecha ? `versión ${version} · ${fecha}` : `versión ${version}`
}
