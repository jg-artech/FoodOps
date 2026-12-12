<template>
  <div class="max-w-4xl mx-auto px-4 py-8">
    <div v-if="mostrandoCache" class="mb-4 bg-yellow-50 border border-yellow-200 rounded-lg px-4 py-2 text-sm text-yellow-700">
      {{ isOffline ? 'Sin conexión' : 'No se pudo actualizar' }} — mostrando órdenes guardadas localmente.
    </div>

    <div class="flex items-center justify-between mb-6">
      <h1 class="text-2xl font-bold text-gray-800">{{ periodo === 'todas' ? 'Todas las órdenes' : 'Órdenes de hoy' }}</h1>
      <button
        @click="showForm = !showForm"
        :disabled="isOffline"
        class="bg-orange-500 hover:bg-orange-600 text-white font-semibold px-4 py-2 rounded-lg text-sm transition disabled:opacity-50"
      >
        {{ showForm ? 'Ver listado' : '+ Nueva Orden' }}
      </button>
    </div>

    <!-- Hoy o todas las fechas (responsable, gerentes y admin), igual que
         Órdenes del POS. -->
    <div v-if="puedeVerTodasLasFechas && !showForm" class="inline-flex rounded-lg border border-gray-300 overflow-hidden mb-4 text-sm">
      <button v-for="op in periodos" :key="op.value" @click="cambiarPeriodo(op.value)"
        class="px-4 py-1.5 font-semibold transition"
        :class="periodo === op.value ? 'bg-orange-500 text-white' : 'bg-white text-gray-600 hover:bg-gray-100'">
        {{ op.label }}
      </button>
    </div>

    <div v-if="showForm" class="bg-white rounded-xl border border-gray-200 shadow-sm p-6 mb-6">
      <h2 class="font-semibold text-gray-700 mb-4">Nueva Orden</h2>
      <OrdenForm @created="onOrdenCreada" @cancel="showForm = false" />
    </div>

    <div v-else class="bg-white rounded-xl border border-gray-200 shadow-sm p-5">
      <OrdenList :ordenes="ordenes" :loading="loading" />
    </div>
  </div>
</template>

<script setup>
import { computed, ref, onMounted } from 'vue'
import { ROLES_VER_ORDENES_TODAS_FECHAS, tieneRol } from '@/permisos.js'
import { useAuthStore } from '@/store/index'
import OrdenForm from '@/components/OrdenForm.vue'
import OrdenList from '@/components/OrdenList.vue'
import { fetchOrdenesConCache, guardarOrdenesEnCache } from '@/utils/ordenes.js'

const auth = useAuthStore()
const ordenes = ref([])
const loading = ref(false)
const showForm = ref(false)
const isOffline = ref(!navigator.onLine)
const mostrandoCache = ref(false)

// Por defecto solo las de hoy; "todas" solo para quien puede verlas (el
// backend responde 403 a los demás).
const puedeVerTodasLasFechas = computed(() => tieneRol(auth.user, ROLES_VER_ORDENES_TODAS_FECHAS))
const periodo = ref('hoy')
const periodos = [
  { value: 'hoy', label: 'Hoy' },
  { value: 'todas', label: 'Todas las fechas' },
]
function cambiarPeriodo(valor) {
  if (periodo.value === valor) return
  periodo.value = valor
  ordenes.value = []
  fetchOrdenes()
}

async function fetchOrdenes() {
  loading.value = true
  const { ordenes: data, deCache } = await fetchOrdenesConCache({ periodo: periodo.value })
  ordenes.value = data
  mostrandoCache.value = deCache
  loading.value = false
}

function onOrdenCreada(nuevaOrden) {
  ordenes.value.unshift(nuevaOrden)
  guardarOrdenesEnCache(ordenes.value, { periodo: periodo.value })
  showForm.value = false
}

onMounted(() => {
  window.addEventListener('online', () => { isOffline.value = false; fetchOrdenes() })
  window.addEventListener('offline', () => { isOffline.value = true })
  fetchOrdenes()
})
</script>
