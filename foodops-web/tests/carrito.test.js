// Carrito de Nueva orden: editar lo elegido de una línea sin agregar otra
// (pedido de Centro, 2026-12-13). Sin dependencias: node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'

import {
  agregarEntrada, agregarEntradas, armarEntrada, cambiarCantidad, conteoInicial, entradasDesdeUnidades,
  errorConteo, etiquetaComponentesElegidos, reemplazarEntrada, repartirPorUnidad,
} from '../src/utils/carrito.js'

const COMBO = { id: 7, nombre: 'Combo Familiar', precio: 95 }
const PEPSI = { item_id: 21, nombre: 'Pepsi 1.75L' }
const MIRINDA = { item_id: 22, nombre: 'Mirinda 1.75L' }
const ARROZ = { item_id: 31, nombre: 'Arroz con Verduras (porción)' }
const ENSALADA = { item_id: 32, nombre: 'Ensalada Rusa (porción)' }
const PAPAS = { item_id: 33, nombre: 'Papas (porción)' }

// Como el selector del Combo Familiar: bebida (elige 1) y 2 guarniciones.
const BEBIDA = { key: 'g0', tipo: 'radio', label: 'Bebida', items: [PEPSI, MIRINDA], min: 1, max: 1 }
const GUARNICIONES = { key: 'g1', tipo: 'multi', label: 'Guarniciones', items: [ARROZ, ENSALADA, PAPAS], min: 2, max: 2 }
const SECCIONES = [BEBIDA, GUARNICIONES]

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
  const c = conteoInicial(SECCIONES, 1, [MIRINDA, ARROZ, ARROZ])
  assert.deepEqual(c, { g0: { 21: 0, 22: 1 }, g1: { 31: 2, 32: 0, 33: 0 } })
  const c2 = conteoInicial(SECCIONES, 1, [PEPSI, ARROZ, ENSALADA])
  assert.deepEqual(c2, { g0: { 21: 1, 22: 0 }, g1: { 31: 1, 32: 1, 33: 0 } })
})

test('el selector respeta el máximo del grupo y lo que ya no está en la receta', () => {
  const c = conteoInicial(SECCIONES, 1, [{ item_id: 99, nombre: 'Ya no existe' }, ARROZ, ARROZ, ARROZ])
  assert.deepEqual(c.g0, { 21: 1, 22: 0 }, 'sin bebida elegida, la primera opción')
  assert.deepEqual(c.g1, { 31: 2, 32: 0, 33: 0 })
})

test('los opcionales quedan marcados solo si se habían elegido', () => {
  const CHIRMOL = { item_id: 41, nombre: 'Chirmol' }
  const JALAPENO = { item_id: 42, nombre: 'Jalapeño' }
  const secciones = [...SECCIONES,
    { key: 'o2', tipo: 'opcional', label: 'Chirmol', items: [CHIRMOL], min: 0, max: 1 },
    { key: 'o3', tipo: 'opcional', label: 'Jalapeño', items: [JALAPENO], min: 0, max: 1 }]
  const c = conteoInicial(secciones, 1, [PEPSI, CHIRMOL, ARROZ, PAPAS])
  assert.deepEqual([c.o2, c.o3], [{ 41: 1 }, { 42: 0 }])
  // Al agregar, vienen marcados para todos.
  const nuevo = conteoInicial(secciones, 3)
  assert.deepEqual([nuevo.o2, nuevo.o3, nuevo.g0], [{ 41: 3 }, { 42: 3 }, { 21: 3, 22: 0 }])
})

// ---------------------------------------------------------------------------
// Varios iguales en una sola ventana (pedido de Centro, 2026-12-15)
// ---------------------------------------------------------------------------

// 3 Combo Familiar: 2 Pepsi y 1 Mirinda; 3 Arroz, 2 Ensalada y 1 Papas.
const TRES = { g0: { 21: 2, 22: 1 }, g1: { 31: 3, 32: 2, 33: 1 } }

test('el total elegido se reparte entre los combos, cada uno completo', () => {
  assert.equal(errorConteo(SECCIONES, TRES, 3), null)
  const unidades = repartirPorUnidad(SECCIONES, TRES, 3)
  assert.equal(unidades.length, 3)
  for (const u of unidades) {
    assert.equal(u.filter((c) => BEBIDA.items.includes(c)).length, 1, 'una bebida cada uno')
    assert.equal(u.filter((c) => GUARNICIONES.items.includes(c)).length, 2, 'dos guarniciones cada uno')
  }
  const todos = unidades.flat().map((c) => c.item_id).sort()
  assert.deepEqual(todos, [21, 21, 22, 31, 31, 31, 32, 32, 33], 'nada se pierde ni se duplica')
})

