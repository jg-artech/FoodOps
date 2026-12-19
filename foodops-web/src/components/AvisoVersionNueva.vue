<template>
  <!-- Versión nueva del sistema: no se recarga sola para no perder una orden a medio tomar. -->
  <div v-if="hayVersionNueva" role="status"
    class="fixed bottom-4 inset-x-4 z-50 mx-auto max-w-md bg-gray-900 text-white rounded-2xl shadow-xl p-4 flex items-center gap-3">
    <div class="flex-1 min-w-0">
      <p class="font-bold">🔄 Hay una versión nueva del sistema</p>
      <p class="text-xs text-gray-300">Termina la orden que estás tomando y toca Actualizar.</p>
    </div>
    <button @click="actualizar" :disabled="actualizando"
      class="shrink-0 bg-orange-500 hover:bg-orange-600 text-white font-bold px-4 py-2.5 rounded-xl disabled:opacity-60">
      {{ actualizando ? 'Actualizando…' : 'Actualizar' }}
    </button>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { actualizarVersion, hayVersionNueva } from '@/utils/versionNueva.js'

const actualizando = ref(false)
function actualizar() {
  actualizando.value = true
  actualizarVersion()
}
</script>
