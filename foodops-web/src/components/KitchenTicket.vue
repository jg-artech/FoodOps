<template>
  <div class="rounded-2xl border-2 flex flex-col" :class="ticketBg">
    <!-- Header -->
    <div class="flex items-start justify-between p-4 pb-2">
      <div class="min-w-0">
        <p class="font-bold text-xl">{{ orden.numero_orden }}</p>
        <p v-if="orden.cliente_nombre" class="font-semibold text-base truncate" :title="orden.cliente_nombre">
          {{ orden.cliente_nombre }}
        </p>
        <p class="text-sm opacity-75">{{ horaFormato }} · hace {{ minutos }} min</p>
        <!-- Domicilio visible de inmediato (pedido de Centro, 2026-12-14) -->
        <p v-if="orden.es_domicilio"
          class="mt-1 inline-block rounded-full bg-sky-400 text-sky-950 px-3 py-0.5 text-sm font-black tracking-wide">
          🏠 DOMICILIO
        </p>
      </div>
      <span class="text-sm font-bold px-3 py-1 rounded-full bg-black/20 shrink-0">
        {{ minutos }}m
      </span>
    </div>

    <!-- Responsable de preparar la orden -->
    <div class="px-4 pb-2">
      <div class="flex items-center justify-between mb-1">
        <label class="text-xs font-bold uppercase tracking-wider opacity-60" :for="`resp-${orden.id}`">
          Responsable
        </label>
        <span class="text-xs font-bold px-2 py-0.5 rounded-full"
          :class="orden.estado === 'preparando' ? 'bg-blue-300 text-blue-950' : 'bg-white/20'">
          {{ etiquetaEstado(orden.estado) }}
        </span>
      </div>
      <!-- Lista propia en vez de <select> (pedido de Centro, 2026-12-13): letra
           grande y filas separadas para no tocar a otra persona por error. El
           <select> nativo no deja separar las opciones. Hasta ~10 personas:
           la lista abierta tiene alto máximo y se desplaza. -->
      <div v-if="puedeElegirResponsable">
        <p v-if="!personal.length" class="text-base font-semibold text-yellow-300">
          Sin personal activo en esta tienda
        </p>
        <template v-else>
          <button type="button" :id="`resp-${orden.id}`" :disabled="asignando"
            :aria-expanded="abierta" :aria-controls="`lista-resp-${orden.id}`"
            @click="abierta = !abierta"
            class="w-full flex items-center justify-between gap-2 rounded-xl px-4 py-3 text-lg font-bold bg-white text-gray-900 border-2 focus:outline-none focus:ring-2 focus:ring-orange-400 disabled:opacity-60"
            :class="abierta ? 'border-orange-400' : 'border-transparent'">
            <span class="truncate">{{ orden.responsable_cocina?.nombre || 'Elige quién la prepara' }}</span>
            <span aria-hidden="true" class="shrink-0 text-base">{{ abierta ? '▲' : '▼' }}</span>
          </button>
          <ul v-if="abierta" :id="`lista-resp-${orden.id}`" role="listbox"
            :aria-label="`Quién prepara la orden ${orden.numero_orden}`"
            class="mt-2 max-h-80 overflow-y-auto rounded-xl bg-white p-2 space-y-2">
            <li v-for="p in personal" :key="p.id">
              <button type="button" role="option" :aria-selected="p.id === orden.responsable_cocina?.id"
                :disabled="asignando" @click="elegir(p)"
                class="w-full text-left px-4 py-3 rounded-lg text-xl font-bold border-2 transition disabled:opacity-60"
                :class="p.id === orden.responsable_cocina?.id
                  ? 'bg-orange-500 border-orange-500 text-white'
                  : 'bg-gray-100 border-gray-200 text-gray-900 hover:bg-orange-100 hover:border-orange-300'">
                {{ p.nombre }}
              </button>
            </li>
          </ul>
        </template>
      </div>
      <!-- Sin permiso para elegir (o el cocinero con responsable ya asignado:
           solo resp. de tienda y gerencia reasignan, regla del 2026-11-26). -->
      <p v-else :id="`resp-${orden.id}`" class="text-xl font-black leading-tight break-words">
        {{ orden.responsable_cocina?.nombre || 'Sin asignar' }}
      </p>
    </div>

    <!-- Items con detalle de componentes, estilo comanda impresa: cada línea con su cantidad -->
    <div class="px-4 py-2 flex-1">
      <p class="text-xs font-bold uppercase tracking-wider opacity-60 mb-2">Productos</p>
      <ul class="space-y-3">
        <li v-for="(item, idx) in itemsCocina" :key="idx">
          <div class="flex gap-2 items-baseline">
            <span class="font-black text-lg leading-tight shrink-0">{{ item.cantidad }}×</span>
            <span class="font-semibold text-base leading-snug">{{ desglosar(item.producto).base }}</span>
            <!-- Precio de lista (productos_menu.precio), solo combos y costillas. No sale en el ticket de papel. -->
            <span v-if="precioLista(item) != null" class="ml-auto font-bold tabular-nums shrink-0">
              {{ formatQ(precioLista(item)) }}
            </span>
          </div>
          <ul v-if="componentesDe(item).length" class="ml-6 mt-1 space-y-0.5">
            <li v-for="(comp, i) in componentesDe(item)" :key="i"
              class="flex gap-2 items-baseline text-sm leading-snug">
              <span class="font-bold opacity-80 tabular-nums shrink-0 w-5 text-right">{{ comp.cantidad }}</span>
              <span :class="comp.elegible ? 'font-medium' : 'opacity-70'">{{ comp.nombre }}</span>
            </li>
          </ul>
          <p v-else-if="getContenido(item)"
            class="text-xs opacity-70 ml-6 mt-0.5 leading-relaxed border-l-2 border-white/20 pl-2">
            {{ getContenido(item) }}
          </p>
          <p v-if="item.especiales" class="ml-6 mt-1 text-xs font-semibold text-yellow-300">
            🧂 {{ item.especiales }}
          </p>
        </li>
      </ul>
    </div>

    <!-- Domicilio: resaltado, con teléfono y dirección legibles -->
    <div v-if="orden.es_domicilio" class="mx-3 mt-2 mb-1 rounded-xl bg-sky-400 text-sky-950 p-3">
      <p class="font-black text-lg uppercase tracking-wide">🏠 Domicilio</p>
      <p v-if="orden.cliente_telefono" class="text-base font-semibold mt-1">📱 {{ orden.cliente_telefono }}</p>
      <p v-if="orden.cliente_direccion" class="text-base font-semibold break-words">📍 {{ orden.cliente_direccion }}</p>
      <!-- Domicilio en efectivo sin cobrar: lo que el piloto cobra al dejarla. -->
      <p v-if="cobraAlEntregar(orden) && orden.estado_cobro !== 'cobrada' && orden.total != null" class="text-base font-black mt-1">
        💵 Cobrar {{ formatQ(orden.total) }} en efectivo
      </p>
    </div>

    <!-- Tipo (para llevar) + quién tomó la orden -->
    <div class="px-4 py-2 border-t border-white/20 text-sm">
      <!-- El nombre del cliente va arriba, bajo el número de orden -->
      <p v-if="!orden.es_domicilio">🥡 Para llevar</p>
      <p v-if="orden.tomada_por_nombre" class="opacity-70 text-xs mt-0.5">🧑‍💼 Tomó la orden: <strong class="opacity-100">{{ orden.tomada_por_nombre }}</strong></p>
    </div>

    <!-- ⚠️ Requerimientos especiales — DESTACADOS -->
    <div v-if="orden.notas_especiales"
      class="mx-3 mb-3 bg-yellow-300 text-yellow-900 rounded-xl p-3">
      <p class="font-black text-sm uppercase tracking-wide mb-1">⚠️ ESPECIALES</p>
      <p class="text-sm font-semibold leading-snug">{{ orden.notas_especiales }}</p>
    </div>

    <!-- Vuelto del cliente (migración 019): lo prepara el cajero al confirmar
         la entrega; quien entrega el paquete lo marca entregado. -->
    <div v-if="vuelto" class="mx-3 mb-3 rounded-xl p-3 bg-white/90 text-gray-900 flex items-center gap-3">
      <div class="flex-1 min-w-0">
        <p class="text-xs font-bold uppercase tracking-wider opacity-60">Vuelto</p>
        <p class="font-black text-2xl tabular-nums">{{ formatQ(montoVuelto(orden)) }}</p>
        <span class="text-xs font-bold px-2 py-0.5 rounded-full" :class="vuelto.clase">{{ vuelto.texto }}</span>
      </div>
      <button v-if="puedeMarcarVuelto && puedeEntregarVuelto(orden)" @click="$emit('vuelto', orden)"
        :disabled="marcandoVuelto"
        class="bg-blue-600 hover:bg-blue-500 text-white font-bold px-3 py-3 rounded-xl text-sm disabled:opacity-50">
        Vuelto entregado
      </button>
    </div>

    <!-- Acciones -->
    <div class="flex gap-2 p-3 pt-0">
      <!-- Sin responsable o sin cobro no se marca listo (el backend responde 409) -->
      <button v-if="puedeMarcarListo" @click="$emit('cambiar', orden, 'listo')" :disabled="!listoHabilitado"
        :class="esperandoCobro ? 'text-base leading-tight' : 'text-lg'"
        class="flex-1 bg-green-400 hover:bg-green-300 text-green-900 font-black py-3 rounded-xl transition disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-green-400">
        {{ textoListo }}
      </button>
      <!-- Solo roles que cancelan desde cocina, y nunca en una orden cobrada
           (el backend igual responde 403 / 409). -->
      <button v-if="puedeCancelar && orden.estado_cobro !== 'cobrada'" @click="$emit('cancelar', orden)"
        title="Cancelar orden" aria-label="Cancelar orden"
        class="bg-red-500 hover:bg-red-400 text-white font-black px-4 py-3 rounded-xl transition">
        ✕
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { getMenu, contenidoDeItem } from '@/data/menu.js'
import { itemsSinCargo } from '@/utils/cargoEntrega.js'
import { TEXTO_ASIGNA_RESPONSABLE, TEXTO_ESPERANDO_COBRO, etiquetaEstado } from '@/utils/ordenes.js'
import { cobraAlEntregar, faltaCobro, faltaResponsable } from '@/permisos.js'
import { formatQ } from '@/utils/moneda.js'
import { estadoVuelto, montoVuelto, puedeEntregarVuelto } from '@/utils/entregasEfectivo.js'
import { minutosDesde, parseUtc } from '@/utils/tiempoCocina.js'

