<template>
  <div class="bg-white rounded-xl border-2 shadow-sm p-4 flex flex-col gap-3" :class="borderClase">
    <!-- Header -->
    <div class="flex items-start justify-between">
      <div>
        <p class="font-bold text-gray-800">{{ orden.numero_orden }}</p>
        <p class="text-xs text-gray-400">{{ horaFormato }}</p>
      </div>
      <div class="flex flex-col items-end gap-1">
        <span class="text-xs font-bold px-2 py-1 rounded-full" :class="estadoClase">
          {{ etiquetaEstado(orden.estado).toUpperCase() }}
        </span>
        <span v-if="orden.estado === 'en_espera'"
          class="text-xs font-bold px-2 py-0.5 rounded-full"
          :class="orden.estado_cobro === 'en_espera' ? 'bg-violet-100 text-violet-700' : 'bg-green-100 text-green-700'">
          {{ orden.estado_cobro === 'en_espera' ? '📞 paga al llegar' : '✅ pagada · la quiere más tarde' }}
        </span>
        <!-- Una cancelada conserva pendiente_recibir, pero ya no hay cobro que esperar. -->
        <span v-if="orden.estado_cobro === 'pendiente_recibir' && orden.estado !== 'cancelado'"
          class="text-xs font-bold px-2 py-0.5 rounded-full bg-amber-100 text-amber-700">
          {{ orden.es_domicilio && orden.metodo_pago === 'efectivo' ? '🛵 cobra el piloto' : '💵 cobro pendiente' }}
        </span>
      </div>
    </div>

    <!-- Cliente -->
    <p class="text-sm text-gray-600">
      {{ orden.es_domicilio ? '🏠' : '🥡' }}
      <span class="font-medium">{{ orden.cliente_nombre || 'Para llevar' }}</span>
      <span v-if="orden.cliente_direccion" class="text-gray-400"> · {{ orden.cliente_direccion }}</span>
      <span v-if="tieneDatosEntrega(orden) && orden.cliente_telefono" class="text-gray-400"> · 📞 {{ orden.cliente_telefono }}</span>
    </p>

    <!-- Items con contenido de combos -->
    <div v-if="orden.items?.length" class="space-y-2">
      <div v-for="item in productos" :key="item.producto">
        <p class="text-sm text-gray-800 font-semibold">
          <span class="text-orange-500 font-bold">{{ item.cantidad }}×</span> {{ item.producto }}
        </p>
        <p v-if="getContenido(item)" class="text-xs text-gray-500 ml-4 mt-0.5 leading-relaxed">
          📦 {{ getContenido(item) }}
        </p>
      </div>
      <p v-if="cargo" class="text-sm text-gray-700 flex justify-between">
        <span>🛵 Cargo de entrega</span>
        <span class="font-semibold">{{ totalOculto ? '—' : formatQ(cargo.subtotal ?? cargo.precio_unitario) }}</span>
      </p>
    </div>

    <!-- Requerimientos especiales -->
    <div v-if="orden.notas_especiales" class="bg-amber-50 border border-amber-300 rounded-lg px-3 py-2">
      <p class="text-xs font-bold text-amber-700 mb-0.5">⚠️ Requerimientos especiales:</p>
      <p class="text-xs text-amber-900 font-medium">{{ orden.notas_especiales }}</p>
    </div>

    <EstadoFactura :orden="orden" />

    <!-- Footer -->
    <div class="flex items-center justify-between mt-auto">
      <span class="font-bold text-orange-500">{{ totalOculto ? '—' : formatQ(orden.total) }}</span>
      <div class="flex gap-2">
        <button
          v-if="puedeReimprimir(auth.user, orden) && orden.estado !== 'en_espera'"
          @click="impresion.imprimir(orden)"
          :disabled="impresion.enviando"
          title="Reimprimir ticket"
          class="text-xs bg-gray-100 hover:bg-gray-200 text-gray-700 px-2 py-1 rounded font-medium"
        >
          🖨️
        </button>
        <slot name="acciones" />
      </div>
    </div>
    <EstadoImpresionTicket :impresion="impresion" />
    <HistorialImpresion :orden-id="orden.id" />
  </div>
</template>

<script setup>
import { formatQ } from '@/utils/moneda.js'
import { computed, reactive } from 'vue'
import { getMenu, contenidoDeItem } from '@/data/menu.js'
import { cargoDe, itemsSinCargo } from '@/utils/cargoEntrega.js'
import EstadoImpresionTicket from '@/components/EstadoImpresionTicket.vue'
import EstadoFactura from '@/components/EstadoFactura.vue'
import HistorialImpresion from '@/components/HistorialImpresion.vue'
import { useImpresionTicket } from '@/utils/impresionTicket.js'
import { useAuthStore } from '@/store/index'
import { puedeReimprimir } from '@/permisos.js'
import { etiquetaEstado } from '@/utils/ordenes.js'
import { tieneDatosEntrega } from '@/utils/datosEntrega.js'

const props = defineProps({
  orden: { type: Object, required: true },
})

const productos = computed(() => itemsSinCargo(props.orden.items))
const cargo = computed(() => cargoDe(props.orden.items))
// Al vendedor la API le oculta el total de las órdenes que no tomó él
// (total = null, total_oculto = true). Se muestra "—", no Q0.00.
const totalOculto = computed(() => props.orden.total == null || props.orden.total_oculto === true)

const auth = useAuthStore()
// Carga el menú (GET /api/productos-menu) si nadie lo cargó todavía.
getMenu()
const impresion = reactive(useImpresionTicket())

// Contenido del producto desde la API: por producto_menu_id si el item lo
// trae, si no por nombre. Sin contenido, no se muestra la línea.
function getContenido(item) {
  return contenidoDeItem(item)
}

const horaFormato = computed(() => {
  if (!props.orden.created_at) return ''
  // Fecha y hora de la orden en hora de Guatemala, el día del negocio.
  const d = new Date(props.orden.created_at.replace(' ', 'T') + 'Z')
  const opciones = { timeZone: 'America/Guatemala' }
  const fecha = d.toLocaleDateString('es-GT', { ...opciones, day: '2-digit', month: '2-digit', year: 'numeric' })
  const hora = d.toLocaleTimeString('es-GT', { ...opciones, hour: '2-digit', minute: '2-digit' })
  return `${fecha} · ${hora}`
})

const estadoClase = computed(() => ({
  en_espera:  'bg-violet-100 text-violet-700',
  pendiente:  'bg-yellow-100 text-yellow-700',
  preparando: 'bg-blue-100 text-blue-700',
  listo:      'bg-green-100 text-green-700',
  entregado:  'bg-gray-100 text-gray-600',
  cancelado:  'bg-red-100 text-red-600',
}[props.orden.estado] || 'bg-gray-100 text-gray-600'))

const borderClase = computed(() => ({
  en_espera:  'border-violet-300',
  pendiente:  'border-yellow-300',
  preparando: 'border-blue-300',
  listo:      'border-green-300',
  entregado:  'border-gray-200',
  cancelado:  'border-red-200',
}[props.orden.estado] || 'border-gray-200'))
</script>
