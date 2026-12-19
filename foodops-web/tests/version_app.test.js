// Versión en el pie de página y en Cocina (2026-12-19). node --test.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { VERSION_APP, textoVersion } from '../src/utils/versionApp.js'

test('fuera de Vite la versión es dev', () => {
  assert.equal(VERSION_APP, 'dev')
  assert.equal(textoVersion(), 'versión dev')
})

test('muestra el commit y su fecha', () => {
  assert.equal(textoVersion('5200c70', '19/12/2026 13:45'), 'versión 5200c70 · 19/12/2026 13:45')
  assert.equal(textoVersion('5200c70', ''), 'versión 5200c70')
})

test('Vite la inyecta y se ve en el pie de página y en Cocina', () => {
  const leer = (p) => readFileSync(new URL(p, import.meta.url), 'utf8')
  const config = leer('../vite.config.js')
  assert.match(config, /__APP_VERSION__: JSON\.stringify/)
  assert.match(config, /__APP_FECHA__: JSON\.stringify/)
  assert.match(leer('../src/App.vue'), /\{\{ textoVersion\(\) \}\}/)
  assert.match(leer('../src/views/KitchenView.vue'), /\{\{ textoVersion\(\) \}\}/)
})
