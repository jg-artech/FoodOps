<template>
  <div class="max-w-lg mx-auto px-4 py-6">
    <div class="flex items-center justify-between mb-2">
      <h1 class="text-2xl font-bold text-gray-800">Ingresos</h1>
      <RouterLink to="/caja" class="text-sm text-gray-500 hover:text-gray-700">← Caja</RouterLink>
    </div>
    <p class="text-sm text-gray-500 mb-5">
      Anota lo que recibió la tienda y de dónde viene. Suma en el Ingreso de Stock en Vivo y del reporte de cierre.
    </p>

    <div v-if="loading" class="text-center py-12 text-gray-400">Cargando...</div>
    <p v-else-if="errorCarga" class="bg-red-50 border border-red-200 text-red-700 rounded-2xl p-4 text-sm">
      No se pudieron cargar los ingresos: {{ errorCarga }}
    </p>
    <template v-else>
      <!-- Transferencias de otras tiendas en camino (migración 025): se reciben aquí. -->
      <div v-if="transferenciasPorRecibir.length" class="bg-amber-50 border border-amber-200 rounded-2xl p-4 mb-5">
        <p class="font-bold text-amber-900 mb-1">
          🚚 Por recibir de otras tiendas ({{ transferenciasPorRecibir.length }})
        </p>
        <p class="text-sm text-amber-800 mb-3">
          Anota lo que de verdad llegó (viene con lo que mandaron) y confirma. Suma en el Ingreso de esta caja.
        </p>
        <TransferenciaPorRecibir v-for="t in transferenciasPorRecibir" :key="t.id" :transferencia="t" :caja="cajaTransferencias"
          :puede-registrar="puedeRegistrar" @recibida="recargar" />
      </div>

      <!-- Lo que llega en un pedido se recibe en el pedido, no aquí: sumaría dos veces. -->
      <div v-if="pedidosPorRecibir.length" class="bg-blue-50 border border-blue-200 rounded-2xl p-4 mb-5 text-sm">
        <p class="font-bold text-blue-900 mb-1">
          📦 {{ pedidosPorRecibir.length === 1 ? 'Hay un pedido' : `Hay ${pedidosPorRecibir.length} pedidos` }}
          de reabastecimiento por recibir
        </p>
        <p class="text-blue-800 mb-3">
          Si lo que llegó es de un pedido, recíbelo en Pedidos de reabastecimiento y no lo anotes aquí: sumaría dos veces.
        </p>
        <div v-for="p in pedidosPorRecibir" :key="p.id" class="bg-white border border-blue-100 rounded-xl px-3 py-2 mb-2">
          <p class="font-semibold text-gray-800">{{ tituloPedido(p) }}</p>
          <p class="text-gray-600">
            {{ p.items.map((i) => `${i.nombre}: ${i.cantidad} ${i.unidad}`).join(' · ') || 'Sin items' }}
          </p>
        </div>
        <RouterLink to="/caja/pedidos-reabastecimiento?estado=confirmado"
          class="block text-center bg-blue-600 hover:bg-blue-700 text-white font-semibold py-2 rounded-xl mt-1">
          Recibir en Pedidos de reabastecimiento →
        </RouterLink>
      </div>

      <div v-if="!puedeRegistrar" class="bg-amber-50 border border-amber-200 text-amber-800 rounded-2xl p-4 mb-5 text-sm">
        <template v-if="!caja">No hay caja abierta.</template>
        <template v-else>La caja del {{ caja.fecha }} ya está cerrada.</template>
        Abre la caja para registrar ingresos: lo que llegó antes de abrir se cuenta en el inventario de apertura.
      </div>

      <!-- Registrar -->
      <div v-else class="bg-white rounded-2xl border border-gray-200 shadow-sm p-5 mb-6">
        <p class="text-sm font-medium text-gray-700 mb-2">¿De dónde viene?</p>
        <div class="grid grid-cols-3 gap-2 mb-3">
          <button v-for="o in ORIGENES" :key="o.clave" type="button" @click="elegirOrigen(o.clave)"
            :disabled="o.clave === 'bodega' && !opciones.bodegas.length || o.clave === 'tienda' && !opciones.tiendas.length"
            class="border-2 rounded-xl px-2 py-3 text-sm font-semibold transition disabled:opacity-40"
            :class="form.origen_tipo === o.clave ? 'border-orange-500 bg-orange-50 text-orange-700' : 'border-gray-200 text-gray-600'">
            <div class="text-2xl">{{ o.icono }}</div>
            {{ o.etiqueta }}
          </button>
        </div>
        <select v-if="form.origen_tipo === 'bodega' && opciones.bodegas.length > 1" v-model="form.origen_bodega_id"
          class="w-full border border-gray-300 rounded-xl px-3 py-3 mb-3">
          <option :value="null" disabled>Elige la bodega</option>
          <option v-for="b in opciones.bodegas" :key="b.id" :value="b.id">{{ b.nombre }}</option>
        </select>
        <select v-if="form.origen_tipo === 'tienda'" v-model="form.origen_punto_id"
          class="w-full border border-gray-300 rounded-xl px-3 py-3 mb-1">
          <option :value="null" disabled>Elige la tienda</option>
          <option v-for="t in opciones.tiendas" :key="t.id" :value="t.id">{{ t.nombre }}</option>
        </select>
        <p v-if="form.origen_tipo === 'tienda'" class="text-xs mb-3"
          :class="avisoTienda ? 'text-red-600 font-semibold' : 'text-gray-500'">
          {{ avisoTienda || 'Usa esta opción solo si la otra tienda no registró la salida; si la registró, recíbela en "Por recibir de otras tiendas".' }}
        </p>
        <input v-if="form.origen_tipo === 'otro'" v-model="form.origen_detalle" type="text" maxlength="100"
          placeholder="Ej: compra en el mercado, proveedor de pollo"
          class="w-full border border-gray-300 rounded-xl px-3 py-3 mb-3" />

        <p class="text-sm font-medium text-gray-700 mb-2 mt-2">¿Qué llegó? <span class="text-gray-400 font-normal">(deja en blanco lo que no llegó)</span></p>
        <div class="divide-y divide-gray-100 border border-gray-200 rounded-xl mb-3">
          <label v-for="i in opciones.items" :key="i.id" class="flex items-center justify-between gap-3 px-3 py-2">
            <span class="text-gray-800 min-w-0">
              {{ i.nombre }} <span class="text-xs text-gray-400">({{ i.unidad }})</span>
            </span>
            <input v-model="form.cantidades[i.id]" type="text" inputmode="decimal" placeholder="0"
              class="w-24 shrink-0 border border-gray-300 rounded-lg px-2 py-2 text-right text-lg tabular-nums focus:outline-none focus:ring-2 focus:ring-orange-400"
              :class="Number.isNaN(cantidadDe(form.cantidades[i.id])) ? 'border-red-400' : ''" />
          </label>
          <p v-if="!opciones.items.length" class="px-3 py-4 text-sm text-gray-400">
            No hay items que se cuenten en apertura y cierre (Configuración → Inventario).
          </p>
        </div>

        <input v-model="form.observacion" type="text" maxlength="300" placeholder="Observación (opcional)"
          class="w-full border border-gray-300 rounded-xl px-3 py-3 mb-3" />

        <p v-if="errorMsg" class="text-red-600 text-sm mb-3">{{ errorMsg }}</p>
        <button type="button" @click="registrar" :disabled="!!errorForm || enviando"
          class="w-full bg-orange-500 hover:bg-orange-600 text-white font-bold py-3 rounded-xl transition disabled:opacity-40">
          {{ enviando ? 'Registrando...' : `📥 Registrar ingreso${lineas.length ? ` (${lineas.length})` : ''}` }}
        </button>
        <p v-if="errorForm && form.origen_tipo" class="text-xs text-gray-400 mt-2 text-center">{{ errorForm }}</p>
      </div>

      <!-- Transferencias recibidas en esta caja -->
      <template v-if="transferenciasRecibidas.length">
        <h2 class="text-sm font-bold text-gray-500 uppercase tracking-wider mb-3">Recibido de otras tiendas en esta caja</h2>
        <div class="space-y-3 mb-6">
          <div v-for="t in transferenciasRecibidas" :key="t.id" class="bg-white border border-gray-200 rounded-xl p-3">
            <p class="font-semibold text-gray-800">🏪 De {{ t.origen_nombre }} · #{{ t.id }}</p>
            <p class="text-xs text-gray-400">
              Recibida {{ hora(t.recibido_at) }} · {{ t.recibido_por || '—' }}
              <template v-if="t.recibido_en_apertura"> · ya iba en el conteo de apertura (no suma)</template>
            </p>
            <ul class="mt-2 text-sm text-gray-700">
              <li v-for="i in t.items" :key="i.item_id" class="flex justify-between gap-2">
                <span>{{ i.nombre }}</span>
                <span class="tabular-nums" :class="i.recibido !== i.enviado ? 'text-amber-700 font-semibold' : ''">
                  {{ i.recibido }} {{ i.unidad }}<template v-if="i.recibido !== i.enviado"> (mandaron {{ i.enviado }})</template>
                </span>
              </li>
            </ul>
          </div>
        </div>
      </template>

      <!-- Lista de la caja -->
      <h2 class="text-sm font-bold text-gray-500 uppercase tracking-wider mb-3">
        Ingresos de esta caja<span v-if="caja"> ({{ caja.fecha }})</span>
      </h2>
      <p v-if="!ingresos.length" class="text-center py-6 text-gray-400">Sin ingresos registrados en esta caja.</p>
      <div v-else class="space-y-3">
        <div v-for="g in ingresos" :key="g.id" class="bg-white border rounded-xl p-3"
          :class="g.anulado ? 'border-gray-200 opacity-60' : 'border-gray-200'">
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <p class="font-semibold text-gray-800" :class="g.anulado ? 'line-through' : ''">
                {{ iconoOrigen(g.origen_tipo) }} {{ g.origen_nombre }}
              </p>
              <p class="text-xs text-gray-400">{{ hora(g.registrado_at) }} · {{ g.registrado_por || '—' }}</p>
            </div>
            <button v-if="puedeRegistrar && !g.anulado" type="button" @click="anular(g)" :disabled="!!anulando"
              class="text-xs text-red-600 border border-red-200 rounded-lg px-2 py-1 hover:bg-red-50 disabled:opacity-40">
              {{ anulando === g.id ? 'Anulando…' : 'Anular' }}
            </button>
          </div>
          <ul class="mt-2 text-sm text-gray-700">
            <li v-for="i in g.items" :key="i.item_id" class="flex justify-between">
              <span>{{ i.nombre }}</span><span class="tabular-nums">{{ i.cantidad }} {{ i.unidad }}</span>
            </li>
          </ul>
          <p v-if="g.observacion" class="text-xs text-gray-500 mt-1">{{ g.observacion }}</p>
          <p v-if="g.anulado" class="text-xs text-red-600 mt-1 font-semibold">
            Anulado por {{ g.anulado_por || '—' }} a las {{ hora(g.anulado_at) }}: {{ g.motivo_anulacion }}
          </p>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import api from '@/services/api'
