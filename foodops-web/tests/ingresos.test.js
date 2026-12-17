// Ingresos de inventario por tienda (migración 024). Sin dependencias: node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { ROLES_CAJA } from '../src/permisos.js'
import {
  cantidadDe, cuerpoIngreso, errorIngreso, iconoOrigen, itemsEnPedidos, lineasIngreso, resumenIngreso, tituloPedido,
} from '../src/utils/ingresos.js'

const ITEMS = [
  { id: 1, nombre: 'Pollo Entero', unidad: 'unidad' },
  { id: 2, nombre: 'Costilla Lb', unidad: 'lb' },
  { id: 3, nombre: 'Vasito', unidad: 'unidad' },
]

function form(extra = {}) {
  return { origen_tipo: 'bodega', origen_bodega_id: 1, origen_punto_id: null, origen_detalle: '', observacion: '',
    cantidades: {}, ...extra }
}

test('cantidad: acepta coma decimal y vacío es cero', () => {
  assert.equal(cantidadDe('12'), 12)
  assert.equal(cantidadDe('12,5'), 12.5)
  assert.equal(cantidadDe(' 3.25 '), 3.25)
  assert.equal(cantidadDe(''), 0)
  assert.equal(cantidadDe(undefined), 0)
  assert.ok(Number.isNaN(cantidadDe('-4')))
  assert.ok(Number.isNaN(cantidadDe('1.234')))
  assert.ok(Number.isNaN(cantidadDe('abc')))
})

test('solo van las líneas con cantidad, en el orden de los items', () => {
  const lineas = lineasIngreso(ITEMS, { 3: '5', 1: '40', 2: '' })
  assert.deepEqual(lineas.map((l) => [l.item.id, l.cantidad]), [[1, 40], [3, 5]])
})

test('errores del formulario', () => {
  assert.equal(errorIngreso(form({ origen_tipo: null }), ITEMS), 'Elige de dónde viene')
  assert.equal(errorIngreso(form({ origen_tipo: 'tienda' }), ITEMS), 'Elige la tienda de donde viene')
  assert.match(errorIngreso(form({ origen_tipo: 'otro', origen_detalle: 'ab' }), ITEMS), /al menos 3/)
  assert.equal(errorIngreso(form(), ITEMS), 'Anota la cantidad de al menos un item')
  assert.equal(errorIngreso(form({ cantidades: { 2: '1,2,3' } }), ITEMS), 'Cantidad inválida en Costilla Lb')
  assert.equal(errorIngreso(form({ cantidades: { 1: '40' } }), ITEMS), '')
})

test('cuerpo del POST según el origen', () => {
  assert.deepEqual(cuerpoIngreso(form({ cantidades: { 1: '40', 2: '25,5' }, observacion: ' Mañana ' }), ITEMS), {
    origen_tipo: 'bodega', origen_bodega_id: 1, observacion: 'Mañana',
    items: [{ item_id: 1, cantidad: 40 }, { item_id: 2, cantidad: 25.5 }],
  })
  assert.deepEqual(cuerpoIngreso(form({ origen_tipo: 'tienda', origen_punto_id: 8, cantidades: { 1: '6' } }), ITEMS), {
    origen_tipo: 'tienda', origen_punto_id: 8, items: [{ item_id: 1, cantidad: 6 }],
  })
  assert.deepEqual(
    cuerpoIngreso(form({ origen_tipo: 'otro', origen_detalle: ' Mercado ', cantidades: { 3: '100' } }), ITEMS),
    { origen_tipo: 'otro', origen_detalle: 'Mercado', items: [{ item_id: 3, cantidad: 100 }] },
  )
})

test('resumen para confirmar e íconos', () => {
  const texto = resumenIngreso('Centro de distribución', ITEMS, { 1: '40', 2: '25.5' })
  assert.match(texto, /Ingreso desde Centro de distribución/)
  assert.match(texto, /• Pollo Entero: 40 unidad/)
  assert.match(texto, /• Costilla Lb: 25.5 lb/)
  assert.equal(iconoOrigen('bodega'), '🏭')
  assert.equal(iconoOrigen('tienda'), '🏪')
})

const PEDIDOS = [
  { id: 12, responsable_tipo: 'POLLO', fecha_envio: '2026-12-17', items: [{ item_id: 1, nombre: 'Pollo Entero', cantidad: 30, unidad: 'unidad' }] },
  { id: 15, responsable_tipo: null, fecha_envio: null, items: [{ item_id: 1 }, { item_id: 2 }] },
]

test('título del pedido por recibir', () => {
  assert.equal(tituloPedido(PEDIDOS[0]), 'Pedido #12 de Abastecimiento (pollo) · enviado el 2026-12-17')
  assert.equal(tituloPedido(PEDIDOS[1]), 'Pedido #15')
  assert.equal(tituloPedido({ id: 3, responsable_tipo: 'DESECHABLE_SALSA' }), 'Pedido #3 de Abastecimiento (desechables y salsas)')
})

test('avisa de los items que vienen en un pedido por recibir', () => {
  assert.deepEqual(itemsEnPedidos(PEDIDOS, ITEMS, { 1: '30', 2: '4', 3: '9' }), [
    { nombre: 'Pollo Entero', pedidos: [12, 15] },
    { nombre: 'Costilla Lb', pedidos: [15] },
  ])
  assert.deepEqual(itemsEnPedidos([], ITEMS, { 1: '30' }), [])

  const texto = resumenIngreso('Centro de distribución', ITEMS, { 1: '30' }, PEDIDOS)
  assert.match(texto, /⚠️ Pollo Entero viene en el pedido #12, #15 por recibir\./)
  assert.match(texto, /anotarlo aquí lo sumaría dos veces/)
  assert.doesNotMatch(resumenIngreso('Otro', ITEMS, { 3: '5' }, PEDIDOS), /⚠️/)
})

test('el aviso de Ingresos lleva a la pestaña de confirmados', () => {
  const vista = readFileSync(new URL('../src/views/IngresosView.vue', import.meta.url), 'utf8')
  assert.match(vista, /to="\/caja\/pedidos-reabastecimiento\?estado=confirmado"/)
  const pedidos = readFileSync(new URL('../src/views/PedidosReabastecimientoView.vue', import.meta.url), 'utf8')
  assert.match(pedidos, /route\.query\.estado/)
})

test('la ruta /caja/ingresos es de los roles de caja', () => {
  const router = readFileSync(new URL('../src/router.js', import.meta.url), 'utf8')
  assert.match(router, /path: '\/caja\/ingresos', component: IngresosView, meta: \{ requiresAuth: true, roles: ROLES_CAJA \}/)
  assert.deepEqual(ROLES_CAJA, ['resp_tienda', 'gerente_general', 'admin'])
})
