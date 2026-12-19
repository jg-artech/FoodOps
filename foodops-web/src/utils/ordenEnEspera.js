// Orden en espera (migración 023): el cliente pasa a recogerla y paga al
// llegar. No va a Cocina hasta que un vendedor de la tienda (cualquiera, no
// solo quien la tomó) o el responsable la cobra y la envía
// (POST /api/ordenes/{id}/enviar-cocina).
import { ROLES_ENVIAR_EN_ESPERA_AJENA, ROLES_LIBERAR_ESPERA, ROLES_SIN_COBRO_EFECTIVO, tieneRol } from '../permisos.js'

export const METODOS_PAGO = [
  { value: 'efectivo',      label: 'Efectivo',      emoji: '💵' },
  { value: 'tarjeta',       label: 'Tarjeta',       emoji: '💳' },
  { value: 'transferencia', label: 'Transferencia', emoji: '📱' },
]

// Admin y gerente general no cobran en efectivo (el backend responde 422).
export function metodosPara(usuario) {
  return tieneRol(usuario, ROLES_SIN_COBRO_EFECTIVO)
    ? METODOS_PAGO.filter((m) => m.value !== 'efectivo')
    : METODOS_PAGO
}

export function estaEnEspera(orden) {
  return orden?.estado === 'en_espera'
}

// En espera ya cobrada: el cliente pagó y la quiere más tarde.
export function estaPagada(orden) {
  return !!orden?.estado_cobro && orden.estado_cobro !== 'en_espera'
}

function esPropia(usuario, orden) {
  return orden.tomada_por != null && orden.tomada_por === usuario.user_id
}

// La cobra y la envía (o la deja cobrada en espera) quien la tomó, cualquier
// vendedor de la tienda o un responsable (403 a cocina y reparto); solo
// mientras no esté cobrada.
export function puedeEnviarACocina(usuario, orden) {
  if (!usuario?.rol || !estaEnEspera(orden) || estaPagada(orden)) return false
  return esPropia(usuario, orden) || tieneRol(usuario, ROLES_ENVIAR_EN_ESPERA_AJENA)
}

// En la tarjeta: las que esperan pago, todos los que pueden cobrarlas (el
// vendedor también las de otros, 2026-12-19); las ya pagadas que el cliente
// quiere más tarde, quien la tomó y el responsable, que es quien las envía.
function laVe(usuario, orden) {
  if (!usuario?.rol) return false
  if (!estaPagada(orden)) return puedeEnviarACocina(usuario, orden)
  return esPropia(usuario, orden) || tieneRol(usuario, ROLES_LIBERAR_ESPERA)
}

// Ya cobrada, la envía a cocina el responsable cuando él decide.
export function puedeLiberar(usuario, orden) {
  return estaEnEspera(orden) && estaPagada(orden) && tieneRol(usuario, ROLES_LIBERAR_ESPERA)
}

// Las que ve el usuario en la tarjeta del POS, cobradas o no. Las más
// viejas primero: ese cliente lleva más tiempo de haber llamado.
export function enEsperaVisibles(ordenes, usuario) {
  return (ordenes || [])
    .filter((o) => estaEnEspera(o) && laVe(usuario, o))
    .sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)))
}

// Motivo por el que no se puede enviar, o '' si se puede.
export function errorEnvio({ metodo, recibido, total }) {
  if (!metodo) return 'Elige cómo paga el cliente'
  if (metodo !== 'efectivo') return ''
  if (recibido === '' || recibido == null) return ''
  const r = Number(recibido)
  if (!Number.isFinite(r) || r < 0) return 'Monto recibido inválido'
  if (r < Number(total)) return 'El efectivo recibido no alcanza para el total'
  return ''
}

export function vueltoEnvio(total, recibido) {
  if (recibido === '' || recibido == null) return 0
  return Math.round((Number(recibido) - Number(total)) * 100) / 100
}

// Cuerpo de POST /enviar-cocina: "paga con" solo en efectivo; con
// prepararDespues queda en espera, ya cobrada.
export function cuerpoEnvio(metodo, recibido, prepararDespues = false) {
  const body = { metodo_pago: metodo, preparar_despues: !!prepararDespues }
  if (metodo === 'efectivo' && recibido !== '' && recibido != null) {
    body.dinero_recibido = Number(recibido).toFixed(2)
  }
  return body
}
