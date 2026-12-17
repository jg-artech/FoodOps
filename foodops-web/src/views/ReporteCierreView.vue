<template>
  <div class="max-w-3xl mx-auto px-4 py-6 space-y-4">
    <div class="flex items-center justify-between">
      <h1 class="text-2xl font-bold text-gray-800">Reporte de cierre</h1>
      <div class="flex items-center gap-4">
        <button v-if="rep" type="button" @click="exportar" :disabled="exportando"
          class="text-sm border border-green-600 text-green-700 font-semibold px-3 py-1.5 rounded-lg hover:bg-green-50 disabled:opacity-40">
          {{ exportando ? 'Generando...' : '⬇ Excel' }}
        </button>
        <RouterLink to="/caja/cierres" class="text-sm text-gray-500 hover:text-gray-700">← Historial</RouterLink>
      </div>
    </div>
    <p v-if="errorExcel" class="text-sm text-red-600 text-right">{{ errorExcel }}</p>

    <div v-if="loading" class="text-center py-12 text-gray-400">Cargando...</div>
    <div v-else-if="error" class="bg-red-50 border border-red-200 rounded-2xl p-4 text-sm text-red-700">{{ error }}</div>

    <template v-else-if="rep">
      <!-- Encabezado -->
      <section class="bg-white rounded-2xl border border-gray-200 p-5 text-sm">
        <p class="text-lg font-bold text-gray-800">{{ rep.caja.punto_nombre }} · Caja del {{ fecha(rep.caja.fecha) }}</p>
        <p class="text-gray-500">Abierta por {{ rep.caja.abierta_por_nombre || '—' }} el {{ fechaHora(rep.caja.created_at) }}</p>
        <p class="text-gray-500">Cerrada por {{ rep.caja.cerrada_por_nombre || '—' }} el {{ fechaHora(rep.caja.cerrada_at) }}</p>
        <p v-if="rep.caja.observacion_cierre" class="mt-2 text-gray-700"><span class="font-semibold">Observación:</span> {{ rep.caja.observacion_cierre }}</p>
        <p v-if="rep.reconstruido" class="mt-3 text-xs bg-amber-50 border border-amber-200 text-amber-800 rounded-lg p-2">
          Esta caja se cerró antes de guardar el detalle del cierre: el desglose se reconstruyó con los datos actuales y no tiene arqueo.
        </p>
      </section>

      <!-- Resultado -->
      <section class="rounded-2xl p-5 text-white" :class="cuadra ? 'bg-green-600' : 'bg-red-500'">
        <p class="text-sm opacity-80">{{ rotuloDescuadre }}</p>
        <p class="text-3xl font-black">{{ formatQ(rep.caja.descuadre ?? 0) }}</p>
        <div class="flex gap-6 text-sm mt-2 opacity-90">
          <span>Esperado: <strong>{{ formatQ(rep.caja.efectivo_esperado ?? 0) }}</strong></span>
          <span>Contado: <strong>{{ formatQ(rep.caja.efectivo_contado ?? 0) }}</strong></span>
        </div>
      </section>

      <!-- Revisión de gerencia -->
      <section class="rounded-2xl border p-5 text-sm"
        :class="rep.caja.revisada_at ? 'bg-green-50 border-green-200' : 'bg-amber-50 border-amber-200'">
        <p class="font-bold text-gray-800">
          {{ rep.caja.revisada_at ? '✓ Revisado por gerencia' : 'Pendiente de revisión de gerencia' }}
        </p>
        <p v-if="rep.caja.revisada_at" class="text-gray-600">
          {{ rep.caja.revisada_por_nombre || '—' }} · {{ fechaHora(rep.caja.revisada_at) }}
        </p>
        <p v-if="rep.caja.observacion_gerente && !editandoRevision" class="mt-1 text-gray-700">
          <span class="font-semibold">Observación:</span> {{ rep.caja.observacion_gerente }}
        </p>
        <template v-if="puedeRevisar">
          <div v-if="editandoRevision || !rep.caja.revisada_at" class="mt-3 space-y-2">
            <textarea v-model="observacionGerente" maxlength="1000" rows="2"
              placeholder="Observación (opcional): qué se revisó, acuerdos, faltantes descontados..."
              class="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-orange-400"></textarea>
            <div class="flex gap-2 justify-end">
              <button v-if="editandoRevision" type="button" @click="editandoRevision = false"
                class="border border-gray-300 text-gray-600 font-semibold px-4 py-2 rounded-lg bg-white">Cancelar</button>
              <button type="button" @click="guardarRevision" :disabled="guardandoRevision"
                class="bg-green-600 hover:bg-green-700 text-white font-semibold px-4 py-2 rounded-lg disabled:opacity-40">
                {{ guardandoRevision ? 'Guardando...' : (rep.caja.revisada_at ? 'Guardar revisión' : 'Marcar como revisado') }}
              </button>
            </div>
            <p v-if="errorRevision" class="text-red-600 text-xs text-right">{{ errorRevision }}</p>
          </div>
          <button v-else type="button" @click="editarRevision" class="mt-2 text-orange-600 hover:underline font-semibold">
            Editar observación
          </button>
        </template>
      </section>

      <div class="flex justify-end gap-4 text-sm">
        <button type="button" @click="todas(true)" class="text-orange-600 hover:underline font-semibold">Expandir todo</button>
        <button type="button" @click="todas(false)" class="text-gray-500 hover:underline font-semibold">Contraer todo</button>
      </div>

      <!-- Cuadre paso a paso -->
      <SeccionPlegable v-model:abierta="abiertas.cuadre" titulo="Cómo se calculó el efectivo esperado"
        :resumen="formatQ(rep.cuadre.efectivo_esperado)">
        <div v-for="f in filasCuadre" :key="f.texto" class="flex justify-between py-1"
          :class="f.total ? 'border-t mt-1 pt-2 font-bold' : ''">
          <span class="text-gray-600">{{ f.texto }}</span>
          <span class="tabular-nums" :class="f.signo === '-' ? 'text-red-600' : ''">
            {{ f.signo === '-' ? '-' : '' }}{{ formatQ(f.monto) }}
          </span>
        </div>
      </SeccionPlegable>

      <!-- Arqueo -->
      <SeccionPlegable v-model:abierta="abiertas.arqueo" titulo="Arqueo (billetes y monedas contados)"
        :resumen="rep.arqueo ? formatQ(rep.arqueo.total) : 'Sin arqueo'">
        <p v-if="!rep.arqueo" class="text-gray-400">Sin arqueo por denominación: se registró solo el total contado.</p>
        <table v-else class="w-full">
          <thead class="text-xs text-gray-400 uppercase"><tr>
            <th class="text-left py-1">Denominación</th><th class="text-right">Cantidad</th><th class="text-right">Subtotal</th>
          </tr></thead>
          <tbody>
            <tr v-for="l in rep.arqueo.lineas" :key="l.tipo + l.denominacion" class="border-t">
              <td class="py-1">{{ l.tipo === 'billete' ? 'Billete' : 'Moneda' }} de {{ formatQ(l.denominacion) }}</td>
              <td class="text-right tabular-nums">{{ l.cantidad }}</td>
              <td class="text-right tabular-nums">{{ formatQ(l.subtotal) }}</td>
            </tr>
            <tr class="border-t font-bold">
              <td class="py-1" colspan="2">Total</td>
              <td class="text-right tabular-nums">{{ formatQ(rep.arqueo.total) }}</td>
            </tr>
          </tbody>
        </table>
      </SeccionPlegable>

      <!-- Ventas que forman el efectivo -->
      <SeccionPlegable v-model:abierta="abiertas.ventas" titulo="Ventas en efectivo de la caja"
        :subtitulo="`${rep.cuadre.entregas.length} entrega(s) confirmada(s), ${totalOrdenesEntregas} orden(es)`"
        :resumen="formatQ(rep.cuadre.recibido_entregas)">
        <p v-if="!rep.cuadre.entregas.length" class="text-gray-400">No hubo entregas confirmadas.</p>
        <div v-else class="flex justify-end gap-4 text-xs mb-1">
          <button type="button" @click="todasEntregas(true)" class="text-orange-600 hover:underline">Ver todas las órdenes</button>
          <button type="button" @click="todasEntregas(false)" class="text-gray-500 hover:underline">Ocultar órdenes</button>
        </div>
        <div v-for="e in rep.cuadre.entregas" :key="e.entrega_id" class="border-t py-2">
          <button type="button" @click="entregasAbiertas[e.entrega_id] = !entregasAbiertas[e.entrega_id]"
            class="w-full flex justify-between text-left" :aria-expanded="!!entregasAbiertas[e.entrega_id]">
            <span class="font-semibold">
              <span class="text-gray-400 inline-block w-4" :class="entregasAbiertas[e.entrega_id] ? 'rotate-90' : ''">▶</span>
              {{ e.vendedor || 'Vendedor' }} → {{ e.cajero || 'Cajero' }} · {{ hora(e.confirmado_at) }}
              <span class="text-xs font-normal text-gray-400">· {{ e.ordenes.length }} orden(es)</span>
            </span>
            <span class="tabular-nums font-semibold">{{ formatQ(e.recibido) }}</span>
          </button>
          <!-- Entregas registradas antes de la entrega por lote (019): no tienen
               órdenes y no entran al cuadre. -->
          <p v-if="!e.ordenes.length" class="text-xs text-gray-400 mt-1 ml-4">
            Declarado {{ formatQ(e.monto_declarado) }}, sin órdenes: entrega anterior a la entrega por lote, no entra al cuadre.
          </p>
          <table v-else-if="entregasAbiertas[e.entrega_id]" class="w-full text-xs mt-1">
            <tbody>
              <tr v-for="o in e.ordenes" :key="o.orden_id" :class="o.cancelada ? 'line-through text-gray-400' : 'text-gray-600'">
                <td class="py-0.5">{{ o.numero_orden }} · {{ o.cliente_nombre || 'Sin nombre' }}</td>
                <td class="text-right tabular-nums">Total {{ formatQ(o.total) }}</td>
                <td class="text-right tabular-nums">Recibido {{ formatQ(o.recibido) }}</td>
                <td class="text-right tabular-nums">Vuelto {{ formatQ(o.vuelto_entregado) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </SeccionPlegable>

      <!-- Gastos -->
      <SeccionPlegable v-model:abierta="abiertas.gastos" titulo="Gastos"
        :subtitulo="`${rep.cuadre.gastos.length} gasto(s)`" :resumen="formatQ(rep.cuadre.total_gastos)">
        <p v-if="!rep.cuadre.gastos.length" class="text-gray-400">Sin gastos.</p>
        <table v-else class="w-full">
          <tbody>
            <tr v-for="g in rep.cuadre.gastos" :key="g.gasto_id" class="border-t">
              <td class="py-1">
                <p class="text-gray-800">{{ g.descripcion }}</p>
                <p class="text-xs text-gray-400">{{ g.categoria }} · {{ g.registrado_por || '—' }} · {{ fechaHora(g.created_at) }}</p>
              </td>
              <td class="text-right tabular-nums align-top">{{ formatQ(g.monto) }}</td>
            </tr>
          </tbody>
        </table>
      </SeccionPlegable>

      <!-- Fondos de repartidor -->
      <SeccionPlegable v-if="fondos.length" v-model:abierta="abiertas.fondos" titulo="Fondos de repartidor"
        :subtitulo="`${fondos.length} fondo(s)`">
        <div v-for="f in fondos" :key="f.fondo_id" class="flex justify-between border-t py-1">
          <span>{{ f.repartidor || 'Repartidor' }} · {{ f.monto_liquidado === null ? 'sin liquidar' : 'liquidado ' + formatQ(f.monto_liquidado) }}</span>
          <span class="tabular-nums">{{ formatQ(f.monto_entregado) }}</span>
        </div>
      </SeccionPlegable>

      <!-- Ventas por producto del menú -->
      <SeccionPlegable v-model:abierta="abiertas.productos" titulo="Ventas por producto del menú"
        :subtitulo="`${porProducto.unidades} unidad(es) · ${periodoVentas}`"
        :resumen="formatQ(porProducto.total)">
        <p v-if="!porProducto.categorias.length" class="text-gray-400">No hubo ventas.</p>
        <div v-for="c in porProducto.categorias" :key="c.clave" class="mb-3">
          <div class="flex justify-between font-semibold text-gray-800 border-b pb-1">
            <span>{{ c.emoji ? c.emoji + ' ' : '' }}{{ c.nombre }} <span class="text-xs font-normal text-gray-400">· {{ c.unidades }} unidad(es)</span></span>
            <span class="tabular-nums">{{ formatQ(c.total) }}</span>
          </div>
          <table class="w-full">
            <thead class="text-xs text-gray-400 uppercase"><tr>
              <th class="text-left py-1 font-normal">Producto</th><th class="text-right font-normal">Cantidad</th>
              <th class="text-right font-normal">Precio pagado</th><th class="text-right font-normal">Monto total</th>
            </tr></thead>
            <tbody>
              <tr v-for="p in c.productos" :key="p.producto + p.precio" class="border-t border-gray-100">
                <td class="py-1">{{ p.producto }}</td>
                <td class="text-right tabular-nums">{{ p.cantidad }}</td>
                <td class="text-right tabular-nums">{{ formatQ(p.precio) }}</td>
                <td class="text-right tabular-nums">{{ formatQ(p.total) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="porProducto.cargos_entrega" class="flex justify-between border-t py-1 text-gray-600">
          <span>Cargos de entrega · {{ porProducto.cargos_entrega.cantidad }}</span>
          <span class="tabular-nums">{{ formatQ(porProducto.cargos_entrega.total) }}</span>
        </div>
        <div v-if="porProducto.categorias.length" class="flex justify-between border-t-2 pt-2 mt-1 font-bold">
          <span>Total vendido · {{ porProducto.unidades }} unidad(es)</span>
          <span class="tabular-nums">{{ formatQ(porProducto.total) }}</span>
        </div>
      </SeccionPlegable>

      <!-- Ventas por método de pago -->
      <SeccionPlegable v-model:abierta="abiertas.ventasDia" titulo="Ventas por método de pago"
        :subtitulo="`Órdenes no canceladas · ${periodoVentas}. Solo el efectivo entra al cuadre.`"
        :resumen="formatQ(rep.ventas.total)">
        <div v-for="m in rep.ventas.por_metodo" :key="m.metodo" class="flex justify-between border-t py-1">
          <span class="capitalize">{{ m.metodo }} · {{ m.ordenes }} orden(es)</span>
          <span class="tabular-nums">{{ formatQ(m.total) }}</span>
        </div>
        <details v-if="rep.ventas.otros_metodos.length" class="mt-2">
          <summary class="cursor-pointer text-xs text-gray-500">Ver órdenes con tarjeta o transferencia</summary>
          <div v-for="o in rep.ventas.otros_metodos" :key="o.orden_id" class="flex justify-between text-xs text-gray-600 py-0.5">
            <span>{{ o.numero_orden }} · {{ o.cliente_nombre || 'Sin nombre' }} · {{ o.metodo }}</span>
            <span class="tabular-nums">{{ formatQ(o.total) }}</span>
          </div>
        </details>
      </SeccionPlegable>

      <!-- Inventario -->
      <SeccionPlegable v-model:abierta="abiertas.inventario" titulo="Inventario contado"
        :subtitulo="`Apertura: ${descripcionInventario(rep.inventario.apertura)} · Cierre: ${descripcionInventario(rep.inventario.cierre)}`"
        :resumen="`${rep.inventario.items.length} item(s)`">
        <p v-if="!rep.inventario.items.length" class="text-gray-400">No hay conteos registrados en esta caja.</p>
        <template v-else>
          <div class="overflow-x-auto">
            <table class="w-full">
              <thead class="text-xs text-gray-400 uppercase"><tr>
                <th class="text-left py-1">Item</th><th class="text-right">Apertura</th><th class="text-right">Ingreso</th>
                <th class="text-right">Salida</th><th class="text-right">Consumo</th><th class="text-right">Desperdicio</th>
                <th class="text-right">Inv. teórico</th><th class="text-right">Cierre</th>
                <th class="text-right">Diferencia</th>
              </tr></thead>
              <tbody>
                <tr v-for="i in rep.inventario.items" :key="i.item_id" class="border-t">
                  <td class="py-1">{{ i.nombre }} <span class="text-xs text-gray-400">({{ i.unidad }})</span></td>
                  <td class="text-right tabular-nums">{{ i.apertura ?? '—' }}</td>
                  <td class="text-right tabular-nums">{{ i.ingreso ?? 0 }}</td>
                  <td class="text-right tabular-nums">{{ i.salida ?? 0 }}</td>
                  <td class="text-right tabular-nums">{{ i.consumo ?? 0 }}</td>
                  <td class="text-right tabular-nums">{{ i.desperdicio ?? 0 }}</td>
                  <td class="text-right tabular-nums font-semibold">{{ i.inv_teorico ?? '—' }}</td>
                  <td class="text-right tabular-nums">{{ i.cierre ?? '—' }}</td>
                  <td class="text-right tabular-nums" :class="claseDiferencia(i.diferencia)">{{ i.diferencia ?? '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="text-xs text-gray-400 mt-2">
            Inv. teórico = apertura + ingreso − salida (enviado a otras tiendas) − consumo (receta de las ventas,
            sin canceladas) − desperdicio.
            Diferencia = teórico − cierre: positiva, falta; negativa, sobra.
          </p>
        </template>
      </SeccionPlegable>

      <!-- Cancelaciones -->
      <SeccionPlegable v-model:abierta="abiertas.cancelaciones" titulo="Órdenes canceladas durante la caja"
        :resumen="`${rep.cancelaciones.length}`">
        <p v-if="!rep.cancelaciones.length" class="text-gray-400">Ninguna.</p>
        <div v-for="c in rep.cancelaciones" :key="(c.orden_id || '') + c.created_at" class="border-t py-1">
          <p class="text-gray-800">{{ c.numero_orden || 'Orden' }} · {{ c.motivo || 'sin motivo' }}</p>
          <p class="text-xs text-gray-400">Desde {{ c.origen }} · {{ c.cancelada_por || '—' }} · {{ fechaHora(c.created_at) }}</p>
        </div>
      </SeccionPlegable>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import api from '@/services/api'
import { formatQ } from '@/utils/moneda.js'
import { hora } from '@/utils/entregasEfectivo.js'
import { descargarArchivo } from '@/utils/descargas.js'
import { useAuthStore } from '@/store/index'
import { ROLES_GERENCIA, tieneRol } from '@/permisos.js'
import SeccionPlegable from '@/components/SeccionPlegable.vue'

const UMBRAL = 10

const route = useRoute()
const rep = ref(null)
const loading = ref(true)
const error = ref('')
const auth = useAuthStore()

// Revisión de gerencia (migración 021): solo gerente general y admin.
const puedeRevisar = computed(() => tieneRol(auth.user, ROLES_GERENCIA))
const editandoRevision = ref(false)
const observacionGerente = ref('')
const guardandoRevision = ref(false)
const errorRevision = ref('')
function editarRevision() {
  observacionGerente.value = rep.value.caja.observacion_gerente || ''
  errorRevision.value = ''
  editandoRevision.value = true
}
async function guardarRevision() {
  errorRevision.value = ''
  guardandoRevision.value = true
  try {
    const { data } = await api.put(`/api/caja/cierres/${route.params.id}/revision`, {
      observacion: observacionGerente.value.trim() || null,
    })
    rep.value.caja = { ...rep.value.caja, ...data }
    editandoRevision.value = false
    observacionGerente.value = ''
  } catch (e) {
    const d = e.response?.data?.detail
    errorRevision.value = Array.isArray(d) ? d.map((x) => x.msg).join('. ') : (d || 'No se pudo guardar la revisión')
  } finally {
    guardandoRevision.value = false
  }
}

const exportando = ref(false)
const errorExcel = ref('')
async function exportar() {
  errorExcel.value = ''
  exportando.value = true
  try {
    await descargarArchivo(`/api/caja/cierres/${route.params.id}/reporte/excel`, {},
      `cierre_${rep.value.caja.fecha}_${route.params.id}.xlsx`)
  } catch (e) {
    errorExcel.value = e.message
  } finally {
    exportando.value = false
  }
}

// Secciones expandidas: al abrir, solo el cuadre y el arqueo. Las ventas
// pueden ser muchas: cada entrega se expande aparte.
const abiertas = reactive({
  cuadre: true, arqueo: true, ventas: false, gastos: false, fondos: false,
  productos: false, ventasDia: false, inventario: false, cancelaciones: false,
})
const entregasAbiertas = reactive({})
function todasEntregas(valor) {
  for (const e of rep.value?.cuadre.entregas || []) entregasAbiertas[e.entrega_id] = valor
}
function todas(valor) {
  for (const k of Object.keys(abiertas)) abiertas[k] = valor
  todasEntregas(valor)
}
const totalOrdenesEntregas = computed(() =>
  (rep.value?.cuadre.entregas || []).reduce((n, e) => n + e.ordenes.length, 0))

const cuadra = computed(() => Math.abs(Number(rep.value?.caja.descuadre ?? 0)) <= UMBRAL)
const rotuloDescuadre = computed(() => {
  const d = Number(rep.value?.caja.descuadre ?? 0)
  if (Math.abs(d) < 0.005) return 'Cuadra'
  return d < 0 ? 'Faltante' : 'Sobrante'
})

const filasCuadre = computed(() => {
  const c = rep.value.cuadre
  const filas = [
    { texto: 'Fondo inicial', monto: c.fondo_inicial },
    { texto: 'Recibido en entregas de efectivo confirmadas', monto: c.recibido_entregas },
    { texto: 'Vuelto entregado a clientes', monto: c.vuelto_entregado, signo: '-' },
  ]
  if (c.cobro_por_orden_sin_entrega) {
    filas.push({ texto: 'Cobrado por orden (antes de la entrega por lote)', monto: c.cobro_por_orden_sin_entrega })
  }
  filas.push({ texto: 'Gastos', monto: c.total_gastos, signo: '-' })
  if (c.total_fondos_pendientes) filas.push({ texto: 'Fondos de repartidor sin liquidar', monto: c.total_fondos_pendientes, signo: '-' })
  if (c.total_fondos_liquidados) filas.push({ texto: 'Fondos de repartidor liquidados', monto: c.total_fondos_liquidados })
  filas.push({ texto: 'Efectivo esperado', monto: c.efectivo_esperado, total: true })
  return filas
})

const porProducto = computed(() => rep.value.ventas.por_producto)
const periodoVentas = computed(() => `del ${fechaHora(rep.value.ventas.desde)} al ${fechaHora(rep.value.ventas.hasta)}`)
const fondos = computed(() => [...(rep.value?.cuadre.fondos_pendientes || []), ...(rep.value?.cuadre.fondos_liquidados || [])])
// Positiva: falta producto; negativa: sobra.
function claseDiferencia(d) {
  if (!d) return ''
  return d > 0 ? 'text-red-600 font-semibold' : 'text-amber-600 font-semibold'
}

function aFecha(iso) {
  if (!iso) return null
  const d = new Date(String(iso).replace(' ', 'T') + (/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? '' : 'Z'))
  return Number.isNaN(d.getTime()) ? null : d
}
function fechaHora(iso) {
  const d = aFecha(iso)
  return d ? d.toLocaleString('es-GT', { dateStyle: 'short', timeStyle: 'short' }) : '—'
}
function fecha(iso) {
  // Fecha de la caja (YYYY-MM-DD, sin hora): se muestra tal cual, sin zona horaria.
  const [a, m, d] = String(iso || '').split('-')
  return a && m && d ? `${d}/${m}/${a}` : iso
}
function descripcionInventario(inv) {
  if (!inv) return 'no registrado'
  return `${inv.completado ? 'completo' : 'incompleto'}, ${inv.registrado_por || '—'}`
}

onMounted(async () => {
  try {
    const { data } = await api.get(`/api/caja/cierres/${route.params.id}/reporte`)
    rep.value = data
  } catch (e) {
    const s = e.response?.status
    error.value = s === 403 ? 'No tienes acceso al cierre de esta tienda.'
      : s === 404 ? 'No se encontró esa caja.'
        : (e.response?.data?.detail || 'No se pudo cargar el reporte.')
  } finally {
    loading.value = false
  }
})
</script>
