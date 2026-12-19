// Listas de roles de impresión y cobro: copia EXACTA de las del backend, en
// un solo lugar del frontend. Si cambian allá, cambian aquí.
// La autorización real es siempre la del backend; esto solo decide qué
// botones mostrar para no ofrecer acciones que devolverían 403.

// router_impresion.py: ROLES_IMPRESION_TICKET
export const ROLES_IMPRESION_TICKET = [
  'tomador_orden', 'resp_tienda', 'gerente_punto',
  'gerente_general', 'admin',
]

// router_impresion.py: ROLES_ABRIR_CAJON (tomador_orden fuera a propósito)
export const ROLES_ABRIR_CAJON = [
  'resp_tienda', 'gerente_punto', 'gerente_general', 'admin',
]

// router_impresion.py: ROLES_ESTADO_AGENTE (indicador del agente)
export const ROLES_ESTADO_AGENTE = [
  'resp_tienda', 'gerente_punto', 'gerente_general', 'admin',
]

// router_ordenes.py: _ROLES_CONFIRMAR_COBRO. A diferencia de ROLES_CAJA
// (caja financiera/gastos/fondos), gerente_punto SÍ confirma cobros - ver
// docs/AUDITORIA_COBRO_EFECTIVO.md.
export const ROLES_CONFIRMAR_COBRO = [
  'resp_tienda', 'gerente_punto', 'gerente_general', 'admin',
]

// router_ordenes.py: ROLES_ENVIAR_EN_ESPERA_AJENA. Además de quien la tomó,
// cobran y envían a cocina una orden en espera (el cliente llegó a pagar):
// cualquier vendedor de la tienda, porque el cliente llega con cualquiera
// (decisión de Jorge, 2026-12-19), y el responsable.
export const ROLES_ENVIAR_EN_ESPERA_AJENA = [
  'tomador_orden', 'resp_tienda', 'gerente_punto', 'gerente_general', 'admin',
]

// router_ordenes.py: ROLES_LIBERAR_ESPERA. Envían a cocina una orden en
// espera ya cobrada (el cliente pagó y la quiere más tarde).
export const ROLES_LIBERAR_ESPERA = [
  'resp_tienda', 'gerente_punto', 'gerente_general', 'admin',
]

// router_ordenes.py: _ROLES_CANCELAR_COCINA (los mismos que confirman cobros).
// Cancelan con motivo y contraseña, en cocina y en Órdenes (POS).
export const ROLES_CANCELAR_COCINA = ROLES_CONFIRMAR_COBRO

// core/permisos_ordenes.py: ROLES_VER_ORDENES_TODAS_FECHAS. En Órdenes
// eligen entre las de hoy y las de todas las fechas; los demás, solo hoy.
export const ROLES_VER_ORDENES_TODAS_FECHAS = [
  'resp_tienda', 'gerente_punto', 'gerente_general', 'admin',
]

// ¿El rol de la sesión actual está en la lista?
export function tieneRol(usuario, roles) {
  return !!usuario?.rol && roles.includes(usuario.rol)
}

// _ROLES_GERENCIA (router_abastecimiento.py, router_config.py, router_caja.py...):
// reglas de abastecimiento, puntos de venta y usuarios.
export const ROLES_GERENCIA = ['gerente_general', 'admin']

// core/permisos_ordenes.py: quién cambia el estado de cocina por PUT /status.
// El repartidor solo marca entregado; el vendedor, nada.
export const ROLES_MARCAR_LISTO = [
  'cocinero', 'resp_tienda', 'gerente_punto', 'gerente_general', 'admin',
]
export const ROLES_MARCAR_ENTREGADO = ['repartidor', ...ROLES_MARCAR_LISTO]

// core/permisos_ordenes.py: ROLES_SOLO_ORDENES_DE_HOY. En el frontend, estos
// roles solo navegan por el POS (RUTAS_SOLO_POS); el resto lo bloquea el backend.
export const ROLES_SOLO_POS = ['tomador_orden']
export const RUTAS_SOLO_POS = ['/pos', '/pos/nueva-orden', '/pos/ordenes']

// Repartidor (2026-12-19, decisión de Jorge): solo ve su pantalla, donde
// entrega al responsable el efectivo de las órdenes a domicilio
// (router_entregas_efectivo.py: ROL_REPARTIDOR).
export const ROLES_SOLO_REPARTO = ['repartidor']
export const RUTAS_SOLO_REPARTO = ['/reparto']

// router_caja.py / router_stock.py: _ROLES_TIENDA (caja, gastos, inventario).
export const ROLES_CAJA = ['resp_tienda', 'gerente_general', 'admin']

// Cobro en efectivo por lote (migración 019): admin y gerente general no
// cobran en efectivo (core/permisos_ordenes.py: ROLES_SIN_COBRO_EFECTIVO).
export const ROLES_SIN_COBRO_EFECTIVO = ['gerente_general', 'admin']

