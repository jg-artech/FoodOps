<template>
  <div class="fixed inset-0 bg-black/60 flex items-end sm:items-center justify-center p-3 z-50">
    <div class="bg-white rounded-2xl w-full max-w-md p-5 shadow-2xl max-h-[95vh] overflow-y-auto">
      <!-- ───── Cobro ───── -->
      <template v-if="!enviada">
        <p class="font-black text-lg text-gray-800">Cobrar orden en espera</p>
        <p class="text-sm text-gray-500 mb-1">
          {{ orden.numero_orden }} · {{ orden.cliente_nombre || 'Sin nombre' }}
          <span v-if="orden.cliente_telefono"> · 📞 {{ orden.cliente_telefono }}</span>
        </p>
        <p class="text-2xl font-black text-orange-500 mb-4">Total: {{ formatQ(orden.total) }}</p>

        <div class="grid grid-cols-3 gap-2 mb-4">
          <button v-for="m in metodos" :key="m.value" type="button"
            @click="metodo = m.value; recibido = ''"
            class="p-3 border-2 rounded-xl flex flex-col items-center gap-1 transition"
            :class="metodo === m.value ? 'border-orange-500 bg-orange-50' : 'border-gray-200 hover:border-gray-300'">
            <span class="text-2xl">{{ m.emoji }}</span>
            <span class="font-bold text-sm">{{ m.label }}</span>
          </button>
        </div>

        <!-- Efectivo: "paga con" y vuelto, como en Nueva orden -->
        <div v-if="metodo === 'efectivo'" class="bg-green-50 border border-green-200 rounded-2xl p-4 mb-4">
          <label class="block text-sm font-bold text-green-800 mb-2" for="paga-con">💵 Efectivo recibido</label>
          <div class="flex items-center gap-3 mb-3">
            <span class="text-lg font-bold text-gray-500">Q</span>
            <input id="paga-con" v-model.number="recibido" type="number" min="0" step="1" placeholder="0.00"
              class="flex-1 text-2xl font-black text-center border-2 border-green-300 rounded-xl px-3 py-2 focus:outline-none focus:border-green-500 bg-white" />
          </div>
          <div class="grid grid-cols-4 gap-2 mb-3">
            <button v-for="b in billetes" :key="b" type="button" @click="recibido = b"
              class="py-2 rounded-xl text-sm font-bold border-2 transition"
              :class="recibido === b ? 'border-green-500 bg-green-500 text-white' : 'border-gray-200 bg-white text-gray-700 hover:border-green-400'">
              {{ formatQ(b) }}
            </button>
          </div>
          <div v-if="recibido > 0" class="rounded-xl p-3 text-center"
            :class="vuelto >= 0 ? 'bg-white border border-green-300' : 'bg-red-50 border border-red-300'">
            <p class="text-xs font-bold uppercase tracking-wide" :class="vuelto >= 0 ? 'text-green-700' : 'text-red-600'">
              {{ vuelto >= 0 ? 'Vuelto' : '⚠️ Falta' }}
            </p>
            <p class="text-3xl font-black" :class="vuelto >= 0 ? 'text-green-600' : 'text-red-500'">
              {{ formatQ(Math.abs(vuelto)) }}
            </p>
          </div>
        </div>

        <!-- El cliente paga ahora y la quiere más tarde: queda en espera, ya
             cobrada, y el responsable decide cuándo va a Cocina. -->
        <label class="flex items-start gap-3 bg-violet-50 border border-violet-200 rounded-xl p-3 mb-4 cursor-pointer">
          <input v-model="prepararDespues" type="checkbox" class="w-5 h-5 mt-0.5 accent-violet-600" />
          <span class="text-sm text-violet-900">
            <span class="font-bold">⏰ El cliente la quiere más tarde</span><br>
            <span class="text-xs">Queda cobrada y en espera; el responsable la envía a cocina cuando toque prepararla.</span>
          </span>
        </label>

        <p v-if="aviso && metodo" class="text-red-500 text-sm mb-3">{{ aviso }}</p>
        <p v-if="errorMsg" class="text-red-500 text-sm mb-3">{{ errorMsg }}</p>

        <div class="flex gap-3">
          <button type="button" @click="$emit('cerrar')" :disabled="enviando"
            class="flex-1 border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl hover:bg-gray-50">
            Volver
          </button>
          <button type="button" @click="enviar" :disabled="!!aviso || enviando"
            class="flex-1 bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl transition disabled:opacity-40">
            {{ enviando ? 'Guardando...' : prepararDespues ? '💵 Cobrar y dejar en espera' : '🍳 Enviar a cocina' }}
          </button>
        </div>
      </template>

      <!-- ───── Enviada ───── -->
      <template v-else>
        <div class="text-center">
          <div class="text-5xl mb-2">{{ retenida ? '⏰' : '✅' }}</div>
          <p class="font-black text-lg text-gray-800">{{ retenida ? 'Cobrada: queda en espera' : 'Enviada a cocina' }}</p>
          <p class="text-sm text-gray-500 mb-3">{{ enviada.numero_orden }} · {{ enviada.cliente_nombre }}</p>
          <p v-if="retenida" class="text-xs text-violet-800 bg-violet-50 border border-violet-200 rounded-xl px-3 py-2 mb-3 text-left">
            No va a Cocina todavía: el responsable la envía cuando toque prepararla. El ticket sale entonces.
          </p>
        </div>
        <div v-if="enviada.metodo_pago === 'efectivo'" class="bg-green-50 border border-green-200 rounded-xl p-3 mb-3 text-sm">
          <p v-if="enviada.dinero_recibido" class="flex justify-between">
            <span>Recibido</span><span class="font-bold">{{ formatQ(enviada.dinero_recibido) }}</span>
          </p>
          <p v-if="enviada.dinero_recibido" class="flex justify-between font-black">
            <span class="text-green-700">Vuelto (lo prepara el cajero)</span>
            <span class="text-green-600">{{ formatQ(enviada.vuelto || 0) }}</span>
          </p>
          <p class="text-xs text-amber-700 mt-1">
            💵 Guarda el efectivo y entrégalo al cajero desde "Efectivo en mano".
          </p>
        </div>
        <div class="flex flex-col gap-3">
          <!-- En efectivo el ticket sale al confirmar el pago (2026-12-19) -->
          <p v-if="!retenida && ticketAlConfirmarPago(enviada)"
            class="text-sm font-semibold text-gray-600 bg-gray-50 border border-gray-200 rounded-xl px-3 py-3 text-center">
            {{ TEXTO_TICKET_AL_CONFIRMAR }}
          </p>
          <button v-else-if="!retenida" type="button" @click="impresion.imprimir(enviada)" :disabled="impresion.enviando"
            class="bg-gray-800 hover:bg-gray-900 text-white font-bold py-3 rounded-xl flex items-center justify-center gap-2 disabled:opacity-60">
            🖨️ Imprimir ticket
          </button>
          <EstadoImpresionTicket :impresion="impresion" class="text-center" />
          <button type="button" @click="$emit('cerrar')"
            class="bg-orange-500 hover:bg-orange-600 text-white font-bold py-3 rounded-xl">
            Listo
          </button>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup>
