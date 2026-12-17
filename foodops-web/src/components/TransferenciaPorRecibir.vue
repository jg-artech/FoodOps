<template>
  <!-- Transferencia de otra tienda en camino hacia esta: se confirma lo que
       de verdad llegó (prellenado con lo enviado). Migración 025. -->
  <div class="bg-white border border-amber-200 rounded-xl p-3 mb-3">
    <div class="flex items-start justify-between gap-2 mb-2">
      <div class="min-w-0">
        <p class="font-semibold text-gray-800">🏪 De {{ transferencia.origen_nombre }} · #{{ transferencia.id }}</p>
        <p class="text-xs text-gray-500">
          Salió {{ fechaHora(transferencia.enviado_at) }} · {{ transferencia.enviado_por || '—' }}
        </p>
        <p v-if="transferencia.observacion" class="text-xs text-gray-500 mt-0.5">{{ transferencia.observacion }}</p>
      </div>
    </div>

    <div class="divide-y divide-gray-100 border border-gray-200 rounded-lg mb-2">
      <label v-for="i in transferencia.items" :key="i.item_id" class="flex items-center justify-between gap-3 px-3 py-2">
        <span class="text-gray-800 text-sm min-w-0">
          {{ i.nombre }}
          <span class="text-xs text-gray-400">(mandaron {{ i.enviado }} {{ i.unidad }})</span>
        </span>
        <input v-model="cantidades[i.item_id]" type="text" inputmode="decimal" :disabled="!puedeRegistrar"
          class="w-24 shrink-0 border rounded-lg px-2 py-2 text-right text-lg tabular-nums focus:outline-none focus:ring-2 focus:ring-orange-400"
          :class="claseCantidad(i)" />
      </label>
    </div>

    <label v-if="puedeRegistrar && antesDeAbrir" class="flex items-start gap-2 text-sm text-gray-700 mb-2">
      <input v-model="enApertura" type="checkbox" class="mt-1" />
      <span>Llegó con la caja cerrada y ya lo conté en el inventario de apertura (no suma otra vez).</span>
    </label>

    <p v-if="errorMsg" class="text-red-600 text-sm mb-2">{{ errorMsg }}</p>
    <button v-if="puedeRegistrar" type="button" @click="recibir" :disabled="!!errorForm || enviando"
      class="w-full bg-green-600 hover:bg-green-700 text-white font-bold py-2.5 rounded-xl disabled:opacity-40">
      {{ enviando ? 'Recibiendo...' : '✅ Recibir' }}
    </button>
    <p v-else class="text-xs text-amber-700">Abre la caja para recibirla.</p>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import api from '@/services/api'
import { normalizarError } from '@/services/impresion.js'
import { cantidadDe } from '@/utils/ingresos.js'
import {
  cantidadesIniciales, cuerpoRecepcion, errorRecepcion, resumenRecepcion, salioAntesDeAbrir,
} from '@/utils/transferencias.js'

const props = defineProps({
  transferencia: { type: Object, required: true },
  caja: { type: Object, default: null },
  puedeRegistrar: { type: Boolean, default: false },
})
const emit = defineEmits(['recibida'])

const cantidades = reactive(cantidadesIniciales(props.transferencia))
const enApertura = ref(false)
const enviando = ref(false)
const errorMsg = ref('')

const antesDeAbrir = computed(() => salioAntesDeAbrir(props.transferencia, props.caja))
const errorForm = computed(() => errorRecepcion(props.transferencia, cantidades))

function claseCantidad(i) {
  const n = cantidadDe(cantidades[i.item_id])
  if (Number.isNaN(n) || String(cantidades[i.item_id] ?? '').trim() === '') return 'border-red-400'
  return n !== i.enviado ? 'border-amber-400 bg-amber-50' : 'border-gray-300'
}

function fechaHora(iso) {
  if (!iso) return ''
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`)
  return d.toLocaleString('es-GT', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

async function recibir() {
  if (errorForm.value || enviando.value) return
  const enAp = antesDeAbrir.value && enApertura.value
  if (!window.confirm(resumenRecepcion(props.transferencia, cantidades, enAp))) return
  errorMsg.value = ''
  enviando.value = true
  try {
    await api.post(`/api/transferencias/${props.transferencia.id}/recibir`,
      cuerpoRecepcion(props.transferencia, cantidades, enAp))
    emit('recibida')
  } catch (e) {
    errorMsg.value = normalizarError(e).mensaje
  } finally {
    enviando.value = false
  }
}
</script>
