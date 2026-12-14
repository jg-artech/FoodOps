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
          <p class="text-sm text-gray-500">{{ formatQ(precio) }}</p>
        </div>
        <button type="button" @click="$emit('cancelar')" aria-label="Cerrar"
          class="shrink-0 w-11 h-11 flex items-center justify-center rounded-full text-gray-400 hover:text-gray-600 hover:bg-gray-100 text-2xl leading-none">✕</button>
      </div>

      <div class="flex-1 min-h-0 overflow-y-auto overscroll-contain px-5 py-4">
        <!-- Grupos en el orden de la receta (grupo 1, 2, …), sea "elige 1" o
             "elige N". Antes iban primero todos los "elige 1": en Combo
             Familiar, bebidas salía antes que Guarniciones. -->
        <template v-for="(grupo, n) in gruposOrdenados" :key="'grupo-' + grupo.gi">
          <hr v-if="n > 0" class="my-4 border-gray-100" />

          <!-- elige 1 -->
          <div v-if="grupo.tipo === 'radio'" class="mb-5">
            <p class="text-sm font-bold text-gray-700 mb-2">🧂 {{ grupo.label }} (elige 1):</p>
            <div class="space-y-2">
              <label v-for="it in grupo.items" :key="it.item_id"
                class="flex items-center gap-3 min-h-11 border rounded-xl px-3 py-2 cursor-pointer transition-all"
                :class="seleccionRadio[grupo.gi] === it.item_id ? 'border-orange-400 bg-orange-50' : 'border-gray-200'">
                <input type="radio" :name="'grupo-' + grupo.gi" :value="it.item_id" v-model="seleccionRadio[grupo.gi]" class="w-5 h-5 shrink-0 accent-orange-500" />
                <span class="text-sm text-gray-700">{{ it.nombre }}<span class="text-gray-400"> ({{ it.unidad }})</span></span>
              </label>
            </div>
          </div>

          <!-- elige N de M, repetibles, con tope máximo -->
          <div v-else class="mb-5">
            <p class="text-sm font-bold text-gray-700 mb-2">🧂 {{ grupo.label }} (elige {{ grupo.min }}-{{ grupo.max }}, se puede repetir):</p>
            <div class="space-y-2">
              <div v-for="it in grupo.items" :key="it.item_id"
                class="flex items-center justify-between gap-2 min-h-11 border border-gray-200 rounded-xl px-3 py-1.5">
                <span class="text-sm text-gray-700">{{ it.nombre }}<span class="text-gray-400"> ({{ it.unidad }})</span></span>
                <div class="flex items-center gap-2 shrink-0">
                  <button type="button" @click="decrementarMulti(grupo.gi, it)" :disabled="cantidadDeItemMulti(grupo.gi, it) === 0"
                    class="w-11 h-11 rounded-full border border-gray-300 text-gray-600 text-xl disabled:opacity-30 disabled:cursor-not-allowed leading-none">−</button>
                  <span class="w-6 text-center text-sm font-semibold text-gray-700">{{ cantidadDeItemMulti(grupo.gi, it) }}</span>
                  <button type="button" @click="incrementarMulti(grupo.gi, grupo, it)" :disabled="(seleccionMulti[grupo.gi] || []).length >= grupo.max"
                    class="w-11 h-11 rounded-full border border-orange-300 text-orange-600 text-xl disabled:opacity-30 disabled:cursor-not-allowed leading-none">+</button>
                </div>
              </div>
            </div>
            <p class="text-sm text-gray-500 mt-1.5">Seleccionadas: {{ (seleccionMulti[grupo.gi] || []).length }} / {{ grupo.max }}</p>
          </div>
        </template>

        <hr v-if="gruposOrdenados.length && gruposCheckbox.length" class="my-4 border-gray-100" />

        <!-- Opcionales (checkbox simple) -->
        <div v-if="gruposCheckbox.length" class="mb-5">
          <p class="text-sm font-bold text-gray-700 mb-2">📋 Opcionales:</p>
          <div class="space-y-2">
            <label v-for="it in gruposCheckbox" :key="it.item_id"
              class="flex items-center gap-3 min-h-11 border border-gray-200 rounded-xl px-3 py-2 cursor-pointer">
              <input type="checkbox" v-model="seleccionCheckbox[it.item_id]" class="w-5 h-5 shrink-0 accent-orange-500" />
              <span class="text-sm text-gray-700">{{ it.nombre }}<span class="text-gray-400"> ({{ it.cantidad }} {{ it.unidad }})</span></span>
            </label>
          </div>
        </div>

        <hr v-if="fijos.length" class="my-4 border-gray-100" />

        <!-- Componentes fijos (solo lectura) -->
        <div v-if="fijos.length">
          <p class="text-sm font-bold text-gray-700 mb-2">Componentes fijos:</p>
          <ul class="text-sm text-gray-500 space-y-0.5">
            <li v-for="f in fijos" :key="f.item_id">✓ {{ f.nombre }}</li>
          </ul>
        </div>
      </div>

      <!-- Acciones -->
      <div class="flex gap-3 px-5 py-3 border-t border-gray-200 shrink-0">
        <button type="button" @click="$emit('cancelar')"
          class="flex-1 min-h-11 border border-gray-300 text-gray-600 font-semibold rounded-xl hover:bg-gray-50">
          Cancelar
        </button>
        <button type="button" @click="confirmar" class="flex-1 min-h-11 bg-orange-500 hover:bg-orange-600 text-white font-bold rounded-xl">
          {{ textoConfirmar }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { formatQ } from '@/utils/moneda.js'
import { reactive, computed, watch, onMounted, onUnmounted } from 'vue'
import { repartirSeleccion } from '@/utils/carrito.js'

const props = defineProps({
  nombre: { type: String, required: true },
  precio: { type: [Number, String], default: 0 },
  // grupos: [{ label, items: [{item_id, nombre, unidad, cantidad}], min, max }]
  // max === 1 && items.length > 1 -> radio (elige exactamente 1)
  // max === 1 && items.length === 1 -> checkbox opcional único
  // max > 1 -> checkboxes múltiples, tope max, mínimo min al confirmar
  grupos: { type: Array, required: true },
  fijos: { type: Array, default: () => [] },
  // Para editar una línea del carrito: lo que ya se había elegido
  // (componentesSeleccionados, con item_id repetido si se eligió 2 veces).
  // null = valores por defecto, como al agregar.
  seleccionInicial: { type: Array, default: null },
  textoConfirmar: { type: String, default: 'Confirmar' },
})
const emit = defineEmits(['confirmar', 'cancelar'])

// gi = posición del grupo en props.grupos (orden de la receta); es la clave
// de seleccionRadio y seleccionMulti.
const gruposOrdenados = computed(() => props.grupos
  .map((g, gi) => ({ ...g, gi, tipo: (g.max ?? 1) > 1 ? 'multi' : 'radio' }))
  .filter((g) => g.tipo === 'multi' || g.items.length > 1))
const gruposRadio = computed(() => gruposOrdenados.value.filter((g) => g.tipo === 'radio'))
const gruposMulti = computed(() => gruposOrdenados.value.filter((g) => g.tipo === 'multi'))
// Grupos de un solo item con max 1: opcionales, al final.
const gruposCheckbox = computed(() => props.grupos.filter((g) => (g.max ?? 1) === 1 && g.items.length === 1).map((g) => g.items[0]))

const seleccionRadio = reactive({})
const seleccionCheckbox = reactive({})
const seleccionMulti = reactive({})

function inicializar() {
  for (const k of Object.keys(seleccionRadio)) delete seleccionRadio[k]
  for (const k of Object.keys(seleccionMulti)) delete seleccionMulti[k]
  for (const k of Object.keys(seleccionCheckbox)) delete seleccionCheckbox[k]
  if (props.seleccionInicial) return inicializarDesde(props.seleccionInicial)
  gruposRadio.value.forEach((g) => {
    seleccionRadio[g.gi] = g.items[0]?.item_id ?? null
  })
  gruposCheckbox.value.forEach((it) => {
    seleccionCheckbox[it.item_id] = true // opcionales vienen marcados por defecto
  })
  gruposMulti.value.forEach((g) => {
    seleccionMulti[g.gi] = []
  })
}

// Marca lo ya elegido (ver repartirSeleccion en utils/carrito.js).
function inicializarDesde(seleccion) {
  const { radio, checkbox, multi } = repartirSeleccion({
    gruposRadio: gruposRadio.value, gruposCheckbox: gruposCheckbox.value, gruposMulti: gruposMulti.value,
  }, seleccion)
  Object.assign(seleccionRadio, radio)
  Object.assign(seleccionCheckbox, checkbox)
  Object.assign(seleccionMulti, multi)
}
watch(() => props.grupos, inicializar, { immediate: true })

// Escape cierra igual que ✕ / Cancelar.
function onKeydown(e) {
  if (e.key === 'Escape') emit('cancelar')
}
onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))

