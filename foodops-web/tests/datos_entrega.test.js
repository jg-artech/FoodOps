// Datos de entrega (2026-12-15). Sin dependencias: node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'

import { cuerpoEntrega, errorEntrega, puedeEditarEntrega, tieneDatosEntrega } from '../src/utils/datosEntrega.js'

const vendedor = { user_id: 10, rol: 'tomador_orden' }
const otroVendedor = { user_id: 11, rol: 'tomador_orden' }
const responsable = { user_id: 20, rol: 'resp_tienda' }
const cocinero = { user_id: 30, rol: 'cocinero' }

const domicilio = { estado: 'listo', es_domicilio: true, tomada_por: 10 }
const enEspera = { estado: 'en_espera', es_domicilio: false, tomada_por: 10 }
const recogerEnviada = { estado: 'preparando', es_domicilio: false, tomada_por: 10, enviada_cocina_at: '2026-12-15 18:00:00' }
const paraLlevar = { estado: 'pendiente', es_domicilio: false, tomada_por: 10 }

test('solo domicilio y pasa a recoger tienen datos de entrega', () => {
  assert.equal(tieneDatosEntrega(domicilio), true)
  assert.equal(tieneDatosEntrega(enEspera), true)
  assert.equal(tieneDatosEntrega(recogerEnviada), true)
  assert.equal(tieneDatosEntrega(paraLlevar), false)
})

test('quién corrige y hasta cuándo', () => {
  assert.equal(puedeEditarEntrega(vendedor, domicilio), true)
  assert.equal(puedeEditarEntrega(otroVendedor, domicilio), false)
  assert.equal(puedeEditarEntrega(cocinero, domicilio), false)
  assert.equal(puedeEditarEntrega(responsable, domicilio), true)
  assert.equal(puedeEditarEntrega(responsable, { ...domicilio, estado: 'entregado' }), false)
  assert.equal(puedeEditarEntrega(responsable, { ...domicilio, estado: 'cancelado' }), false)
  assert.equal(puedeEditarEntrega(responsable, paraLlevar), false)
})

test('validación y cuerpo', () => {
  assert.equal(errorEntrega({ telefono: ' ', direccion: 'zona 1', domicilio: true }), 'El teléfono es obligatorio')
  assert.equal(errorEntrega({ telefono: '5555', direccion: '', domicilio: true }), 'La dirección es obligatoria')
  assert.equal(errorEntrega({ telefono: '5555', direccion: '', domicilio: false }), '')
  assert.deepEqual(cuerpoEntrega({ telefono: ' 5555 ', direccion: ' zona 1 ', domicilio: true }),
    { cliente_telefono: '5555', cliente_direccion: 'zona 1' })
  assert.deepEqual(cuerpoEntrega({ telefono: '5555', direccion: 'zona 1', domicilio: false }),
    { cliente_telefono: '5555' })
})
