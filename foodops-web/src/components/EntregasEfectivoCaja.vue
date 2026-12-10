<template>
  <!-- Entregas de efectivo de los vendedores (migración 018): las pendientes
       arriba para confirmarlas en el momento, y la diferencia por vendedor. -->
  <div class="space-y-4">
    <div class="bg-white rounded-xl border-2 p-4"
      :class="pendientes.length ? 'border-amber-400' : 'border-gray-200'">
      <div class="flex items-center justify-between mb-2">
        <p class="font-bold text-gray-800">💵 Entregas de efectivo pendientes</p>
        <span class="text-xs font-bold px-2 py-0.5 rounded-full"
          :class="pendientes.length ? 'bg-amber-100 text-amber-800' : 'bg-gray-100 text-gray-500'">
          {{ pendientes.length }}
        </span>
      </div>
      <p v-if="!pendientes.length" class="text-sm text-gray-400">No hay entregas por confirmar.</p>
      <ul v-else class="divide-y divide-gray-100">
        <li v-for="e in pendientes" :key="e.id" class="py-2 flex items-center gap-2">
          <div class="flex-1 min-w-0">
            <p class="font-semibold text-gray-800 truncate">{{ e.vendedor_nombre || `Usuario ${e.vendedor_id}` }}</p>
            <p class="text-xs text-gray-500">{{ hora(e.created_at) }}</p>
          </div>
          <p class="font-black text-lg text-gray-800">{{ formatQ(e.monto) }}</p>
          <template v-if="e.vendedor_id !== miId">
            <button @click="confirmar(e)" :disabled="ocupado === e.id"
              class="bg-green-600 hover:bg-green-700 text-white text-sm font-bold px-3 py-2 rounded-lg disabled:opacity-50">
              Confirmar
            </button>
            <button @click="abrirRechazo(e)" :disabled="ocupado === e.id"
              class="bg-red-100 hover:bg-red-200 text-red-700 text-sm font-bold px-3 py-2 rounded-lg disabled:opacity-50">
              Rechazar
            </button>
          </template>
          <span v-else class="text-xs text-gray-400 max-w-[7rem] text-right">Tuya: la confirma otra persona</span>
        </li>
      </ul>
      <p v-if="error" class="text-xs text-red-600 mt-2">{{ error }}</p>
    </div>

    <!-- Diferencia por vendedor -->
    <div v-if="!soloPendientes && vendedores.length" class="bg-white rounded-xl border border-gray-200 p-4">
      <p class="font-bold text-gray-800 mb-2">Efectivo por vendedor</p>
      <div class="overflow-x-auto">
        <table class="w-full text-sm">
          <thead>
            <tr class="text-xs text-gray-400 text-right">
              <th class="text-left font-medium pb-1">Vendedor</th>
              <th class="font-medium pb-1">Cobrado</th>
              <th class="font-medium pb-1">Entregado</th>
              <th class="font-medium pb-1">Por confirmar</th>
              <th class="font-medium pb-1">Diferencia</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="v in vendedores" :key="v.vendedor_id" class="border-t border-gray-100 text-right tabular-nums">
              <td class="text-left py-1.5 text-gray-700">{{ v.vendedor_nombre || `Usuario ${v.vendedor_id}` }}</td>
              <td>{{ formatQ(v.neto_cobrado) }}</td>
              <td>{{ formatQ(v.entregado_confirmado) }}</td>
              <td :class="v.pendiente_confirmar > 0 ? 'text-amber-600 font-semibold' : ''">{{ formatQ(v.pendiente_confirmar) }}</td>
              <td class="font-bold" :class="hayDiferencia(v) ? 'text-red-600' : 'text-green-600'">{{ formatQ(v.diferencia) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="text-xs text-gray-400 mt-2">Diferencia = cobrado (recibido − vuelto) − entregado confirmado.</p>
      <p class="text-xs text-gray-500 mt-1">La diferencia baja cuando se entrega efectivo, no cuando se confirma un cobro.</p>
    </div>

    <!-- Entregas ya resueltas -->
    <details v-if="!soloPendientes && resueltas.length" class="bg-white rounded-xl border border-gray-200 p-4">
      <summary class="font-bold text-gray-700 cursor-pointer">Entregas resueltas ({{ resueltas.length }})</summary>
      <ul class="mt-2 divide-y divide-gray-100 text-sm">
        <li v-for="e in resueltas" :key="e.id" class="py-2">
          <div class="flex items-center gap-2">
            <span class="flex-1 text-gray-700 truncate">{{ e.vendedor_nombre }} · {{ hora(e.created_at) }}</span>
            <span class="font-semibold">{{ formatQ(e.monto) }}</span>
            <span class="text-xs px-2 py-0.5 rounded-full font-bold" :class="claseEstado(e.estado)">{{ etiquetaEstado(e.estado) }}</span>
          </div>
          <p class="text-xs text-gray-500">
            {{ e.cajero_nombre }} a las {{ hora(e.confirmado_at) }}
            <template v-if="e.monto_contado != null"> · contó {{ formatQ(e.monto_contado) }}</template>
            <template v-if="e.observacion"> · {{ e.observacion }}</template>
          </p>
        </li>
      </ul>
    </details>

    <!-- Rechazo: observación obligatoria y monto contado opcional -->
    <div v-if="rechazo" class="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4" @click.self="rechazo = null">
      <div class="bg-white rounded-2xl p-6 w-full max-w-sm">
        <h3 class="font-bold text-lg text-gray-800 mb-1">Rechazar entrega</h3>
        <p class="text-sm text-gray-500 mb-4">
          {{ rechazo.vendedor_nombre }} declaró {{ formatQ(rechazo.monto) }}. El monto declarado no se cambia;
          el vendedor registra una entrega nueva con el monto correcto.
        </p>
        <label class="block text-xs text-gray-500 mb-1" for="obs-rechazo">Observación (obligatoria)</label>
        <textarea id="obs-rechazo" v-model="observacion" maxlength="200" rows="2"
          class="w-full border-2 border-gray-200 rounded-xl px-3 py-2 text-sm focus:outline-none focus:border-red-400"></textarea>
        <label class="block text-xs text-gray-500 mb-1 mt-3" for="contado-rechazo">Monto que contaste (opcional)</label>
        <input id="contado-rechazo" v-model.number="montoContado" type="number" min="0" step="0.01"
          class="w-full border-2 border-gray-200 rounded-xl px-3 py-2 text-center font-bold focus:outline-none focus:border-red-400" />
        <p v-if="errorRechazo" class="text-xs text-red-600 mt-2">{{ errorRechazo }}</p>
        <div class="flex gap-2 mt-4">
          <button @click="rechazo = null" class="flex-1 bg-gray-100 hover:bg-gray-200 text-gray-700 font-semibold py-3 rounded-xl">Volver</button>
          <button @click="rechazar" :disabled="ocupado === rechazo.id"
            class="flex-1 bg-red-600 hover:bg-red-700 text-white font-bold py-3 rounded-xl disabled:opacity-50">Rechazar</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import api from '@/services/api'
import { useAuthStore } from '@/store/index'
import { formatQ } from '@/utils/moneda.js'
import { claseEstado, etiquetaEstado, hayDiferencia, hora } from '@/utils/entregasEfectivo.js'

const props = defineProps({
  // Solo la lista de pendientes con Confirmar y Rechazar (Cobros pendientes),
  // sin el efectivo por vendedor ni las resueltas.
  soloPendientes: { type: Boolean, default: false },
})
const emit = defineEmits(['cambio'])
const auth = useAuthStore()
const miId = computed(() => auth.user?.user_id)

const entregas = ref([])
const vendedores = ref([])
const pendientes = computed(() => entregas.value.filter((e) => e.estado === 'pendiente'))
const resueltas = computed(() => entregas.value.filter((e) => e.estado !== 'pendiente'))
const ocupado = ref(null)
const error = ref('')

const rechazo = ref(null)
const observacion = ref('')
const montoContado = ref(null)
const errorRechazo = ref('')
let timer = null

function mensaje(e, porDefecto) {
  const d = e.response?.data?.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d) && d[0]?.msg) return d[0].msg.replace(/^Value error, /, '')
  return porDefecto
}

