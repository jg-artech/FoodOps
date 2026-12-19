<template>
  <!-- Entregas de efectivo por lote (migración 019): las pendientes arriba
       para confirmarlas en el momento; luego los vueltos del cajero y el
       efectivo por vendedor. -->
  <div class="space-y-4">
    <div class="bg-white rounded-xl border-2 p-4"
      :class="pendientes.length ? 'border-amber-400' : 'border-gray-200'">
      <div class="flex items-center justify-between mb-2">
        <p class="font-bold text-gray-800">💵 Entregas de efectivo pendientes</p>
        <span class="text-xs font-bold px-2 py-0.5 rounded-full"
          :class="pendientes.length ? 'bg-amber-100 text-amber-800' : 'bg-gray-100 text-gray-500'">
          {{ pendientes.length }}
        </span>
      </div>
      <p v-if="!pendientes.length" class="text-sm text-gray-400">No hay entregas por confirmar.</p>
      <!-- Agrupadas por vendedor, con el total que el cajero debe contar
           (pedido de Centro, 2026-12-14). -->
      <ul v-else class="divide-y divide-gray-100">
        <li v-for="g in grupos" :key="g.vendedor_id" class="py-3">
          <div class="flex items-center gap-2">
            <div class="flex-1 min-w-0">
              <p class="font-semibold text-gray-800 truncate">{{ g.vendedor_nombre || `Usuario ${g.vendedor_id}` }}</p>
              <p class="text-xs text-gray-500">
                <template v-if="g.entregas.length > 1">{{ g.entregas.length }} entregas · </template>{{ g.ordenes.length }} orden(es)
                <template v-if="g.entregas.length === 1"> · {{ hora(g.entregas[0].created_at) }}</template>
              </p>
            </div>
            <div class="text-right">
              <p v-if="g.entregas.length > 1" class="text-xs text-gray-500">Total a contar</p>
              <p class="font-black text-lg text-gray-800">{{ formatQ(g.total) }}</p>
            </div>
          </div>
          <!-- Cada entrega con sus órdenes: el cajero cuenta contra esta lista
               y puede rechazar una sola si no cuadra. -->
          <div v-for="e in g.entregas" :key="e.id" class="mt-2 bg-gray-50 rounded-lg px-3 py-1 text-xs">
            <div v-if="g.entregas.length > 1" class="flex items-center justify-between gap-2 pt-1">
              <span class="text-gray-500">{{ hora(e.created_at) }} · {{ formatQ(e.monto_declarado) }}</span>
              <button v-if="e.vendedor_id !== miId" @click="abrirRechazo(e)" :disabled="!!ocupado"
                class="text-red-600 hover:text-red-800 font-semibold disabled:opacity-40">Rechazar esta</button>
            </div>
            <ul>
              <li v-for="o in e.ordenes" :key="o.id" class="flex justify-between gap-2 py-1 tabular-nums">
                <span class="truncate" :class="o.estado === 'cancelado' ? 'text-red-600' : 'text-gray-600'">
                  {{ numeroCorto(o.numero_orden) }} · {{ o.cliente_nombre || 'Sin nombre' }}
                  <span v-if="o.estado === 'cancelado'" class="font-bold">· CANCELADA</span>
                </span>
                <span class="shrink-0 text-gray-700">
                  recibió {{ formatQ(o.recibido) }}<template v-if="o.vuelto > 0"> · vuelto {{ formatQ(o.vuelto) }}</template>
                </span>
              </li>
            </ul>
            <!-- No se confirma: el cajero la rechaza y el vendedor entrega de
                 nuevo lo demás. Si es del propio cajero, la rechaza otro. -->
            <p v-if="conOrdenCancelada(e)" class="text-red-700 font-semibold pb-1">
              Tiene una orden cancelada: no se puede confirmar.
              {{ e.vendedor_id === miId ? 'Pide a otro responsable que la rechace' : 'Recházala' }}
              y que {{ e.vendedor_id === miId ? 'entregues' : 'el vendedor entregue' }} de nuevo lo demás.
            </p>
          </div>
          <template v-if="g.vendedor_id !== miId">
            <div v-if="g.entregas.length === 1" class="flex gap-2 mt-2">
              <button v-if="!g.conCancelada" @click="confirmar(g.entregas[0])" :disabled="!!ocupado"
                class="flex-1 bg-green-600 hover:bg-green-700 text-white text-sm font-bold px-3 py-2 rounded-lg disabled:opacity-50">
                Confirmar
              </button>
              <button @click="abrirRechazo(g.entregas[0])" :disabled="!!ocupado"
                class="flex-1 bg-red-100 hover:bg-red-200 text-red-700 text-sm font-bold px-3 py-2 rounded-lg disabled:opacity-50">
                Rechazar
              </button>
            </div>
            <p v-else-if="g.conCancelada" class="mt-2 text-xs text-red-700 font-semibold">
              Rechaza primero la entrega con la orden cancelada; después confirma las demás.
            </p>
            <button v-else @click="confirmarGrupo(g)" :disabled="!!ocupado"
              class="mt-2 w-full bg-green-600 hover:bg-green-700 text-white text-sm font-bold px-3 py-2 rounded-lg disabled:opacity-50">
              {{ ocupado === `g${g.vendedor_id}` ? 'Confirmando…' : `Confirmar todo (${formatQ(g.total)})` }}
            </button>
          </template>
          <p v-else class="text-xs text-gray-400 mt-2 text-right">Tuya: la confirma otra persona</p>
        </li>
      </ul>
      <p v-if="error" class="text-xs text-red-600 mt-2">{{ error }}</p>
    </div>

    <!-- Vueltos pendientes de preparar -->
    <div v-if="!soloPendientes && vueltos.pendientes.length" class="bg-white rounded-xl border-2 border-amber-300 p-4">
      <p class="font-bold text-gray-800 mb-1">🪙 Vueltos pendientes de preparar</p>
      <p class="text-xs text-gray-500 mb-2">
        <template v-if="vueltos.impresora_activa">Se marcan preparados cuando sale el ticket de vuelto. Los de domicilio se marcan a mano, sin ticket.</template>
        <template v-else>Esta tienda no tiene impresora: marca cada vuelto cuando lo tengas listo.</template>
      </p>
      <ul class="divide-y divide-gray-100">
        <li v-for="v in vueltos.pendientes" :key="v.id" class="py-2 flex items-center gap-2">
          <div class="flex-1 min-w-0">
            <p class="text-sm font-semibold text-gray-800 truncate">{{ numeroCorto(v.numero_orden) }} · {{ v.cliente_nombre || 'Sin nombre' }}</p>
            <p class="text-xs text-gray-500">
              {{ v.vendedor_nombre }}
              <template v-if="v.ticket"> · ticket: {{ estadoTicket(v.ticket) }}</template>
            </p>
          </div>
          <p class="font-black text-gray-800 tabular-nums">{{ formatQ(v.vuelto_monto) }}</p>
          <!-- Pagada y retenida: el ticket con el vuelto sale al enviarla a cocina -->
          <span v-if="vueltos.impresora_activa && v.estado === 'en_espera'" class="text-xs text-violet-700 font-semibold text-right">
            ⏰ Sale al enviarla<br>a cocina
          </span>
          <!-- Domicilio que salió sin cobro: su vuelto se marca a mano, sin ticket (2026-12-19) -->
          <button v-else-if="vueltos.impresora_activa && !v.preparar_a_mano" @click="accionVuelto(v, 'reintentar')"
            :disabled="ocupado === `v${v.id}` || ticketEnCola(v)"
            class="bg-gray-800 hover:bg-gray-900 text-white text-xs font-bold px-3 py-2 rounded-lg disabled:opacity-40">
            Reintentar
          </button>
          <button v-else @click="accionVuelto(v, 'preparado-manual')" :disabled="ocupado === `v${v.id}`"
            class="bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold px-3 py-2 rounded-lg disabled:opacity-40">
            Vuelto preparado
          </button>
        </li>
      </ul>
    </div>

    <!-- Vueltos preparados que el cliente aún no recibe -->
    <div v-if="!soloPendientes && vueltos.preparados.length" class="bg-white rounded-xl border border-gray-200 p-4">
      <p class="font-bold text-gray-800 mb-1">Vueltos preparados</p>
      <p class="text-xs text-gray-500 mb-2">Se marcan entregados en Cocina u Órdenes al entregar el paquete.</p>
      <ul class="divide-y divide-gray-100">
        <li v-for="v in vueltos.preparados" :key="v.id" class="py-2 flex items-center gap-2">
          <div class="flex-1 min-w-0">
            <p class="text-sm font-semibold text-gray-800 truncate">{{ numeroCorto(v.numero_orden) }} · {{ v.cliente_nombre || 'Sin nombre' }}</p>
            <p class="text-xs text-gray-500">
              {{ v.vuelto_estado === 'preparado_manual' ? 'Marcado a mano' : 'Ticket impreso' }} a las {{ hora(v.vuelto_preparado_at) }}
            </p>
          </div>
          <p class="font-black text-gray-800 tabular-nums">{{ formatQ(v.vuelto_monto) }}</p>
          <button v-if="v.vuelto_estado === 'preparado' && vueltos.impresora_activa"
            @click="accionVuelto(v, 'reimprimir')" :disabled="ocupado === `v${v.id}` || ticketEnCola(v)"
            class="bg-gray-100 hover:bg-gray-200 text-gray-700 text-xs font-bold px-3 py-2 rounded-lg disabled:opacity-40">
            Reimprimir ticket de vuelto
          </button>
        </li>
      </ul>
    </div>
    <p v-if="!soloPendientes && errorVuelto" class="text-xs text-red-600">{{ errorVuelto }}</p>

    <!-- Efectivo por vendedor -->
    <div v-if="!soloPendientes && vendedores.length" class="bg-white rounded-xl border border-gray-200 p-4">
      <p class="font-bold text-gray-800 mb-2">Efectivo por vendedor</p>
      <div class="overflow-x-auto">
        <table class="w-full text-sm">
          <thead>
            <tr class="text-xs text-gray-400 text-right">
              <th class="text-left font-medium pb-1">Vendedor</th>
              <th class="font-medium pb-1">En mano</th>
              <th class="font-medium pb-1">Por confirmar</th>
              <th class="font-medium pb-1">Entregado</th>
              <th class="font-medium pb-1">Diferencia</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="v in vendedores" :key="v.vendedor_id ?? 'calle'" class="border-t border-gray-100 text-right tabular-nums"
              :class="v.en_la_calle ? 'bg-sky-50' : ''">
              <td class="text-left py-1.5 text-gray-700">
                {{ v.vendedor_nombre || `Usuario ${v.vendedor_id}` }}
                <!-- Domicilio: lo trae el piloto y lo entrega el repartidor (2026-12-19). -->
                <span v-if="v.en_la_calle" class="block text-xs text-sky-700">{{ v.ordenes_en_mano }} orden(es), las entrega el repartidor</span>
              </td>
              <td>{{ formatQ(v.en_mano) }}</td>
              <td :class="v.pendiente_confirmar > 0 ? 'text-amber-600 font-semibold' : ''">{{ formatQ(v.pendiente_confirmar) }}</td>
              <td>{{ formatQ(v.entregado_confirmado) }}</td>
              <td class="font-bold" :class="hayDiferencia(v) ? 'text-red-600' : 'text-green-600'">{{ formatQ(v.diferencia) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="text-xs text-gray-400 mt-2">Diferencia = efectivo recibido de clientes que aún no entra a la caja (en mano + por confirmar).</p>
      <p class="text-xs text-gray-500 mt-1">La diferencia baja cuando confirmas una entrega.</p>
    </div>

    <!-- Entregas ya resueltas -->
    <details v-if="!soloPendientes && resueltas.length" class="bg-white rounded-xl border border-gray-200 p-4">
      <summary class="font-bold text-gray-700 cursor-pointer">Entregas resueltas ({{ resueltas.length }})</summary>
      <ul class="mt-2 divide-y divide-gray-100 text-sm">
        <li v-for="e in resueltas" :key="e.id" class="py-2">
          <div class="flex items-center gap-2">
            <span class="flex-1 text-gray-700 truncate">{{ e.vendedor_nombre }} · {{ hora(e.created_at) }} · {{ e.ordenes.length }} orden(es)</span>
            <span class="font-semibold">{{ formatQ(e.monto_declarado) }}</span>
            <span class="text-xs px-2 py-0.5 rounded-full font-bold" :class="claseEstado(e.estado)">{{ etiquetaEstado(e.estado) }}</span>
          </div>
          <p class="text-xs text-gray-500">
            {{ e.cajero_nombre }} a las {{ hora(e.confirmado_at) }}
            <template v-if="e.monto_contado != null"> · contó {{ formatQ(e.monto_contado) }}</template>
            <template v-if="e.observacion"> · {{ e.observacion }}</template>
          </p>
        </li>
      </ul>
    </details>

    <!-- Rechazo: observación obligatoria y monto contado opcional -->
    <div v-if="rechazo" class="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4" @click.self="rechazo = null">
      <div class="bg-white rounded-2xl p-6 w-full max-w-sm">
        <h3 class="font-bold text-lg text-gray-800 mb-1">Rechazar entrega</h3>
        <p class="text-sm text-gray-500 mb-4">
          {{ rechazo.vendedor_nombre }} declaró {{ formatQ(rechazo.monto_declarado) }} en {{ rechazo.ordenes.length }} orden(es).
          El rechazo no cambia las órdenes: vuelven al vendedor para una entrega nueva.
        </p>
        <label class="block text-xs text-gray-500 mb-1" for="obs-rechazo">Observación (obligatoria)</label>
        <textarea id="obs-rechazo" v-model="observacion" maxlength="200" rows="2"
          class="w-full border-2 border-gray-200 rounded-xl px-3 py-2 text-sm focus:outline-none focus:border-red-400"></textarea>
        <label class="block text-xs text-gray-500 mb-1 mt-3" for="contado-rechazo">Monto que contaste (opcional)</label>
        <input id="contado-rechazo" v-model.number="montoContado" type="number" min="0" step="0.01"
          class="w-full border-2 border-gray-200 rounded-xl px-3 py-2 text-center font-bold focus:outline-none focus:border-red-400" />
        <p v-if="errorRechazo" class="text-xs text-red-600 mt-2">{{ errorRechazo }}</p>
        <div class="flex gap-2 mt-4">
          <button @click="rechazo = null" class="flex-1 bg-gray-100 hover:bg-gray-200 text-gray-700 font-semibold py-3 rounded-xl">Volver</button>
          <button @click="rechazar" :disabled="ocupado === rechazo.id"
            class="flex-1 bg-red-600 hover:bg-red-700 text-white font-bold py-3 rounded-xl disabled:opacity-50">Rechazar</button>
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
  agruparPorVendedor, claseEstado, conOrdenCancelada, etiquetaEstado, hayDiferencia, hora, numeroCorto, sumaVuelto,
} from '@/utils/entregasEfectivo.js'

const props = defineProps({
  // Solo la lista de pendientes con Confirmar y Rechazar (Cobros pendientes),
  // sin vueltos, efectivo por vendedor ni resueltas.
  soloPendientes: { type: Boolean, default: false },
})
const emit = defineEmits(['cambio'])
const auth = useAuthStore()
const miId = computed(() => auth.user?.user_id)

const entregas = ref([])
const vendedores = ref([])
const vueltos = ref({ impresora_activa: false, pendientes: [], preparados: [] })
const pendientes = computed(() => entregas.value.filter((e) => e.estado === 'pendiente'))
const grupos = computed(() => agruparPorVendedor(pendientes.value))
const resueltas = computed(() => entregas.value.filter((e) => e.estado !== 'pendiente'))
const ocupado = ref(null)
const error = ref('')
const errorVuelto = ref('')

const rechazo = ref(null)
const observacion = ref('')
const montoContado = ref(null)
const errorRechazo = ref('')
let timer = null

const ESTADO_TICKET = { pendiente: 'en cola', imprimiendo: 'imprimiendo', ok: 'impreso', error: 'falló' }
function estadoTicket(t) {
  const texto = ESTADO_TICKET[t.estado] || t.estado
  return t.estado === 'error' && t.error ? `${texto} (${t.error})` : texto
}
function ticketEnCola(v) {
  return v.ticket?.estado === 'pendiente' || v.ticket?.estado === 'imprimiendo'
}

function mensaje(e, porDefecto) {
  const d = e.response?.data?.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d) && d[0]?.msg) return d[0].msg.replace(/^Value error, /, '')
  return porDefecto
}

