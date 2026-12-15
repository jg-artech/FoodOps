<template>
  <div class="max-w-4xl mx-auto px-4 py-6">
    <div class="flex items-center justify-between mb-4">
      <h1 class="text-2xl font-bold text-gray-800">{{ periodo === 'todas' ? 'Todas las órdenes' : 'Órdenes de hoy' }}</h1>
      <RouterLink to="/pos/nueva-orden" class="bg-orange-500 hover:bg-orange-600 text-white font-semibold px-4 py-2 rounded-lg text-sm transition">
        + Nueva Orden
      </RouterLink>
    </div>

    <!-- Hoy o todas las fechas (responsable, gerentes y admin) -->
    <div v-if="puedeVerTodasLasFechas" class="inline-flex rounded-lg border border-gray-300 overflow-hidden mb-4 text-sm">
      <button v-for="op in periodos" :key="op.value" @click="cambiarPeriodo(op.value)"
        class="px-4 py-1.5 font-semibold transition"
        :class="periodo === op.value ? 'bg-orange-500 text-white' : 'bg-white text-gray-600 hover:bg-gray-100'">
        {{ op.label }}
      </button>
    </div>

    <!-- Búsqueda -->
    <input v-model="busqueda" type="text" placeholder="Buscar por cliente o número..."
      class="w-full border border-gray-300 rounded-lg px-3 py-2 mb-4 focus:outline-none focus:ring-2 focus:ring-orange-400 text-sm" />

    <!-- Tabs -->
    <div class="flex gap-2 mb-4 overflow-x-auto pb-1">
      <button v-for="tab in tabs" :key="tab.value" @click="tabActivo = tab.value"
        class="px-4 py-2 rounded-full text-sm font-semibold whitespace-nowrap transition"
        :class="tabActivo === tab.value ? 'bg-orange-500 text-white' : 'bg-gray-100 text-gray-600 hover:bg-gray-200'">
        {{ tab.label }}
        <span class="ml-1 bg-white/30 rounded-full px-1.5 text-xs">{{ conteo(tab.value) }}</span>
      </button>
    </div>

    <EstadoImpresionTicket :impresion="liberacion.impresion" class="mb-3" />

    <!-- Lista -->
    <div v-if="loading" class="text-center py-12 text-gray-400">Cargando...</div>
    <div v-else-if="ordenesFiltradas.length === 0" class="text-center py-12 text-gray-400">
      No hay órdenes {{ tabActivo !== 'todas' ? `en estado "${ETIQUETAS_ESTADO[tabActivo] || tabActivo}"` : '' }}.
    </div>
    <div v-else class="grid grid-cols-1 sm:grid-cols-2 gap-4">
      <OrderCard v-for="orden in ordenesFiltradas" :key="orden.id" :orden="orden">
        <template #acciones>
          <!-- Botones de estado según rol (el vendedor no ve ninguno) -->
          <button v-if="orden.estado === 'pendiente' && puedeMarcarListo"
            @click="cambiarEstado(orden, 'preparando')"
            class="text-xs bg-blue-500 hover:bg-blue-600 text-white px-2 py-1 rounded font-medium">
            En prep.
          </button>
          <!-- Sin responsable de cocina no se marca listo (el backend responde 409) -->
          <button v-if="orden.estado === 'preparando' && puedeMarcarListo"
            @click="cambiarEstado(orden, 'listo')" :disabled="faltaResponsable(orden)"
            :title="faltaResponsable(orden) ? 'Asigna el responsable en Cocina' : ''"
            class="text-xs bg-green-500 hover:bg-green-600 text-white px-2 py-1 rounded font-medium disabled:opacity-40 disabled:cursor-not-allowed">
            {{ faltaResponsable(orden) ? TEXTO_ASIGNA_RESPONSABLE : ETIQUETAS_ESTADO.listo }}
          </button>
          <!-- Vuelto del cliente (migración 019): primero el vuelto, luego la orden -->
          <span v-if="orden.estado === 'listo' && estadoVuelto(orden)"
            class="text-xs px-2 py-1 rounded font-medium" :class="estadoVuelto(orden).clase">
            {{ estadoVuelto(orden).texto }} {{ formatQ(montoVuelto(orden)) }}
          </span>
          <button v-if="orden.estado === 'listo' && puedeMarcarVuelto && puedeEntregarVuelto(orden)"
            @click="entregarVuelto(orden)" :disabled="vueltoId === orden.id"
            class="text-xs bg-blue-600 hover:bg-blue-700 text-white px-2 py-1 rounded font-medium disabled:opacity-40">
            Vuelto entregado
          </button>
          <button v-if="orden.estado === 'listo' && puedeMarcarEntregado"
            @click="cambiarEstado(orden, 'entregado')"
            :disabled="faltaResponsable(orden) || orden.vuelto_pendiente_entregar"
            :title="orden.vuelto_pendiente_entregar ? 'Primero entrega el vuelto' : ''"
            class="text-xs bg-gray-500 hover:bg-gray-600 text-white px-2 py-1 rounded font-medium disabled:opacity-40 disabled:cursor-not-allowed">
            {{ faltaResponsable(orden) ? TEXTO_ASIGNA_RESPONSABLE : ETIQUETAS_ESTADO.entregado }}
          </button>
          <!-- En espera (023): quien la tomó o el responsable la cobra y la envía -->
          <button v-if="puedeEnviarACocina(auth.user, orden)" @click="ordenAEnviar = orden"
            class="text-xs bg-violet-600 hover:bg-violet-700 text-white px-2 py-1 rounded font-medium">
            💵 Cobrar
          </button>
          <!-- Ya cobrada y retenida: el responsable decide cuándo va a cocina -->
          <button v-if="puedeLiberar(auth.user, orden)" @click="liberarOrden(orden)"
            :disabled="liberacion.enviandoId === orden.id"
            class="text-xs bg-green-600 hover:bg-green-700 text-white px-2 py-1 rounded font-medium disabled:opacity-40">
            🍳 Enviar a cocina
          </button>
          <!-- Teléfono y dirección (domicilio o pasa a recoger), hasta entregarla -->
          <button v-if="puedeEditarEntrega(auth.user, orden)" @click="ordenAEditar = orden"
            title="Corregir teléfono o dirección"
            class="text-xs bg-gray-100 hover:bg-gray-200 text-gray-700 px-2 py-1 rounded font-medium">
            ✏️ Entrega
          </button>
          <!-- Cancelar: motivo y contraseña personal, también en órdenes cobradas -->
          <button v-if="['en_espera','pendiente','preparando'].includes(orden.estado) && puedeCancelar"
            @click="ordenACancelar = orden" title="Cancelar orden" aria-label="Cancelar orden"
            class="text-xs bg-red-100 hover:bg-red-200 text-red-600 px-2 py-1 rounded font-medium">
            ✕
          </button>
        </template>
      </OrderCard>
    </div>

    <CancelarOrdenModal v-if="ordenACancelar" :orden="ordenACancelar" origen="pos"
      @cerrar="ordenACancelar = null" @cancelada="alCancelar" />
    <EnviarACocinaModal v-if="ordenAEnviar" :orden="ordenAEnviar"
      @cerrar="ordenAEnviar = null" @enviada="alEnviar" />
    <EditarEntregaModal v-if="ordenAEditar" :orden="ordenAEditar"
      @cerrar="ordenAEditar = null" @guardada="alEnviar" />
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '@/store/index'
import OrderCard from '@/components/OrderCard.vue'
import api from '@/services/api'
import { ROLES_CANCELAR_COCINA, ROLES_MARCAR_ENTREGADO, ROLES_MARCAR_LISTO, ROLES_MARCAR_VUELTO_ENTREGADO, ROLES_VER_ORDENES_TODAS_FECHAS, faltaResponsable, tieneRol } from '@/permisos.js'
import { estadoVuelto, montoVuelto, puedeEntregarVuelto } from '@/utils/entregasEfectivo.js'
import { formatQ } from '@/utils/moneda.js'
import { ETIQUETAS_ESTADO, TEXTO_ASIGNA_RESPONSABLE, mensajeErrorEstado } from '@/utils/ordenes.js'
import CancelarOrdenModal from '@/components/CancelarOrdenModal.vue'
import EnviarACocinaModal from '@/components/EnviarACocinaModal.vue'
import EditarEntregaModal from '@/components/EditarEntregaModal.vue'
import { puedeEditarEntrega } from '@/utils/datosEntrega.js'
import { puedeEnviarACocina, puedeLiberar } from '@/utils/ordenEnEspera.js'
import { useLiberarCocina } from '@/utils/liberarCocina.js'
import EstadoImpresionTicket from '@/components/EstadoImpresionTicket.vue'

