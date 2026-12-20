// Pantalla del repartidor (2026-12-19). node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { alternarElegida, conservarElegidas } from '../src/utils/reparto.js'
import { ROLES_SOLO_REPARTO, RUTAS_SOLO_REPARTO, rutaInicio } from '../src/permisos.js'

test('ninguna orden viene marcada y al refrescar se conservan solo las marcadas que siguen', () => {
  const ordenes = [{ id: 1 }, { id: 2 }, { id: 3 }]
  assert.deepEqual(conservarElegidas([], ordenes), [])
  // La 2 ya se entregó (salió de la lista); la 4 es nueva y llega sin marcar.
  assert.deepEqual(conservarElegidas([1, 2], [{ id: 1 }, { id: 3 }, { id: 4 }]), [1])
  assert.deepEqual(conservarElegidas(null, ordenes), [])
})

test('marcar y desmarcar una orden', () => {
  assert.deepEqual(alternarElegida([], 5), [5])
  assert.deepEqual(alternarElegida([5, 6], 5), [6])
  assert.deepEqual(alternarElegida(undefined, 7), [7])
})

test('el repartidor entra directo a su pantalla y solo navega por ella', () => {
  assert.deepEqual(ROLES_SOLO_REPARTO, ['repartidor'])
  assert.deepEqual(RUTAS_SOLO_REPARTO, ['/reparto'])
  assert.equal(rutaInicio({ rol: 'repartidor' }), '/reparto')
  assert.equal(rutaInicio({ rol: 'tomador_orden' }), '/pos')
  assert.equal(rutaInicio({ rol: 'resp_tienda' }), '/dashboard')
  const router = readFileSync(new URL('../src/router.js', import.meta.url), 'utf8')
  assert.match(router, /path: '\/reparto', component: RepartoView, meta: \{ requiresAuth: true, roles: ROLES_SOLO_REPARTO \}/)
  assert.match(router, /ROLES_SOLO_REPARTO\.includes\(usuario\?\.rol\) && !RUTAS_SOLO_REPARTO\.includes\(to\.path\)/)
  const nav = readFileSync(new URL('../src/components/NavBar.vue', import.meta.url), 'utf8')
  assert.match(nav, /tieneRol\(auth\.user, ROLES_SOLO_REPARTO\) \? \[\{ to: '\/reparto', label: '🛵 Reparto' \}\]/)
})

test('la pantalla arranca sin marcas y no marca las órdenes nuevas', () => {
  const vista = readFileSync(new URL('../src/views/RepartoView.vue', import.meta.url), 'utf8')
  assert.match(vista, /const elegidas = ref\(\[\]\)/)
  assert.match(vista, /elegidas\.value = conservarElegidas\(elegidas\.value, ordenes\.value\)/)
})

test('totales de mis entregas: valor de las órdenes y entregado, sin las rechazadas', async () => {
  const { totalesEntregas } = await import('../src/utils/reparto.js')
  const entregas = [
    { estado: 'confirmada', ordenes: [{ total: 35, recibido: 50 }, { total: 90.1, recibido: 100 }] },
    { estado: 'pendiente', ordenes: [{ total: 0.2, recibido: 0.2 }] },
    { estado: 'rechazada', ordenes: [{ total: 80, recibido: 100 }] },
  ]
  assert.deepEqual(totalesEntregas(entregas), { ordenes: 3, total: 125.3, entregado: 150.2 })
  assert.deepEqual(totalesEntregas([]), { ordenes: 0, total: 0, entregado: 0 })
})

test('el detalle se abre solo con la lista corta y respeta la elección', async () => {
  const { detalleAbierto, MAX_ORDENES_DETALLE_ABIERTO } = await import('../src/utils/reparto.js')
  const conOrdenes = (n) => [{ ordenes: Array.from({ length: n }, (_, i) => ({ id: i })) }]
  assert.equal(MAX_ORDENES_DETALLE_ABIERTO, 5)
  assert.equal(detalleAbierto(null, conOrdenes(5)), true)
  assert.equal(detalleAbierto(null, conOrdenes(6)), false)
  assert.equal(detalleAbierto(true, conOrdenes(20)), true)
  assert.equal(detalleAbierto(false, conOrdenes(1)), false)
})

test('motivo del aviso cuando Reparto no puede cargar', async () => {
  const { motivoErrorCarga } = await import('../src/utils/reparto.js')
  assert.equal(motivoErrorCarga(new Error('Network Error')), 'sin conexión con el sistema')
  assert.equal(motivoErrorCarga({ response: { status: 502, data: '<html>' } }), 'el sistema no respondió (error 502)')
  assert.equal(motivoErrorCarga({ response: { status: 500, data: { detail: 'Traceback…' } } }), 'el sistema no respondió (error 500)')
  assert.equal(motivoErrorCarga({ response: { status: 403, data: { detail: 'No autorizado' } } }), 'No autorizado')
  assert.equal(motivoErrorCarga({ response: { status: 404, data: {} } }), 'error 404')
  assert.equal(motivoErrorCarga(undefined), 'sin conexión con el sistema')
})