async function cargar() {
  try {
    if (props.soloPendientes) {
      const { data } = await api.get('/api/caja/entregas-efectivo', { params: { estado: 'pendiente' } })
      entregas.value = data.entregas
      return
    }
    const [lista, efectivo, vs] = await Promise.all([
      api.get('/api/caja/entregas-efectivo'),
      api.get('/api/caja/efectivo-por-vendedor'),
      api.get('/api/caja/vueltos'),
    ])
    entregas.value = lista.data.entregas
    vendedores.value = efectivo.data.vendedores
    vueltos.value = vs.data
  } catch (e) {
    error.value = mensaje(e, 'No se pudieron cargar las entregas de efectivo')
  }
}

async function confirmar(e) {
  const vuelto = sumaVuelto(e.ordenes)
  const texto = `¿Recibiste ${formatQ(e.monto_declarado)} de ${e.vendedor_nombre || 'este vendedor'} `
    + `(${e.ordenes.length} orden(es))?`
    + (vuelto > 0 ? `\n\nDespués prepara ${formatQ(vuelto)} de vuelto.` : '')
  if (!window.confirm(texto)) return
  ocupado.value = e.id
  error.value = ''
  try {
    await api.put(`/api/caja/entregas-efectivo/${e.id}/confirmar`, { accion: 'confirmar' })
    await cargar()
    emit('cambio')
  } catch (err) {
    error.value = mensaje(err, 'No se pudo confirmar la entrega')
    await cargar()
  } finally {
    ocupado.value = null
  }
}

