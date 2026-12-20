<template>
  <!-- Repartidor (2026-12-19): entrega al responsable el efectivo de las
       órdenes a domicilio que ya entregó. Ninguna viene marcada. -->
  <div class="max-w-xl mx-auto p-4">
    <div class="bg-orange-500 text-white rounded-2xl p-5 mb-4 shadow">
      <p class="text-sm opacity-90">🛵 Efectivo de domicilio</p>
      <p class="text-sm mt-1">Marca solo las órdenes que ya entregaste y cuyo efectivo traes.</p>
      <div class="grid grid-cols-3 gap-2 text-center text-xs mt-3">
        <div class="bg-white/15 rounded-lg p-2">
          <p class="opacity-80">Órdenes</p>
          <p class="font-bold text-sm">{{ ordenes.length }}</p>
        </div>
        <div class="bg-white/15 rounded-lg p-2">
          <p class="opacity-80">Por confirmar</p>
          <p class="font-bold text-sm">{{ formatQ(fila.pendiente_confirmar) }}</p>
        </div>
        <div class="bg-white/15 rounded-lg p-2">
          <p class="opacity-80">Entregado</p>
          <p class="font-bold text-sm">{{ formatQ(fila.entregado_confirmado) }}</p>
        </div>
      </div>
    </div>

    <!-- Aviso si no se pudo cargar (2026-12-20): sin él, el piloto veía "No
         hay órdenes" o la lista vieja sin saber que no estaba al día. -->
    <div v-if="errorCarga" role="alert"
      class="mb-3 bg-red-50 border-2 border-red-300 text-red-800 rounded-2xl px-4 py-3">
      <p class="font-bold">⚠️ No se pudieron cargar las órdenes</p>
      <p class="text-sm mt-0.5">
        Motivo: {{ errorCarga }}.
        <template v-if="cargado">Lo que ves es de las {{ horaActualizado }} y puede no estar al día.</template>
        <template v-else>Todavía no se ha podido ver ninguna orden.</template>
        Se vuelve a intentar sola cada 15 segundos.
      </p>
      <button type="button" @click="reintentar" :disabled="cargando"
        class="mt-2 bg-red-600 hover:bg-red-700 text-white font-bold px-4 py-2 rounded-xl text-sm disabled:opacity-50">
        {{ cargando ? 'Cargando…' : '🔄 Reintentar' }}
      </button>
    </div>
    <p v-else-if="cargado" class="mb-3 -mt-2 text-xs text-gray-400 text-right">Actualizado a las {{ horaActualizado }}</p>

    <ul v-if="rechazadas.length" class="mb-3 space-y-1 text-sm">
      <li v-for="e in rechazadas" :key="`obs-${e.id}`" class="bg-red-50 border border-red-200 text-red-700 rounded-xl px-3 py-2">
        El responsable rechazó tu entrega de las {{ hora(e.created_at) }}<template v-if="e.observacion">: {{ e.observacion }}</template>.
        Sus órdenes volvieron a la lista.
      </li>
    </ul>

    <div v-if="!cargado && !errorCarga" class="bg-white border border-gray-200 rounded-2xl p-8 text-center text-gray-400">
      <p class="font-semibold">Cargando órdenes…</p>
    </div>

    <div v-else-if="cargado && !ordenes.length" class="bg-white border border-gray-200 rounded-2xl p-8 text-center text-gray-400">
      <p class="text-4xl mb-2">🛵</p>
      <p class="font-semibold">No hay órdenes a domicilio por entregar</p>
      <p class="text-xs mt-1">Aparecen cuando Cocina las marca listas.</p>
    </div>

    <ul v-else-if="ordenes.length" class="bg-white border border-gray-200 rounded-2xl divide-y divide-gray-100">
      <li v-for="o in ordenes" :key="o.id">
        <label class="flex items-start gap-3 px-4 py-3 cursor-pointer" :class="elegidas.includes(o.id) ? 'bg-green-50' : ''">
          <input type="checkbox" :checked="elegidas.includes(o.id)" @change="alternar(o.id)"
            class="mt-1 w-6 h-6 accent-green-600 shrink-0" />
          <span class="flex-1 min-w-0">
            <span class="block font-semibold text-gray-800">
              {{ numeroCorto(o.numero_orden) }} · {{ o.cliente_nombre || 'Sin nombre' }}
            </span>
            <span v-if="o.cliente_direccion" class="block text-sm text-sky-800">📍 {{ o.cliente_direccion }}</span>
            <span class="block text-xs text-gray-400">
              {{ hora(o.created_at) }}<template v-if="o.vuelto > 0"> · vuelto {{ formatQ(o.vuelto) }}</template>
              <template v-if="o.tomada_por_nombre"> · tomó {{ o.tomada_por_nombre }}</template>
            </span>
          </span>
          <span class="font-bold text-gray-800 tabular-nums">{{ formatQ(o.recibido) }}</span>
        </label>
      </li>
    </ul>

    <p v-if="ordenes.length && !cajaAbierta" class="mt-3 text-sm text-amber-700">
      No hay caja abierta: entregas cuando el responsable abra la caja.
    </p>
    <button v-if="ordenes.length" @click="abrir" :disabled="!elegidas.length || !cajaAbierta"
      class="mt-4 w-full bg-green-600 hover:bg-green-700 text-white font-bold py-4 rounded-2xl text-lg transition disabled:opacity-40 disabled:cursor-not-allowed">
      {{ elegidas.length ? `Entregar ${formatQ(totalElegido)} (${elegidas.length})` : 'Marca las órdenes que entregaste' }}
    </button>

    <!-- Mis entregas de esta caja: cada orden con su valor y lo entregado, y
         los totales (pedido de Jorge, 2026-12-19). Se pliega si la lista crece. -->
    <div v-if="entregas.length" class="mt-6 bg-white border border-gray-200 rounded-2xl p-4">
      <button type="button" @click="alternarDetalle" :aria-expanded="verDetalle"
        class="w-full flex items-center justify-between gap-2 text-left">
        <span class="font-bold text-gray-700">Mis entregas de esta caja ({{ entregas.length }})</span>
        <span class="text-sm font-semibold text-green-700 shrink-0">{{ verDetalle ? 'Ocultar ▲' : 'Ver ▼' }}</span>
      </button>

      <div v-if="verDetalle" class="mt-3 space-y-3">
        <div v-for="e in entregas" :key="e.id" class="border border-gray-100 rounded-xl overflow-hidden"
          :class="e.estado === 'rechazada' ? 'opacity-70' : ''">
          <div class="flex items-center justify-between gap-2 bg-gray-50 px-3 py-2 text-sm">
            <span class="text-gray-600">{{ hora(e.created_at) }} · {{ e.ordenes.length }} orden(es)</span>
            <span class="px-2 py-0.5 rounded-full text-xs font-bold" :class="claseEstado(e.estado)">{{ etiquetaEstado(e.estado) }}</span>
          </div>
          <table class="w-full text-sm">
            <thead>
              <tr class="text-xs text-gray-400 text-right">
                <th class="text-left font-medium px-3 pt-1">Orden</th>
                <th class="font-medium pt-1">Valor</th>
                <th class="font-medium px-3 pt-1">Entregado</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="o in e.ordenes" :key="o.id" class="border-t border-gray-100 text-right tabular-nums">
                <td class="text-left px-3 py-1.5">
                  <span class="font-semibold text-gray-800">{{ numeroCorto(o.numero_orden) }}</span>
                  <span class="block text-xs text-gray-400 truncate max-w-[10rem]">{{ o.cliente_nombre || 'Sin nombre' }}</span>
                </td>
                <td class="text-gray-600">{{ formatQ(o.total) }}</td>
                <td class="px-3 font-semibold text-gray-800">{{ formatQ(o.recibido) }}</td>
              </tr>
            </tbody>
          </table>
          <p v-if="e.estado === 'rechazada'" class="text-xs text-red-600 px-3 pb-2">
            No suma en el total<template v-if="e.observacion">: {{ e.observacion }}</template>
          </p>
        </div>
      </div>

      <!-- Totales: siempre a la vista, también con la lista plegada -->
      <div class="mt-3 border-t-2 border-gray-200 pt-2 grid grid-cols-3 gap-2 text-sm text-right tabular-nums">
        <span class="text-left font-bold text-gray-700">Total ({{ totales.ordenes }})</span>
        <span class="text-gray-600">{{ formatQ(totales.total) }}</span>
        <span class="font-black text-green-700">{{ formatQ(totales.entregado) }}</span>
      </div>
      <p class="text-xs text-gray-400 text-right">Valor de las órdenes · Entregado</p>
    </div>

    <!-- Confirmación -->
    <div v-if="modal" class="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4" @click.self="cerrar">
      <div class="bg-white rounded-2xl p-6 w-full max-w-sm">
        <h3 class="font-bold text-lg text-gray-800 mb-2">¿Confirmas la entrega?</h3>
        <p class="text-sm text-gray-600">Vas a entregar al responsable el efectivo de {{ seleccion.length }} orden(es):</p>
        <ul class="text-sm text-gray-700 my-2 max-h-40 overflow-y-auto">
          <li v-for="o in seleccion" :key="o.id" class="flex justify-between gap-2">
            <span class="truncate">{{ numeroCorto(o.numero_orden) }} · {{ o.cliente_nombre || 'Sin nombre' }}</span>
            <span class="tabular-nums">{{ formatQ(o.recibido) }}</span>
          </li>
        </ul>
        <p class="text-3xl font-black text-green-700 text-center my-3">{{ formatQ(totalElegido) }}</p>
        <p class="text-xs text-gray-500 mb-4">El responsable cuenta y confirma al recibir el dinero; al confirmar, esas órdenes quedan entregadas al cliente con su vuelto. Una entrega confirmada no se edita.</p>
        <p v-if="error" class="text-sm text-red-600 mb-2">{{ error }}</p>
        <div class="flex gap-2">
          <button @click="cerrar" :disabled="enviando" class="flex-1 bg-gray-100 hover:bg-gray-200 text-gray-700 font-semibold py-3 rounded-xl">Volver</button>
          <button @click="enviar" :disabled="enviando" class="flex-1 bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl disabled:opacity-50">
            {{ enviando ? 'Registrando…' : 'Sí, entregar' }}
          </button>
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
import {
  claseEstado, entregasPropias, etiquetaEstado, filaPropia, hora, numeroCorto, rechazosPorAtender, sumaRecibido,
} from '@/utils/entregasEfectivo.js'
import { alternarElegida, conservarElegidas, detalleAbierto, motivoErrorCarga, totalesEntregas } from '@/utils/reparto.js'

