<template>
  <div>
    <div class="bg-blue-50 border border-blue-200 rounded-xl p-4 mb-5 text-sm text-blue-800">
      <p class="font-bold mb-1">Items de inventario</p>
      <p>
        Se cuentan en el Inventario Diario en este mismo orden (cámbialo con ▲ ▼). Marca en qué conteo sale
        cada uno: <b>Apertura</b>, <b>Cierre</b> o los dos.
        Para que una venta descuente un item, agrégalo a la receta del producto (🧩 en la pestaña Menú).
        No se borran: se desactivan.
      </p>
    </div>

    <!-- Agregar -->
    <form @submit.prevent="agregar" class="bg-white rounded-2xl border border-dashed border-gray-300 p-5 mb-5">
      <h3 class="font-bold text-gray-500 text-sm mb-3">+ Nuevo item</h3>
      <div class="flex flex-wrap gap-2">
        <input v-model="nuevo.nombre" maxlength="100" placeholder="Nombre (ej: Mirinda 1.75L)" autocomplete="off"
          class="flex-1 min-w-[12rem] border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-orange-400" />
        <select v-model="nuevo.tipo"
          class="border border-gray-200 rounded-lg px-2 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-orange-400">
          <option v-for="t in TIPOS" :key="t.key" :value="t.key">{{ t.singular }}</option>
        </select>
        <input v-model="nuevo.unidad" maxlength="20" placeholder="Unidad" list="unidades-inventario" autocomplete="off"
          class="w-28 border border-gray-200 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-orange-400" />
        <button type="submit" :disabled="!nuevo.nombre.trim() || !nuevo.unidad.trim() || guardando"
          class="bg-orange-500 hover:bg-orange-600 text-white text-sm font-semibold px-4 py-2 rounded-lg transition disabled:opacity-40">
          Agregar
        </button>
      </div>
      <div class="flex flex-wrap items-center gap-4 mt-3 text-sm text-gray-700">
        <span class="text-xs font-semibold text-gray-500">Se cuenta en:</span>
        <label class="flex items-center gap-1.5 cursor-pointer">
          <input type="checkbox" v-model="nuevo.contar_apertura" class="w-4 h-4 accent-orange-500" /> Apertura
        </label>
        <label class="flex items-center gap-1.5 cursor-pointer">
          <input type="checkbox" v-model="nuevo.contar_cierre" class="w-4 h-4 accent-orange-500" /> Cierre
        </label>
      </div>
      <p class="text-xs text-gray-400 mt-2">{{ ayudaTipo }} Queda al final de la lista; súbelo con ▲.</p>
      <datalist id="unidades-inventario">
        <option v-for="u in unidades" :key="u" :value="u" />
      </datalist>
    </form>

    <p v-if="errorMsg" class="text-red-500 text-sm mb-3">{{ errorMsg }}</p>
    <p v-if="cargando" class="text-sm text-gray-400 mb-4">Cargando items…</p>

    <!-- Activos: una sola lista en el orden del conteo (migración 022) -->
    <div class="bg-white rounded-2xl border border-gray-200 shadow-sm mb-4 overflow-hidden">
      <div class="px-5 py-3 bg-gray-50 border-b border-gray-200 flex flex-wrap items-baseline justify-between gap-2">
        <h3 class="font-bold text-gray-700">Orden de conteo</h3>
        <span class="text-xs text-gray-500">Apertura cuenta {{ cuentaEn('contar_apertura') }} · Cierre cuenta {{ cuentaEn('contar_cierre') }}</span>
      </div>
      <div class="divide-y divide-gray-100">
        <div v-for="(it, i) in activos" :key="it.id" class="px-5 py-2">
         <div class="flex items-center gap-2">
          <div class="flex flex-col shrink-0">
            <button @click="mover(it, activos[i - 1])" :disabled="i === 0 || guardando" title="Subir"
              class="text-xs leading-none px-1 text-gray-500 hover:text-orange-600 disabled:opacity-20">▲</button>
            <button @click="mover(it, activos[i + 1])" :disabled="i === activos.length - 1 || guardando" title="Bajar"
              class="text-xs leading-none px-1 text-gray-500 hover:text-orange-600 disabled:opacity-20">▼</button>
          </div>
          <span class="text-xs text-gray-400 w-6 text-right shrink-0">{{ i + 1 }}.</span>

          <template v-if="editando.id === it.id">
            <input v-model="editando.nombre" maxlength="100" @keydown.enter.prevent="guardarEdicion(it)" @keydown.esc="cancelarEdicion"
              class="flex-1 min-w-0 border rounded-lg px-2 py-1 text-sm focus:outline-none focus:ring-1 focus:ring-orange-400"
              :class="errorFila.id === it.id ? 'border-red-400' : 'border-gray-200'" />
            <select v-model="editando.tipo" class="border border-gray-200 rounded-lg px-1 py-1 text-xs">
              <option v-for="tt in TIPOS" :key="tt.key" :value="tt.key">{{ tt.singular }}</option>
            </select>
            <input v-model="editando.unidad" maxlength="20" list="unidades-inventario" @keydown.enter.prevent="guardarEdicion(it)"
              class="w-20 border border-gray-200 rounded-lg px-2 py-1 text-xs focus:outline-none focus:ring-1 focus:ring-orange-400" />
            <button @click="guardarEdicion(it)" :disabled="guardando"
              class="text-xs bg-orange-500 hover:bg-orange-600 text-white px-2 py-1 rounded font-medium disabled:opacity-40">Guardar</button>
            <button @click="cancelarEdicion" class="text-xs text-gray-500 hover:text-gray-700 px-1">Cancelar</button>
          </template>
          <template v-else>
            <div class="flex-1 min-w-0">
              <p class="text-sm text-gray-800 font-medium truncate">{{ it.nombre }}</p>
              <div class="flex flex-wrap items-center gap-1.5 mt-0.5">
                <span class="text-xs text-gray-400">{{ tipoEmoji(it.tipo) }} {{ tipoSingular(it.tipo) }} · {{ it.unidad }}</span>
                <button v-for="m in MOMENTOS" :key="m.campo" @click="cambiarConteo(it, m.campo)" :disabled="guardando"
                  :aria-pressed="it[m.campo] ? 'true' : 'false'"
                  :title="it[m.campo] ? `Se cuenta en ${m.label.toLowerCase()}: toca para quitarlo` : `No se cuenta en ${m.label.toLowerCase()}: toca para agregarlo`"
                  class="text-[11px] font-semibold px-2 py-0.5 rounded-full border disabled:opacity-40"
                  :class="it[m.campo] ? 'bg-green-50 border-green-300 text-green-700' : 'bg-white border-gray-200 text-gray-400 line-through'">
                  {{ it[m.campo] ? '✓' : '✕' }} {{ m.label }}
                </button>
              </div>
            </div>
            <button @click="editar(it)" :disabled="guardando"
              class="text-xs border border-gray-200 hover:border-orange-300 text-gray-600 px-2 py-1 rounded font-medium disabled:opacity-40">Editar</button>
            <button @click="cambiarActivo(it, false)" :disabled="guardando"
              class="text-xs bg-red-50 hover:bg-red-100 text-red-600 px-2 py-1 rounded font-medium disabled:opacity-40">Desactivar</button>
          </template>
         </div>
          <!-- El error se muestra en la fila que lo causó: arriba de la página
               no se ve si la lista está desplazada (2026-12-14). -->
          <p v-if="errorFila.id === it.id" role="alert" class="mt-1 ml-14 text-xs text-red-600">{{ errorFila.mensaje }}</p>
        </div>
        <div v-if="activos.length === 0" class="px-5 py-4 text-sm text-gray-400 text-center">Sin items</div>
      </div>
    </div>

    <!-- Inactivos -->
    <div v-if="inactivos.length" class="bg-white rounded-2xl border border-gray-200 p-5 mb-4">
      <h3 class="font-bold text-gray-500 text-sm mb-2">Items inactivos (no se cuentan ni se pueden usar en recetas nuevas)</h3>
      <div v-for="it in inactivos" :key="it.id" class="py-1.5 text-sm">
        <div class="flex items-center justify-between">
          <span class="text-gray-400">{{ it.nombre }} · {{ tipoSingular(it.tipo) }} · {{ it.unidad }}</span>
          <button @click="cambiarActivo(it, true)" :disabled="guardando"
            class="text-xs bg-green-50 hover:bg-green-100 text-green-700 px-2 py-1 rounded font-medium disabled:opacity-40">Reactivar</button>
        </div>
        <p v-if="errorFila.id === it.id" role="alert" class="mt-1 text-xs text-red-600">{{ errorFila.mensaje }}</p>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import api from '@/services/api'