import { normalizarError } from '@/services/impresion.js'
import TransferenciaPorRecibir from '@/components/TransferenciaPorRecibir.vue'
import { hora } from '@/utils/entregasEfectivo.js'
import { avisoIngresoDeTienda } from '@/utils/transferencias.js'
import {
  ORIGENES, cantidadDe, cuerpoIngreso, errorIngreso, iconoOrigen, lineasIngreso, resumenIngreso, tituloPedido,
} from '@/utils/ingresos.js'

const loading = ref(true)
const enviando = ref(false)
const anulando = ref(null)
const errorMsg = ref('')
const errorCarga = ref('')
const caja = ref(null)
const puedeRegistrar = ref(false)
const ingresos = ref([])
const pedidosPorRecibir = ref([])
const transferenciasPorRecibir = ref([])
const transferenciasRecibidas = ref([])
const cajaTransferencias = ref(null)
const opciones = reactive({ items: [], bodegas: [], tiendas: [] })

function formVacio() {
  return {
    origen_tipo: null, origen_bodega_id: null, origen_punto_id: null, origen_detalle: '', observacion: '',
    cantidades: {},
  }
}
const form = reactive(formVacio())

const lineas = computed(() => lineasIngreso(opciones.items, form.cantidades))
const errorForm = computed(() => errorIngreso(form, opciones.items))
const avisoTienda = computed(() => avisoIngresoDeTienda(form, transferenciasPorRecibir.value))

