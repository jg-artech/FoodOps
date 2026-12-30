<template>
  <div class="min-h-screen bg-gray-950 text-white flex flex-col">
    <!-- Header de cocina -->
    <div class="bg-gray-900 border-b border-gray-700 px-4 py-3 flex items-center justify-between">
      <div class="flex items-center gap-3">
        <span class="text-xl font-black">🍗 COCINA</span>
        <span class="text-sm text-gray-400">{{ ordenes.length }} orden(es) activa(s)</span>
      </div>
      <div class="flex items-center gap-4">
        <!-- Usuario en sesión (Cocina no usa la barra de navegación). -->
        <span v-if="auth.user" class="text-sm font-bold bg-gray-700 px-3 py-1 rounded-full truncate max-w-[10rem]"
          :title="auth.user.nombre_completo || auth.user.username">
          👤 {{ auth.user.username }}
        </span>
        <span class="text-lg font-mono">{{ horaActual }}</span>
        <span class="flex items-center gap-1.5 text-sm" :class="conectado ? 'text-green-400' : 'text-red-400'">
          <span class="w-2 h-2 rounded-full animate-pulse" :class="conectado ? 'bg-green-400' : 'bg-red-400'"></span>
          {{ conectado ? 'En línea' : 'Sin conexión' }}
        </span>
        <RouterLink to="/pos" class="text-xs bg-gray-700 hover:bg-gray-600 px-3 py-1.5 rounded-full transition">
          ← Salir
        </RouterLink>
      </div>
    </div>

    <!-- Leyenda de colores -->
    <div class="flex gap-4 text-xs px-4 py-2 bg-gray-900 border-b border-gray-800 text-gray-500">
      <span class="flex items-center gap-1"><span class="w-3 h-3 rounded bg-gray-800 border border-gray-600"></span> &lt;15 min</span>
      <span class="flex items-center gap-1"><span class="w-3 h-3 rounded bg-orange-800 border border-orange-400"></span> 15-30 min</span>
      <span class="flex items-center gap-1"><span class="w-3 h-3 rounded bg-red-900 border border-red-500"></span> +30 min</span>
      <!-- Cocina no tiene pie de página: la versión va aquí. -->
      <span class="ml-auto text-gray-600">{{ textoVersion() }}</span>
    </div>

    <!-- Comandas -->
    <div class="flex-1 p-4">
      <div v-if="ordenes.length === 0" class="flex flex-col items-center justify-center h-64 text-gray-600">
        <p class="text-6xl mb-4">😴</p>
        <p class="text-xl font-semibold">Sin órdenes pendientes</p>
        <p class="text-sm mt-1">Actualizando cada 2 segundos...</p>
      </div>
      <div v-else class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
        <KitchenTicket
          v-for="orden in ordenes"
          :key="orden.id"
          :orden="orden"
          :ahora="ahora"
          :recetas="recetas"
          :puede-cancelar="puedeCancelar"
          :puede-marcar-listo="puedeMarcarListo"
          :personal="personalPorTienda[orden.punto_id] || []"
          :puede-elegir-responsable="puedeElegirResponsable(auth.user, orden)"
          :asignando="asignandoId === orden.id"
          @cambiar="cambiarEstado"
          @cancelar="ordenACancelar = $event"
          @asignar="asignarResponsable"
          :puede-marcar-vuelto="puedeMarcarVuelto"
          :marcando-vuelto="vueltoId === orden.id"
          @vuelto="entregarVuelto"
        />
      </div>
    </div>

    <CancelarOrdenModal v-if="ordenACancelar" :orden="ordenACancelar"
      @cerrar="ordenACancelar = null" @cancelada="quitarOrden" />
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useAuthStore } from '@/store/index'
import { ROLES_CANCELAR_COCINA, ROLES_MARCAR_LISTO, ROLES_MARCAR_VUELTO_ENTREGADO, puedeElegirResponsable, tieneRol } from '@/permisos.js'
import { mensajeErrorEstado, mensajeErrorResponsable } from '@/utils/ordenes.js'
import { textoVersion } from '@/utils/versionApp.js'
import CancelarOrdenModal from '@/components/CancelarOrdenModal.vue'
import KitchenTicket from '@/components/KitchenTicket.vue'
import api from '@/services/api'
import { getMenu, cargarMenu } from '@/data/menu.js'

const auth = useAuthStore()
const puedeCancelar = computed(() => tieneRol(auth.user, ROLES_CANCELAR_COCINA))
const puedeMarcarListo = computed(() => tieneRol(auth.user, ROLES_MARCAR_LISTO))
const ordenes = ref([])
const conectado = ref(true)
const horaActual = ref('')
// Reloj de las tarjetas: avanza cada segundo para que el tiempo de cada orden
// corra aunque sus datos no cambien.
const ahora = ref(Date.now())
let prevIds = new Set()
let pollTimer = null
let clockTimer = null

