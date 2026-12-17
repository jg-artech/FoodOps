// Transferencias entre tiendas (migración 025). Sin dependencias: node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { resumenIngreso } from '../src/utils/ingresos.js'
import {
  avisoIngresoDeTienda, cantidadesIniciales, cuerpoRecepcion, cuerpoSalida, diferenciasRecepcion, errorRecepcion,
  errorSalida, estadoTransferencia, resumenRecepcion, resumenSalida, salioAntesDeAbrir,
} from '../src/utils/transferencias.js'

const ITEMS = [
  { id: 1, nombre: 'Pollo Entero', unidad: 'unidad' },
  { id: 2, nombre: 'Costilla Lb', unidad: 'lb' },
]

const TRANSFERENCIA = {
  id: 40, origen_punto_id: 8, origen_nombre: 'Jordán', enviado_at: '2026-12-17T22:10:00',
  items: [
    { item_id: 1, nombre: 'Pollo Entero', unidad: 'unidad', enviado: 10, recibido: null },
    { item_id: 2, nombre: 'Costilla Lb', unidad: 'lb', enviado: 4.5, recibido: null },
  ],
}

test('salida: destino, cantidades y cuerpo', () => {
  assert.equal(errorSalida({ destino_punto_id: null, cantidades: { 1: '3' } }, ITEMS), 'Elige a qué tienda va')
  assert.equal(errorSalida({ destino_punto_id: 8, cantidades: {} }, ITEMS), 'Anota la cantidad de al menos un item')
  assert.equal(errorSalida({ destino_punto_id: 8, cantidades: { 2: 'x' } }, ITEMS), 'Cantidad inválida en Costilla Lb')
  const form = { destino_punto_id: 8, cantidades: { 1: '10', 2: '4,5' }, observacion: ' Lo lleva Juan ' }
  assert.equal(errorSalida(form, ITEMS), '')
  assert.deepEqual(cuerpoSalida(form, ITEMS), {
    destino_punto_id: 8, observacion: 'Lo lleva Juan',
    items: [{ item_id: 1, cantidad: 10 }, { item_id: 2, cantidad: 4.5 }],
  })
  const texto = resumenSalida('Jordán', ITEMS, form.cantidades)
  assert.match(texto, /Salida a Jordán:/)
  assert.match(texto, /• Costilla Lb: 4.5 lb/)
  assert.match(texto, /Resta ya en el inventario de esta tienda/)
})

test('recepción: viene con lo enviado y marca las diferencias', () => {
  const cantidades = cantidadesIniciales(TRANSFERENCIA)
  assert.deepEqual(cantidades, { 1: '10', 2: '4.5' })
  assert.equal(errorRecepcion(TRANSFERENCIA, cantidades), '')
  assert.deepEqual(diferenciasRecepcion(TRANSFERENCIA, cantidades), [])

  cantidades[1] = '9'
  cantidades[2] = '0'
  assert.deepEqual(diferenciasRecepcion(TRANSFERENCIA, cantidades).map((d) => [d.nombre, d.enviado, d.recibido]), [
    ['Pollo Entero', 10, 9], ['Costilla Lb', 4.5, 0],
  ])
  assert.deepEqual(cuerpoRecepcion(TRANSFERENCIA, cantidades), {
    items: [{ item_id: 1, cantidad: 9 }, { item_id: 2, cantidad: 0 }], en_apertura: false,
  })
  const texto = resumenRecepcion(TRANSFERENCIA, cantidades)
  assert.match(texto, /Recibir de Jordán:/)
  assert.match(texto, /⚠️ Pollo Entero: mandaron 10, llegó 9\./)
  assert.match(texto, /Suma como ingreso/)
  assert.match(resumenRecepcion(TRANSFERENCIA, cantidades, true), /Ya va en el conteo de apertura: queda recibida sin sumar/)

  cantidades[2] = ''
  assert.equal(errorRecepcion(TRANSFERENCIA, cantidades), 'Anota cuánto llegó de Costilla Lb (0 si no llegó)')
  cantidades[2] = '-1'
  assert.equal(errorRecepcion(TRANSFERENCIA, cantidades), 'Cantidad inválida en Costilla Lb')
})

test('solo se marca "ya en la apertura" si salió antes de abrir la caja', () => {
  assert.equal(salioAntesDeAbrir(TRANSFERENCIA, { abierta_at: '2026-12-18T14:00:00' }), true)
  assert.equal(salioAntesDeAbrir(TRANSFERENCIA, { abierta_at: '2026-12-17T15:00:00.123456' }), false)
  assert.equal(salioAntesDeAbrir(TRANSFERENCIA, null), false)
})

test('estados y aviso de ingreso manual de una tienda con salida en camino', () => {
  assert.equal(estadoTransferencia('en_camino').etiqueta, '🚚 En camino')
  assert.equal(estadoTransferencia('recibida').etiqueta, '✅ Recibida')
  assert.equal(avisoIngresoDeTienda({ origen_tipo: 'tienda', origen_punto_id: 8 }, [TRANSFERENCIA]).includes('#40'), true)
  assert.equal(avisoIngresoDeTienda({ origen_tipo: 'tienda', origen_punto_id: 9 }, [TRANSFERENCIA]), '')
  assert.equal(avisoIngresoDeTienda({ origen_tipo: 'bodega', origen_bodega_id: 1 }, [TRANSFERENCIA]), '')

  const aviso = avisoIngresoDeTienda({ origen_tipo: 'tienda', origen_punto_id: 8 }, [TRANSFERENCIA])
  const texto = resumenIngreso('Jordán', ITEMS, { 1: '10' }, [], [aviso])
  assert.match(texto, /registró la salida #40/)
  // Sin pedidos, no agrega la línea de "Pedidos de reabastecimiento".
  assert.doesNotMatch(texto, /Pedidos de reabastecimiento/)
})

test('rutas y columnas', () => {
  const router = readFileSync(new URL('../src/router.js', import.meta.url), 'utf8')
  assert.match(router, /path: '\/caja\/salidas', component: SalidasView, meta: \{ requiresAuth: true, roles: ROLES_CAJA \}/)
  const stock = readFileSync(new URL('../src/views/StockView.vue', import.meta.url), 'utf8')
  assert.match(stock, />Ingreso<\/th>\s*<th[^>]*>Salida<\/th>/)
  const reporte = readFileSync(new URL('../src/views/ReporteCierreView.vue', import.meta.url), 'utf8')
  assert.match(reporte, /Ingreso<\/th>\s*<th class="text-right">Salida<\/th><th class="text-right">Consumo/)
})