function elegirOrigen(clave) {
  form.origen_tipo = clave
  // Con una sola bodega (el centro de distribución) no hay que elegir.
  form.origen_bodega_id = clave === 'bodega' && opciones.bodegas.length === 1 ? opciones.bodegas[0].id : null
  form.origen_punto_id = null
}

function nombreOrigen() {
  if (form.origen_tipo === 'bodega') return opciones.bodegas.find((b) => b.id === form.origen_bodega_id)?.nombre
  if (form.origen_tipo === 'tienda') return opciones.tiendas.find((t) => t.id === form.origen_punto_id)?.nombre
  return String(form.origen_detalle || '').trim()
}

async function cargar() {
  const [{ data: lista }, { data: op }, { data: tr }] = await Promise.all([
    api.get('/api/ingresos/en-curso'),
    api.get('/api/ingresos/opciones'),
    api.get('/api/transferencias/en-curso'),
  ])
  transferenciasPorRecibir.value = tr.por_recibir
  transferenciasRecibidas.value = tr.recibidas
  cajaTransferencias.value = tr.caja
  caja.value = lista.caja
  puedeRegistrar.value = lista.puede_registrar
  ingresos.value = lista.ingresos
  pedidosPorRecibir.value = lista.pedidos_por_recibir || []
  opciones.items = op.items
  opciones.bodegas = op.bodegas
  opciones.tiendas = op.tiendas
}

