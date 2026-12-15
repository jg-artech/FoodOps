// Envío a cocina de una orden en espera ya cobrada (POST /liberar-cocina):
// lo decide el responsable cuando el cliente la quiere más tarde. Con agente
// el papel lo encola el servidor; sin impresora se imprime desde el navegador.
import { reactive, ref } from 'vue'
import api from '@/services/api'
import { normalizarError } from '@/services/impresion.js'
import { useImpresionTicket } from '@/utils/impresionTicket.js'

export function useLiberarCocina() {
  const impresion = reactive(useImpresionTicket())
  const enviandoId = ref(null)

  async function liberar(orden) {
    const ok = window.confirm(
      `¿Enviar a cocina la orden ${orden.numero_orden} de ${orden.cliente_nombre || 'cliente'}? Cocina empieza a prepararla.`,
    )
    if (!ok) return null
    enviandoId.value = orden.id
    try {
      const { data } = await api.post(`/api/ordenes/${orden.id}/liberar-cocina`)
      if (data.impresion === 'sin_impresora') impresion.imprimir(data)
      if (data.impresion === 'error') alert('Se envió a cocina, pero el ticket no salió: reimprímelo desde Órdenes.')
      return data
    } catch (e) {
      alert(normalizarError(e).mensaje || 'No se pudo enviar la orden a cocina')
      return null
    } finally {
      enviandoId.value = null
    }
  }

  return { impresion, enviandoId, liberar }
}