test('los combos que quedan iguales van en la misma línea', () => {
  const entradas = entradasDesdeUnidades(COMBO, null, repartirPorUnidad(SECCIONES, TRES, 3))
  assert.deepEqual(entradas.map((e) => [e.nombre, e.cantidad]), [
    ['Combo Familiar (Pepsi 1.75L, Arroz con Verduras (porción), Ensalada Rusa (porción))', 2],
    ['Combo Familiar (Mirinda 1.75L, Arroz con Verduras (porción), Papas (porción))', 1],
  ])
  let cart = agregarEntradas([], entradas)
  assert.equal(total(cart), 285)
  // Otro igual a una línea suma en esa.
  cart = agregarEntradas(cart, entradasDesdeUnidades(COMBO, null, [[MIRINDA, ARROZ, PAPAS]]))
  assert.deepEqual(cart.map((e) => e.cantidad), [2, 2])
})

test('subir la cantidad con uno ya elegido lo repite para todos', () => {
  const uno = conteoInicial(SECCIONES, 1, [MIRINDA, ARROZ, PAPAS])
  const tres = cambiarCantidad(SECCIONES, uno, 1, 3)
  assert.deepEqual(tres, { g0: { 21: 0, 22: 3 }, g1: { 31: 3, 32: 0, 33: 3 } })
  assert.deepEqual(cambiarCantidad(SECCIONES, tres, 3, 2), { g0: { 21: 0, 22: 2 }, g1: { 31: 2, 32: 0, 33: 2 } })
})

test('al bajar la cantidad la bebida queda completa y las guarniciones dentro del tope', () => {
  const dos = cambiarCantidad(SECCIONES, TRES, 3, 2)
  assert.deepEqual(dos.g0, { 21: 1, 22: 1 })
  assert.equal(Object.values(dos.g1).reduce((a, b) => a + b, 0), 4)
  assert.equal(errorConteo(SECCIONES, dos, 2), null)
  // Al subir sin repetir, la bebida se completa con la que más tiene.
  const cuatro = cambiarCantidad(SECCIONES, dos, 2, 4)
  assert.equal(cuatro.g0[21] + cuatro.g0[22], 4)
  assert.match(errorConteo(SECCIONES, cuatro, 4), /Guarniciones: elige al menos 8 \(llevas 4\)/)
})

test('no se confirma con la bebida o las guarniciones incompletas', () => {
  const falta = { g0: { 21: 1, 22: 1 }, g1: { 31: 3, 32: 2, 33: 1 } }
  assert.equal(errorConteo(SECCIONES, falta, 3), 'Bebida: elige 3 (llevas 2)')
  assert.equal(errorConteo(SECCIONES, { ...TRES, g1: { 31: 5, 32: 0, 33: 0 } }, 3),
    'Guarniciones: elige al menos 6 (llevas 5)')
})

test('cambiar una línea de varios puede dejarla en dos líneas, en su lugar', () => {
  let cart = agregarEntradas([], entradasDesdeUnidades(COMBO, null, [[MIRINDA, ARROZ, PAPAS]]))
  cart = agregarEntradas(cart, entradasDesdeUnidades(COMBO, null, [
    [PEPSI, ARROZ, ENSALADA], [PEPSI, ARROZ, ENSALADA], [PEPSI, ARROZ, ENSALADA]]))
  assert.deepEqual(cart.map((e) => e.cantidad), [1, 3])
  // La línea de 3 se corrige a 2 con Pepsi y 1 con Mirinda: esa se suma a
  // la primera línea, que ya era igual.
  const conteo = conteoInicial(SECCIONES, 3, Array(3).fill([PEPSI, ARROZ, ENSALADA]).flat())
  assert.deepEqual(conteo, { g0: { 21: 3, 22: 0 }, g1: { 31: 3, 32: 3, 33: 0 } })
  const corregido = { g0: { 21: 2, 22: 1 }, g1: { 31: 3, 32: 2, 33: 1 } }
  const entradas = entradasDesdeUnidades(COMBO, null, repartirPorUnidad(SECCIONES, corregido, 3))
  const editado = reemplazarEntrada(cart, cart[1].cartKey, entradas)
  assert.deepEqual(editado.map((e) => [e.cartKey, e.cantidad]), [[cart[0].cartKey, 2], [cart[1].cartKey, 2]])
  assert.equal(total(editado), 380)
  assert.deepEqual(cart.map((e) => e.cantidad), [1, 3], 'no modifica el carrito original')
})