async function recargar() {
  try {
    await cargar()
  } catch (e) {
    errorCarga.value = normalizarError(e).mensaje
  }
}

async function registrar() {
  if (errorForm.value || enviando.value) return
  const texto = resumenIngreso(nombreOrigen(), opciones.items, form.cantidades, pedidosPorRecibir.value, [avisoTienda.value])
  if (!window.confirm(texto)) return
  errorMsg.value = ''
  enviando.value = true
  try {
    await api.post('/api/ingresos', cuerpoIngreso(form, opciones.items))
    Object.assign(form, formVacio())
    await cargar()
  } catch (e) {
    errorMsg.value = normalizarError(e).mensaje
  } finally {
    enviando.value = false
  }
}

async function anular(g) {
  const motivo = window.prompt(`Anular el ingreso de ${g.origen_nombre}.\nMotivo (por ejemplo: eran 10, no 100):`)
  if (motivo === null) return
  if (motivo.trim().length < 3) {
    window.alert('Escribe el motivo (al menos 3 letras).')
    return
  }
  anulando.value = g.id
  try {
    await api.post(`/api/ingresos/${g.id}/anular`, { motivo: motivo.trim() })
    await cargar()
  } catch (e) {
    window.alert(normalizarError(e).mensaje)
  } finally {
    anulando.value = null
  }
}

onMounted(async () => {
  try {
    await cargar()
  } catch (e) {
    errorCarga.value = normalizarError(e).mensaje
  } finally {
    loading.value = false
  }
})
</script>
