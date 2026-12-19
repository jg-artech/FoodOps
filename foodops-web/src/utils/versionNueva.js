// Aviso de versión nueva (pedido de Jorge, 2026-12-19). Después de un
// despliegue, una pantalla abierta seguía con el código anterior hasta que
// alguien la recargaba (vendedor1 no veía las órdenes en espera de otros).
// No se recarga sola: un vendedor podría perder la orden que está tomando.
// Se revisa cada pocos minutos y al volver a la pestaña; si hay versión
// nueva sale un aviso, y al tocar "Actualizar" se activa y se recarga.
import { ref } from 'vue'

export const INTERVALO_REVISION_MS = 5 * 60 * 1000
// Si el service worker nuevo no toma el control en este tiempo, se recarga
// igual: al cargar, el aviso vuelve a salir si sigue en espera.
export const ESPERA_RECARGA_MS = 4000

export const hayVersionNueva = ref(false)

let actualizarSW = null
let aceptada = false
let yaActiva = false
let entorno = null

// registerSW: el de 'virtual:pwa-register' (modo prompt). env: ventana,
// documento y navegador, reemplazables en las pruebas.
export function iniciarAvisoVersion(registerSW, env = {}) {
  entorno = {
    recargar: env.recargar || (() => window.location.reload()),
    setInterval: env.setInterval || ((f, ms) => setInterval(f, ms)),
    setTimeout: env.setTimeout || ((f, ms) => setTimeout(f, ms)),
    documento: env.documento || (typeof document !== 'undefined' ? document : null),
    enLinea: env.enLinea || (() => typeof navigator === 'undefined' || navigator.onLine !== false),
    intervaloMs: env.intervaloMs || INTERVALO_REVISION_MS,
  }
  actualizarSW = registerSW({
    immediate: true,
    // Hay una versión nueva instalada y esperando.
    onNeedRefresh() {
      hayVersionNueva.value = true
    },
    // La versión nueva ya tomó el control: si la aceptó esta pantalla, se
    // recarga; si la aceptó otra pestaña, solo se avisa.
    onNeedReload() {
      yaActiva = true
      if (aceptada) entorno.recargar()
      else hayVersionNueva.value = true
    },
    onRegisteredSW(_url, registro) {
      if (!registro) return
      const revisar = () => {
        if (registro.installing || !entorno.enLinea()) return
        Promise.resolve(registro.update()).catch(() => {})
      }
      entorno.setInterval(revisar, entorno.intervaloMs)
      entorno.documento?.addEventListener('visibilitychange', () => {
        if (entorno.documento.visibilityState === 'visible') revisar()
      })
    },
  })
}

// Botón "Actualizar" del aviso.
export function actualizarVersion() {
  if (!entorno) return
  aceptada = true
  if (yaActiva || !actualizarSW) {
    entorno.recargar()
    return
  }
  actualizarSW(true)
  entorno.setTimeout(() => entorno.recargar(), ESPERA_RECARGA_MS)
}

// Solo para las pruebas.
export function _reiniciarAvisoVersion() {
  hayVersionNueva.value = false
  actualizarSW = null
  aceptada = false
  yaActiva = false
  entorno = null
}