// Confirma todas las entregas pendientes de un vendedor, una por una con el
// mismo PUT de siempre (cada una imprime sus tickets y queda en auditoría).
// Si una falla, se detiene y avisa cuántas quedaron confirmadas.
async function confirmarGrupo(g) {
  const texto = `¿Recibiste ${formatQ(g.total)} de ${g.vendedor_nombre || 'este vendedor'} `
    + `(${g.entregas.length} entregas, ${g.ordenes.length} orden(es))?`
    + (g.vuelto > 0 ? `\n\nDespués prepara ${formatQ(g.vuelto)} de vuelto.` : '')
  if (!window.confirm(texto)) return
  ocupado.value = `g${g.vendedor_id}`
  error.value = ''
  let hechas = 0
  try {
    for (const e of g.entregas) {
      await api.put(`/api/caja/entregas-efectivo/${e.id}/confirmar`, { accion: 'confirmar' })
      hechas++
    }
  } catch (err) {
    error.value = `Se confirmaron ${hechas} de ${g.entregas.length} entregas. `
      + mensaje(err, 'No se pudo confirmar una de las entregas')
  } finally {
    await cargar()
    emit('cambio')
    ocupado.value = null
  }
}

function abrirRechazo(e) {
  rechazo.value = e
  observacion.value = ''
  montoContado.value = null
  errorRechazo.value = ''
}

