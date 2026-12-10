// Entregas de efectivo por lote y vuelto por orden (migración 019).
// Sin dependencias: node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import {
  ROLES_CAJA, ROLES_CONFIRMAR_COBRO, ROLES_MARCAR_VUELTO_ENTREGADO, ROLES_SIN_COBRO_EFECTIVO, tieneRol,
} from '../src/permisos.js'
import {
  estadoVuelto, hayDiferencia, montoVuelto, numeroCorto, puedeEntregarVuelto, sumaRecibido, sumaVuelto,
} from '../src/utils/entregasEfectivo.js'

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

test('Cobros pendientes (solo entregas) es de todos los que confirman, gerente_punto incluido', () => {
  assert.equal(rolesDeRuta('/caja/cobros-pendientes'), ROLES_CONFIRMAR_COBRO)
  for (const rol of ['resp_tienda', 'gerente_punto', 'gerente_general', 'admin']) {
    assert.equal(tieneRol({ rol }, rolesDeRuta('/caja/cobros-pendientes')), true, rol)
  }
  assert.equal(tieneRol({ rol: 'tomador_orden' }, rolesDeRuta('/caja/cobros-pendientes')), false)
})

test('Cobros pendientes ya no confirma por orden', () => {
  const vista = readFileSync(new URL('../src/views/CobrosPendientesView.vue', import.meta.url), 'utf8')
  assert.equal(vista.includes('confirmar-cobro'), false)
  assert.ok(vista.includes('<EntregasEfectivoCaja solo-pendientes'))
})

test('admin y gerente general no cobran en efectivo; el vendedor sí', () => {
  assert.deepEqual([...ROLES_SIN_COBRO_EFECTIVO].sort(), ['admin', 'gerente_general'])
  assert.equal(tieneRol({ rol: 'tomador_orden' }, ROLES_SIN_COBRO_EFECTIVO), false)
})

test('vuelto entregado: quien entrega el paquete, no el vendedor', () => {
  for (const rol of ['cocinero', 'repartidor', 'resp_tienda']) {
    assert.equal(tieneRol({ rol }, ROLES_MARCAR_VUELTO_ENTREGADO), true, rol)
  }
  assert.equal(tieneRol({ rol: 'tomador_orden' }, ROLES_MARCAR_VUELTO_ENTREGADO), false)
})

test('suma del lote al centavo: Q100 + Q100 = Q200, vueltos Q5 + Q40', () => {
  const lote = [{ recibido: 100, vuelto: 5 }, { recibido: 100, vuelto: 40 }]
  assert.equal(sumaRecibido(lote), 200)
  assert.equal(sumaVuelto(lote), 45)
  assert.equal(sumaRecibido([{ recibido: 0.1 }, { recibido: 0.2 }]), 0.3)
  assert.equal(sumaRecibido([]), 0)
})

test('número de orden corto', () => {
  assert.equal(numeroCorto('ORD-2-20261210025819'), '#025819')
  assert.equal(numeroCorto('TEST-abc'), 'TEST-abc')
})

test('estado del vuelto por orden', () => {
  assert.equal(estadoVuelto({ vuelto_pendiente_entregar: false, vuelto_estado: null }), null)
  assert.equal(estadoVuelto({ vuelto_pendiente_entregar: true, vuelto_estado: null }).texto, 'Vuelto por preparar')
  assert.equal(estadoVuelto({ vuelto_pendiente_entregar: true, vuelto_estado: 'preparado_manual' }).texto, 'Vuelto preparado')
  assert.equal(estadoVuelto({ vuelto_pendiente_entregar: false, vuelto_estado: 'entregado' }).texto, 'Vuelto entregado')
  assert.equal(puedeEntregarVuelto({ vuelto_estado: 'preparado' }), true)
  assert.equal(puedeEntregarVuelto({ vuelto_estado: null }), false)
  assert.equal(puedeEntregarVuelto({ vuelto_estado: 'entregado' }), false)
  assert.equal(montoVuelto({ vuelto_monto: 40, vuelto: 40 }), 40)
  assert.equal(montoVuelto({ vuelto_monto: null, vuelto: 5 }), 5)
})

test('diferencia: cero al centavo es al día', () => {
  assert.equal(hayDiferencia({ diferencia: 0 }), false)
  assert.equal(hayDiferencia({ diferencia: 0.004 }), false)
  assert.equal(hayDiferencia({ diferencia: 10 }), true)
  assert.equal(hayDiferencia({ diferencia: -0.01 }), true)
})