const auth = useAuthStore()
const ordenes = ref([])
const loading = ref(false)
const tabActivo = ref('pendiente')
const busqueda = ref('')
let pollTimer = null

// La pantalla siempre pide un periodo: "hoy" por defecto; "todas" solo
// para responsable, gerentes y admin (el backend responde 403 a los demás).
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
  loading.value = true
  fetchOrdenes().finally(() => loading.value = false)
}

const tabs = [
  { value: 'todas', label: 'Todas' },
  ...['en_espera', 'pendiente', 'preparando', 'listo', 'entregado'].map((value) => ({ value, label: ETIQUETAS_ESTADO[value] })),
]

const ordenesFiltradas = computed(() => {
  let lista = tabActivo.value === 'todas' ? ordenes.value : ordenes.value.filter(o => o.estado === tabActivo.value)
  if (busqueda.value) {
    const q = busqueda.value.toLowerCase()
    lista = lista.filter(o =>
      o.numero_orden?.toLowerCase().includes(q) ||
      o.cliente_nombre?.toLowerCase().includes(q)
    )
  }
  return lista
})

function conteo(estado) {
  if (estado === 'todas') return ordenes.value.length
  return ordenes.value.filter(o => o.estado === estado).length
}

// Cancelan responsable, gerentes y admin (los mismos que en cocina), con
// motivo y contraseña por POST /cancelar. El vendedor ya no cancela aquí.
const puedeCancelar = computed(() => tieneRol(auth.user, ROLES_CANCELAR_COCINA))
const puedeMarcarListo = computed(() => tieneRol(auth.user, ROLES_MARCAR_LISTO))
const puedeMarcarEntregado = computed(() => tieneRol(auth.user, ROLES_MARCAR_ENTREGADO))
const ordenACancelar = ref(null)
// Orden en espera que se cobra y se envía a cocina (023), y corrección de
// los datos de entrega: la tarjeta toma lo que devuelve el servidor.
const ordenAEnviar = ref(null)
const liberacion = reactive(useLiberarCocina())
async function liberarOrden(orden) {
  const data = await liberacion.liberar(orden)
  if (data) Object.assign(orden, data)
}
const ordenAEditar = ref(null)
function alEnviar(data) {
  const orden = ordenes.value.find((o) => o.id === data.id)
  if (orden) Object.assign(orden, data)
}
function alCancelar(orden, data) {
  orden.estado = 'cancelado'
  ordenACancelar.value = null
  if (data?.devolucion_pendiente) {
    alert(`Orden ${orden.numero_orden} cancelada. Queda pendiente devolver el pago al cliente.`)
  }
}

