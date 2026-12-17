<template>
  <div class="max-w-lg mx-auto px-4 py-6">
    <div class="flex items-center justify-between mb-2">
      <h1 class="text-2xl font-bold text-gray-800">Salidas a otra tienda</h1>
      <RouterLink to="/caja" class="text-sm text-gray-500 hover:text-gray-700">← Caja</RouterLink>
    </div>
    <p class="text-sm text-gray-500 mb-5">
      Anota lo que mandas a otra tienda. Resta ya en la Salida de Stock en Vivo y del reporte de cierre;
      la otra tienda lo suma cuando lo recibe.
    </p>

    <div v-if="loading" class="text-center py-12 text-gray-400">Cargando...</div>
    <p v-else-if="errorCarga" class="bg-red-50 border border-red-200 text-red-700 rounded-2xl p-4 text-sm">
      No se pudieron cargar las salidas: {{ errorCarga }}
    </p>
    <template v-else>
      <div v-if="!puedeRegistrar" class="bg-amber-50 border border-amber-200 text-amber-800 rounded-2xl p-4 mb-5 text-sm">
        <template v-if="!caja">No hay caja abierta.</template>
        <template v-else>La caja del {{ caja.fecha }} ya está cerrada.</template>
        Abre la caja para registrar salidas: lo que salió con la caja cerrada ya no está en el conteo.
      </div>

      <div v-else class="bg-white rounded-2xl border border-gray-200 shadow-sm p-5 mb-6">
        <p class="text-sm font-medium text-gray-700 mb-2">¿A qué tienda va?</p>
        <p v-if="!opciones.tiendas.length" class="text-sm text-gray-400 mb-3">No hay otras tiendas activas.</p>
        <div class="grid grid-cols-2 gap-2 mb-3">
          <button v-for="t in opciones.tiendas" :key="t.id" type="button" @click="form.destino_punto_id = t.id"
            class="border-2 rounded-xl px-2 py-3 text-sm font-semibold transition"
            :class="form.destino_punto_id === t.id ? 'border-orange-500 bg-orange-50 text-orange-700' : 'border-gray-200 text-gray-600'">
            🏪 {{ t.nombre }}
          </button>
        </div>

        <p class="text-sm font-medium text-gray-700 mb-2 mt-2">¿Qué mandas? <span class="text-gray-400 font-normal">(deja en blanco lo que no va)</span></p>
        <div class="divide-y divide-gray-100 border border-gray-200 rounded-xl mb-3">
          <label v-for="i in opciones.items" :key="i.id" class="flex items-center justify-between gap-3 px-3 py-2">
            <span class="text-gray-800 min-w-0">
              {{ i.nombre }} <span class="text-xs text-gray-400">({{ i.unidad }})</span>
            </span>
            <input v-model="form.cantidades[i.id]" type="text" inputmode="decimal" placeholder="0"
              class="w-24 shrink-0 border border-gray-300 rounded-lg px-2 py-2 text-right text-lg tabular-nums focus:outline-none focus:ring-2 focus:ring-orange-400"
              :class="Number.isNaN(cantidadDe(form.cantidades[i.id])) ? 'border-red-400' : ''" />
          </label>
        </div>

        <input v-model="form.observacion" type="text" maxlength="300" placeholder="Observación (opcional; ej.: quién lo lleva)"
          class="w-full border border-gray-300 rounded-xl px-3 py-3 mb-3" />

        <p v-if="errorMsg" class="text-red-600 text-sm mb-3">{{ errorMsg }}</p>
        <button type="button" @click="registrar" :disabled="!!errorForm || enviando"
          class="w-full bg-orange-500 hover:bg-orange-600 text-white font-bold py-3 rounded-xl transition disabled:opacity-40">
          {{ enviando ? 'Registrando...' : `📤 Registrar salida${lineas.length ? ` (${lineas.length})` : ''}` }}
        </button>
        <p v-if="errorForm && form.destino_punto_id" class="text-xs text-gray-400 mt-2 text-center">{{ errorForm }}</p>
      </div>

      <h2 class="text-sm font-bold text-gray-500 uppercase tracking-wider mb-3">
        Salidas de esta caja<span v-if="caja"> ({{ caja.fecha }})</span>
      </h2>
      <p v-if="!salidas.length" class="text-center py-6 text-gray-400">Sin salidas registradas en esta caja.</p>
      <div v-else class="space-y-3">
        <div v-for="t in salidas" :key="t.id" class="bg-white border border-gray-200 rounded-xl p-3"
          :class="t.estado === 'anulada' ? 'opacity-60' : ''">
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <p class="font-semibold text-gray-800" :class="t.estado === 'anulada' ? 'line-through' : ''">
                🏪 A {{ t.destino_nombre }} · #{{ t.id }}
              </p>
              <p class="text-xs text-gray-400">{{ hora(t.enviado_at) }} · {{ t.enviado_por || '—' }}</p>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <span class="text-xs font-semibold px-2 py-0.5 rounded-full" :class="estadoTransferencia(t.estado).clase">
                {{ estadoTransferencia(t.estado).etiqueta }}
              </span>
              <button v-if="puedeRegistrar && t.estado === 'en_camino'" type="button" @click="anular(t)" :disabled="!!anulando"
                class="text-xs text-red-600 border border-red-200 rounded-lg px-2 py-1 hover:bg-red-50 disabled:opacity-40">
                {{ anulando === t.id ? 'Anulando…' : 'Anular' }}
              </button>
            </div>
          </div>
          <ul class="mt-2 text-sm text-gray-700">
            <li v-for="i in t.items" :key="i.item_id" class="flex justify-between gap-2">
              <span>{{ i.nombre }}</span>
              <span class="tabular-nums" :class="i.recibido !== null && i.recibido !== i.enviado ? 'text-amber-700 font-semibold' : ''">
                {{ i.enviado }} {{ i.unidad }}<template v-if="i.recibido !== null && i.recibido !== i.enviado"> · llegó {{ i.recibido }}</template>
              </span>
            </li>
          </ul>
          <p v-if="t.observacion" class="text-xs text-gray-500 mt-1">{{ t.observacion }}</p>
          <p v-if="t.estado === 'recibida'" class="text-xs text-green-700 mt-1">
            Recibida por {{ t.recibido_por || '—' }} a las {{ hora(t.recibido_at) }}<template v-if="t.con_diferencia">, con diferencias</template>.
          </p>
          <p v-if="t.estado === 'anulada'" class="text-xs text-red-600 mt-1 font-semibold">
            Anulada por {{ t.anulado_por || '—' }} a las {{ hora(t.anulado_at) }}: {{ t.motivo_anulacion }}
          </p>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import api from '@/services/api'