async function rechazar() {
  if (!observacion.value.trim()) {
    errorRechazo.value = 'Escribe por qué la rechazas'
    return
  }
  const e = rechazo.value
  ocupado.value = e.id
  errorRechazo.value = ''
  const body = { accion: 'rechazar', observacion: observacion.value.trim() }
  if (montoContado.value !== null && montoContado.value !== '') body.monto_contado = Number(montoContado.value)
  try {
    await api.put(`/api/caja/entregas-efectivo/${e.id}/confirmar`, body)
    rechazo.value = null
    await cargar()
    emit('cambio')
  } catch (err) {
    errorRechazo.value = mensaje(err, 'No se pudo rechazar la entrega')
  } finally {
    ocupado.value = null
  }
}

// reintentar | reimprimir | preparado-manual
async function accionVuelto(v, accion) {
  ocupado.value = `v${v.id}`
  errorVuelto.value = ''
  try {
    if (accion === 'preparado-manual') {
      await api.put(`/api/caja/vueltos/${v.id}/preparado-manual`)
    } else {
      await api.post(`/api/caja/vueltos/${v.id}/${accion}`)
    }
    await cargar()
    emit('cambio')
  } catch (err) {
    errorVuelto.value = mensaje(err, 'No se pudo completar la acción del vuelto')
    await cargar()
  } finally {
    ocupado.value = null
  }
}

onMounted(() => {
  cargar()
  timer = setInterval(cargar, 10000)
})
onUnmounted(() => clearInterval(timer))
</script>
