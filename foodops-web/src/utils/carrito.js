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

// Agrega varias líneas (cada una con su cantidad): cada una suma en la línea
// con la misma combinación o va al final. Devuelve un carrito nuevo.
export function agregarEntradas(cart, entradas) {
  const nuevo = [...cart]
  for (const e of entradas) {
    const i = nuevo.findIndex((x) => x.cartKey === e.cartKey)
    if (i === -1) nuevo.push({ ...e })
    else nuevo[i] = { ...nuevo[i], cantidad: nuevo[i].cantidad + e.cantidad }
  }
  return nuevo
}

// Cambia una línea por lo que se eligió al editarla, en el mismo lugar del
// carrito. nuevas: una entrada (conserva la cantidad de la línea) o una lista
// de entradas con su cantidad (Personalizar con varios: lo elegido puede
// quedar en varias líneas). Lo que quede igual a otra línea se suma en esa.
// Devuelve el carrito nuevo; sin la línea anterior, lo devuelve igual.
export function reemplazarEntrada(cart, cartKeyAnterior, nuevas) {
  const idx = cart.findIndex((i) => i.cartKey === cartKeyAnterior)
  if (idx === -1) return cart
  const lista = Array.isArray(nuevas) ? nuevas : [{ ...nuevas, cantidad: cart[idx].cantidad }]
  const resto = cart.filter((_, i) => i !== idx)
  const enSuLugar = []
  for (const e of lista) {
    const j = resto.findIndex((x) => x.cartKey === e.cartKey)
    if (j !== -1) {
      resto[j] = { ...resto[j], cantidad: resto[j].cantidad + e.cantidad }
      continue
    }
    const k = enSuLugar.findIndex((x) => x.cartKey === e.cartKey)
    if (k !== -1) enSuLugar[k] = { ...enSuLugar[k], cantidad: enSuLugar[k].cantidad + e.cantidad }
    else enSuLugar.push({ ...e })
  }
  return [...resto.slice(0, idx), ...enSuLugar, ...resto.slice(idx)]
}

// ---------------------------------------------------------------------------
// Personalizar con cantidad (pedido de Centro, 2026-12-15): varios iguales
// del mismo producto en una sola ventana. Se elige el total de cada opción
// (3 combos: 2 Pepsi y 1 Mirinda) y se reparte entre las unidades; el ticket
// de papel ya suma los repetidos (consolidar_items), así que Cocina ve los
// mismos totales.
//
// secciones: [{ key, tipo, label, items, min, max }], con tipo
//   radio    elige exactamente 1 por unidad;
//   opcional un solo item, 0 o 1 por unidad (viene marcado);
//   multi    entre min y max por unidad, se puede repetir.
// conteo: { [key]: { [item_id]: cuántos en total } }.
// ---------------------------------------------------------------------------

// Orden en que se arma cada unidad (el mismo de antes: elige 1, opcionales,
// elige N); da el nombre de la línea y a qué grupo va un item repetido.
const ORDEN_ARMADO = { radio: 0, opcional: 1, multi: 2 }
function enOrdenDeArmado(secciones) {
  return [...secciones].sort((a, b) => ORDEN_ARMADO[a.tipo] - ORDEN_ARMADO[b.tipo])
}

// Cuántos caben en total en la sección con esa cantidad de unidades.
export function topeSeccion(seccion, cantidad) {
  return seccion.tipo === 'multi' ? (seccion.max ?? 1) * cantidad : cantidad
}

export function totalSeccion(conteo, seccion) {
  return seccion.items.reduce((n, it) => n + (conteo[seccion.key]?.[it.item_id] || 0), 0)
}