import { normalizarError } from '@/services/impresion.js'
import { hora } from '@/utils/entregasEfectivo.js'
import { cantidadDe, lineasIngreso } from '@/utils/ingresos.js'
import { cuerpoSalida, errorSalida, estadoTransferencia, resumenSalida } from '@/utils/transferencias.js'

const loading = ref(true)
const enviando = ref(false)
const anulando = ref(null)
const errorMsg = ref('')
const errorCarga = ref('')
const caja = ref(null)
const puedeRegistrar = ref(false)
const salidas = ref([])
const opciones = reactive({ items: [], tiendas: [] })

function formVacio() {
  return { destino_punto_id: null, observacion: '', cantidades: {} }
}
const form = reactive(formVacio())

const lineas = computed(() => lineasIngreso(opciones.items, form.cantidades))
const errorForm = computed(() => errorSalida(form, opciones.items))

async function cargar() {
  const [{ data: vista }, { data: op }] = await Promise.all([
    api.get('/api/transferencias/en-curso'),
    api.get('/api/ingresos/opciones'),
  ])
  caja.value = vista.caja
  puedeRegistrar.value = vista.puede_registrar
  salidas.value = vista.salidas
  opciones.items = op.items
  opciones.tiendas = op.tiendas
}

async function registrar() {
  if (errorForm.value || enviando.value) return
  const destino = opciones.tiendas.find((t) => t.id === form.destino_punto_id)?.nombre
  if (!window.confirm(resumenSalida(destino, opciones.items, form.cantidades))) return
  errorMsg.value = ''
  enviando.value = true
  try {
    await api.post('/api/transferencias', cuerpoSalida(form, opciones.items))
    Object.assign(form, formVacio())
    await cargar()
  } catch (e) {
    errorMsg.value = normalizarError(e).mensaje
  } finally {
    enviando.value = false
  }
}

async function anular(t) {
  const motivo = window.prompt(`Anular la salida #${t.id} a ${t.destino_nombre}.\nMotivo (por ejemplo: no se mandó):`)
  if (motivo === null) return
  if (motivo.trim().length < 3) {
    window.alert('Escribe el motivo (al menos 3 letras).')
    return
  }
  anulando.value = t.id
  try {
    await api.post(`/api/transferencias/${t.id}/anular`, { motivo: motivo.trim() })
    await cargar()
  } catch (e) {
    window.alert(normalizarError(e).mensaje)
  } finally {
    anulando.value = null
  }
}

onMounted(async () => {
  try {
    await cargar()
  } catch (e) {
    errorCarga.value = normalizarError(e).mensaje
  } finally {
    loading.value = false
  }
})
</script>
