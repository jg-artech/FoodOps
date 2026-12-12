<template>
  <div class="max-w-5xl mx-auto px-4 py-6 space-y-4">
    <div class="flex items-center justify-between">
      <h1 class="text-2xl font-bold text-gray-800">Historial de cierres</h1>
      <RouterLink to="/caja" class="text-sm text-gray-500 hover:text-gray-700">← Caja</RouterLink>
    </div>

    <!-- Filtros -->
    <section class="bg-white rounded-2xl border border-gray-200 p-4 grid grid-cols-2 md:grid-cols-5 gap-3 items-end text-sm">
      <label v-if="auth.veTodasLasTiendas" class="col-span-2 md:col-span-1">
        <span class="block text-xs text-gray-500 mb-1">Tienda</span>
        <select v-model="filtros.punto_id" class="w-full border border-gray-300 rounded-lg px-2 py-2">
          <option value="">Todas las tiendas</option>
          <option v-for="t in tiendas" :key="t.id" :value="String(t.id)">{{ t.nombre }}</option>
        </select>
      </label>
      <label>
        <span class="block text-xs text-gray-500 mb-1">Desde</span>
        <input v-model="filtros.desde" type="date" class="w-full border border-gray-300 rounded-lg px-2 py-2" />
      </label>
      <label>
        <span class="block text-xs text-gray-500 mb-1">Hasta</span>
        <input v-model="filtros.hasta" type="date" class="w-full border border-gray-300 rounded-lg px-2 py-2" />
      </label>
      <label>
        <span class="block text-xs text-gray-500 mb-1">Revisión</span>
        <select v-model="filtros.revision" class="w-full border border-gray-300 rounded-lg px-2 py-2">
          <option value="todas">Todas</option>
          <option value="pendientes">Sin revisar</option>
          <option value="revisadas">Revisadas</option>
        </select>
      </label>
      <div class="flex gap-2">
        <button type="button" @click="cargar" class="flex-1 bg-orange-500 hover:bg-orange-600 text-white font-semibold py-2 rounded-lg">
          Buscar
        </button>
        <button type="button" @click="exportar" :disabled="exportando || !data?.cierres.length"
          class="flex-1 border border-green-600 text-green-700 font-semibold py-2 rounded-lg hover:bg-green-50 disabled:opacity-40">
          {{ exportando ? '...' : 'Excel' }}
        </button>
      </div>
    </section>

    <p v-if="error" class="bg-red-50 border border-red-200 rounded-2xl p-3 text-sm text-red-700">{{ error }}</p>
    <div v-if="loading" class="text-center py-12 text-gray-400">Cargando...</div>

    <template v-else-if="data">
      <!-- Resumen -->
      <section class="grid grid-cols-2 md:grid-cols-5 gap-3 text-sm">
        <div class="bg-white rounded-2xl border border-gray-200 p-4">
          <p class="text-xs text-gray-500">Cierres</p>
          <p class="text-xl font-black">{{ data.resumen.cierres }}</p>
        </div>
        <div class="bg-white rounded-2xl border border-gray-200 p-4">
          <p class="text-xs text-gray-500">Esperado</p>
          <p class="text-xl font-black tabular-nums">{{ formatQ(data.resumen.total_esperado) }}</p>
        </div>
        <div class="bg-white rounded-2xl border border-gray-200 p-4">
          <p class="text-xs text-gray-500">Contado</p>
          <p class="text-xl font-black tabular-nums">{{ formatQ(data.resumen.total_contado) }}</p>
        </div>
        <div class="rounded-2xl border p-4"
          :class="Math.abs(data.resumen.total_descuadre) < 0.005 ? 'bg-white border-gray-200' : 'bg-red-50 border-red-200'">
          <p class="text-xs text-gray-500">Descuadre acumulado</p>
          <p class="text-xl font-black tabular-nums">{{ formatQ(data.resumen.total_descuadre) }}</p>
          <p class="text-xs text-gray-500">{{ data.resumen.fuera_de_margen }} fuera de margen</p>
        </div>
        <div class="rounded-2xl border p-4"
          :class="data.resumen.sin_revisar ? 'bg-amber-50 border-amber-200' : 'bg-white border-gray-200'">
          <p class="text-xs text-gray-500">Sin revisar</p>
          <p class="text-xl font-black">{{ data.resumen.sin_revisar }}</p>
        </div>
      </section>

      <!-- Lista -->
      <section class="bg-white rounded-2xl border border-gray-200 overflow-x-auto">
        <p v-if="!data.cierres.length" class="p-6 text-center text-gray-400 text-sm">No hay cierres con esos filtros.</p>
        <table v-else class="w-full text-sm">
          <thead class="text-xs text-gray-400 uppercase bg-gray-50">
            <tr>
              <th class="text-left px-3 py-2">Fecha</th>
              <th v-if="mostrarTienda" class="text-left px-3 py-2">Tienda</th>
              <th class="text-left px-3 py-2">Cerró</th>
              <th class="text-right px-3 py-2">Esperado</th>
              <th class="text-right px-3 py-2">Contado</th>
              <th class="text-right px-3 py-2">Descuadre</th>
              <th class="text-left px-3 py-2">Revisión</th>
              <th class="px-3 py-2"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="c in data.cierres" :key="c.id" class="border-t hover:bg-orange-50 cursor-pointer"
              @click="router.push(`/caja/cierres/${c.id}`)">
              <td class="px-3 py-2">
                <p class="font-semibold">{{ fecha(c.fecha) }}</p>
                <p class="text-xs text-gray-400">cerró {{ fechaHora(c.cerrada_at) }}</p>
              </td>
              <td v-if="mostrarTienda" class="px-3 py-2">{{ c.punto_nombre }}</td>
              <td class="px-3 py-2">
                {{ c.cerrada_por_nombre || '—' }}
                <span v-if="!c.con_arqueo" class="block text-xs text-gray-400">sin arqueo</span>
              </td>
              <td class="px-3 py-2 text-right tabular-nums">{{ formatQ(c.efectivo_esperado) }}</td>
              <td class="px-3 py-2 text-right tabular-nums">{{ formatQ(c.efectivo_contado) }}</td>
              <td class="px-3 py-2 text-right tabular-nums font-bold"
                :class="c.fuera_de_margen ? 'text-red-600' : 'text-green-700'">
                {{ formatQ(c.descuadre) }}
              </td>
              <td class="px-3 py-2">
                <span v-if="c.revisada" class="text-xs bg-green-100 text-green-800 rounded-full px-2 py-0.5" :title="c.observacion_gerente || ''">
                  ✓ {{ c.revisada_por_nombre || 'Revisado' }}
                </span>
                <span v-else class="text-xs bg-amber-100 text-amber-800 rounded-full px-2 py-0.5">Sin revisar</span>
              </td>
              <td class="px-3 py-2 text-right text-orange-600 font-semibold">Ver →</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import api from '@/services/api'
