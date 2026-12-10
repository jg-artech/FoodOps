// Entregas de efectivo: gerente_punto las resuelve en Cobros pendientes y no
// entra a /caja. Sin dependencias: node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { ROLES_CAJA, ROLES_CONFIRMAR_COBRO, tieneRol, verEntregasEnCobros } from '../src/permisos.js'
import { hayDiferencia } from '../src/utils/entregasEfectivo.js'

// El guard de router.js deja pasar solo si meta.roles incluye el rol.
const router = readFileSync(new URL('../src/router.js', import.meta.url), 'utf8')
function rolesDeRuta(path) {
  const linea = router.split('\n').find((l) => l.includes(`path: '${path}',`))
  assert.ok(linea, `no está la ruta ${path}`)
  const nombre = linea.match(/roles:\s*([A-Z_]+)/)?.[1]
  return { ROLES_CAJA, ROLES_CONFIRMAR_COBRO }[nombre]
}

const gerentePunto = { user_id: 30, rol: 'gerente_punto', punto_id: 8 }

test('gerente_punto no entra a /caja', () => {
  assert.equal(rolesDeRuta('/caja'), ROLES_CAJA)
  assert.equal(tieneRol(gerentePunto, rolesDeRuta('/caja')), false)
})

test('gerente_punto sí entra a Cobros pendientes y ve ahí las entregas', () => {
  assert.equal(rolesDeRuta('/caja/cobros-pendientes'), ROLES_CONFIRMAR_COBRO)
  assert.equal(tieneRol(gerentePunto, rolesDeRuta('/caja/cobros-pendientes')), true)
  assert.equal(verEntregasEnCobros(gerentePunto), true)
})

test('quien tiene Caja resuelve las entregas allí, no en Cobros pendientes', () => {
  for (const rol of ['resp_tienda', 'gerente_general', 'admin']) {
    assert.equal(verEntregasEnCobros({ rol }), false, rol)
  }
})

test('vendedor y demás roles no ven el bloque de entregas en Cobros', () => {
  for (const rol of ['tomador_orden', 'cocinero', 'repartidor', 'bodeguero', 'gerente_central']) {
    assert.equal(verEntregasEnCobros({ rol }), false, rol)
  }
  assert.equal(verEntregasEnCobros(null), false)
})

test('diferencia: cero al centavo es al día', () => {
  assert.equal(hayDiferencia({ diferencia: 0 }), false)
  assert.equal(hayDiferencia({ diferencia: 0.004 }), false)
  assert.equal(hayDiferencia({ diferencia: 10 }), true)
  assert.equal(hayDiferencia({ diferencia: -0.01 }), true)
})
