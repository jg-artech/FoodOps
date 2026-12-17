// Tiempo transcurrido de las órdenes en Cocina. Reporte de Centro
// (2026-12-17): a ratos la tarjeta se quedaba en "0 min" y solo cerrando y
// abriendo la ventana mostraba el tiempo. node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { computed, ref, shallowReactive } from 'vue'

import { minutosDesde, parseUtc } from '../src/utils/tiempoCocina.js'

const MIN = 60000

test('parseUtc lee la hora del backend como UTC', () => {
  assert.equal(parseUtc('2026-12-17T20:00:00').toISOString(), '2026-12-17T20:00:00.000Z')
  assert.equal(parseUtc('2026-12-17 20:00:00.123456').toISOString(), '2026-12-17T20:00:00.123Z')
  // Si ya trae zona no se le agrega otra.
  assert.equal(parseUtc('2026-12-17T20:00:00Z').toISOString(), '2026-12-17T20:00:00.000Z')
  assert.equal(parseUtc('2026-12-17T14:00:00-06:00').toISOString(), '2026-12-17T20:00:00.000Z')
  assert.equal(parseUtc(null), null)
  assert.equal(parseUtc('no es fecha'), null)
})

test('minutosDesde cuenta minutos enteros, nunca negativos', () => {
  const base = Date.parse('2026-12-17T20:00:00Z')
  assert.equal(minutosDesde('2026-12-17T20:00:00', base), 0)
  assert.equal(minutosDesde('2026-12-17T20:00:00', base + 59_999), 0)
  assert.equal(minutosDesde('2026-12-17T20:00:00', base + 7 * MIN + 30_000), 7)
  // Reloj del equipo un poco atrasado respecto al servidor: 0, no negativo.
  assert.equal(minutosDesde('2026-12-17T20:00:00', base - 20_000), 0)
  assert.equal(minutosDesde(null, base), 0)
})

test('el tiempo avanza con el reloj aunque la orden no cambie', () => {
  // Como la tarjeta: el sondeo de cada 2 s cambia el objeto de la orden con
  // los mismos datos, y el reloj de KitchenView avanza.
  const creada = new Date(Date.parse('2026-12-17T20:00:00Z')).toISOString().replace('Z', '')
  const props = shallowReactive({ orden: { created_at: creada, enviada_cocina_at: null } })
  const ahora = ref(Date.parse('2026-12-17T20:00:10Z'))
  const desdeCocina = computed(() => props.orden.enviada_cocina_at || props.orden.created_at)
  const minutos = computed(() => minutosDesde(desdeCocina.value, ahora.value))

  assert.equal(minutos.value, 0)
  for (let s = 0; s < 8 * 60; s += 2) {
    props.orden = { ...props.orden }
    ahora.value += 2000
  }
  assert.equal(minutos.value, 8)

  // Lo que pasaba: un computed que lee Date.now() no se vuelve a calcular
  // cuando los datos de la orden no cambian, y se queda en el valor inicial.
  let llamadas = 0
  const congelado = computed(() => { llamadas++; return desdeCocina.value })
  congelado.value
  for (let i = 0; i < 5; i++) props.orden = { ...props.orden }
  congelado.value
  assert.equal(llamadas, 1)
})

test('la tarjeta de Cocina usa el reloj, no Date.now()', () => {
  const tarjeta = readFileSync(new URL('../src/components/KitchenTicket.vue', import.meta.url), 'utf8')
  const vista = readFileSync(new URL('../src/views/KitchenView.vue', import.meta.url), 'utf8')
  assert.ok(!tarjeta.includes('Date.now()'), 'KitchenTicket no debe leer Date.now() en un computed')
  assert.match(tarjeta, /minutosDesde\(desdeCocina\.value, props\.ahora\)/)
  assert.match(vista, /:ahora="ahora"/)
  assert.match(vista, /ahora\.value = Date\.now\(\)/)
})
