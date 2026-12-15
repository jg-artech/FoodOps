<template>
  <!-- Centrado siempre. No se cierra al tocar fuera (evita cierres sin querer
       en la tablet): solo con ✕, Cancelar o Escape. -->
  <div class="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-3"
    role="dialog" aria-modal="true" :aria-label="'Personalizar: ' + nombre">
    <div class="caja-modal bg-white rounded-2xl w-full shadow-2xl flex flex-col">
      <!-- Header -->
      <div class="flex items-center justify-between gap-2 pl-5 pr-2 py-2 border-b border-gray-200 shrink-0">
        <div class="min-w-0">
          <p class="font-bold text-gray-800 text-lg leading-tight">Personalizar: {{ nombre }}</p>
          <p class="text-sm text-gray-500">
            <template v-if="cantidad > 1">
              {{ cantidad }} × {{ formatQ(precio) }} = <span class="font-bold text-gray-700">{{ formatQ(cantidad * precio) }}</span>
            </template>
            <template v-else>{{ formatQ(precio) }}</template>
          </p>
        </div>
        <button type="button" @click="$emit('cancelar')" aria-label="Cerrar"
          class="shrink-0 w-11 h-11 flex items-center justify-center rounded-full text-gray-400 hover:text-gray-600 hover:bg-gray-100 text-2xl leading-none">✕</button>
      </div>

      <!-- Cantidad: varios iguales en una sola ventana, eligiendo el total de
           cada opción (pedido de Centro, 2026-12-15). -->
      <div class="flex items-center justify-between gap-3 px-5 py-2 bg-orange-50 border-b border-orange-100 shrink-0">
        <div class="min-w-0">
          <p class="text-sm font-bold text-gray-800">Cantidad</p>
          <p class="text-xs text-gray-500">
            {{ cantidad > 1 ? `Elige el total para los ${cantidad}` : '¿Lleva varios? Súbela antes de elegir' }}
          </p>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <button type="button" @click="fijarCantidad(cantidad - 1)" :disabled="cantidad <= 1" aria-label="Uno menos"
            class="w-11 h-11 rounded-full border border-gray-300 bg-white text-gray-600 text-xl disabled:opacity-30 disabled:cursor-not-allowed leading-none">−</button>
          <span class="w-8 text-center text-xl font-black text-gray-800 tabular-nums" aria-live="polite">{{ cantidad }}</span>
          <button type="button" @click="fijarCantidad(cantidad + 1)" :disabled="cantidad >= MAX_CANTIDAD" aria-label="Uno más"
            class="w-11 h-11 rounded-full bg-orange-500 hover:bg-orange-600 text-white text-xl disabled:opacity-30 disabled:cursor-not-allowed leading-none">+</button>
        </div>
      </div>

      <div class="flex-1 min-h-0 overflow-y-auto overscroll-contain px-5 py-4">
        <!-- Grupos en el orden de la receta (grupo 1, 2, …), sea "elige 1" o
             "elige N". Antes iban primero todos los "elige 1": en Combo
             Familiar, bebidas salía antes que Guarniciones. -->
        <template v-for="(s, n) in seccionesGrupo" :key="s.key">
          <hr v-if="n > 0" class="my-4 border-gray-100" />

          <!-- elige 1, con uno solo: como siempre, un toque -->
          <div v-if="s.tipo === 'radio' && cantidad === 1" class="mb-5">
            <p class="text-sm font-bold text-gray-700 mb-2">🧂 {{ s.label }} (elige 1):</p>
            <div class="space-y-2">
              <label v-for="it in s.items" :key="it.item_id"
                class="flex items-center gap-3 min-h-11 border rounded-xl px-3 py-2 cursor-pointer transition-all"
                :class="cuenta(s, it) > 0 ? 'border-orange-400 bg-orange-50' : 'border-gray-200'">
                <input type="radio" :name="'grupo-' + s.key" :checked="cuenta(s, it) > 0" @change="elegirUno(s, it)"
                  class="w-5 h-5 shrink-0 accent-orange-500" />
                <span class="text-sm text-gray-700">{{ it.nombre }}<span class="text-gray-400"> ({{ it.unidad }})</span></span>
              </label>
            </div>
          </div>

          <!-- elige N, y elige 1 con varios: cuántos de cada opción en total -->
          <div v-else class="mb-5">
            <p class="text-sm font-bold text-gray-700 mb-2">🧂 {{ s.label }} ({{ textoTope(s) }}):</p>
            <div class="space-y-2">
              <div v-for="it in s.items" :key="it.item_id"
                class="flex items-center justify-between gap-2 min-h-11 border rounded-xl px-3 py-1.5"
                :class="cuenta(s, it) > 0 ? 'border-orange-300 bg-orange-50' : 'border-gray-200'">
                <span class="text-sm text-gray-700">{{ it.nombre }}<span class="text-gray-400"> ({{ it.unidad }})</span></span>
                <div class="flex items-center gap-2 shrink-0">
                  <button type="button" @click="sumar(s, it, -1)" :disabled="cuenta(s, it) === 0" :aria-label="'Quitar ' + it.nombre"
                    class="w-11 h-11 rounded-full border border-gray-300 text-gray-600 text-xl disabled:opacity-30 disabled:cursor-not-allowed leading-none">−</button>
                  <span class="w-6 text-center text-sm font-semibold text-gray-700 tabular-nums">{{ cuenta(s, it) }}</span>
                  <button type="button" @click="sumar(s, it, 1)" :disabled="total(s) >= tope(s)" :aria-label="'Agregar ' + it.nombre"
                    class="w-11 h-11 rounded-full border border-orange-300 text-orange-600 text-xl disabled:opacity-30 disabled:cursor-not-allowed leading-none">+</button>
                </div>
              </div>
            </div>
            <p class="text-sm mt-1.5" :class="completa(s) ? 'text-gray-500' : 'text-red-500'">
              Seleccionadas: {{ total(s) }} / {{ tope(s) }}
            </p>
          </div>
        </template>

        <hr v-if="seccionesGrupo.length && opcionales.length" class="my-4 border-gray-100" />

        <!-- Opcionales: con uno solo, casilla; con varios, cuántos lo llevan -->
        <div v-if="opcionales.length" class="mb-5">
          <p class="text-sm font-bold text-gray-700 mb-2">
            📋 Opcionales{{ cantidad > 1 ? ` (cuántos de los ${cantidad} lo llevan)` : '' }}:
          </p>
          <div class="space-y-2">
            <template v-for="s in opcionales" :key="s.key">
              <label v-if="cantidad === 1"
                class="flex items-center gap-3 min-h-11 border border-gray-200 rounded-xl px-3 py-2 cursor-pointer">
                <input type="checkbox" :checked="cuenta(s, s.items[0]) > 0" @change="alternar(s)"
                  class="w-5 h-5 shrink-0 accent-orange-500" />
                <span class="text-sm text-gray-700">{{ s.items[0].nombre }}<span class="text-gray-400"> ({{ s.items[0].cantidad }} {{ s.items[0].unidad }})</span></span>
              </label>
              <div v-else class="flex items-center justify-between gap-2 min-h-11 border border-gray-200 rounded-xl px-3 py-1.5">
                <span class="text-sm text-gray-700">{{ s.items[0].nombre }}<span class="text-gray-400"> ({{ s.items[0].cantidad }} {{ s.items[0].unidad }})</span></span>
                <div class="flex items-center gap-2 shrink-0">
                  <button type="button" @click="sumar(s, s.items[0], -1)" :disabled="cuenta(s, s.items[0]) === 0" :aria-label="'Quitar ' + s.items[0].nombre"
                    class="w-11 h-11 rounded-full border border-gray-300 text-gray-600 text-xl disabled:opacity-30 disabled:cursor-not-allowed leading-none">−</button>
                  <span class="w-6 text-center text-sm font-semibold text-gray-700 tabular-nums">{{ cuenta(s, s.items[0]) }}</span>
                  <button type="button" @click="sumar(s, s.items[0], 1)" :disabled="total(s) >= tope(s)" :aria-label="'Agregar ' + s.items[0].nombre"
                    class="w-11 h-11 rounded-full border border-orange-300 text-orange-600 text-xl disabled:opacity-30 disabled:cursor-not-allowed leading-none">+</button>
                </div>
              </div>
            </template>
          </div>
        </div>

        <hr v-if="fijos.length" class="my-4 border-gray-100" />

        <!-- Componentes fijos (solo lectura) -->
        <div v-if="fijos.length">
          <p class="text-sm font-bold text-gray-700 mb-2">Componentes fijos{{ cantidad > 1 ? ' (cada uno)' : '' }}:</p>
          <ul class="text-sm text-gray-500 space-y-0.5">
            <li v-for="f in fijos" :key="f.item_id">✓ {{ f.nombre }}</li>
          </ul>
        </div>
      </div>

      <!-- Acciones -->
      <div class="px-5 py-3 border-t border-gray-200 shrink-0">
        <p v-if="error" class="text-sm text-red-600 font-semibold mb-2" role="alert">{{ error }}</p>
        <div class="flex gap-3">
          <button type="button" @click="$emit('cancelar')"
            class="flex-1 min-h-11 border border-gray-300 text-gray-600 font-semibold rounded-xl hover:bg-gray-50">
            Cancelar
          </button>
          <button type="button" @click="confirmar" class="flex-1 min-h-11 bg-orange-500 hover:bg-orange-600 text-white font-bold rounded-xl">
            {{ textoConfirmar }}{{ cantidad > 1 ? ` (${cantidad})` : '' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { formatQ } from '@/utils/moneda.js'
import { computed, ref, watch, onMounted, onUnmounted } from 'vue'
import {
  cambiarCantidad, conteoInicial, errorConteo, repartirPorUnidad, topeSeccion, totalSeccion,
} from '@/utils/carrito.js'

const MAX_CANTIDAD = 50

const props = defineProps({
  nombre: { type: String, required: true },
  precio: { type: [Number, String], default: 0 },
  // grupos: [{ label, items: [{item_id, nombre, unidad, cantidad}], min, max }]
  // max === 1 && items.length > 1 -> elige exactamente 1
  // max === 1 && items.length === 1 -> opcional (viene marcado)
  // max > 1 -> elige entre min y max, se puede repetir
  grupos: { type: Array, required: true },
  fijos: { type: Array, default: () => [] },
  // Para editar una línea del carrito: lo que ya se había elegido en cada
  // unidad (componentesSeleccionados, con item_id repetido si se eligió 2
  // veces). null = valores por defecto, como al agregar.
  seleccionInicial: { type: Array, default: null },
  // Unidades al abrir: 1 al agregar, la cantidad de la línea al editarla.
  cantidadInicial: { type: Number, default: 1 },
  textoConfirmar: { type: String, default: 'Confirmar' },
})
// confirmar: una lista de componentes elegidos por unidad.
const emit = defineEmits(['confirmar', 'cancelar'])

// Secciones de utils/carrito.js. Las de grupo van en el orden de la receta;
// los opcionales (un solo item con max 1), al final.
const seccionesGrupo = computed(() => props.grupos
  .map((g, gi) => ({ g, gi, tipo: (g.max ?? 1) > 1 ? 'multi' : 'radio' }))
  .filter(({ g, tipo }) => tipo === 'multi' || g.items.length > 1)
  .map(({ g, gi, tipo }) => ({
    key: `g${gi}`, tipo, label: g.label, items: g.items,
    min: tipo === 'radio' ? 1 : (g.min ?? 0),
    max: tipo === 'radio' ? 1 : (g.max ?? 1),
  })))
const opcionales = computed(() => props.grupos
  .map((g, gi) => ({ g, gi }))
  .filter(({ g }) => (g.max ?? 1) === 1 && g.items.length === 1)
  .map(({ g, gi }) => ({ key: `o${gi}`, tipo: 'opcional', label: g.items[0].nombre, items: [g.items[0]], min: 0, max: 1 })))
const secciones = computed(() => [...seccionesGrupo.value, ...opcionales.value])

const cantidad = ref(1)
const conteo = ref({})
const error = ref('')

function inicializar() {
  cantidad.value = Math.min(MAX_CANTIDAD, Math.max(1, props.cantidadInicial || 1))
  // Lo elegido en cada unidad de la línea, repetido por su cantidad.
  const seleccion = props.seleccionInicial
    ? Array.from({ length: cantidad.value }).flatMap(() => props.seleccionInicial)
    : null
  conteo.value = conteoInicial(secciones.value, cantidad.value, seleccion)
  error.value = ''
}
watch(() => props.grupos, inicializar, { immediate: true })

// Escape cierra igual que ✕ / Cancelar.
function onKeydown(e) {
  if (e.key === 'Escape') emit('cancelar')
}
onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))

