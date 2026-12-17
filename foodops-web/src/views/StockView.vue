<template>
  <div class="max-w-2xl mx-auto px-4 py-6">
    <div class="flex items-center justify-between mb-4">
      <h1 class="text-2xl font-bold text-gray-800">Stock en Vivo</h1>
      <RouterLink to="/caja" class="text-sm text-gray-500 hover:text-gray-700">← Caja</RouterLink>
    </div>

    <!-- Selector de tienda (solo gerencia con varias tiendas) -->
    <div v-if="esGerencia && tiendas.length > 1" class="flex gap-2 mb-4 overflow-x-auto pb-1">
      <button v-for="t in tiendas" :key="t.punto.id" @click="seleccionarTienda(t.punto.id)"
        class="px-4 py-2 rounded-xl text-sm font-semibold whitespace-nowrap border-2 transition-all"
        :class="puntoSeleccionado === t.punto.id ? 'border-orange-500 bg-orange-50 text-orange-700' : 'border-gray-200 text-gray-500'">
        {{ t.punto.nombre }}
      </button>
    </div>

    <div v-if="loading" class="text-center py-12 text-gray-400">Cargando...</div>

    <div v-else class="space-y-4">
      <!-- Resumen -->
      <!-- Para todos los roles, contado con el estado de cada fila. -->
      <div v-if="stock.length" class="grid grid-cols-4 gap-3">
        <div v-for="e in ESTADOS" :key="e.clave" class="rounded-xl p-3 text-center border" :class="tarjetaEstado[e.clave]">
          <p class="text-2xl font-black">{{ resumen[e.clave] }}</p>
          <p class="text-xs">{{ e.etiqueta }}</p>
        </div>
      </div>

      <!-- Tabla de stock -->
      <div class="bg-white rounded-2xl border border-gray-200 shadow-sm overflow-hidden">
        <div class="overflow-x-auto">
          <table class="w-full text-sm">
            <thead class="bg-gray-50 text-gray-500 text-xs uppercase">
              <tr>
                <th class="text-left px-3 py-2">Item</th>
                <th class="text-right px-3 py-2">Apertura</th>
                <th class="text-right px-3 py-2" title="Recibido desde la apertura: pedidos, ingresos y transferencias de otras tiendas">Ingreso</th>
                <th class="text-right px-3 py-2" title="Enviado a otras tiendas desde la apertura">Salida</th>
                <th class="text-right px-3 py-2" title="Receta de las ventas, sin órdenes canceladas">Consumo</th>
                <th class="text-right px-3 py-2">Desperdicio</th>
                <th class="text-right px-3 py-2">Inv. teórico</th>
                <template v-if="hayCierre">
                  <th class="text-right px-3 py-2">Cierre</th>
                  <th class="text-right px-3 py-2">Diferencia</th>
                </template>
                <th class="text-center px-3 py-2">Estado</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in stockConEstado" :key="item.item_id" class="border-t border-gray-100">
                <td class="px-3 py-2 font-medium text-gray-800">{{ item.nombre }}</td>
                <td class="px-3 py-2 text-right text-gray-500">{{ item.cantidad_apertura }}</td>
                <!-- El estimado ya lo sumaba (apertura + ingreso - consumo), pero la
                     tabla no lo mostraba y el estimado parecía mal (2026-12-14). -->
                <td class="px-3 py-2 text-right"
                  :class="item.cantidad_recibida > 0 ? 'text-blue-600 font-semibold' : 'text-gray-500'">
                  {{ item.cantidad_recibida > 0 ? `+${item.cantidad_recibida}` : 0 }}
                </td>
                <td class="px-3 py-2 text-right"
                  :class="item.salida > 0 ? 'text-purple-600 font-semibold' : 'text-gray-500'">
                  {{ item.salida > 0 ? `−${item.salida}` : 0 }}
                </td>
                <td class="px-3 py-2 text-right text-gray-500">{{ item.consumo_teorico }}</td>
                <td class="px-3 py-2 text-right text-gray-500">{{ item.desperdicio ?? 0 }}</td>
                <td class="px-3 py-2 text-right font-bold text-gray-800">{{ item.stock_estimado }}</td>
                <template v-if="hayCierre">
                  <td class="px-3 py-2 text-right text-gray-500">{{ item.cantidad_cierre ?? '—' }}</td>
                  <td class="px-3 py-2 text-right" :class="claseDiferencia(item.diferencia)">{{ item.diferencia ?? '—' }}</td>
                </template>
                <td class="px-3 py-2 text-center">
                  <span class="inline-block w-3 h-3 rounded-full" :class="colorEstado(item.estado)" :title="motivoEstado(item)" />
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <!-- Mismo cálculo que el inventario del reporte de cierre (2026-12-17). -->
        <p class="text-xs text-gray-400 px-3 py-2 border-t border-gray-100">
          Desde la apertura de la caja en curso (si no hay una abierta, la última).
          Inv. teórico = apertura + ingreso − salida − consumo − desperdicio.
          <span v-if="hayCierre">Diferencia = teórico − cierre: positiva, falta; negativa, sobra.</span>
          <br />Estado: con regla de abastecimiento, por su mínimo (bajo la mitad, urgente; bajo el mínimo, por pedir);
          sin regla, por los días que alcanza con el consumo promedio de 7 días (menos de 2, urgente; menos de 5, por pedir).
          Gris: sin regla ni consumo. Pasa el puntero sobre el punto para ver el motivo.
        </p>
      </div>

      <!-- Recomendaciones (solo gerencia) -->
      <div v-if="recomendacionesUrgentes.length" class="bg-white rounded-2xl border border-red-200 shadow-sm p-5">
        <h2 class="font-bold text-red-600 mb-3">🚨 Recomendaciones de reabastecimiento</h2>
        <div class="space-y-2 mb-4">
          <label v-for="r in recomendacionesUrgentes" :key="r.item_id"
            class="flex items-center gap-3 border border-gray-200 rounded-xl p-3">
            <input type="checkbox" v-model="seleccionados[r.item_id]" class="w-5 h-5 accent-orange-500" />
            <div class="flex-1 min-w-0">
              <p class="font-semibold text-gray-800 text-sm">{{ r.nombre }}</p>
              <p class="text-xs text-gray-400">
                {{ r.dias_disponibles !== null ? `${r.dias_disponibles.toFixed(1)} días disponibles` : 'sin historial' }}
              </p>
            </div>
            <span class="font-bold text-orange-500">{{ r.cantidad_sugerida.toFixed(0) }}</span>
          </label>
        </div>
        <p v-if="errorMsg" class="text-red-500 text-sm mb-2">{{ errorMsg }}</p>
        <button @click="crearPedido" :disabled="!haySeleccionados || creandoPedido"
          class="w-full bg-orange-500 hover:bg-orange-600 text-white font-bold py-3 rounded-xl transition disabled:opacity-40">
          {{ creandoPedido ? 'Creando...' : '+ Crear Pedido de Reabastecimiento' }}
        </button>
      </div>

      <RouterLink v-if="puedeAbastecimiento" to="/caja/abastecimiento" class="block text-center bg-orange-50 border border-orange-200 text-orange-700 font-semibold py-3 rounded-xl hover:bg-orange-100">
        🚚 Abastecimiento por responsable
      </RouterLink>

      <div v-if="!esGerencia" class="grid grid-cols-2 gap-2">
        <RouterLink to="/caja/ingresos" class="block text-center bg-orange-500 hover:bg-orange-600 text-white font-semibold py-3 rounded-xl">
          📥 Lo que llegó
        </RouterLink>
        <RouterLink to="/caja/salidas" class="block text-center bg-orange-500 hover:bg-orange-600 text-white font-semibold py-3 rounded-xl">
          📤 Enviar a otra tienda
        </RouterLink>
      </div>
      <RouterLink to="/caja/pedidos-reabastecimiento" class="block text-center border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl hover:bg-gray-50">
        📋 Ver pedidos de reabastecimiento
      </RouterLink>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { useAuthStore } from '@/store/index'