// Marca el vuelto entregado al cliente: quien entrega el paquete
// (ROLES_MARCAR_VUELTO_ENTREGADO = ROLES_MARCAR_ENTREGADO).
export const ROLES_MARCAR_VUELTO_ENTREGADO = ROLES_MARCAR_ENTREGADO

// router_abastecimiento.py: _ROLES_CENTRAL.
export const ROLES_CENTRAL = ['gerente_central', 'gerente_general', 'admin']

// core/permisos_ordenes.py: ROLES_SOLO_IMPORTES_PROPIOS. La API les oculta
// los importes de las órdenes que no tomaron ellos.
export const ROLES_SOLO_IMPORTES_PROPIOS = ['tomador_orden']

// router_ordenes.py: ticket_espera_confirmacion. Orden de un cliente que
// pasa a recoger (en espera o enviada a cocina desde ahí) con el pago sin
// confirmar: nadie imprime su ticket; sale una sola vez cuando el
// responsable confirma el efectivo (decisión de Jorge, 2026-12-19). Con
// tarjeta o transferencia queda cobrada al cobrarla. Domicilio no entra:
// quien la tomó imprime su ticket.
export const TEXTO_TICKET_AL_CONFIRMAR = '🧾 El ticket sale cuando el responsable confirma el pago.'
export function ticketAlConfirmarPago(orden) {
  if (!orden) return false
  const pasaARecoger = orden.estado === 'en_espera' || !!orden.enviada_cocina_at
  return pasaARecoger && orden.estado_cobro !== 'cobrada'
}

// Botón de reimprimir ticket en listados de órdenes. El vendedor solo
// reimprime las órdenes que tomó él: en las ajenas no recibe importes y el
// ticket saldría en Q0.00. Los demás roles, cualquier orden.
export function puedeReimprimir(usuario, orden) {
  if (!usuario?.rol || ticketAlConfirmarPago(orden)) return false
  if (!tieneRol(usuario, ROLES_SOLO_IMPORTES_PROPIOS)) return true
  return orden?.tomada_por != null && orden.tomada_por === usuario.user_id
}

// Pantalla de inicio según el rol.
export function rutaInicio(usuario) {
  if (tieneRol(usuario, ROLES_SOLO_REPARTO)) return '/reparto'
  return tieneRol(usuario, ROLES_SOLO_POS) ? '/pos' : '/dashboard'
}

// core/permisos_ordenes.py: responsable de cocina (PUT /responsable-cocina).
// Sin vínculo entre usuario y personal: el cocinero elige a cualquier persona
// activa de su tienda, pero solo si la orden aún no tiene responsable.
// Reasignar es de gerencia.
export const ROLES_ASIGNAR_RESPONSABLE = ROLES_MARCAR_LISTO
export const ROLES_REASIGNAR_RESPONSABLE = ['resp_tienda', 'gerente_punto', 'gerente_general', 'admin']

// core/permisos_ordenes.py: ROLES_ADMINISTRAR_PERSONAL_COCINA.
export const ROLES_ADMINISTRAR_PERSONAL_COCINA = ['resp_tienda', 'gerente_general', 'admin']

// Estados en los que ya no se cambia el responsable (el backend responde 409).
const ESTADOS_SIN_CAMBIO_DE_RESPONSABLE = ['listo', 'entregado', 'cancelado']

// ¿Puede elegir o cambiar el responsable de esta orden? El cocinero, solo si
// la orden no tiene responsable; gerencia, siempre que no esté cerrada.
export function puedeElegirResponsable(usuario, orden) {
  if (!tieneRol(usuario, ROLES_ASIGNAR_RESPONSABLE)) return false
  if (ESTADOS_SIN_CAMBIO_DE_RESPONSABLE.includes(orden?.estado)) return false
  if (orden?.responsable_cocina == null) return true
  return tieneRol(usuario, ROLES_REASIGNAR_RESPONSABLE)
}

// ¿Falta el responsable para marcar listo o entregado? Las órdenes anteriores
// a la migración 016 (exige_responsable_cocina = false) no lo necesitan.
export function faltaResponsable(orden) {
  return orden?.exige_responsable_cocina === true && orden?.responsable_cocina == null
}

// Domicilio en efectivo (2026-12-15): el piloto cobra al dejar la orden y
// trae el dinero después, así que la orden se libera sin cobro confirmado.
export function cobraAlEntregar(orden) {
  return orden?.es_domicilio === true && orden?.metodo_pago === 'efectivo'
}

// ¿Falta el cobro para marcar listo o entregado? Sin estado_cobro = cobrada
// la orden no se libera, en ningún método de pago (el backend responde 409),
// salvo domicilio en efectivo (cobraAlEntregar). En efectivo pasa a cobrada
// al confirmarse la entrega del vendedor.
export function faltaCobro(orden) {
  return orden?.estado_cobro !== 'cobrada' && !cobraAlEntregar(orden)
}