const TIPOS = [
  { key: 'vendible', label: 'Vendibles', singular: 'Vendible', emoji: '🍗',
    ayuda: 'Vendible: se vende tal cual (pollo, costilla, bebidas).' },
  { key: 'insumo', label: 'Insumos', singular: 'Insumo', emoji: '🧂',
    ayuda: 'Insumo: se usa para preparar (arroz, mayonesa, porciones).' },
  { key: 'desechable', label: 'Desechables', singular: 'Desechable', emoji: '🥡',
    ayuda: 'Desechable: empaque (bolsas, platos, vasitos).' },
]
const MOMENTOS = [
  { campo: 'contar_apertura', label: 'Apertura' },
  { campo: 'contar_cierre', label: 'Cierre' },
]
const URL = '/api/inventario/items'

const items = ref([])
const cargando = ref(false)
const guardando = ref(false)
const errorMsg = ref('')
// Error de una escritura sobre un item: se muestra debajo de su fila.
const errorFila = reactive({ id: null, mensaje: '' })
const nuevo = reactive({ nombre: '', tipo: 'vendible', unidad: 'unidad', contar_apertura: true, contar_cierre: true })
const editando = reactive({ id: null, nombre: '', tipo: '', unidad: '' })

const ayudaTipo = computed(() => TIPOS.find((t) => t.key === nuevo.tipo)?.ayuda || '')
const activos = computed(() => items.value.filter((i) => i.activo))
const inactivos = computed(() => items.value.filter((i) => !i.activo))
const unidades = computed(() => [...new Set(items.value.map((i) => i.unidad))].sort())
function cuentaEn(campo) {
  return activos.value.filter((i) => i[campo]).length
}
function tipoSingular(tipo) {
  return TIPOS.find((t) => t.key === tipo)?.singular || tipo
}
function tipoEmoji(tipo) {
  return TIPOS.find((t) => t.key === tipo)?.emoji || ''
}

