<template>
  <!-- Órdenes en espera (migración 023): el cliente pasa a recogerla y paga
       al llegar. Aquí se cobra y se envía a cocina. -->
  <div>
  <div v-if="visibles.length" class="bg-white border-2 border-violet-300 rounded-2xl p-4 mb-6 shadow-sm">
    <div class="flex items-center justify-between mb-1">
      <p class="font-bold text-gray-800">⏸ Órdenes en espera</p>
      <span class="text-xs font-bold bg-violet-100 text-violet-700 rounded-full px-2 py-0.5">{{ visibles.length }}</span>
    </div>
    <p class="text-xs text-gray-500 mb-3">
      No están en Cocina. Cuando el cliente llegue, cóbrala y envíala.
    </p>
    <ul class="divide-y divide-gray-100 border border-gray-100 rounded-xl">
      <li v-for="o in visibles" :key="o.id" class="px-3 py-3">
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0">
            <p class="text-sm font-semibold text-gray-800 truncate">
              {{ numeroCorto(o.numero_orden) }} · {{ o.cliente_nombre || 'Sin nombre' }}
            </p>
            <p class="text-xs text-gray-500">
              {{ hora(o.created_at) }}<template v-if="o.cliente_telefono"> · 📞 {{ o.cliente_telefono }}</template>
              <template v-if="o.tomada_por !== auth.user?.user_id && o.tomada_por_nombre"> · tomó {{ o.tomada_por_nombre }}</template>
            </p>
            <p class="text-xs text-gray-600 mt-1">{{ resumen(o) }}</p>
            <p v-if="o.notas_especiales" class="text-xs text-amber-800 mt-1">⚠️ {{ o.notas_especiales }}</p>
            <p v-if="estaPagada(o)" class="text-xs font-bold text-green-700 mt-1">
              ✅ Pagada ({{ METODO[o.metodo_pago] || o.metodo_pago }}) · la quiere más tarde
            </p>
          </div>
          <span class="font-bold text-gray-800 tabular-nums shrink-0">{{ formatQ(o.total) }}</span>
        </div>
        <div class="mt-2 flex gap-2">
          <button v-if="puedeEditarEntrega(auth.user, o)" @click="aEditar = o" title="Corregir teléfono"
            class="shrink-0 bg-gray-100 hover:bg-gray-200 text-gray-700 font-semibold px-3 rounded-xl text-sm">
            ✏️ Teléfono
          </button>
          <button v-if="puedeEnviarACocina(auth.user, o)" @click="elegida = o"
            class="flex-1 bg-violet-600 hover:bg-violet-700 text-white font-bold py-2.5 rounded-xl text-sm transition">
            💵 Cobrar
          </button>
          <button v-else-if="puedeLiberar(auth.user, o)" @click="liberarOrden(o)" :disabled="liberacion.enviandoId === o.id"
            class="flex-1 bg-green-600 hover:bg-green-700 text-white font-bold py-2.5 rounded-xl text-sm transition disabled:opacity-40">
            🍳 Enviar a cocina
          </button>
          <p v-else class="flex-1 text-xs text-gray-500 self-center">
            La envía a cocina el responsable cuando toque prepararla.
          </p>
        </div>
      </li>
    </ul>
    <EstadoImpresionTicket :impresion="liberacion.impresion" class="mt-2 text-center" />
  </div>

  <!-- Fuera de la tarjeta: al enviar la última, la tarjeta se oculta y la
       ventana sigue abierta para imprimir el ticket. -->
  <EnviarACocinaModal v-if="elegida" :orden="elegida" @cerrar="elegida = null" @enviada="alEnviar" />
  <EditarEntregaModal v-if="aEditar" :orden="aEditar" @cerrar="aEditar = null" @guardada="alCorregir" />
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useAuthStore } from '@/store/index'
import api from '@/services/api'
import { formatQ } from '@/utils/moneda.js'
import { numeroCorto } from '@/utils/entregasEfectivo.js'
import { enEsperaVisibles, estaPagada, puedeEnviarACocina, puedeLiberar } from '@/utils/ordenEnEspera.js'
import { puedeEditarEntrega } from '@/utils/datosEntrega.js'
import { useLiberarCocina } from '@/utils/liberarCocina.js'
import EstadoImpresionTicket from '@/components/EstadoImpresionTicket.vue'
import EnviarACocinaModal from '@/components/EnviarACocinaModal.vue'
import EditarEntregaModal from '@/components/EditarEntregaModal.vue'

const emit = defineEmits(['enviada'])
const auth = useAuthStore()
const ordenes = ref([])
const elegida = ref(null)
const aEditar = ref(null)
let timer = null

const visibles = computed(() => enEsperaVisibles(ordenes.value, auth.user))

function hora(creada) {
  if (!creada) return ''
  const d = new Date(String(creada).replace(' ', 'T') + 'Z')
  return d.toLocaleTimeString('es-GT', { timeZone: 'America/Guatemala', hour: '2-digit', minute: '2-digit' })
}

function resumen(o) {
  return (o.items || [])
    .filter((i) => i.tipo !== 'entrega')
    .map((i) => `${i.cantidad}× ${i.producto}`)
    .join(', ')
}

async function cargar() {
  try {
    const { data } = await api.get('/api/ordenes/', { params: { estado_cobro: 'en_espera' } })
    ordenes.value = data
  } catch {}
}

const METODO = { efectivo: 'efectivo', tarjeta: 'tarjeta', transferencia: 'transferencia' }

// Enviada a cocina: sale de la lista aunque la ventana siga abierta para
// imprimir el ticket. Cobrada y retenida: se queda, ya como pagada.
function alEnviar(data) {
  if (data.estado === 'en_espera') {
    const o = ordenes.value.find((x) => x.id === data.id)
    if (o) Object.assign(o, data)
  } else {
    ordenes.value = ordenes.value.filter((o) => o.id !== data.id)
  }
  emit('enviada', data)
}

// El responsable la envía a cocina cuando toca prepararla.
const liberacion = reactive(useLiberarCocina())
async function liberarOrden(o) {
  const data = await liberacion.liberar(o)
  if (data) {
    ordenes.value = ordenes.value.filter((x) => x.id !== data.id)
    emit('enviada', data)
  }
}

function alCorregir(data) {
  const o = ordenes.value.find((x) => x.id === data.id)
  if (o) Object.assign(o, data)
}

defineExpose({ cargar })

onMounted(() => {
  cargar()
  timer = setInterval(cargar, 15000)
})
onUnmounted(() => clearInterval(timer))
</script>
