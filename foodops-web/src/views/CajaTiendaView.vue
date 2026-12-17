<template>
  <div class="max-w-lg mx-auto px-4 py-6">
    <div class="flex items-center justify-between mb-6">
      <h1 class="text-2xl font-bold text-gray-800">Caja y Tienda</h1>
      <RouterLink to="/dashboard" class="text-sm text-gray-500 hover:text-gray-700">← Dashboard</RouterLink>
    </div>
    <EstadoAgente class="-mt-4 mb-4" />

    <div v-if="loading" class="text-center py-12 text-gray-400">Cargando...</div>

    <!-- No hay caja hoy: formulario de apertura -->
    <div v-else-if="!caja" class="bg-white rounded-2xl border border-gray-200 shadow-sm p-6">
      <p class="text-gray-600 mb-4">Aún no se ha abierto la caja de hoy.</p>
      <label class="block text-sm font-medium text-gray-700 mb-1">Fondo inicial</label>
      <div class="flex items-center gap-2 mb-4">
        <span class="text-lg font-bold text-gray-500">Q</span>
        <input v-model.number="fondoInicial" type="number" min="0" step="0.01"
          class="flex-1 text-2xl font-bold border-2 border-gray-300 rounded-xl px-3 py-3 focus:outline-none focus:border-orange-400" />
      </div>
      <p v-if="errorMsg" class="text-red-500 text-sm mb-3">{{ errorMsg }}</p>
      <button @click="abrirCaja" :disabled="!fondoInicial || fondoInicial < 0 || submitting"
        class="w-full bg-orange-500 hover:bg-orange-600 text-white font-bold py-4 rounded-xl text-lg transition disabled:opacity-40">
        📂 {{ submitting ? 'Abriendo...' : 'Abrir Caja' }}
      </button>
    </div>

    <!-- Caja abierta o cerrada -->
    <div v-else class="space-y-4">
      <div class="rounded-2xl p-5 shadow text-white" :class="caja.estado === 'abierta' ? 'bg-orange-500' : 'bg-gray-500'">
        <p class="text-sm opacity-80">
          {{ caja.es_de_hoy === false ? `Caja del ${fechaCorta(caja.fecha)}` : 'Caja de hoy' }} — {{ caja.estado === 'abierta' ? 'Abierta' : 'Cerrada' }}
        </p>
        <p class="text-3xl font-black">{{ formatQ(caja.fondo_inicial) }}</p>
        <p class="text-xs opacity-80">fondo inicial</p>
        <div v-if="caja.estado !== 'abierta'" class="mt-3 pt-3 border-t border-white/30 flex justify-between text-sm">
          <span>Descuadre</span>
          <span class="font-bold">{{ formatQ(caja.descuadre ?? 0) }}</span>
        </div>
      </div>

      <div v-if="caja.es_de_hoy === false && caja.estado === 'abierta'"
        class="bg-yellow-50 border border-yellow-300 text-yellow-800 rounded-xl p-4 text-sm">
        <p class="font-bold">Cierra la caja de ayer para abrir hoy</p>
        <p class="mt-1">Esta caja es del {{ fechaCorta(caja.fecha) }} y sigue abierta. Haz el inventario de cierre y ciérrala antes de abrir la de hoy.</p>
      </div>

      <!-- Entregas de efectivo de los vendedores: las pendientes arriba -->
      <EntregasEfectivoCaja @cambio="cargar" />
      <div v-if="actual" class="grid grid-cols-2 gap-3">
        <div class="col-span-2 bg-white rounded-xl border border-gray-200 p-4 text-center">
          <p class="text-xs text-gray-400 mb-1">Efectivo de ventas en caja (entregas confirmadas − vuelto entregado)</p>
          <p class="text-xl font-bold text-green-600">{{ formatQ(actual.ventas_efectivo ?? 0) }}</p>
        </div>
        <div class="bg-white rounded-xl border border-gray-200 p-4 text-center">
          <p class="text-xs text-gray-400 mb-1">Gastos hoy</p>
          <p class="text-xl font-bold text-red-500">{{ formatQ(actual.gastos_hoy) }}</p>
        </div>
        <div class="bg-white rounded-xl border border-gray-200 p-4 text-center">
          <p class="text-xs text-gray-400 mb-1">Fondos sin liquidar</p>
          <p class="text-xl font-bold text-blue-500">{{ formatQ(actual.fondos_entregados) }}</p>
        </div>
      </div>

      <div v-if="caja.estado === 'abierta'" class="grid grid-cols-2 gap-3">
        <RouterLink to="/caja/gastos" class="bg-white border border-gray-200 rounded-2xl p-5 text-center shadow-sm hover:border-orange-300">
          <div class="text-3xl mb-1">💰</div>
          <div class="font-bold text-gray-700 text-sm">Registrar Gasto</div>
        </RouterLink>
        <RouterLink to="/caja/desperdicios" class="bg-white border border-gray-200 rounded-2xl p-5 text-center shadow-sm hover:border-orange-300">
          <div class="text-3xl mb-1">🗑️</div>
          <div class="font-bold text-gray-700 text-sm">Desperdicio</div>
        </RouterLink>
        <!-- Lo que recibe la tienda (migración 024) y lo que manda a otra (025):
             columnas Ingreso y Salida del inventario. -->
        <RouterLink to="/caja/ingresos" class="relative bg-white border border-gray-200 rounded-2xl p-5 text-center shadow-sm hover:border-orange-300">
          <div class="text-3xl mb-1">📥</div>
          <div class="font-bold text-gray-700 text-sm">Ingresos</div>
          <span v-if="porRecibir" class="absolute top-2 right-2 bg-amber-500 text-white text-xs font-bold rounded-full px-2 py-0.5">
            {{ porRecibir }} por recibir
          </span>
        </RouterLink>
        <RouterLink to="/caja/salidas" class="bg-white border border-gray-200 rounded-2xl p-5 text-center shadow-sm hover:border-orange-300">
          <div class="text-3xl mb-1">📤</div>
          <div class="font-bold text-gray-700 text-sm">Salidas a otra tienda</div>
        </RouterLink>
        <RouterLink to="/caja/fondos-repartidor" class="bg-white border border-gray-200 rounded-2xl p-5 text-center shadow-sm hover:border-orange-300">
          <div class="text-3xl mb-1">🚚</div>
          <div class="font-bold text-gray-700 text-sm">Fondos Repartidor</div>
        </RouterLink>
        <RouterLink to="/caja/inventario/apertura" class="bg-white border border-gray-200 rounded-2xl p-5 text-center shadow-sm hover:border-orange-300">
          <div class="text-3xl mb-1">📋</div>
          <div class="font-bold text-gray-700 text-sm">Inventario inicial</div>
        </RouterLink>
        <RouterLink to="/caja/inventario/cierre" class="bg-white border border-gray-200 rounded-2xl p-5 text-center shadow-sm hover:border-orange-300">
          <div class="text-3xl mb-1">📝</div>
          <div class="font-bold text-gray-700 text-sm">Inventario de cierre</div>
        </RouterLink>
        <RouterLink to="/caja/stock" class="bg-white border border-gray-200 rounded-2xl p-5 text-center shadow-sm hover:border-orange-300">
          <div class="text-3xl mb-1">📊</div>
          <div class="font-bold text-gray-700 text-sm">Ver Stock Hoy</div>
        </RouterLink>
        <RouterLink to="/caja/cierre" class="col-span-2 bg-green-600 hover:bg-green-700 text-white rounded-2xl p-5 text-center shadow-sm font-bold text-lg">
          ✅ CERRAR CAJA
        </RouterLink>
      </div>

      <RouterLink v-else to="/caja/cierre" class="block bg-white border border-gray-200 rounded-2xl p-5 text-center shadow-sm hover:border-orange-300">
        <div class="font-bold text-gray-700">Ver reporte de cierre →</div>
      </RouterLink>
    </div>
  </div>