// Cobro de una orden en espera cuando el cliente llega (migración 023):
// método de pago, "paga con" en efectivo y POST /enviar-cocina. Desde ahí la
// orden sigue el flujo de siempre. Con tarjeta o transferencia el ticket se
// imprime como en Nueva orden; en efectivo sale cuando el responsable
// confirma el pago (2026-12-19).
import { computed, onUnmounted, reactive, ref } from 'vue'
import { useAuthStore } from '@/store/index'
import api from '@/services/api'
import { normalizarError } from '@/services/impresion.js'
import { formatQ } from '@/utils/moneda.js'
import { cuerpoEnvio, errorEnvio, metodosPara, vueltoEnvio } from '@/utils/ordenEnEspera.js'
import { useImpresionTicket } from '@/utils/impresionTicket.js'
import { TEXTO_TICKET_AL_CONFIRMAR, ticketAlConfirmarPago } from '@/permisos.js'
import EstadoImpresionTicket from '@/components/EstadoImpresionTicket.vue'

const props = defineProps({
  orden: { type: Object, required: true },
})
const emit = defineEmits(['cerrar', 'enviada'])

const auth = useAuthStore()
const metodos = computed(() => metodosPara(auth.user))
const billetes = [20, 50, 100, 200]

const metodo = ref('')
const recibido = ref('')
const enviando = ref(false)
const errorMsg = ref('')
const enviada = ref(null)
const prepararDespues = ref(false)
// Cobrada pero retenida: su ticket sale cuando el responsable la envía.
const retenida = computed(() => enviada.value?.estado === 'en_espera')
const impresion = reactive(useImpresionTicket())
onUnmounted(() => impresion.limpiar())

const vuelto = computed(() => vueltoEnvio(props.orden.total, recibido.value))
const aviso = computed(() => errorEnvio({ metodo: metodo.value, recibido: recibido.value, total: props.orden.total }))

async function enviar() {
  if (aviso.value || enviando.value) return
  enviando.value = true
  errorMsg.value = ''
  try {
    const { data } = await api.post(`/api/ordenes/${props.orden.id}/enviar-cocina`,
      cuerpoEnvio(metodo.value, recibido.value, prepararDespues.value))
    enviada.value = data
    emit('enviada', data)
  } catch (e) {
    errorMsg.value = normalizarError(e).mensaje || 'No se pudo enviar la orden a cocina'
  } finally {
    enviando.value = false
  }
}
</script>
