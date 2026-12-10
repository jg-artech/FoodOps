<template>
  <!-- Efectivo del vendedor en la caja en curso (GET /api/caja/efectivo-por-vendedor).
       Solo se muestra si la tienda tiene caja. -->
  <div v-if="caja" class="bg-white border border-green-200 rounded-2xl p-4 mb-6 shadow-sm">
    <div class="flex items-center justify-between mb-3">
      <p class="font-bold text-gray-800">💵 Efectivo en mano</p>
      <p class="text-2xl font-black" :class="fila.en_mano > 0 ? 'text-green-700' : 'text-gray-400'">
        {{ formatQ(fila.en_mano) }}
      </p>
    </div>
    <div class="grid grid-cols-3 gap-2 text-center text-xs">
      <div class="bg-gray-50 rounded-lg p-2">
        <p class="text-gray-400">Cobrado (neto)</p>
        <p class="font-bold text-gray-700 text-sm">{{ formatQ(fila.neto_cobrado) }}</p>
      </div>
      <div class="bg-gray-50 rounded-lg p-2">
        <p class="text-gray-400">Entregado</p>
        <p class="font-bold text-gray-700 text-sm">{{ formatQ(fila.entregado_confirmado) }}</p>
      </div>
      <div class="bg-gray-50 rounded-lg p-2">
        <p class="text-gray-400">Por confirmar</p>
        <p class="font-bold text-sm" :class="fila.pendiente_confirmar > 0 ? 'text-amber-600' : 'text-gray-700'">
          {{ formatQ(fila.pendiente_confirmar) }}
        </p>
      </div>
    </div>

    <button v-if="caja.estado === 'abierta'" @click="abrir" :disabled="!(fila.en_mano > 0)"
      class="mt-3 w-full bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl transition disabled:opacity-40 disabled:cursor-not-allowed">
      Entregar efectivo
    </button>

    <!-- Mis entregas de esta caja -->
    <ul v-if="entregas.length" class="mt-3 space-y-1 text-xs">
      <li v-for="e in entregas" :key="e.id" class="flex items-center justify-between gap-2">
        <span class="text-gray-500">{{ hora(e.created_at) }}</span>
        <span class="font-semibold text-gray-700">{{ formatQ(e.monto) }}</span>
        <span class="px-2 py-0.5 rounded-full font-bold" :class="claseEstado(e.estado)">{{ etiquetaEstado(e.estado) }}</span>
      </li>
      <li v-for="e in rechazadas" :key="`obs-${e.id}`" class="text-red-600">
        Rechazada a las {{ hora(e.confirmado_at) }}: {{ e.observacion }}
      </li>
    </ul>

    <!-- Modal: monto y luego confirmación -->
    <div v-if="modal" class="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4" @click.self="cerrar">
      <div class="bg-white rounded-2xl p-6 w-full max-w-sm">
        <template v-if="!confirmando">
          <h3 class="font-bold text-lg text-gray-800 mb-1">Entregar efectivo</h3>
          <p class="text-sm text-gray-500 mb-4">Tienes {{ formatQ(fila.en_mano) }} por entregar.</p>
          <label class="block text-xs text-gray-500 mb-1" for="monto-entrega">Monto que entregas al cajero</label>
          <input id="monto-entrega" v-model.number="monto" type="number" min="0.01" step="0.01" autofocus
            class="w-full border-2 border-gray-200 rounded-xl px-3 py-3 text-xl font-bold text-center focus:outline-none focus:border-green-500" />
          <p v-if="errorMonto" class="text-xs text-red-600 mt-2">{{ errorMonto }}</p>
          <div class="flex gap-2 mt-4">
            <button @click="cerrar" class="flex-1 bg-gray-100 hover:bg-gray-200 text-gray-700 font-semibold py-3 rounded-xl">Cancelar</button>
            <button @click="revisar" class="flex-1 bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl">Continuar</button>
          </div>
        </template>
        <template v-else>
          <h3 class="font-bold text-lg text-gray-800 mb-2">¿Confirmas la entrega?</h3>
          <p class="text-sm text-gray-600 mb-1">Vas a entregar al cajero:</p>
          <p class="text-3xl font-black text-green-700 text-center my-3">{{ formatQ(monto) }}</p>
          <p class="text-xs text-gray-500 mb-4">El cajero la confirma al recibir el dinero. Una vez confirmada no se edita.</p>
          <p v-if="error" class="text-xs text-red-600 mb-2">{{ error }}</p>
          <div class="flex gap-2">
            <button @click="confirmando = false" :disabled="enviando" class="flex-1 bg-gray-100 hover:bg-gray-200 text-gray-700 font-semibold py-3 rounded-xl">Volver</button>
            <button @click="enviar" :disabled="enviando" class="flex-1 bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl disabled:opacity-50">
              {{ enviando ? 'Registrando…' : 'Sí, entregar' }}
            </button>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import api from '@/services/api'
import { formatQ } from '@/utils/moneda.js'
import { claseEstado, etiquetaEstado, hora } from '@/utils/entregasEfectivo.js'

const VACIA = { neto_cobrado: 0, entregado_confirmado: 0, pendiente_confirmar: 0, en_mano: 0 }

const caja = ref(null)
const fila = ref({ ...VACIA })
const entregas = ref([])
const rechazadas = computed(() => entregas.value.filter((e) => e.estado === 'rechazada' && e.observacion))

const modal = ref(false)
const confirmando = ref(false)
const monto = ref(null)
const errorMonto = ref('')
const error = ref('')
const enviando = ref(false)
let timer = null

async function cargar() {
  try {
    const [efectivo, lista] = await Promise.all([
      api.get('/api/caja/efectivo-por-vendedor'),
      api.get('/api/caja/entregas-efectivo'),
    ])
    caja.value = efectivo.data.caja
    // El vendedor solo recibe su propia fila.
    fila.value = efectivo.data.vendedores[0] || { ...VACIA }
    entregas.value = lista.data.entregas
  } catch {
    // Sin conexión o sin permiso: la tarjeta no se muestra; la venta sigue.
  }
}

function abrir() {
  monto.value = Number(fila.value.en_mano)
  errorMonto.value = ''
  error.value = ''
  confirmando.value = false
  modal.value = true
}

function cerrar() {
  if (enviando.value) return
  modal.value = false
}

function revisar() {
  const m = Number(monto.value)
  if (!Number.isFinite(m) || m <= 0) {
    errorMonto.value = 'Escribe un monto mayor que cero'
    return
  }
  if (m > Number(fila.value.en_mano) + 0.001) {
    errorMonto.value = `No puede pasar de ${formatQ(fila.value.en_mano)}`
    return
  }
  errorMonto.value = ''
  confirmando.value = true
}

async function enviar() {
  enviando.value = true
  error.value = ''
  try {
    await api.post('/api/caja/entregas-efectivo', { monto: Number(monto.value) })
    modal.value = false
    await cargar()
  } catch (e) {
    const detalle = e.response?.data?.detail
    error.value = typeof detalle === 'string' ? detalle : 'No se pudo registrar la entrega'
  } finally {
    enviando.value = false
  }
}

onMounted(() => {
  cargar()
  timer = setInterval(cargar, 15000)
})
onUnmounted(() => clearInterval(timer))
</script>
