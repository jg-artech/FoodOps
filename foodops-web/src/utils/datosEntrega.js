// Datos de entrega (2026-12-15): teléfono y dirección de una orden a
// domicilio o de un cliente que pasa a recoger se corrigen hasta que la
// orden se entrega (PUT /api/ordenes/{id}/datos-entrega).
import { ROLES_CONFIRMAR_COBRO, tieneRol } from '../permisos.js'

// Domicilio, o pasa a recoger (en espera o ya enviada a cocina).
export function tieneDatosEntrega(orden) {
  return orden?.es_domicilio === true || orden?.estado === 'en_espera' || !!orden?.enviada_cocina_at
}

// El vendedor corrige las que tomó; el responsable y gerencia, cualquiera.
export function puedeEditarEntrega(usuario, orden) {
  if (!usuario?.rol || !tieneDatosEntrega(orden)) return false
  if (['entregado', 'cancelado'].includes(orden.estado)) return false
  if (tieneRol(usuario, ROLES_CONFIRMAR_COBRO)) return true
  return usuario.rol === 'tomador_orden' && orden.tomada_por != null && orden.tomada_por === usuario.user_id
}

// Motivo por el que no se puede guardar, o '' si se puede.
export function errorEntrega({ telefono, direccion, domicilio }) {
  if (!String(telefono ?? '').trim()) return 'El teléfono es obligatorio'
  if (domicilio && !String(direccion ?? '').trim()) return 'La dirección es obligatoria'
  return ''
}

export function cuerpoEntrega({ telefono, direccion, domicilio }) {
  const body = { cliente_telefono: String(telefono ?? '').trim() }
  if (domicilio) body.cliente_direccion = String(direccion ?? '').trim()
  return body
}