async function fetchOrdenes() {
  try {
    const pedido = periodo.value
    const { data } = await api.get('/api/ordenes/', { params: { periodo: pedido } })
    // Una respuesta lenta del periodo anterior no pisa la lista nueva.
    if (pedido === periodo.value) ordenes.value = data
  } catch {}
}

// Vuelto entregado al cliente (migración 019).
const puedeMarcarVuelto = computed(() => tieneRol(auth.user, ROLES_MARCAR_VUELTO_ENTREGADO))
const vueltoId = ref(null)
async function entregarVuelto(orden) {
  vueltoId.value = orden.id
  try {
    const { data } = await api.put(`/api/ordenes/${orden.id}/vuelto-entregado`)
    Object.assign(orden, { vuelto_estado: data.vuelto_estado, vuelto_pendiente_entregar: false })
  } catch (e) {
    alert(mensajeErrorEstado(e))
  } finally {
    vueltoId.value = null
  }
}

async function cambiarEstado(orden, nuevoEstado) {
  try {
    await api.put(`/api/ordenes/${orden.id}/status`, { estado: nuevoEstado })
    orden.estado = nuevoEstado
  } catch (e) {
    alert(mensajeErrorEstado(e))
  }
}

// Se puede abrir ya filtrada desde otra pantalla (p. ej. el cierre de caja
// manda a marcar un vuelto): ?periodo=todas&tab=listo&q=<numero de orden>.
const route = useRoute()
function aplicarQuery() {
  const { periodo: p, tab, q } = route.query
  if (p === 'todas' && puedeVerTodasLasFechas.value) periodo.value = 'todas'
  if (tabs.some((t) => t.value === tab)) tabActivo.value = tab
  if (typeof q === 'string') busqueda.value = q
}

onMounted(() => {
  aplicarQuery()
  loading.value = true
  fetchOrdenes().finally(() => loading.value = false)
  pollTimer = setInterval(fetchOrdenes, 5000)
})

onUnmounted(() => clearInterval(pollTimer))
</script>