// Receta completa (fijos + elegibles) por producto_menu_id, para que el ticket
// muestre TODOS los componentes de la orden (no solo la guarnición elegida que
// ya viene en el nombre del item). Se carga una sola vez; la receta de cada
// producto no cambia mientras la pantalla de cocina está abierta.
// Sale de la misma carga de GET /api/productos-menu que el contenido de cada
// producto (data/menu.js), así cocina hace una sola petición.
const menuItems = getMenu()
const recetas = computed(() => {
  const map = {}
  for (const p of menuItems) map[p.id] = p.componentes || []
  return map
})

function playBell() {
  try {
    const ctx = new AudioContext()
    const osc = ctx.createOscillator()
    const gain = ctx.createGain()
    osc.connect(gain)
    gain.connect(ctx.destination)
    osc.frequency.value = 880
    gain.gain.setValueAtTime(0.5, ctx.currentTime)
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.7)
    osc.start()
    osc.stop(ctx.currentTime + 0.7)
  } catch {}
}

function actualizarHora() {
  ahora.value = Date.now()
  horaActual.value = new Date().toLocaleTimeString('es-GT', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

async function fetchOrdenes() {
  try {
    // Solo las de Cocina: sin filtro la API trae todas las órdenes de la
    // tienda desde el principio (~4 MB cada 2 s dejó al servidor sin memoria
    // el 2026-12-29). Se arma la URL a mano porque axios manda "estado[]=".
    const filtro = new URLSearchParams([['estado', 'pendiente'], ['estado', 'preparando']])
    const { data } = await api.get(`/api/ordenes/?${filtro}`)
    const activas = data.filter(o => ['pendiente', 'preparando'].includes(o.estado))
    // Ordenar: más antigua primero (FIFO)
    // Una orden que estuvo en espera (023) entra a la cola cuando se envía.
    const llegada = (o) => new Date(o.enviada_cocina_at || o.created_at)
    activas.sort((a, b) => llegada(a) - llegada(b))
    const currentIds = new Set(activas.map(o => o.id))
    if (prevIds.size > 0 && [...currentIds].some(id => !prevIds.has(id))) playBell()
    prevIds = currentIds
    ordenes.value = activas
    conectado.value = true
    cargarPersonalFaltante()
  } catch {
    conectado.value = false
  }
}

// Cancelar desde cocina: modal con motivo y contraseña personal
// (POST /api/ordenes/{id}/cancelar-cocina). Ya no pasa por PUT /status.
const ordenACancelar = ref(null)
function quitarOrden(orden) {
  ordenes.value = ordenes.value.filter(o => o.id !== orden.id)
  prevIds.delete(orden.id)
  ordenACancelar.value = null
}

// Personal activo por tienda, para el selector de responsable. Gerencia puede
// ver órdenes de varias tiendas: se pide el de cada tienda que aparezca.
const personalPorTienda = ref({})
const pidiendoPersonal = new Set()
async function cargarPersonal(puntoId) {
  if (puntoId == null || pidiendoPersonal.has(puntoId)) return
  pidiendoPersonal.add(puntoId)
  try {
    const { data } = await api.get('/api/config/personal-cocina', { params: { punto_id: puntoId } })
    personalPorTienda.value = { ...personalPorTienda.value, [puntoId]: data }
  } catch {
    // Sin la lista, el selector queda vacío; se reintenta en la próxima carga.
    pidiendoPersonal.delete(puntoId)
  }
}
function cargarPersonalFaltante() {
  for (const o of ordenes.value) {
    if (!(o.punto_id in personalPorTienda.value)) cargarPersonal(o.punto_id)
  }
}

// Elegir responsable: PUT /responsable-cocina y se actualiza la tarjeta con
// la respuesta, sin esperar a la próxima consulta.
const asignandoId = ref(null)
async function asignarResponsable(orden, personalId) {
  if (!personalId) return
  asignandoId.value = orden.id
  try {
    const { data } = await api.put(`/api/ordenes/${orden.id}/responsable-cocina`, { personal_id: personalId })
    const tarjeta = ordenes.value.find((o) => o.id === orden.id)
    if (tarjeta) Object.assign(tarjeta, {
      estado: data.estado,
      responsable_cocina: data.responsable_cocina,
      en_preparacion_at: data.en_preparacion_at,
    })
  } catch (e) {
    alert(mensajeErrorResponsable(e))
  } finally {
    asignandoId.value = null
  }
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
    quitarOrden(orden)
  } catch (e) {
    alert(mensajeErrorEstado(e))
  }
}

onMounted(() => {
  actualizarHora()
  clockTimer = setInterval(actualizarHora, 1000)
  cargarMenu({ forzar: true })
  fetchOrdenes()
  pollTimer = setInterval(fetchOrdenes, 2000)
})
onUnmounted(() => {
  clearInterval(pollTimer)
  clearInterval(clockTimer)
})
</script>
