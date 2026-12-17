// Estado de Stock en Vivo (2026-12-17). Sin dependencias: node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'

import { colorEstado, motivoEstado, resumenEstados } from '../src/utils/estadoStock.js'

test('sin datos es gris, no verde', () => {
  assert.equal(colorEstado('SIN_DATOS'), 'bg-gray-300')
  assert.equal(colorEstado('OK'), 'bg-green-500')
  assert.equal(colorEstado('URGENTE'), 'bg-red-500')
  assert.equal(colorEstado('NORMAL'), 'bg-yellow-400')
  assert.equal(colorEstado(undefined), 'bg-gray-300')
})

test('el motivo dice qué criterio se usó', () => {
  assert.equal(
    motivoEstado({ estado: 'URGENTE', criterio: 'regla', stock_minimo: 20, stock_maximo: 60 }),
    'URGENTE: regla mínimo 20, máximo 60',
  )
  assert.equal(
    motivoEstado({ estado: 'NORMAL', criterio: 'consumo', dias_disponibles: 3.25, consumo_diario_promedio: 4 }),
    'NORMAL: alcanza 3.3 días (consumo promedio 4 por día)',
  )
  assert.match(motivoEstado({ estado: 'SIN_DATOS', criterio: 'sin_datos' }), /Sin datos/)
})

test('el resumen cuenta cada estado, incluido sin datos', () => {
  const items = [
    { estado: 'URGENTE' }, { estado: 'URGENTE' }, { estado: 'NORMAL' }, { estado: 'OK' }, { estado: 'SIN_DATOS' },
  ]
  assert.deepEqual(resumenEstados(items), { URGENTE: 2, NORMAL: 1, OK: 1, SIN_DATOS: 1 })
  assert.deepEqual(resumenEstados([]), { URGENTE: 0, NORMAL: 0, OK: 0, SIN_DATOS: 0 })
})