</template>

<script setup>
import { formatQ } from '@/utils/moneda.js'
import { ref, onMounted } from 'vue'
import api from '@/services/api'
import EstadoAgente from '@/components/EstadoAgente.vue'
import EntregasEfectivoCaja from '@/components/EntregasEfectivoCaja.vue'

const caja = ref(null)
const actual = ref(null)
const loading = ref(true)
const submitting = ref(false)
const errorMsg = ref('')
const fondoInicial = ref('')
// Transferencias de otras tiendas en camino hacia esta (aviso en Ingresos).
const porRecibir = ref(0)

function fechaCorta(iso) {
  if (!iso) return ''
  const [a, m, d] = iso.split('-')
  return `${d}/${m}/${a}`
}

async function cargar() {
  loading.value = true
  try {
    const { data } = await api.get('/api/caja/actual')
    actual.value = data
    caja.value = data
    api.get('/api/transferencias/en-curso')
      .then(({ data: tr }) => { porRecibir.value = tr.por_recibir.length })
      .catch(() => { porRecibir.value = 0 })
  } catch (e) {
    if (e.response?.status === 404) {
      caja.value = null
    }
  } finally {
    loading.value = false
  }
}

async function abrirCaja() {
  errorMsg.value = ''
  submitting.value = true
  try {
    const { data } = await api.post('/api/caja/abrir', { fondo_inicial: fondoInicial.value })
    caja.value = data
    await cargar()
  } catch (e) {
    errorMsg.value = e.response?.data?.detail || 'Error al abrir la caja'
  } finally {
    submitting.value = false
  }
}

onMounted(cargar)
</script>