// Conteo al abrir. Sin selección: en cada "elige 1" la primera opción para
// todas las unidades, los opcionales marcados y los "elige N" vacíos. Con
// la selección de una línea (sus componentes repetidos por su cantidad),
// cada elección se usa una vez, en el orden de armado, hasta el tope de su
// sección; un "elige 1" incompleto se completa con su primera opción.
export function conteoInicial(secciones, cantidad, seleccion = null) {
  const conteo = {}
  for (const s of secciones) conteo[s.key] = Object.fromEntries(s.items.map((it) => [it.item_id, 0]))
  if (!seleccion) {
    for (const s of secciones) {
      if (s.tipo === 'radio' && s.items.length) conteo[s.key][s.items[0].item_id] = cantidad
      if (s.tipo === 'opcional') for (const it of s.items) conteo[s.key][it.item_id] = cantidad
    }
    return conteo
  }
  const pendientes = seleccion.map((c) => c.item_id)
  for (const s of enOrdenDeArmado(secciones)) {
    let libre = topeSeccion(s, cantidad)
    for (const it of s.items) {
      let i = pendientes.indexOf(it.item_id)
      while (libre > 0 && i !== -1) {
        pendientes.splice(i, 1)
        conteo[s.key][it.item_id]++
        libre--
        i = pendientes.indexOf(it.item_id)
      }
    }
    if (s.tipo === 'radio' && s.items.length && libre > 0) conteo[s.key][s.items[0].item_id] += libre
  }
  return conteo
}

function opcionConMas(seccion, c) {
  return seccion.items.reduce((m, it) => ((c[it.item_id] || 0) > (c[m.item_id] || 0) ? it : m), seccion.items[0])
}

// Al cambiar la cantidad de "de" a "a" unidades. Si lo elegido es lo mismo
// para cada unidad (todo divisible entre "de"), se escala: 1 combo con Pepsi,
// Arroz y Papas pasa a 3 Pepsi, 3 Arroz y 3 Papas. Si no, cada "elige 1"
// queda con "a" en total (sube o baja la opción con más) y lo demás se
// recorta a su nuevo tope, quitando de la opción con más.
export function cambiarCantidad(secciones, conteo, de, a) {
  const nuevo = {}
  for (const s of secciones) {
    const c = { ...(conteo[s.key] || {}) }
    nuevo[s.key] = c
    if (!s.items.length) continue
    const valores = s.items.map((it) => c[it.item_id] || 0)
    if (de > 0 && valores.every((v) => v % de === 0)) {
      for (const it of s.items) c[it.item_id] = ((c[it.item_id] || 0) / de) * a
      continue
    }
    let total = valores.reduce((x, y) => x + y, 0)
    const tope = topeSeccion(s, a)
    while (total > tope) {
      c[opcionConMas(s, c).item_id]--
      total--
    }
    if (s.tipo === 'radio') {
      while (total < a) {
        c[opcionConMas(s, c).item_id]++
        total++
      }
    }
  }
  return nuevo
}

// Por qué no se puede confirmar, o null.
export function errorConteo(secciones, conteo, cantidad) {
  for (const s of secciones) {
    const total = totalSeccion(conteo, s)
    if (s.tipo === 'radio' && s.items.length && total !== cantidad) {
      return `${s.label}: elige ${cantidad} (llevas ${total})`
    }
    if (s.tipo === 'multi') {
      const min = (s.min ?? 0) * cantidad
      const max = topeSeccion(s, cantidad)
      if (total < min) return `${s.label}: elige al menos ${min} (llevas ${total})`
      if (total > max) return `${s.label}: máximo ${max} (llevas ${total})`
    }
    if (s.tipo === 'opcional' && total > cantidad) return `${s.label}: máximo ${cantidad}`
  }
  return null
}

// Reparte el total de cada opción entre las unidades, uno a cada una por
// turno y en el orden de las opciones: cada unidad queda con 1 de cada
// "elige 1" y entre min y max de cada "elige N". Devuelve una lista de
// componentes por unidad.
export function repartirPorUnidad(secciones, conteo, cantidad) {
  const unidades = Array.from({ length: cantidad }, () => [])
  for (const s of enOrdenDeArmado(secciones)) {
    let k = 0
    for (const it of s.items) {
      for (let n = 0; n < (conteo[s.key]?.[it.item_id] || 0); n++) {
        unidades[k % cantidad].push(it)
        k++
      }
    }
  }
  return unidades
}

// Líneas del carrito para esas unidades: las que quedaron iguales van juntas.
export function entradasDesdeUnidades(item, tipoPieza, unidades) {
  let entradas = []
  for (const u of unidades) entradas = agregarEntrada(entradas, armarEntrada(item, tipoPieza, u))
  return entradas
}
