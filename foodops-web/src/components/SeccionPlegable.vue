<template>
  <section class="bg-white rounded-2xl border border-gray-200 text-sm">
    <button type="button" @click="emit('update:abierta', !abierta)" :aria-expanded="abierta"
      class="w-full flex items-center justify-between gap-3 p-5 text-left">
      <span class="min-w-0">
        <span class="block font-bold text-gray-800">{{ titulo }}</span>
        <span v-if="subtitulo" class="block text-xs text-gray-500 mt-0.5">{{ subtitulo }}</span>
      </span>
      <span class="flex items-center gap-3 shrink-0">
        <span v-if="resumen" class="font-semibold tabular-nums text-gray-700">{{ resumen }}</span>
        <span class="text-gray-400 transition-transform" :class="abierta ? 'rotate-90' : ''">▶</span>
      </span>
    </button>
    <div v-if="abierta" class="px-5 pb-5">
      <slot />
    </div>
  </section>
</template>

<script setup>
// Sección del reporte que se expande o contrae tocando el encabezado. El
// resumen (p. ej. el total) se ve también contraída.
defineProps({
  titulo: { type: String, required: true },
  subtitulo: { type: String, default: '' },
  resumen: { type: String, default: '' },
  abierta: { type: Boolean, default: false },
})
const emit = defineEmits(['update:abierta'])
</script>