function mensajeError(e, porDefecto) {
  const d = e?.response?.data?.detail
  if (Array.isArray(d)) return d.map((x) => x.msg).join(' · ')
  return d || porDefecto
}

async function cargar() {
  cargando.value = true
  try {
    const { data } = await api.get(URL, { params: { incluir_inactivos: true } })
    items.value = data
  } catch (e) {
    errorMsg.value = mensajeError(e, 'No se pudieron cargar los items')
  } finally {
    cargando.value = false
  }
}
onMounted(cargar)

// Toda escritura: ejecuta, muestra el error del backend si lo hay y recarga.
// Con itemId, el error va debajo de esa fila; sin él (agregar), arriba.
async function escribir(fn, porDefecto, itemId = null) {
  guardando.value = true
  errorMsg.value = ''
  Object.assign(errorFila, { id: null, mensaje: '' })
  try {
    await fn()
    return true
  } catch (e) {
    const mensaje = mensajeError(e, porDefecto)
    if (itemId != null) Object.assign(errorFila, { id: itemId, mensaje })
    else errorMsg.value = mensaje
    return false
  } finally {
    await cargar()
    guardando.value = false
  }
}

async function agregar() {
  const body = {
    nombre: nuevo.nombre.trim(), tipo: nuevo.tipo, unidad: nuevo.unidad.trim(),
    contar_apertura: nuevo.contar_apertura, contar_cierre: nuevo.contar_cierre,
  }
  if (!body.nombre || !body.unidad) return
  const ok = await escribir(() => api.post(URL, body), 'No se pudo agregar el item')
  if (ok) nuevo.nombre = ''
}

function editar(it) {
  Object.assign(errorFila, { id: null, mensaje: '' })
  Object.assign(editando, { id: it.id, nombre: it.nombre, tipo: it.tipo, unidad: it.unidad })
}

function cancelarEdicion() {
  editando.id = null
  Object.assign(errorFila, { id: null, mensaje: '' })
}

async function guardarEdicion(it) {
  const body = { nombre: editando.nombre.trim(), tipo: editando.tipo, unidad: editando.unidad.trim() }
  if (!body.nombre || !body.unidad) return
  const ok = await escribir(() => api.put(`${URL}/${it.id}`, body), 'No se pudo guardar el item', it.id)
  if (ok) editando.id = null
}

function cambiarActivo(it, activo) {
  if (!activo && !confirm(`¿Desactivar "${it.nombre}"? Dejará de aparecer en el Inventario Diario.`)) return
  escribir(() => api.put(`${URL}/${it.id}`, { activo }), 'No se pudo cambiar el item', it.id)
}

// Apertura / Cierre: si el item sale en ese conteo del Inventario Diario.
function cambiarConteo(it, campo) {
  escribir(() => api.put(`${URL}/${it.id}`, { [campo]: !it[campo] }), 'No se pudo cambiar el conteo', it.id)
}

// ▲ ▼: intercambia el lugar de dos items activos en la lista completa
// (orden de conteo) y la envía entera.
function mover(it, otro) {
  if (!otro) return
  const ids = items.value.map((i) => i.id)
  const a = ids.indexOf(it.id)
  const b = ids.indexOf(otro.id)
  ;[ids[a], ids[b]] = [ids[b], ids[a]]
  escribir(() => api.put(`${URL}/orden`, { ids }), 'No se pudo cambiar el orden', it.id)
}
</script>