import { useAuthStore } from '@/store/index'
import { formatQ } from '@/utils/moneda.js'
import { descargarArchivo } from '@/utils/descargas.js'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

function hoyLocal() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
function haceDias(n) {
  const d = new Date()
  d.setDate(d.getDate() - n)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

// Los filtros viven en la URL: al volver de un reporte se conserva la búsqueda.
const filtros = reactive({
  punto_id: route.query.punto_id ?? (auth.puntoActivo != null ? String(auth.puntoActivo) : ''),
  desde: route.query.desde || haceDias(30),
  hasta: route.query.hasta || hoyLocal(),
  revision: route.query.revision || 'todas',
})
const tiendas = ref([])
const data = ref(null)
const loading = ref(false)
const exportando = ref(false)
const error = ref('')

const mostrarTienda = computed(() => auth.veTodasLasTiendas && !data.value?.filtros.punto_id)

function params() {
  const p = { desde: filtros.desde, hasta: filtros.hasta, revision: filtros.revision }
  if (auth.veTodasLasTiendas && filtros.punto_id) p.punto_id = filtros.punto_id
  return p
}

function mensaje(e, porDefecto) {
  const d = e?.response?.data?.detail
  if (Array.isArray(d)) return d.map((x) => x.msg).join('. ')
  return d || e?.message || porDefecto
}

async function cargar() {
  error.value = ''
  loading.value = true
  router.replace({ query: params() })
  try {
    const { data: d } = await api.get('/api/caja/cierres', { params: params() })
    data.value = d
  } catch (e) {
    data.value = null
    error.value = mensaje(e, 'No se pudo cargar el historial')
  } finally {
    loading.value = false
  }
}

async function exportar() {
  error.value = ''
  exportando.value = true
  try {
    await descargarArchivo('/api/caja/cierres/excel', params(), `cierres_${filtros.desde}_${filtros.hasta}.xlsx`)
  } catch (e) {
    error.value = e.message
  } finally {
    exportando.value = false
  }
}

function fecha(iso) {
  const [a, m, d] = String(iso || '').split('-')
  return a && m && d ? `${d}/${m}/${a}` : iso
}
function fechaHora(iso) {
  if (!iso) return '—'
  const d = new Date(String(iso).replace(' ', 'T') + (/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? '' : 'Z'))
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString('es-GT', { dateStyle: 'short', timeStyle: 'short' })
}

onMounted(async () => {
  if (auth.veTodasLasTiendas) {
    try {
      const { data: t } = await api.get('/api/puntos-venta')
      tiendas.value = t
    } catch {
      tiendas.value = []
    }
  }
  await cargar()
})
</script>
