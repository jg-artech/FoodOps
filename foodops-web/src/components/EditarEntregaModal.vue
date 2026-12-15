<template>
  <div class="fixed inset-0 bg-black/60 flex items-end sm:items-center justify-center p-3 z-50">
    <form @submit.prevent="guardar" autocomplete="off" class="bg-white rounded-2xl w-full max-w-md p-5 shadow-2xl">
      <p class="font-black text-lg text-gray-800">Corregir datos de entrega</p>
      <p class="text-sm text-gray-500 mb-4">
        {{ orden.numero_orden }} · {{ orden.cliente_nombre || 'Sin nombre' }}
        · {{ domicilio ? '🏠 Domicilio' : '📞 Pasa a recoger' }}
      </p>

      <label class="block text-sm font-medium text-gray-700 mb-1" for="entrega-telefono">Teléfono *</label>
      <input id="entrega-telefono" v-model="telefono" type="tel" maxlength="20" placeholder="5000-0000"
        :disabled="guardando"
        class="w-full border border-gray-300 rounded-xl px-3 py-3 mb-3 focus:outline-none focus:ring-2 focus:ring-orange-400" />

      <template v-if="domicilio">
        <label class="block text-sm font-medium text-gray-700 mb-1" for="entrega-direccion">Dirección *</label>
        <textarea id="entrega-direccion" v-model="direccion" rows="2" maxlength="200" :disabled="guardando"
          class="w-full border border-gray-300 rounded-xl px-3 py-2 mb-3 resize-none focus:outline-none focus:ring-2 focus:ring-orange-400"></textarea>
      </template>

      <p v-if="domicilio" class="text-xs text-gray-500 mb-3">
        Si el ticket ya salió con el dato anterior, reimprímelo con 🖨️ en la orden.
      </p>
      <p v-if="aviso && tocado" class="text-red-500 text-sm mb-3">{{ aviso }}</p>
      <p v-if="errorMsg" class="text-red-500 text-sm mb-3">{{ errorMsg }}</p>

      <div class="flex gap-3">
        <button type="button" @click="$emit('cerrar')" :disabled="guardando"
          class="flex-1 border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl hover:bg-gray-50">
          Cancelar
        </button>
        <button type="submit" :disabled="!!aviso || guardando"
          class="flex-1 bg-orange-500 hover:bg-orange-600 text-white font-bold py-3 rounded-xl transition disabled:opacity-40">
          {{ guardando ? 'Guardando...' : 'Guardar' }}
        </button>
      </div>
    </form>
  </div>
</template>

<script setup>
// Corrección del teléfono y la dirección (2026-12-15): PUT /datos-entrega.
import { computed, ref, watch } from 'vue'
import api from '@/services/api'
import { normalizarError } from '@/services/impresion.js'
import { cuerpoEntrega, errorEntrega } from '@/utils/datosEntrega.js'

const props = defineProps({
  orden: { type: Object, required: true },
})
const emit = defineEmits(['cerrar', 'guardada'])

const domicilio = computed(() => props.orden.es_domicilio === true)
const telefono = ref(props.orden.cliente_telefono || '')
const direccion = ref(props.orden.cliente_direccion || '')
const guardando = ref(false)
const errorMsg = ref('')
const tocado = ref(false)
watch([telefono, direccion], () => { tocado.value = true })

const aviso = computed(() => errorEntrega({ telefono: telefono.value, direccion: direccion.value, domicilio: domicilio.value }))

async function guardar() {
  if (aviso.value || guardando.value) return
  guardando.value = true
  errorMsg.value = ''
  try {
    const { data } = await api.put(`/api/ordenes/${props.orden.id}/datos-entrega`,
      cuerpoEntrega({ telefono: telefono.value, direccion: direccion.value, domicilio: domicilio.value }))
    emit('guardada', data)
    emit('cerrar')
  } catch (e) {
    errorMsg.value = normalizarError(e).mensaje || 'No se pudieron guardar los datos de entrega'
  } finally {
    guardando.value = false
  }
}
</script>