const cuenta = (s, it) => conteo.value[s.key]?.[it.item_id] || 0
const total = (s) => totalSeccion(conteo.value, s)
const tope = (s) => topeSeccion(s, cantidad.value)
const completa = (s) => (s.tipo === 'radio' ? total(s) === cantidad.value : total(s) >= (s.min ?? 0) * cantidad.value)

function textoTope(s) {
  const n = cantidad.value
  if (s.tipo === 'radio') return `elige ${n}, 1 para cada uno`
  const rango = (a, b) => (a === b ? `${a}` : `${a}-${b}`)
  if (n === 1) return `elige ${rango(s.min, s.max)}, se puede repetir`
  return `elige ${rango(s.min * n, s.max * n)} en total, ${rango(s.min, s.max)} por cada uno; se puede repetir`
}

function poner(s, it, n) {
  conteo.value = { ...conteo.value, [s.key]: { ...conteo.value[s.key], [it.item_id]: n } }
  error.value = ''
}

function sumar(s, it, d) {
  const n = cuenta(s, it) + d
  if (n < 0 || (d > 0 && total(s) >= tope(s))) return
  poner(s, it, n)
}

function elegirUno(s, it) {
  conteo.value = {
    ...conteo.value,
    [s.key]: Object.fromEntries(s.items.map((x) => [x.item_id, x.item_id === it.item_id ? 1 : 0])),
  }
  error.value = ''
}

function alternar(s) {
  const it = s.items[0]
  poner(s, it, cuenta(s, it) > 0 ? 0 : 1)
}

function fijarCantidad(n) {
  if (n < 1 || n > MAX_CANTIDAD) return
  conteo.value = cambiarCantidad(secciones.value, conteo.value, cantidad.value, n)
  cantidad.value = n
  error.value = ''
}

function confirmar() {
  const e = errorConteo(secciones.value, conteo.value, cantidad.value)
  if (e) {
    error.value = e
    return
  }
  emit('confirmar', repartirPorUnidad(secciones.value, conteo.value, cantidad.value))
}
</script>

<style scoped>
/* 90dvh descuenta la barra del navegador en Android; 90vh es el respaldo. */
.caja-modal { max-width: 560px; max-height: 90vh; max-height: 90dvh; }
</style>