const props = defineProps({
  orden: { type: Object, required: true },
  // Hora actual en ms, de un reloj reactivo de KitchenView (cada segundo):
  // sin ella el tiempo transcurrido no avanza (se quedaba en 0).
  ahora: { type: Number, required: true },
  // producto_menu_id -> componentes[] (item_id, nombre, elegible, ...), tal como
  // lo devuelve GET /api/productos-menu. Trae la receta completa, no solo lo que
  // el cliente eligió (que ya viene embebido en item.producto).
  recetas: { type: Object, default: () => ({}) },
  // ¿El usuario en sesión puede cancelar desde cocina? (ROLES_CANCELAR_COCINA)
  puedeCancelar: { type: Boolean, default: false },
  // Solo ROLES_MARCAR_LISTO (cocina y superiores; ni vendedor ni repartidor).
  puedeMarcarListo: { type: Boolean, default: false },
  // Personal activo de la tienda de la orden (GET /api/config/personal-cocina).
  personal: { type: Array, default: () => [] },
  // permisos.js puedeElegirResponsable: el cocinero solo si no hay responsable.
  puedeElegirResponsable: { type: Boolean, default: false },
  asignando: { type: Boolean, default: false },
  // ROLES_MARCAR_VUELTO_ENTREGADO: quien entrega el paquete.
  puedeMarcarVuelto: { type: Boolean, default: false },
  marcandoVuelto: { type: Boolean, default: false },
})
const emit = defineEmits(['cambiar', 'cancelar', 'asignar', 'vuelto'])