const auth = useAuthStore()
const VACIA = { entregado_confirmado: 0, pendiente_confirmar: 0 }

const caja = ref(null)
const fila = ref({ ...VACIA })
const ordenes = ref([])
const entregas = ref([])
const elegidas = ref([])
const rechazadas = computed(() => rechazosPorAtender(entregas.value, ordenes.value))
const cajaAbierta = computed(() => caja.value?.estado === 'abierta')
const seleccion = computed(() => ordenes.value.filter((o) => elegidas.value.includes(o.id)))
const totalElegido = computed(() => sumaRecibido(seleccion.value))
const totales = computed(() => totalesEntregas(entregas.value))

// Detalle de mis entregas: abierto mientras la lista es corta; la elección
// del repartidor se recuerda en el equipo.
const CLAVE_DETALLE = 'foodops.reparto.verDetalle'
function leerEleccion() {
  try {
    const v = localStorage.getItem(CLAVE_DETALLE)
    return v === '1' ? true : v === '0' ? false : null
  } catch { return null }
}
const eleccionDetalle = ref(leerEleccion())
const verDetalle = computed(() => detalleAbierto(eleccionDetalle.value, entregas.value))
function alternarDetalle() {
  eleccionDetalle.value = !verDetalle.value
  try { localStorage.setItem(CLAVE_DETALLE, eleccionDetalle.value ? '1' : '0') } catch { /* sin almacenamiento */ }
}