import api from '@/services/api'
import { ESTADOS, colorEstado, motivoEstado, resumenEstados } from '@/utils/estadoStock.js'

const auth = useAuthStore()
const esGerencia = computed(() => ['gerente_general', 'admin'].includes(auth.user?.rol))
const puedeAbastecimiento = computed(() => ['gerente_central', 'gerente_general', 'admin'].includes(auth.user?.rol))

const tiendas = ref([])
const puntoSeleccionado = ref(auth.puntoActivo || auth.puntoId)
const stock = ref([])
const recomendaciones = ref([])
const seleccionados = reactive({})
const loading = ref(true)
const creandoPedido = ref(false)
const errorMsg = ref('')

// El estado viene en cada fila, para todos los roles (antes solo gerencia lo
// tenía y al responsable le salía todo en verde).
const stockConEstado = computed(() => stock.value)
const resumen = computed(() => resumenEstados(stock.value))
const tarjetaEstado = {
  URGENTE: 'bg-red-50 border-red-200 text-red-600',
  NORMAL: 'bg-yellow-50 border-yellow-200 text-yellow-700',
  OK: 'bg-green-50 border-green-200 text-green-700',
  SIN_DATOS: 'bg-gray-50 border-gray-200 text-gray-500',
}

// Las columnas de cierre salen cuando ya se contó el cierre de la caja.
const hayCierre = computed(() => stock.value.some((s) => s.cantidad_cierre != null))
// Positiva: falta producto; negativa: sobra.
function claseDiferencia(d) {
  if (!d) return 'text-gray-500'
  return d > 0 ? 'text-red-600 font-semibold' : 'text-amber-600 font-semibold'
}
const recomendacionesUrgentes = computed(() => recomendaciones.value.filter((r) => r.recomendacion === 'URGENTE'))
const haySeleccionados = computed(() => Object.values(seleccionados).some(Boolean))

