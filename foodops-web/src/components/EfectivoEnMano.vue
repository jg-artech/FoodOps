<template>
  <!-- Efectivo del vendedor (migración 019): sus órdenes en efectivo que aún
       no entrega, para entregarlas en lote al cajero. -->
  <div v-if="caja || ordenes.length || entregas.length"
    class="bg-white border border-green-200 rounded-2xl p-4 mb-6 shadow-sm">
    <div class="flex items-center justify-between mb-3">
      <p class="font-bold text-gray-800">💵 Efectivo en mano</p>
      <p class="text-2xl font-black" :class="enMano > 0 ? 'text-green-700' : 'text-gray-400'">
        {{ formatQ(enMano) }}
      </p>
    </div>
    <div class="grid grid-cols-3 gap-2 text-center text-xs">
      <div class="bg-gray-50 rounded-lg p-2">
        <p class="text-gray-400">Órdenes</p>
        <p class="font-bold text-gray-700 text-sm">{{ ordenes.length }}</p>
      </div>
      <div class="bg-gray-50 rounded-lg p-2">
        <p class="text-gray-400">Por confirmar</p>
        <p class="font-bold text-sm" :class="fila.pendiente_confirmar > 0 ? 'text-amber-600' : 'text-gray-700'">
          {{ formatQ(fila.pendiente_confirmar) }}
        </p>
      </div>
      <div class="bg-gray-50 rounded-lg p-2">
        <p class="text-gray-400">Entregado</p>
        <p class="font-bold text-gray-700 text-sm">{{ formatQ(fila.entregado_confirmado) }}</p>
      </div>
    </div>

    <!-- Órdenes por entregar: se eligen las que van en el lote -->
    <ul v-if="ordenes.length" class="mt-3 divide-y divide-gray-100 border border-gray-100 rounded-xl">
      <li v-for="o in ordenes" :key="o.id">
        <label class="flex items-center gap-3 px-3 py-2 cursor-pointer">
          <input type="checkbox" :value="o.id" v-model="elegidas" class="w-5 h-5 accent-green-600" />
          <span class="flex-1 min-w-0">
            <span class="block text-sm font-semibold text-gray-800 truncate">
              {{ numeroCorto(o.numero_orden) }} · {{ o.cliente_nombre || 'Sin nombre' }}
            </span>
            <span class="block text-xs text-gray-400">
              {{ hora(o.created_at) }}<template v-if="o.vuelto > 0"> · vuelto {{ formatQ(o.vuelto) }}</template>
              <!-- Domicilio: entrégala cuando el piloto vuelva con el dinero. -->
              <span v-if="o.es_domicilio" class="text-sky-700 font-semibold"> · 🛵 la trae el piloto</span>
            </span>
          </span>
          <span class="font-bold text-gray-800 tabular-nums">{{ formatQ(o.recibido) }}</span>
        </label>
      </li>
    </ul>

    <p v-if="ordenes.length && !cajaAbierta" class="mt-3 text-xs text-amber-700">
      No hay caja abierta: entregas cuando el responsable abra la caja.
    </p>
    <button v-if="ordenes.length" @click="abrir" :disabled="!elegidas.length || !cajaAbierta"
      class="mt-3 w-full bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl transition disabled:opacity-40 disabled:cursor-not-allowed">
      Entregar {{ formatQ(totalElegido) }}
    </button>

    <!-- Mis entregas de esta caja: se pliegan para que la tarjeta no crezca
         con el día (pedido de Centro, 2026-12-13). El aviso de rechazo sale
         mientras alguna de sus órdenes siga por entregar; después queda en
         la lista. -->
    <ul v-if="rechazadas.length" class="mt-3 space-y-1 text-xs">
      <li v-for="e in rechazadas" :key="`obs-${e.id}`" class="text-red-600">
        Rechazada a las {{ hora(e.confirmado_at) }}<template v-if="e.observacion">: {{ e.observacion }}</template>. Sus órdenes volvieron a tu lista.
      </li>
    </ul>
    <template v-if="entregas.length">
      <button type="button" @click="alternarDetalle" :aria-expanded="verDetalle"
        class="mt-3 w-full flex items-center justify-between gap-2 border-t border-gray-100 pt-3 text-sm text-gray-600 hover:text-gray-800">
        <span>Mis entregas de esta caja ({{ entregas.length }})</span>
        <span class="font-semibold text-green-700">{{ verDetalle ? 'Ocultar ▲' : 'Ver ▼' }}</span>
      </button>
      <ul v-if="verDetalle" class="mt-2 space-y-1 text-xs">
        <li v-for="e in entregas" :key="e.id">
          <div class="flex items-center justify-between gap-2">
            <span class="text-gray-500">{{ hora(e.created_at) }} · {{ e.ordenes.length }} orden(es)</span>
            <span class="font-semibold text-gray-700">{{ formatQ(e.monto_declarado) }}</span>
            <span class="px-2 py-0.5 rounded-full font-bold" :class="claseEstado(e.estado)">{{ etiquetaEstado(e.estado) }}</span>
          </div>
          <p v-if="e.estado === 'rechazada' && e.observacion" class="text-red-600 mt-0.5">{{ e.observacion }}</p>
        </li>
      </ul>
    </template>

    <!-- Confirmación del lote -->
    <div v-if="modal" class="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4" @click.self="cerrar">
      <div class="bg-white rounded-2xl p-6 w-full max-w-sm">
        <h3 class="font-bold text-lg text-gray-800 mb-2">¿Confirmas la entrega?</h3>
        <p class="text-sm text-gray-600">Vas a entregar al cajero {{ seleccion.length }} orden(es):</p>
        <p class="text-3xl font-black text-green-700 text-center my-3">{{ formatQ(totalElegido) }}</p>
        <p v-if="vueltoElegido > 0" class="text-xs text-gray-500 mb-2">
          El cajero prepara el vuelto de esas órdenes ({{ formatQ(vueltoElegido) }}).
        </p>
        <p class="text-xs text-gray-500 mb-4">El cajero cuenta y confirma al recibir el dinero. Una entrega confirmada no se edita.</p>
        <p v-if="error" class="text-xs text-red-600 mb-2">{{ error }}</p>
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
  claseEstado, entregasPropias, etiquetaEstado, filaPropia, hora, numeroCorto, rechazosPorAtender,
  sumaRecibido, sumaVuelto,
} from '@/utils/entregasEfectivo.js'

