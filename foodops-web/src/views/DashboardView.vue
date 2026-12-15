<template>
  <div class="max-w-4xl mx-auto px-4 py-8">
    <div v-if="mostrandoCache" class="mb-4 bg-yellow-50 border border-yellow-200 rounded-lg px-4 py-2 text-sm text-yellow-700">
      {{ isOffline ? 'Sin conexión' : 'No se pudo actualizar' }} — mostrando datos guardados localmente.
    </div>

    <div class="flex items-center justify-between mb-6">
      <div>
        <h1 class="text-2xl font-bold text-gray-800">Dashboard</h1>
        <p class="text-gray-500 text-sm mt-0.5">Bienvenido, <strong>{{ auth.user?.username }}</strong></p>
      </div>
      <RouterLink
        to="/pos/nueva-orden"
        class="bg-orange-500 hover:bg-orange-600 text-white font-semibold px-4 py-2 rounded-lg text-sm transition"
      >
        Nueva Orden
      </RouterLink>
    </div>

    <div class="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-8">
      <div class="bg-white rounded-xl border border-gray-200 p-5 shadow-sm text-center">
        <p class="text-3xl font-bold text-orange-500">{{ ordenesValidas.length }}</p>
        <p class="text-gray-500 text-sm mt-1">Órdenes de hoy</p>
        <p v-if="canceladas" class="text-xs text-gray-400">{{ canceladas }} cancelada(s), no cuentan</p>
      </div>
      <div class="bg-white rounded-xl border border-gray-200 p-5 shadow-sm text-center">
        <p class="text-3xl font-bold text-green-500">{{ ordenesActivas }}</p>
        <p class="text-gray-500 text-sm mt-1">En cocina ahora</p>
        <p class="text-xs text-gray-400">pendientes o preparándose</p>
      </div>
      <div class="bg-white rounded-xl border border-gray-200 p-5 shadow-sm text-center">
        <p class="text-3xl font-bold text-gray-700">{{ formatQ(totalVentas) }}</p>
        <p class="text-gray-500 text-sm mt-1">Ventas de hoy</p>
        <p class="text-xs text-gray-400">todos los métodos de pago</p>
      </div>
    </div>

    <div class="bg-white rounded-xl border border-gray-200 shadow-sm p-5">
      <h2 class="font-semibold text-gray-700 mb-4">Últimas órdenes de hoy</h2>
      <OrdenList :ordenes="ordenes.slice(0, 5)" :loading="loading" />
    </div>
  </div>
</template>

<script setup>
import { formatQ } from '@/utils/moneda.js'
import { ref, computed, onMounted } from 'vue'
import { useAuthStore } from '@/store/index'
import OrdenList from '@/components/OrdenList.vue'
import { fetchOrdenesConCache } from '@/utils/ordenes.js'

const auth = useAuthStore()
const ordenes = ref([])
const loading = ref(false)
const isOffline = ref(!navigator.onLine)
const mostrandoCache = ref(false)

// Solo las órdenes de hoy (periodo=hoy). Las canceladas no cuentan como
// venta ni como orden, ni las que esperan al cliente sin cobrar (migración
// 023); la que ya se cobró y el cliente quiere más tarde sí cuenta.
const ordenesValidas = computed(() => ordenes.value.filter(o => o.estado !== 'cancelado' && o.estado_cobro !== 'en_espera'))
const canceladas = computed(() => ordenes.value.filter(o => o.estado === 'cancelado').length)
const ordenesActivas = computed(() =>
  ordenesValidas.value.filter(o => ['pendiente', 'preparando'].includes(o.estado)).length
)
const totalVentas = computed(() =>
  ordenesValidas.value.reduce((acc, o) => acc + (Number(o.total) || 0), 0)
)

async function fetchOrdenes() {
  loading.value = true
  const { ordenes: data, deCache } = await fetchOrdenesConCache({ periodo: 'hoy' })
  ordenes.value = data
  mostrandoCache.value = deCache
  loading.value = false
}

onMounted(() => {
  window.addEventListener('online', () => { isOffline.value = false; fetchOrdenes() })
  window.addEventListener('offline', () => { isOffline.value = true })
  fetchOrdenes()
})
</script>
