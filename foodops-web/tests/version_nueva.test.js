// Aviso de versión nueva (2026-12-19). node --test, con un registerSW falso.
import { test, beforeEach } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import {
  ESPERA_RECARGA_MS, INTERVALO_REVISION_MS, _reiniciarAvisoVersion, actualizarVersion, hayVersionNueva,
  iniciarAvisoVersion,
} from '../src/utils/versionNueva.js'

function montar() {
  const st = { recargas: 0, intervalos: [], timeouts: [], oyentes: {}, updates: 0, skipWaiting: 0, opciones: null }
  const documento = {
    visibilityState: 'hidden',
    addEventListener: (ev, f) => { st.oyentes[ev] = f },
  }
  const registerSW = (opciones) => {
    st.opciones = opciones
    return () => { st.skipWaiting++ }
  }
  iniciarAvisoVersion(registerSW, {
    recargar: () => { st.recargas++ },
    setInterval: (f, ms) => st.intervalos.push({ f, ms }),
    setTimeout: (f, ms) => st.timeouts.push({ f, ms }),
    documento,
    enLinea: () => true,
  })
  const registro = { installing: null, update: () => { st.updates++; return Promise.resolve() } }
  st.opciones.onRegisteredSW('/sw.js', registro)
  return { st, documento, registro }
}

beforeEach(() => _reiniciarAvisoVersion())

test('registra el service worker en modo aviso y revisa cada 5 minutos y al volver a la pestaña', () => {
  const { st, documento, registro } = montar()
  assert.equal(st.opciones.immediate, true)
  assert.equal(st.intervalos.length, 1)
  assert.equal(st.intervalos[0].ms, INTERVALO_REVISION_MS)
  assert.equal(INTERVALO_REVISION_MS, 5 * 60 * 1000)
  st.intervalos[0].f()
  assert.equal(st.updates, 1)
  documento.visibilityState = 'visible'
  st.oyentes.visibilitychange()
  assert.equal(st.updates, 2)
  // Mientras se instala otra, no se vuelve a pedir.
  registro.installing = {}
  st.intervalos[0].f()
  assert.equal(st.updates, 2)
})

test('con versión nueva sale el aviso y no recarga hasta que tocan Actualizar', () => {
  const { st } = montar()
  assert.equal(hayVersionNueva.value, false)
  st.opciones.onNeedRefresh()
  assert.equal(hayVersionNueva.value, true)
  assert.equal(st.recargas, 0)

  actualizarVersion()
  assert.equal(st.skipWaiting, 1)
  // Al tomar el control la versión nueva, recarga esta pantalla.
  st.opciones.onNeedReload()
  assert.equal(st.recargas, 1)
  // Y si no llegara a tomar el control, recarga igual después de esperar.
  assert.equal(st.timeouts[0].ms, ESPERA_RECARGA_MS)
})

test('si la aceptó otra pestaña, esta solo avisa y recarga al tocar Actualizar', () => {
  const { st } = montar()
  st.opciones.onNeedReload()
  assert.equal(hayVersionNueva.value, true)
  assert.equal(st.recargas, 0)
  actualizarVersion()
  assert.equal(st.recargas, 1)
  assert.equal(st.skipWaiting, 0)
})

test('la app usa el modo con aviso, no la recarga automática', () => {
  const config = readFileSync(new URL('../vite.config.js', import.meta.url), 'utf8')
  const main = readFileSync(new URL('../src/main.js', import.meta.url), 'utf8')
  const app = readFileSync(new URL('../src/App.vue', import.meta.url), 'utf8')
  assert.match(config, /registerType: 'prompt'/)
  assert.match(main, /iniciarAvisoVersion\(registerSW\)/)
  assert.ok(!main.includes('controllerchange'), 'main.js no debe recargar solo al cambiar el service worker')
  assert.match(app, /<AvisoVersionNueva \/>/)
})
