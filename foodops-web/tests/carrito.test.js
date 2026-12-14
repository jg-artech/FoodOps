// Carrito de Nueva orden: editar lo elegido de una línea sin agregar otra
// (pedido de Centro, 2026-12-13). Sin dependencias: node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'

import {
  agregarEntrada, armarEntrada, etiquetaComponentesElegidos, reemplazarEntrada, repartirSeleccion,
} from '../src/utils/carrito.js'

const COMBO = { id: 7, nombre: 'Combo Familiar', precio: 95 }
const PEPSI = { item_id: 21, nombre: 'Pepsi 1.75L' }
const MIRINDA = { item_id: 22, nombre: 'Mirinda 1.75L' }
const ARROZ = { item_id: 31, nombre: 'Arroz con Verduras (porción)' }
const ENSALADA = { item_id: 32, nombre: 'Ensalada Rusa (porción)' }
const PAPAS = { item_id: 33, nombre: 'Papas (porción)' }

// Como el selector del Combo Familiar: bebida (elige 1) y 2 guarniciones.
const GRUPOS = {
  gruposRadio: [{ gi: 0, items: [PEPSI, MIRINDA], max: 1 }],
  gruposCheckbox: [],
  gruposMulti: [{ gi: 1, items: [ARROZ, ENSALADA, PAPAS], max: 2 }],
}

// El carrito de la captura de Centro: dos combos con elecciones distintas.
function carritoDeLaCaptura() {
  let cart = []
  cart = agregarEntrada(cart, armarEntrada(COMBO, null, [PEPSI, ARROZ, ENSALADA]))
  cart = agregarEntrada(cart, armarEntrada(COMBO, null, [MIRINDA, ARROZ, ARROZ]))
  return cart
}
const total = (cart) => cart.reduce((s, i) => s + i.cantidad * i.precio, 0)

test('el nombre de la línea agrupa las elecciones repetidas', () => {
  assert.deepEqual(etiquetaComponentesElegidos([MIRINDA, ARROZ, ARROZ]), ['Mirinda 1.75L', '2x Arroz con Verduras (porción)'])
  assert.equal(armarEntrada(COMBO, null, [MIRINDA, ARROZ, ARROZ]).nombre,
    'Combo Familiar (Mirinda 1.75L, 2x Arroz con Verduras (porción))')
  assert.equal(armarEntrada(COMBO, null, []).nombre, 'Combo Familiar')
})

test('agregar la misma combinación suma en la misma línea', () => {
  let cart = carritoDeLaCaptura()
  cart = agregarEntrada(cart, armarEntrada(COMBO, null, [ARROZ, PEPSI, ENSALADA]))
  assert.equal(cart.length, 2)
  assert.equal(cart[0].cantidad, 2)
})

test('cambiar lo elegido no agrega otra línea ni cambia el total', () => {
  const cart = carritoDeLaCaptura()
  const editado = reemplazarEntrada(cart, cart[0].cartKey, armarEntrada(COMBO, null, [MIRINDA, PAPAS, ENSALADA]))
  assert.equal(editado.length, 2)
  assert.equal(total(editado), 190)
  assert.equal(editado[0].nombre, 'Combo Familiar (Mirinda 1.75L, Papas (porción), Ensalada Rusa (porción))')
  assert.deepEqual(editado[0].componentesSeleccionados, [MIRINDA, PAPAS, ENSALADA])
  assert.equal(editado[1].cartKey, cart[1].cartKey, 'la otra línea no cambia')
  assert.equal(cart[0].nombre.includes('Pepsi'), true, 'no modifica el carrito original')
})

test('cambiar lo elegido conserva la cantidad y el lugar de la línea', () => {
  let cart = carritoDeLaCaptura()
  cart = agregarEntrada(cart, armarEntrada(COMBO, null, [MIRINDA, ARROZ, ARROZ]))
  const editado = reemplazarEntrada(cart, cart[1].cartKey, armarEntrada(COMBO, null, [PEPSI, PAPAS, PAPAS]))
  assert.equal(editado[1].cantidad, 2)
  assert.equal(editado[1].nombre, 'Combo Familiar (Pepsi 1.75L, 2x Papas (porción))')
  assert.equal(total(editado), 285)
})

test('si queda igual a otra línea, se suman en esa', () => {
  const cart = carritoDeLaCaptura()
  const editado = reemplazarEntrada(cart, cart[1].cartKey, armarEntrada(COMBO, null, [ENSALADA, PEPSI, ARROZ]))
  assert.equal(editado.length, 1)
  assert.equal(editado[0].cantidad, 2)
  assert.equal(total(editado), 190)
})

test('guardar sin cambiar nada deja el carrito igual', () => {
  const cart = carritoDeLaCaptura()
  const editado = reemplazarEntrada(cart, cart[0].cartKey, armarEntrada(COMBO, null, [ENSALADA, ARROZ, PEPSI]))
  assert.deepEqual(editado.map((i) => [i.cartKey, i.cantidad]), cart.map((i) => [i.cartKey, i.cantidad]))
})

test('una línea que ya no está no cambia el carrito', () => {
  const cart = carritoDeLaCaptura()
  assert.equal(reemplazarEntrada(cart, 'item-99', armarEntrada(COMBO, null, [PEPSI])), cart)
})

test('el selector abre con lo que la línea ya tenía elegido', () => {
  const r = repartirSeleccion(GRUPOS, [MIRINDA, ARROZ, ARROZ])
  assert.deepEqual(r.radio, { 0: MIRINDA.item_id })
  assert.deepEqual(r.multi[1].map((i) => i.item_id), [ARROZ.item_id, ARROZ.item_id])
  const r2 = repartirSeleccion(GRUPOS, [PEPSI, ARROZ, ENSALADA])
  assert.deepEqual(r2.radio, { 0: PEPSI.item_id })
  assert.deepEqual(r2.multi[1].map((i) => i.item_id), [ARROZ.item_id, ENSALADA.item_id])
})

test('el selector respeta el máximo del grupo y lo que ya no está en la receta', () => {
  const r = repartirSeleccion(GRUPOS, [{ item_id: 99, nombre: 'Ya no existe' }, ARROZ, ARROZ, ARROZ])
  assert.deepEqual(r.radio, { 0: PEPSI.item_id }, 'sin bebida elegida, la primera opción')
  assert.equal(r.multi[1].length, 2)
})

test('los opcionales quedan marcados solo si se habían elegido', () => {
  const CHIRMOL = { item_id: 41, nombre: 'Chirmol' }
  const JALAPENO = { item_id: 42, nombre: 'Jalapeño' }
  const grupos = { ...GRUPOS, gruposCheckbox: [CHIRMOL, JALAPENO] }
  const r = repartirSeleccion(grupos, [PEPSI, CHIRMOL, ARROZ, PAPAS])
  assert.deepEqual(r.checkbox, { 41: true, 42: false })
})
