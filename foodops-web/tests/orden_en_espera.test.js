// Orden en espera (migración 023): el cliente paga al llegar a recogerla.
// Sin dependencias: node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'

import {
  cuerpoEnvio, enEsperaVisibles, errorEnvio, estaPagada, metodosPara, puedeEnviarACocina, puedeLiberar,
  vueltoEnvio,
} from '../src/utils/ordenEnEspera.js'

const vendedor = { user_id: 10, rol: 'tomador_orden' }
const otroVendedor = { user_id: 11, rol: 'tomador_orden' }
const responsable = { user_id: 20, rol: 'resp_tienda' }
const cocinero = { user_id: 30, rol: 'cocinero' }
const admin = { user_id: 1, rol: 'admin' }

const propia = { id: 1, estado: 'en_espera', estado_cobro: 'en_espera', tomada_por: 10, created_at: '2026-12-15 18:10:00' }
const ajena = { id: 2, estado: 'en_espera', estado_cobro: 'en_espera', tomada_por: 11, created_at: '2026-12-15 17:50:00' }
const enviada = { id: 3, estado: 'pendiente', estado_cobro: 'cobrada', tomada_por: 10, created_at: '2026-12-15 17:00:00' }
// Pagada y retenida: el cliente la quiere más tarde.
const pagada = { id: 4, estado: 'en_espera', estado_cobro: 'pendiente_recibir', tomada_por: 10, created_at: '2026-12-15 17:30:00' }

test('la cobra cualquier vendedor o un responsable; nadie cobra una que ya salió', () => {
  assert.equal(puedeEnviarACocina(vendedor, propia), true)
  // El cliente llega con cualquier vendedor (decisión de Jorge, 2026-12-19).
  assert.equal(puedeEnviarACocina(otroVendedor, propia), true)
  assert.equal(puedeEnviarACocina(cocinero, propia), false)
  assert.equal(puedeEnviarACocina(responsable, propia), true)
  assert.equal(puedeEnviarACocina(responsable, enviada), false)
  assert.equal(puedeEnviarACocina(null, propia), false)
})

test('el vendedor ve las que esperan pago y sus pagadas; el responsable, todas; las más viejas primero', () => {
  // Pagada por otro vendedor y retenida: la envía el responsable, no se ve.
  const pagadaAjena = { ...pagada, id: 5, tomada_por: 11 }
  const todas = [propia, ajena, enviada, pagada, pagadaAjena]
  assert.deepEqual(enEsperaVisibles(todas, vendedor).map((o) => o.id), [4, 2, 1])
  assert.deepEqual(enEsperaVisibles(todas, otroVendedor).map((o) => o.id), [5, 2, 1])
  assert.deepEqual(enEsperaVisibles(todas, responsable).map((o) => o.id), [4, 5, 2, 1])
  // Cocina no cobra: no las ve.
  assert.deepEqual(enEsperaVisibles(todas, cocinero), [])
  assert.deepEqual(enEsperaVisibles(null, responsable), [])
})

test('admin y gerente general no ven efectivo entre los métodos', () => {
  assert.deepEqual(metodosPara(admin).map((m) => m.value), ['tarjeta', 'transferencia'])
  assert.deepEqual(metodosPara(vendedor).map((m) => m.value), ['efectivo', 'tarjeta', 'transferencia'])
})

test('validación y cuerpo del envío', () => {
  assert.equal(errorEnvio({ metodo: '', total: 150 }), 'Elige cómo paga el cliente')
  assert.equal(errorEnvio({ metodo: 'efectivo', recibido: '', total: 150 }), '')
  assert.equal(errorEnvio({ metodo: 'efectivo', recibido: 100, total: 150 }),
    'El efectivo recibido no alcanza para el total')
  assert.equal(errorEnvio({ metodo: 'efectivo', recibido: 200, total: 150 }), '')
  assert.equal(errorEnvio({ metodo: 'tarjeta', recibido: 10, total: 150 }), '')
  assert.equal(vueltoEnvio(150, 200), 50)
  assert.equal(vueltoEnvio(150, ''), 0)
  assert.deepEqual(cuerpoEnvio('efectivo', 200),
    { metodo_pago: 'efectivo', preparar_despues: false, dinero_recibido: '200.00' })
  assert.deepEqual(cuerpoEnvio('efectivo', ''), { metodo_pago: 'efectivo', preparar_despues: false })
  // Con tarjeta no se manda el "paga con" aunque quedara escrito (422).
  assert.deepEqual(cuerpoEnvio('tarjeta', 200, true), { metodo_pago: 'tarjeta', preparar_despues: true })
})

test('pagada y en espera: no se cobra otra vez y la envía solo el responsable', () => {
  assert.equal(estaPagada(pagada), true)
  assert.equal(estaPagada(propia), false)
  assert.equal(puedeEnviarACocina(vendedor, pagada), false)
  assert.equal(puedeEnviarACocina(responsable, pagada), false)
  assert.equal(puedeLiberar(vendedor, pagada), false)
  assert.equal(puedeLiberar(responsable, pagada), true)
  assert.equal(puedeLiberar(responsable, propia), false)
  assert.equal(puedeLiberar(responsable, enviada), false)
})