const vuelto = computed(() => estadoVuelto(props.orden))

// Lista de responsable: se abre con el botón; elegir guarda y la cierra.
const abierta = ref(false)
function elegir(persona) {
  if (persona.id !== props.orden.responsable_cocina?.id) emit('asignar', props.orden, persona.id)
  abierta.value = false
}
// Si otro cambia el responsable mientras está abierta, se cierra.
watch(() => props.orden.responsable_cocina?.id, () => { abierta.value = false })

// Botón LISTO: primero el responsable (sin él la orden ni empezó), luego el
// cobro: en preparando sin cobro se avisa que se espera la entrega de efectivo.
const esperandoCobro = computed(() => !faltaResponsable(props.orden) && faltaCobro(props.orden))
const listoHabilitado = computed(() => !faltaResponsable(props.orden) && !faltaCobro(props.orden))
const textoListo = computed(() => {
  if (faltaResponsable(props.orden)) return TEXTO_ASIGNA_RESPONSABLE
  if (esperandoCobro.value) return TEXTO_ESPERANDO_COBRO
  return '✓ LISTO'
})

// El cargo de entrega no es algo que cocina prepare: no se muestra.
const itemsCocina = computed(() => itemsSinCargo(props.orden.items))

// Menú de GET /api/productos-menu (arreglo reactivo; se carga si nadie lo cargó).
const menuItems = getMenu()

