<template>
  <div class="max-w-lg mx-auto px-4 py-6">
    <div class="flex items-center justify-between mb-6">
      <h1 class="text-2xl font-bold text-gray-800">Cierre de Caja</h1>
      <RouterLink to="/caja" class="text-sm text-gray-500 hover:text-gray-700">← Caja</RouterLink>
    </div>

    <div v-if="loading" class="text-center py-12 text-gray-400">Cargando...</div>

    <!-- Ya cerrada: mostrar reporte -->
    <div v-else-if="caja?.estado !== 'abierta'" class="space-y-4">
      <div class="rounded-2xl p-5 shadow text-white"
        :class="Math.abs(Number(caja.descuadre ?? 0)) <= UMBRAL ? 'bg-green-600' : 'bg-red-500'">
        <p class="text-sm opacity-80">Caja cerrada</p>
        <p class="text-3xl font-black">{{ formatQ(caja.descuadre ?? 0) }}</p>
        <p class="text-xs opacity-80">descuadre</p>
      </div>
      <div class="bg-white rounded-2xl border border-gray-200 p-5 space-y-2 text-sm">
        <div class="flex justify-between"><span class="text-gray-500">Efectivo esperado</span><span class="font-bold">{{ formatQ(caja.efectivo_esperado ?? 0) }}</span></div>
        <div class="flex justify-between"><span class="text-gray-500">Efectivo contado</span><span class="font-bold">{{ formatQ(caja.efectivo_contado ?? 0) }}</span></div>
      </div>
      <RouterLink v-if="caja?.estado === 'cerrada' && caja?.id" :to="`/caja/cierres/${caja.id}`"
        class="block w-full text-center bg-orange-500 hover:bg-orange-600 text-white font-bold py-3 rounded-xl">
        Ver reporte del cierre
      </RouterLink>
      <RouterLink to="/caja" class="block w-full text-center border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl hover:bg-gray-50">
        Volver a Caja
      </RouterLink>
    </div>

    <!-- Paso 1: resumen -->
    <div v-else-if="paso === 1" class="space-y-4">
      <div class="bg-white rounded-2xl border border-gray-200 shadow-sm p-5 space-y-2 text-sm">
        <div class="flex justify-between"><span class="text-gray-500">Fondo inicial</span><span class="font-bold">{{ formatQ(caja.fondo_inicial) }}</span></div>
        <div class="flex justify-between"><span class="text-gray-500">Gastos del día</span><span class="font-bold text-red-500">-{{ formatQ(actual.gastos_hoy) }}</span></div>
        <div class="flex justify-between"><span class="text-gray-500">Fondos sin liquidar</span><span class="font-bold text-red-500">-{{ formatQ(actual.fondos_entregados) }}</span></div>
        <hr class="my-2">
        <p class="text-xs text-amber-600">El efectivo esperado final se calcula en el backend al confirmar el cierre (incluye ventas en efectivo y liquidaciones del día).</p>
      </div>

      <!-- Bloqueos: los calcula el backend con la misma regla que el cierre
           (GET /api/caja/bloqueos-cierre); la pantalla no cuenta por su cuenta. -->
      <div v-if="errorBloqueos" class="bg-red-50 border border-red-200 rounded-2xl p-4 text-sm text-red-700">
        <p class="font-bold mb-1">⚠️ No se pudo revisar si la caja se puede cerrar</p>
        <p class="text-xs mb-2">{{ errorBloqueos }}</p>
        <button @click="cargar" class="underline font-semibold">Reintentar</button>
      </div>

      <div v-for="b in bloqueos" :key="b.codigo" class="bg-amber-50 border border-amber-200 rounded-2xl p-4 text-sm text-amber-800">
        <p class="font-bold mb-1">⚠️ {{ tituloBloqueo(b) }}</p>
        <p v-if="ACCIONES[b.codigo]?.ayuda" class="text-xs mb-1">{{ ACCIONES[b.codigo].ayuda }}</p>
        <!-- Vueltos sin entregar y órdenes en espera: cada orden lleva a donde está su botón. -->
        <ul v-if="b.ordenes?.length" class="mt-2 space-y-1">
          <li v-for="o in b.ordenes" :key="o.id" class="flex items-center justify-between gap-2 bg-white/70 rounded-lg px-3 py-2">
            <span class="min-w-0 truncate">
              <span class="font-semibold">{{ o.numero_orden }}</span> · {{ o.cliente_nombre || 'Sin nombre' }}
              <span class="text-xs opacity-70">({{ etiquetaEstado(o.estado) }}{{ o.pagada ? ', pagada' : '' }})</span>
            </span>
            <span class="flex items-center gap-3 shrink-0">
              <span class="font-bold tabular-nums">{{ formatQ(o.vuelto ?? o.total ?? 0) }}</span>
              <RouterLink :to="rutaOrden(o)" class="underline font-semibold text-xs">{{ enlaceOrden(o) }}</RouterLink>
            </span>
          </li>
        </ul>
        <RouterLink v-else-if="ACCIONES[b.codigo]" :to="ACCIONES[b.codigo].ruta" class="underline font-semibold">
          {{ ACCIONES[b.codigo].enlace }}
        </RouterLink>
      </div>

      <button @click="paso = 2" :disabled="!puedeCerrar"
        class="w-full bg-orange-500 hover:bg-orange-600 text-white font-bold py-4 rounded-xl text-lg transition disabled:opacity-40">
        Continuar al conteo →
      </button>
    </div>

    <!-- Paso 2: conteo físico -->
    <div v-else class="space-y-4">
      <!-- Arqueo: cuántos billetes y monedas de cada valor hay en la caja.
           El total es el efectivo contado. -->
      <div class="bg-white rounded-2xl border border-gray-200 shadow-sm p-5">
        <p class="font-bold text-gray-700 mb-1">Arqueo de caja</p>
        <p class="text-xs text-gray-500 mb-3">Escribe cuántos billetes y monedas contaste de cada valor.</p>
        <div v-for="grupo in GRUPOS" :key="grupo.tipo" class="mb-3">
          <p class="text-xs font-bold uppercase tracking-wider text-gray-400 mb-1">{{ grupo.titulo }}</p>
          <div v-for="d in grupo.denominaciones" :key="claveDenominacion(d)"
            class="grid grid-cols-[5rem_1fr_6rem] items-center gap-3 py-1">
            <span class="font-semibold text-gray-700">{{ formatQ(d.valor) }}</span>
            <input v-model="cantidades[claveDenominacion(d)]" type="number" min="0" step="1" inputmode="numeric"
              placeholder="0"
              class="border rounded-lg px-3 py-2 text-right focus:outline-none focus:ring-2 focus:ring-orange-400"
              :class="cantidadValida(cantidades[claveDenominacion(d)]) ? 'border-gray-300' : 'border-red-400'" />
            <span class="text-right tabular-nums text-gray-600">{{ formatQ(subtotalCentavos(d, cantidades[claveDenominacion(d)]) / 100) }}</span>
          </div>
        </div>
        <div class="flex justify-between items-center border-t pt-3 mt-2">
          <span class="font-bold text-gray-700">Total contado</span>
          <span class="text-2xl font-black tabular-nums">{{ formatQ(efectivoContado) }}</span>
        </div>
        <p v-if="!arqueoValido" class="text-xs text-red-500 mt-1">Las cantidades deben ser números enteros, sin negativos.</p>
      </div>

      <div class="bg-white rounded-2xl border border-gray-200 shadow-sm p-5">
        <label class="block font-bold text-gray-700 mb-1">Observación (opcional)</label>
        <textarea v-model="observacion" maxlength="500" rows="2"
          placeholder="Ej.: se separó el fondo de mañana, faltante explicado por..."
          class="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-orange-400"></textarea>
      </div>

      <p v-if="errorMsg" class="text-red-500 text-sm text-center">{{ errorMsg }}</p>

      <div class="flex gap-3">
        <button @click="paso = 1" class="flex-1 border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl hover:bg-gray-50">
          ← Volver
        </button>
        <button @click="confirmar = true" :disabled="!arqueoValido"
          class="flex-1 bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl transition disabled:opacity-40">
          CERRAR CAJA
        </button>
      </div>
    </div>

    <!-- Modal de confirmación -->
    <div v-if="confirmar" class="fixed inset-0 bg-black/50 flex items-center justify-center px-4 z-50">
      <div class="bg-white rounded-2xl p-6 max-w-sm w-full">
        <p class="font-bold text-gray-800 text-lg mb-2">¿Está seguro?</p>
        <p class="text-sm text-gray-500 mb-5">Esta acción cerrará la caja del día. Contado: <strong>{{ formatQ(efectivoContado) }}</strong></p>
        <div class="flex gap-3">
          <button @click="confirmar = false" class="flex-1 border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl">Cancelar</button>
          <button @click="cerrarCaja" :disabled="submitting" class="flex-1 bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl disabled:opacity-40">
            {{ submitting ? 'Cerrando...' : 'Confirmar' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { formatQ } from '@/utils/moneda.js'
import { etiquetaEstado } from '@/utils/ordenes.js'
import {
  DENOMINACIONES, cantidadValida, claveDenominacion, lineasArqueo, subtotalCentavos, totalArqueo,
} from '@/utils/arqueo.js'
import { computed, reactive, ref, onMounted } from 'vue'
import api from '@/services/api'

const UMBRAL = 10

const caja = ref(null)
const actual = ref(null)
// null mientras no se sepa: el botón sigue deshabilitado si la consulta falla.
const bloqueos = ref(null)
const errorBloqueos = ref('')
const loading = ref(true)
const submitting = ref(false)
const confirmar = ref(false)
const errorMsg = ref('')
const paso = ref(1)
const cantidades = reactive({})
const observacion = ref('')
const efectivoContado = computed(() => totalArqueo(cantidades))
const arqueoValido = computed(() => Object.values(cantidades).every(cantidadValida))
const GRUPOS = [
  { tipo: 'billete', titulo: 'Billetes', denominaciones: DENOMINACIONES.filter((d) => d.tipo === 'billete') },
  { tipo: 'moneda', titulo: 'Monedas', denominaciones: DENOMINACIONES.filter((d) => d.tipo === 'moneda') },
]
const puedeCerrar = computed(() => Array.isArray(bloqueos.value) && bloqueos.value.length === 0)

// Qué hacer con cada bloqueo. Un código nuevo del backend se muestra igual,
// con su mensaje y sin enlace.
const ACCIONES = {
  ORDENES_EN_ESPERA: {
    ayuda: 'Sin cobrar: si el cliente llegó, cóbrala y envíala a cocina; si no, cancélala desde Órdenes. Ya pagada: envíala a cocina.',
    ruta: { path: '/pos/ordenes', query: { periodo: 'todas', tab: 'en_espera' } }, enlace: 'Ir a Órdenes →',
  },
  ENTREGAS_PENDIENTES: {
    ayuda: 'Confírmalas o recházalas antes de cerrar.',
    ruta: '/caja/cobros-pendientes', enlace: 'Ir a Cobros pendientes →',
  },
  ORDENES_PENDIENTES_RECIBIR: {
    ayuda: 'El vendedor debe entregar ese efectivo desde "Efectivo en mano" en el POS; después se confirma en Cobros pendientes. Las órdenes canceladas no cuentan.',
    ruta: '/caja/cobros-pendientes', enlace: 'Ir a Cobros pendientes →',
  },
  VUELTOS_SIN_PREPARAR: {
    ayuda: 'Reintenta el ticket de vuelto o márcalo preparado en Caja.',
    ruta: '/caja', enlace: 'Ir a Caja →',
  },
  VUELTOS_SIN_ENTREGAR: {
    ayuda: 'Marca "Vuelto entregado" cuando el cliente lo reciba: en Cocina si la orden aún se prepara, o en Órdenes del POS si ya está lista.',
    ruta: '/pos/ordenes', enlace: 'Ir a Órdenes →',
  },
  INVENTARIO_CIERRE: {
    ayuda: '',
    ruta: '/caja/inventario/cierre', enlace: 'Completar inventario →',
  },
}

// "Vuelto entregado" está en Cocina (pendiente o preparando) y en Órdenes
// del POS solo con la orden en listo. Una orden en espera se cobra o se
// cancela en Órdenes.
function rutaOrden(o) {
  if (o.estado === 'pendiente' || o.estado === 'preparando') return '/cocina'
  const tab = ['listo', 'en_espera'].includes(o.estado) ? o.estado : 'todas'
  return { path: '/pos/ordenes', query: { periodo: 'todas', tab, q: o.numero_orden } }
}
function enlaceOrden(o) {
  return o.estado === 'pendiente' || o.estado === 'preparando' ? 'Ir a Cocina →' : 'Ir a Órdenes →'
}

function tituloBloqueo(b) {
  return b.mensaje.replace(/^No se puede cerrar la caja: hay /, '')
}

async function cargar() {
  loading.value = true
  try {
    const { data } = await api.get('/api/caja/actual')
    actual.value = data
    caja.value = data
    if (data.estado === 'abierta') {
      bloqueos.value = null
      errorBloqueos.value = ''
      try {
        const { data: b } = await api.get('/api/caja/bloqueos-cierre')
        bloqueos.value = b.bloqueos
      } catch (e) {
        errorBloqueos.value = e.response?.data?.detail || 'Error de conexión'
      }
    }
  } finally {
    loading.value = false
  }
}

async function cerrarCaja() {
  errorMsg.value = ''
  submitting.value = true
  try {
    // El efectivo contado lo calcula el backend como la suma del arqueo.
    const { data } = await api.post('/api/caja/cerrar', {
      arqueo: lineasArqueo(cantidades),
      observacion: observacion.value.trim() || null,
    })
    caja.value = data
    confirmar.value = false
  } catch (e) {
    const detail = e.response?.data?.detail
    errorMsg.value = Array.isArray(detail)
      ? detail.map((d) => d.msg).join('. ')
      : (detail || 'Error al cerrar la caja')
    confirmar.value = false
  } finally {
    submitting.value = false
  }
}

onMounted(cargar)
</script>