const auth = useAuthStore()

const VACIA = { entregado_confirmado: 0, pendiente_confirmar: 0, en_mano: 0 }

const caja = ref(null)
const fila = ref({ ...VACIA })
const ordenes = ref([])
const entregas = ref([])
const elegidas = ref([])
const rechazadas = computed(() => rechazosPorAtender(entregas.value, ordenes.value))
const cajaAbierta = computed(() => caja.value?.estado === 'abierta')
const enMano = computed(() => sumaRecibido(ordenes.value))
const seleccion = computed(() => ordenes.value.filter((o) => elegidas.value.includes(o.id)))
const totalElegido = computed(() => sumaRecibido(seleccion.value))
const vueltoElegido = computed(() => sumaVuelto(seleccion.value))

// Detalle de mis entregas: cerrado por defecto; cada equipo recuerda la
// última elección.
const CLAVE_DETALLE = 'foodops.efectivoEnMano.verDetalle'
function leerPreferencia() {
  try { return localStorage.getItem(CLAVE_DETALLE) === '1' } catch { return false }
}
const verDetalle = ref(leerPreferencia())
function alternarDetalle() {
  verDetalle.value = !verDetalle.value
  try { localStorage.setItem(CLAVE_DETALLE, verDetalle.value ? '1' : '0') } catch { /* sin almacenamiento: solo esta vez */ }
}

const modal = ref(false)
const error = ref('')
const enviando = ref(false)
let timer = null

async function cargar() {
  try {
    const [efectivo, porEntregar, lista] = await Promise.all([
      api.get('/api/caja/efectivo-por-vendedor'),
      api.get('/api/caja/ordenes-por-entregar'),
      api.get('/api/caja/entregas-efectivo'),
    ])
    caja.value = efectivo.data.caja
    // Solo lo del usuario conectado: al cajero la API le da todos.
    const userId = auth.user?.user_id ?? null
    fila.value = filaPropia(efectivo.data.vendedores, userId) || { ...VACIA }
    const antes = new Set(ordenes.value.map((o) => o.id))
    ordenes.value = porEntregar.data.ordenes
    // Las órdenes nuevas entran marcadas; las que ya estaban conservan la
    // elección del vendedor.
    const ids = new Set(ordenes.value.map((o) => o.id))
    elegidas.value = [
      ...elegidas.value.filter((id) => ids.has(id)),
      ...ordenes.value.filter((o) => !antes.has(o.id)).map((o) => o.id),
    ]
    entregas.value = entregasPropias(lista.data.entregas, userId)
  } catch {
    // Sin conexión o sin permiso: la tarjeta no se actualiza; la venta sigue.
  }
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
    await cargar()
  } catch (e) {
    const detalle = e.response?.data?.detail
    error.value = typeof detalle === 'string' ? detalle : 'No se pudo registrar la entrega'
    await cargar()
  } finally {
    enviando.value = false
  }
}

// POSMainView la refresca cuando una orden en espera se cobra en efectivo.
defineExpose({ cargar })

onMounted(() => {
  cargar()
  timer = setInterval(cargar, 15000)
})
onUnmounted(() => clearInterval(timer))
</script>