// Contenido del producto desde la API: por producto_menu_id si el item lo
// trae, si no por nombre. Sin contenido, no se muestra la línea.
function getContenido(item) {
  return contenidoDeItem(item)
}

// Categorías cuyo producto principal muestra precio en Cocina (combos desde
// 2026-12-09; costillas agregada el mismo día a pedido de Jorge).
const CATEGORIAS_CON_PRECIO = ['combos', 'costillas']

// Precio de lista del producto principal (productos_menu.precio de la receta
// cargada, nunca precio_unitario de la orden), solo para CATEGORIAS_CON_PRECIO.
// Sin producto o sin precio devuelve null y la tarjeta no muestra nada.
function precioLista(item) {
  let producto = null
  if (item.producto_menu_id != null) {
    producto = menuItems.find((m) => m.id === item.producto_menu_id) || null
  }
  if (!producto) {
    // Respaldo por nombre: orden_items no guarda producto_menu_id. Se exige
    // igualdad exacta con el nombre base (no prefijo) para no mostrar el
    // precio de otro producto con nombre parecido.
    const base = desglosar(item.producto || '').base
    producto = menuItems.find((m) => m.nombre === base) || null
  }
  if (!producto || !CATEGORIAS_CON_PRECIO.includes(producto.categoria)) return null
  const precio = Number(producto.precio)
  return producto.precio != null && producto.precio !== '' && Number.isFinite(precio) ? precio : null
}

// Componentes FIJOS (elegible=false) de la receta real del producto — el pollo,
// las salsas, el jalapeño, la Pepsi, etc. que nunca aparecen en item.producto
// porque no son una elección del cliente, pero cocina/empaque igual necesita
// verlos para preparar la orden completa. Devuelve {nombre, cantidad} con la
// cantidad POR UNIDAD del producto (aún sin multiplicar por lo pedido en la línea).
const cacheFijos = new Map()
function fijosDe(nombreCompleto) {
  const base = desglosar(nombreCompleto).base
  if (cacheFijos.has(base)) return cacheFijos.get(base)
  const menuItem = menuItems.find((m) => base === m.nombre)
  const receta = menuItem ? props.recetas[menuItem.id] : null
  if (!receta) return [] // recetas aún no cargó (o no existe) - no memorizar, reintentar en el próximo render
  const resultado = receta.filter((c) => !c.elegible).map((c) => ({ nombre: c.nombre, cantidad: c.cantidad }))
  cacheFijos.set(base, resultado)
  return resultado
}