const modal = ref(false)
const error = ref('')
const enviando = ref(false)
let timer = null

// Estado de la carga: si ya cargó alguna vez, a qué hora y por qué falló la
// última vez.
const cargado = ref(false)
const cargando = ref(false)
const errorCarga = ref('')
const actualizadoEn = ref(null)
const horaActualizado = computed(() =>
  actualizadoEn.value
    ? actualizadoEn.value.toLocaleTimeString('es-GT', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    : '')

async function cargar() {
  cargando.value = true
  try {
    const [efectivo, porEntregar, lista] = await Promise.all([
      api.get('/api/caja/efectivo-por-vendedor'),
      api.get('/api/caja/ordenes-por-entregar'),
      api.get('/api/caja/entregas-efectivo'),
    ])
    const userId = auth.user?.user_id ?? null
    caja.value = efectivo.data.caja
    fila.value = filaPropia(efectivo.data.vendedores, userId) || { ...VACIA }
    ordenes.value = porEntregar.data.ordenes
    // Las nuevas llegan sin marcar; las marcadas que siguen, se conservan.
    elegidas.value = conservarElegidas(elegidas.value, ordenes.value)
    entregas.value = entregasPropias(lista.data.entregas, userId)
    cargado.value = true
    errorCarga.value = ''
    actualizadoEn.value = new Date()
  } catch (e) {
    // La lista se queda como estaba y se avisa; se reintenta en el siguiente ciclo.
    errorCarga.value = motivoErrorCarga(e)
  } finally {
    cargando.value = false
  }
}

function reintentar() {
  if (!cargando.value) cargar()
}

// Al volver a la pantalla (el celular se desbloquea o se cambia de app), se
// recarga en seguida en vez de esperar al siguiente ciclo.
function alVolver() {
  if (document.visibilityState === 'visible') reintentar()
}

function alternar(id) {
  elegidas.value = alternarElegida(elegidas.value, id)
}

function abrir() {
  error.value = ''
  modal.value = true
}

function cerrar() {
  if (enviando.value) return
  modal.value = false
}

async function enviar() {
  enviando.value = true
  error.value = ''
  try {
    await api.post('/api/caja/entregas-efectivo', {
      orden_ids: seleccion.value.map((o) => o.id),
      monto_declarado: totalElegido.value,
    })
    modal.value = false
    elegidas.value = []
    await cargar()
  } catch (e) {
    const detalle = e.response?.data?.detail
    error.value = typeof detalle === 'string' ? detalle : 'No se pudo registrar la entrega'
    await cargar()
  } finally {
    enviando.value = false
  }
}

onMounted(() => {
  cargar()
  timer = setInterval(cargar, 15000)
  document.addEventListener('visibilitychange', alVolver)
})
onUnmounted(() => {
  clearInterval(timer)
  document.removeEventListener('visibilitychange', alVolver)
})
</script>