async function cargar() {
  try {
    if (props.soloPendientes) {
      const { data } = await api.get('/api/caja/entregas-efectivo', { params: { estado: 'pendiente' } })
      entregas.value = data.entregas
      return
    }
    const [lista, efectivo] = await Promise.all([
      api.get('/api/caja/entregas-efectivo'),
      api.get('/api/caja/efectivo-por-vendedor'),
    ])
    entregas.value = lista.data.entregas
    vendedores.value = efectivo.data.vendedores
  } catch (e) {
    error.value = mensaje(e, 'No se pudieron cargar las entregas de efectivo')
  }
}

async function confirmar(e) {
  if (!window.confirm(`¿Recibiste ${formatQ(e.monto)} de ${e.vendedor_nombre || 'este vendedor'}?`)) return
  ocupado.value = e.id
  error.value = ''
  try {
    await api.put(`/api/caja/entregas-efectivo/${e.id}/confirmar`, { accion: 'confirmar' })
    await cargar()
    emit('cambio')
  } catch (err) {
    error.value = mensaje(err, 'No se pudo confirmar la entrega')
    await cargar()
  } finally {
    ocupado.value = null
  }
}

function abrirRechazo(e) {
  rechazo.value = e
  observacion.value = ''
  montoContado.value = null
  errorRechazo.value = ''
}

async function rechazar() {
  if (!observacion.value.trim()) {
    errorRechazo.value = 'Escribe por qué la rechazas'
    return
  }
  const e = rechazo.value
  ocupado.value = e.id
  errorRechazo.value = ''
  const body = { accion: 'rechazar', observacion: observacion.value.trim() }
  if (montoContado.value !== null && montoContado.value !== '') body.monto_contado = Number(montoContado.value)
  try {
    await api.put(`/api/caja/entregas-efectivo/${e.id}/confirmar`, body)
    rechazo.value = null
    await cargar()
    emit('cambio')
  } catch (err) {
    errorRechazo.value = mensaje(err, 'No se pudo rechazar la entrega')
  } finally {
    ocupado.value = null
  }
}

onMounted(() => {
  cargar()
  timer = setInterval(cargar, 10000)
})
onUnmounted(() => clearInterval(timer))
</script>