// NewOrderView arma item.producto como "Nombre base (pieza, 2x Arroz con Verduras
// (porción), Ensalada Rusa (porción))". Lo separamos aquí para mostrar el nombre
// del producto y cada elección como una etiqueta aparte, en vez de un párrafo
// corrido. Los "(porción)"/"(unidad)" de cada item de inventario se recortan por
// ser ruido para cocina (ya se entiende que es una porción). El prefijo "Nx " que
// agrega NewOrderView cuando el cliente repite la misma elección (p.ej. "2x Arroz
// con Verduras") se separa como cantidad por unidad del producto.
const cacheDesglose = new Map()
function desglosar(nombreCompleto) {
  if (cacheDesglose.has(nombreCompleto)) return cacheDesglose.get(nombreCompleto)
  const match = nombreCompleto.match(/^(.+?)\s\((.+)\)$/s)
  const resultado = match
    ? {
        base: match[1],
        extras: match[2].split(', ').map((ex) => {
          const limpio = ex.replace(/\s*\([^)]*\)\s*$/, '').trim()
          const conCantidad = limpio.match(/^(\d+)x\s+(.+)$/)
          return conCantidad
            ? { nombre: conCantidad[2], cantidad: parseInt(conCantidad[1], 10) }
            : { nombre: limpio, cantidad: 1 }
        }),
      }
    : { base: nombreCompleto, extras: [] }
  cacheDesglose.set(nombreCompleto, resultado)
  return resultado
}

// Formatea cantidades: enteros sin decimales, fraccionarias con máx. 2 decimales
// sin ceros de sobra (p.ej. 1.5 en vez de 1.50, 1 en vez de 1.00).
function formatCantidad(n) {
  return Number.isInteger(n) ? String(n) : n.toFixed(2).replace(/\.?0+$/, '')
}

// Lista unificada de componentes a preparar para un item de la orden (fijos +
// elegidos), con la cantidad TOTAL de la línea (cantidad por unidad del producto
// × cuántas unidades de ese producto se pidieron) — lo que cocina realmente
// necesita saber para preparar toda la línea, no solo una unidad.
function componentesDe(item) {
  const { extras } = desglosar(item.producto)
  const fijos = fijosDe(item.producto)
  return [
    ...fijos.map((f) => ({ nombre: f.nombre, cantidad: formatCantidad(f.cantidad * item.cantidad), elegible: false })),
    ...extras.map((e) => ({ nombre: e.nombre, cantidad: formatCantidad(e.cantidad * item.cantidad), elegible: true })),
  ]
}

// Una orden que estuvo en espera (023) llega a Cocina al enviarse: el tiempo
// corre desde ahí, no desde que se tomó.
const desdeCocina = computed(() => props.orden.enviada_cocina_at || props.orden.created_at)

// Depende de props.ahora: avanza solo, aunque los datos de la orden no
// cambien (antes leía la hora del equipo, que no es reactiva, y se quedaba fijo).
const minutos = computed(() => minutosDesde(desdeCocina.value, props.ahora))

const horaFormato = computed(() => {
  const d = parseUtc(desdeCocina.value)
  if (!d) return ''
  return d.toLocaleTimeString('es-GT', { hour: '2-digit', minute: '2-digit' })
})

const ticketBg = computed(() => {
  const m = minutos.value
  if (m > 30) return 'bg-red-900 border-red-500 text-white'
  if (m > 15) return 'bg-orange-800 border-orange-400 text-white'
  return 'bg-gray-800 border-gray-600 text-white'
})
</script>