async function cargar() {
  loading.value = true
  errorMsg.value = ''
  try {
    if (esGerencia.value) {
      const { data: multi } = await api.get('/api/gerencia/dashboard/multi-tienda')
      tiendas.value = multi
      if (!puntoSeleccionado.value && multi.length) puntoSeleccionado.value = multi[0].punto.id

      const { data } = await api.get('/api/gerencia/dashboard', { params: { punto_id: puntoSeleccionado.value } })
      stock.value = data.stock
      recomendaciones.value = data.recomendaciones
    } else {
      const { data } = await api.get('/api/stock/actual')
      stock.value = data
      recomendaciones.value = []
    }
  } finally {
    loading.value = false
  }
}

async function crearPedido() {
  errorMsg.value = ''
  creandoPedido.value = true
  try {
    const items = recomendacionesUrgentes.value
      .filter((r) => seleccionados[r.item_id])
      .map((r) => ({ item_id: r.item_id, cantidad: r.cantidad_sugerida, razon: 'stock_bajo' }))
    await api.post('/api/pedidos-reabastecimiento', { tipo: 'solicitud_central', items })
    Object.keys(seleccionados).forEach((k) => delete seleccionados[k])
    await cargar()
  } catch (e) {
    errorMsg.value = e.response?.data?.detail || 'Error al crear el pedido'
  } finally {
    creandoPedido.value = false
  }
}

function seleccionarTienda(puntoId) {
  puntoSeleccionado.value = puntoId
  // Mantiene el selector global de la NavBar en sintonía con esta vista.
  if (auth.veTodasLasTiendas) auth.seleccionarTienda(puntoId)
  cargar()
}

onMounted(cargar)
</script>
