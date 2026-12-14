// Carrito de Nueva orden: líneas por combinación elegida y edición de una
// línea sin agregar otra (pedido de Centro, 2026-12-13). Sin dependencias.

// Agrupa los componentes elegidos (pueden traer el mismo item_id repetido,
// p.ej. 2x Arroz de las guarniciones de un combo) en "2x Arroz con Verduras"
// en vez de listar el nombre duplicado.
export function etiquetaComponentesElegidos(componentesSeleccionados) {
  const conteo = new Map()
  for (const c of componentesSeleccionados) {
    conteo.set(c.item_id, { nombre: c.nombre, cantidad: (conteo.get(c.item_id)?.cantidad || 0) + 1 })
  }
  return [...conteo.values()].map(({ nombre, cantidad }) => (cantidad > 1 ? `${cantidad}x ${nombre}` : nombre))
}

// Línea del carrito (con cantidad 1) para un producto y lo elegido. La clave
// identifica la combinación: la misma elección suma en la misma línea.
export function armarEntrada(item, tipoPieza, componentesSeleccionados = []) {
  const sufijoPieza = tipoPieza ? `-${tipoPieza}` : ''
  const sufijoElegidos = componentesSeleccionados.length
    ? '-' + componentesSeleccionados.map((c) => c.item_id).sort((a, b) => a - b).join('.')
    : ''
  const cartKey = `item-${item.id}${sufijoPieza}${sufijoElegidos}`
  const extra = [tipoPieza, ...etiquetaComponentesElegidos(componentesSeleccionados)].filter(Boolean).join(', ')
  const nombre = extra ? `${item.nombre} (${extra})` : item.nombre
  return {
    cartKey, id: item.id, nombre, precio: item.precio, cantidad: 1,
    tipoPieza: tipoPieza || null,
    componentesSeleccionados,
  }
}

// Agrega una unidad: suma en la línea con la misma combinación o crea otra.
export function agregarEntrada(cart, nueva) {
  const existente = cart.find((i) => i.cartKey === nueva.cartKey)
  if (existente) {
    existente.cantidad++
    return cart
  }
  return [...cart, nueva]
}

// Cambia lo elegido de una línea (todas sus unidades) en el mismo lugar del
// carrito. Si la nueva combinación ya está en otra línea, se suman en esa.
// Devuelve el carrito nuevo; sin la línea anterior, lo devuelve igual.
export function reemplazarEntrada(cart, cartKeyAnterior, nueva) {
  const idx = cart.findIndex((i) => i.cartKey === cartKeyAnterior)
  if (idx === -1) return cart
  const { cantidad } = cart[idx]
  if (nueva.cartKey !== cartKeyAnterior) {
    const igual = cart.find((i) => i.cartKey === nueva.cartKey)
    if (igual) {
      return cart
        .filter((_, i) => i !== idx)
        .map((i) => (i === igual ? { ...i, cantidad: i.cantidad + cantidad } : i))
    }
  }
  return cart.map((i, n) => (n === idx ? { ...nueva, cantidad } : i))
}

// Reparte lo que una línea ya tenía elegido entre los grupos del selector,
// para abrirlo marcado al editar. Cada elección se usa una vez, en el mismo
// orden en que el selector arma la lista al confirmar (radio, opcionales,
// múltiples). Un grupo de radio sin elección que exista en la receta queda
// con su primera opción; un opcional sin elección, desmarcado.
// gruposRadio y gruposMulti: [{ gi, items, max }]; gruposCheckbox: [item].
export function repartirSeleccion({ gruposRadio = [], gruposCheckbox = [], gruposMulti = [] }, seleccion = []) {
  const pendientes = seleccion.map((c) => c.item_id)
  const tomar = (itemId) => {
    const i = pendientes.indexOf(itemId)
    if (i === -1) return false
    pendientes.splice(i, 1)
    return true
  }
  const radio = {}
  const checkbox = {}
  const multi = {}
  for (const g of gruposRadio) {
    const elegido = g.items.find((it) => tomar(it.item_id))
    radio[g.gi] = elegido ? elegido.item_id : (g.items[0]?.item_id ?? null)
  }
  for (const it of gruposCheckbox) {
    checkbox[it.item_id] = tomar(it.item_id)
  }
  for (const g of gruposMulti) {
    const elegidos = []
    for (const it of g.items) {
      while (elegidos.length < (g.max ?? 1) && tomar(it.item_id)) elegidos.push(it)
    }
    multi[g.gi] = elegidos
  }
  return { radio, checkbox, multi }
}
