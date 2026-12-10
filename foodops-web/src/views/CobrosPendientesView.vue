<template>
  <div class="max-w-2xl mx-auto px-4 py-6">
    <div class="flex items-center justify-between mb-1">
      <h1 class="text-2xl font-bold text-gray-800">Cobros Pendientes</h1>
      <!-- gerente_punto no entra a /caja: el enlace lo mandaría a su inicio -->
      <RouterLink v-if="puedeVerCaja" to="/caja" class="text-sm text-gray-500 hover:text-gray-700">← Caja</RouterLink>
    </div>
    <p class="text-sm text-gray-400 mb-3">
      Órdenes en efectivo entregadas por el vendedor, esperando que confirmes cuánto recibiste de verdad.
    </p>
    <EstadoAgente class="mb-3" />
    <AbrirCajon class="mb-4" />

    <!-- Entregas de efectivo pendientes para quien no entra a Caja (gerente_punto) -->
    <EntregasEfectivoCaja v-if="verEntregas" solo-pendientes class="mb-4" />

    <!-- Último cobro confirmado: el ticket de efectivo se imprime ahora (§7, §12) -->
    <div v-if="ultimaConfirmada" class="bg-green-50 border border-green-200 rounded-2xl p-4 mb-4">
      <div class="flex items-center justify-between gap-3">
        <p class="text-sm text-green-700">
          ✅ Cobro de <strong>{{ ultimaConfirmada.numero_orden }}</strong> confirmado.
        </p>
        <button @click="impresion.imprimir(ultimaConfirmada)" :disabled="impresion.enviando"
          class="bg-gray-800 hover:bg-gray-900 text-white text-sm font-semibold px-3 py-2 rounded-xl shrink-0 disabled:opacity-60">
          🖨️ Imprimir ticket
        </button>
      </div>
      <EstadoImpresionTicket :impresion="impresion" class="mt-2" />
      <!-- Ya cobrada: si requiere factura, aquí se puede marcar generada -->
      <EstadoFactura :orden="ultimaConfirmada" class="mt-2"
        @actualizado="(df) => (ultimaConfirmada = { ...ultimaConfirmada, datos_factura: df })" />
    </div>

    <div v-if="loading" class="text-center py-12 text-gray-400">Cargando...</div>

    <div v-else-if="ordenes.length === 0" class="bg-white rounded-2xl border border-gray-200 shadow-sm py-12 text-center">
      <div class="text-4xl mb-2">✅</div>
      <p class="text-gray-500">No hay cobros pendientes de confirmar.</p>
    </div>

    <div v-else class="space-y-3">
      <div v-for="orden in ordenes" :key="orden.id"
        class="bg-white rounded-2xl border border-amber-200 shadow-sm p-4">
        <div class="flex items-start justify-between mb-2">
          <div>
            <p class="font-bold text-gray-800">{{ orden.numero_orden }}</p>
            <p class="text-xs text-gray-400">{{ horaFormato(orden.created_at) }} · tomó: {{ orden.tomada_por_nombre || '—' }}</p>
          </div>
          <span class="text-xs font-bold px-2 py-1 rounded-full bg-amber-100 text-amber-700">
            PENDIENTE
          </span>
        </div>

        <p class="text-sm text-gray-600 mb-3">
          {{ orden.es_domicilio ? '🏠' : '🥡' }}
          <span class="font-medium">{{ orden.cliente_nombre || 'Para llevar' }}</span>
        </p>

        <EstadoFactura :orden="orden" class="mb-3" />

        <div class="bg-gray-50 rounded-xl p-3 text-sm space-y-1 mb-3">
          <!-- Concepto: productos y cargo de entrega, que se cobra junto con la orden -->
          <template v-if="cargoDe(orden.items)">
            <div class="flex justify-between text-gray-500">
              <span>Productos</span>
              <span>{{ formatQ(orden.total - cargoDe(orden.items).subtotal) }}</span>
            </div>
            <div class="flex justify-between text-gray-500">
              <span>🛵 Cargo de entrega</span>
              <span>{{ formatQ(cargoDe(orden.items).subtotal) }}</span>
            </div>
          </template>
          <div class="flex justify-between">
            <span class="text-gray-500">Total de la orden</span>
            <span class="font-bold">{{ formatQ(orden.total) }}</span>
          </div>
          <div class="flex justify-between text-gray-400 text-xs">
            <span>Estimado por el vendedor</span>
            <span>recibió {{ formatQ(orden.dinero_recibido ?? 0) }}, vuelto {{ formatQ(orden.vuelto ?? 0) }}</span>
          </div>
        </div>

        <button @click="abrirConfirmar(orden)"
          class="w-full bg-orange-500 hover:bg-orange-600 text-white font-semibold py-2.5 rounded-xl text-sm transition">
          Confirmar cobro
        </button>
      </div>
    </div>

    <p v-if="errorMsg" class="text-red-500 text-sm text-center mt-4">{{ errorMsg }}</p>

    <!-- Modal de confirmación -->
    <div v-if="ordenActiva" class="fixed inset-0 bg-black/50 flex items-end sm:items-center justify-center px-4 z-50">
      <div class="bg-white rounded-2xl p-6 max-w-sm w-full">
        <p class="font-bold text-gray-800 text-lg mb-1">{{ ordenActiva.numero_orden }}</p>
        <p class="text-sm text-gray-500" :class="cargoDe(ordenActiva.items) ? 'mb-1' : 'mb-4'">Total: <strong>{{ formatQ(ordenActiva.total) }}</strong></p>
        <p v-if="cargoDe(ordenActiva.items)" class="text-xs text-gray-500 mb-4">
          Incluye productos {{ formatQ(ordenActiva.total - cargoDe(ordenActiva.items).subtotal) }}
          y cargo de entrega {{ formatQ(cargoDe(ordenActiva.items).subtotal) }}
        </p>

        <label class="block text-xs text-gray-500 mb-1">¿Cuánto efectivo recibiste?</label>
        <input v-model.number="form.monto_recibido" type="number" min="0" step="0.01" autofocus
          class="w-full text-2xl font-black text-center border-2 border-gray-300 rounded-xl px-3 py-3 mb-3 focus:outline-none focus:border-orange-400" />

        <label class="block text-xs text-gray-500 mb-1">¿Cuánto vuelto entregaste?</label>
        <input v-model.number="form.vuelto_entregado" type="number" min="0" step="0.01"
          class="w-full text-xl font-bold text-center border-2 border-gray-300 rounded-xl px-3 py-2 mb-4 focus:outline-none focus:border-orange-400" />

        <p v-if="vueltoCalculadoDistinto" class="text-xs text-amber-600 mb-3 text-center">
          ⚠ El vuelto que escribiste no coincide con recibido − total ({{ formatQ(vueltoCalculado) }}). Se guarda igual tal como lo confirmes.
        </p>

        <p v-if="modalError" class="text-red-500 text-xs text-center mb-3">{{ modalError }}</p>

        <div class="flex gap-3">
          <button @click="ordenActiva = null" class="flex-1 border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl">
            Cancelar
          </button>
          <button @click="confirmarCobro" :disabled="guardando"
            class="flex-1 bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl disabled:opacity-40">
            {{ guardando ? 'Guardando...' : 'Confirmar' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { formatQ } from '@/utils/moneda.js'
import { cargoDe } from '@/utils/cargoEntrega.js'
import { ref, reactive, computed, onMounted } from 'vue'
import api from '@/services/api'
import AbrirCajon from '@/components/AbrirCajon.vue'
import EstadoAgente from '@/components/EstadoAgente.vue'
import EstadoImpresionTicket from '@/components/EstadoImpresionTicket.vue'
import EstadoFactura from '@/components/EstadoFactura.vue'
import { useImpresionTicket } from '@/utils/impresionTicket.js'
import EntregasEfectivoCaja from '@/components/EntregasEfectivoCaja.vue'
import { useAuthStore } from '@/store/index'
import { ROLES_CAJA, tieneRol, verEntregasEnCobros } from '@/permisos.js'

const auth = useAuthStore()
const puedeVerCaja = computed(() => tieneRol(auth.user, ROLES_CAJA))
const verEntregas = computed(() => verEntregasEnCobros(auth.user))

const ordenes = ref([])
const loading = ref(true)
const errorMsg = ref('')

const ordenActiva = ref(null)
const modalError = ref('')
const guardando = ref(false)
const form = reactive({ monto_recibido: null, vuelto_entregado: null })

// Orden recién confirmada, para ofrecer "Imprimir ticket" (mismo flujo que
// el resto de la app: agente si está activo, window.print() si no).
const ultimaConfirmada = ref(null)
const impresion = reactive(useImpresionTicket())

function horaFormato(fecha) {
  if (!fecha) return ''
  return new Date(fecha.replace(' ', 'T') + 'Z').toLocaleTimeString('es-GT', { hour: '2-digit', minute: '2-digit' })
}

const vueltoCalculado = computed(() => {
  if (!ordenActiva.value || form.monto_recibido == null) return 0
  return form.monto_recibido - Number(ordenActiva.value.total)
})
const vueltoCalculadoDistinto = computed(() =>
  form.vuelto_entregado != null && Math.abs(form.vuelto_entregado - vueltoCalculado.value) > 0.01
)

async function cargar() {
  errorMsg.value = ''
  try {
    const { data } = await api.get('/api/ordenes/', { params: { estado_cobro: 'pendiente_recibir' } })
    ordenes.value = data
  } catch (e) {
    errorMsg.value = e.response?.data?.detail || 'Error al cargar los cobros pendientes'
  } finally {
    loading.value = false
  }
}

function abrirConfirmar(orden) {
  ordenActiva.value = orden
  modalError.value = ''
  // Precarga con el estimado del vendedor - el responsable lo ajusta si el
  // billete real que llegó fue distinto.
  form.monto_recibido = orden.dinero_recibido ?? orden.total
  form.vuelto_entregado = orden.vuelto ?? Math.max(0, (orden.dinero_recibido ?? orden.total) - orden.total)
}

async function confirmarCobro() {
  modalError.value = ''
  if (form.monto_recibido == null || form.monto_recibido < 0 || form.vuelto_entregado == null || form.vuelto_entregado < 0) {
    modalError.value = 'Completa ambos montos'
    return
  }
  guardando.value = true
  try {
    const { data } = await api.post(`/api/ordenes/${ordenActiva.value.id}/confirmar-cobro`, {
      monto_recibido: form.monto_recibido,
      vuelto_entregado: form.vuelto_entregado,
    })
    // La respuesta no trae tomada_por_nombre; se conserva el de la lista
    // para el ticket impreso desde el navegador.
    impresion.limpiar()
    ultimaConfirmada.value = {
      ...ordenActiva.value,
      ...data,
      tomada_por_nombre: data.tomada_por_nombre ?? ordenActiva.value.tomada_por_nombre,
    }
    ordenes.value = ordenes.value.filter((o) => o.id !== ordenActiva.value.id)
    ordenActiva.value = null
  } catch (e) {
    modalError.value = e.response?.data?.detail || 'Error al confirmar el cobro'
  } finally {
    guardando.value = false
  }
}

onMounted(cargar)
</script>