// A diferencia de gruposRadio/gruposCheckbox, seleccionMulti[gi] es una lista
// que puede tener el mismo item_id repetido (p.ej. 2x Arroz) - cada repetición
// cuenta contra el máximo del grupo igual que una opción distinta.
function cantidadDeItemMulti(gi, item) {
  return (seleccionMulti[gi] || []).filter((it) => it.item_id === item.item_id).length
}

function incrementarMulti(gi, grupo, item) {
  const actuales = seleccionMulti[gi] || []
  if (actuales.length >= grupo.max) {
    alert(`${grupo.label}: máximo ${grupo.max} opciones`)
    return
  }
  seleccionMulti[gi] = [...actuales, item]
}

function decrementarMulti(gi, item) {
  const actuales = seleccionMulti[gi] || []
  const idx = actuales.findIndex((it) => it.item_id === item.item_id)
  if (idx === -1) return
  const copia = [...actuales]
  copia.splice(idx, 1)
  seleccionMulti[gi] = copia
}

function confirmar() {
  const seleccionados = []
  gruposRadio.value.forEach((g) => {
    const elegido = g.items.find((it) => it.item_id === seleccionRadio[g.gi])
    if (elegido) seleccionados.push(elegido)
  })
  gruposCheckbox.value.forEach((it) => {
    if (seleccionCheckbox[it.item_id]) seleccionados.push(it)
  })
  for (const grupo of gruposMulti.value) {
    const elegidos = seleccionMulti[grupo.gi] || []
    if (elegidos.length < grupo.min) {
      alert(`${grupo.label}: debes elegir mín. ${grupo.min} opción(es)`)
      return
    }
    seleccionados.push(...elegidos)
  }
  emit('confirmar', seleccionados)
}
</script>

<style scoped>
/* 90dvh descuenta la barra del navegador en Android; 90vh es el respaldo. */
.caja-modal { max-width: 560px; max-height: 90vh; max-height: 90dvh; }
</style>
