<template>
  <!-- El paso de productos usa más ancho para la cuadrícula en horizontal -->
  <div class="mx-auto px-4 py-6" :class="step === 2 ? 'max-w-5xl' : 'max-w-2xl'">

    <!-- Barra de progreso -->
    <div class="flex items-center justify-between mb-5">
      <button @click="goBack" class="text-gray-500 hover:text-gray-700 text-sm">← Volver</button>
      <div class="flex gap-1.5">
        <span v-for="i in 4" :key="i" class="h-2 rounded-full transition-all"
          :class="[step >= i ? 'bg-orange-500' : 'bg-gray-200', step === i ? 'w-8' : 'w-4']" />
      </div>
      <span class="text-xs text-gray-400">{{ step }}/4</span>
    </div>

    <!-- ───── PASO 1: Tipo de cliente ───── -->
    <div v-if="step === 1">
      <h2 class="text-xl font-bold text-gray-800 mb-6">¿Cómo deseas ordenar?</h2>
      <div class="grid grid-cols-2 gap-4 mb-6">
        <button @click="form.tipo = 'llevar'"
          class="p-8 rounded-2xl border-2 text-center transition-all"
          :class="form.tipo === 'llevar' ? 'border-orange-500 bg-orange-50 text-orange-700' : 'border-gray-200 text-gray-600 hover:border-orange-300'">
          <div class="text-4xl mb-2">🥡</div>
          <div class="font-bold text-lg">Para llevar</div>
        </button>
        <button @click="form.tipo = 'domicilio'"
          class="p-8 rounded-2xl border-2 text-center transition-all"
          :class="form.tipo === 'domicilio' ? 'border-orange-500 bg-orange-50 text-orange-700' : 'border-gray-200 text-gray-600 hover:border-orange-300'">
          <div class="text-4xl mb-2">🏠</div>
          <div class="font-bold text-lg">Domicilio</div>
        </button>
        <!-- Pasa a recoger y paga al llegar (migración 023): la orden queda en
             espera y no va a Cocina hasta que se cobra. -->
        <button @click="form.tipo = 'recoger'"
          class="col-span-2 p-4 rounded-2xl border-2 text-center transition-all"
          :class="form.tipo === 'recoger' ? 'border-violet-500 bg-violet-50 text-violet-700' : 'border-gray-200 text-gray-600 hover:border-violet-300'">
          <div class="font-bold text-lg">📞 Pasa a recoger y paga al llegar</div>
          <div class="text-xs opacity-80">Queda en espera: no va a Cocina hasta que el cliente pague</div>
        </button>
      </div>

      <transition name="slide">
        <div v-if="form.tipo === 'recoger'" class="space-y-3 mb-6">
          <div>
            <label class="block text-sm font-medium text-gray-700 mb-1">Nombre cliente *</label>
            <input v-model="form.cliente_nombre" type="text" placeholder="Juan Pérez" autocomplete="off"
              class="w-full border border-gray-300 rounded-xl px-3 py-3 focus:outline-none focus:ring-2 focus:ring-violet-400" />
          </div>
          <div>
            <label class="block text-sm font-medium text-gray-700 mb-1">Teléfono *</label>
            <input v-model="form.cliente_telefono" type="tel" placeholder="5000-0000" autocomplete="off"
              class="w-full border border-gray-300 rounded-xl px-3 py-3 focus:outline-none focus:ring-2 focus:ring-violet-400" />
          </div>
        </div>
      </transition>

      <transition name="slide">
        <div v-if="form.tipo === 'domicilio'" class="space-y-3 mb-6">
          <div>
            <label class="block text-sm font-medium text-gray-700 mb-1">Nombre cliente *</label>
            <input v-model="form.cliente_nombre" type="text" placeholder="Juan Pérez" autocomplete="off"
              class="w-full border border-gray-300 rounded-xl px-3 py-3 focus:outline-none focus:ring-2 focus:ring-orange-400" />
          </div>
          <div>
            <label class="block text-sm font-medium text-gray-700 mb-1">Teléfono *</label>
            <input v-model="form.cliente_telefono" type="tel" placeholder="5000-0000" autocomplete="off"
              class="w-full border border-gray-300 rounded-xl px-3 py-3 focus:outline-none focus:ring-2 focus:ring-orange-400" />
          </div>
          <div>
            <label class="block text-sm font-medium text-gray-700 mb-1">Dirección *</label>
            <input v-model="form.cliente_direccion" type="text" placeholder="Zona 3, San Lucas" autocomplete="off"
              class="w-full border border-gray-300 rounded-xl px-3 py-3 focus:outline-none focus:ring-2 focus:ring-orange-400" />
          </div>
        </div>
      </transition>

      <button @click="step = 2" :disabled="!canStep1"
        class="w-full bg-orange-500 hover:bg-orange-600 text-white font-bold py-4 rounded-xl text-lg transition disabled:opacity-40">
        Siguiente →
      </button>
    </div>

    <!-- ───── PASO 2: Seleccionar productos ───── -->
    <!-- El espacio de la barra fija lo reserva el body (ver reservarEspacioBarra) -->
    <div v-if="step === 2" class="pb-4">
      <h2 class="text-xl font-bold text-gray-800 mb-1">Seleccionar productos</h2>
      <!-- Quién atiende y en qué tienda, en una sola línea -->
      <p class="text-sm text-gray-600 truncate" :title="`${auth.user?.username} · ${nombreTiendaPos}`">
        👤 Atiende: <span class="font-semibold">{{ auth.user?.username }}</span>
        · 🏪 <span class="font-semibold">{{ nombreTiendaPos }}</span>
      </p>
      <p class="text-sm text-gray-400 mb-5">Toca [+] para agregar</p>
      <div v-if="estadoMenu.error" class="bg-red-50 border border-red-200 text-red-700 text-sm rounded-xl px-4 py-3 mb-4 flex items-center justify-between gap-3">
        <span>{{ estadoMenu.error }}{{ menuItems.length ? ' (se muestra el último cargado)' : '' }}</span>
        <button @click="cargarMenu({ forzar: true })" class="shrink-0 font-semibold underline">Reintentar</button>
      </div>
      <p v-else-if="!estadoMenu.cargado && estadoMenu.cargando" class="text-sm text-gray-400 mb-4">Cargando menú…</p>

      <div v-for="cat in categorias" :key="cat.key" class="mb-6">
        <h3 class="text-xs font-bold text-gray-500 uppercase tracking-wider mb-3">{{ cat.label }}</h3>
        <div class="grid-productos gap-3">
          <div v-for="item in itemsPorCategoria(cat.key)" :key="item.id"
            class="bg-white border border-gray-200 rounded-xl p-3 shadow-sm flex flex-col">
            <div class="text-2xl mb-1">{{ item.emoji }}</div>
            <p class="font-semibold text-gray-800 text-sm leading-tight">{{ item.nombre }}</p>
            <p v-if="item.contenido" class="text-xs text-gray-400 mt-0.5 leading-tight">{{ item.contenido }}</p>
            <p class="text-orange-500 font-bold mt-1 mb-2">{{ formatQ(item.precio) }}</p>
            <div class="flex items-center justify-between mt-auto">
              <button @click="quitarItem(item)"
                :aria-label="'Quitar ' + item.nombre"
                class="w-11 h-11 rounded-full bg-gray-100 hover:bg-gray-200 font-bold flex items-center justify-center text-xl">−</button>
              <span class="font-bold text-base w-6 text-center">{{ getTotalQty(item.id) }}</span>
              <button @click="agregarItem(item)"
                :aria-label="'Agregar ' + item.nombre"
                class="w-11 h-11 rounded-full bg-orange-500 hover:bg-orange-600 text-white font-bold flex items-center justify-center text-xl">+</button>
            </div>
          </div>
        </div>
      </div>

      <!-- Barra fija: artículos, total y Revisar, siempre a mano -->
      <div class="fixed inset-x-0 bottom-0 z-40 bg-white shadow-[0_-1px_0_rgba(0,0,0,0.08),0_-4px_12px_rgba(0,0,0,0.08)] pb-[env(safe-area-inset-bottom)]">
        <div class="max-w-5xl mx-auto h-16 px-4 flex items-center justify-between gap-3">
          <div class="min-w-0">
            <!-- Por qué Revisar está deshabilitado, en el mismo patrón de errores -->
            <p v-if="cart.length === 0" class="text-red-500 text-sm leading-tight whitespace-nowrap">Agrega productos</p>
            <p v-else class="text-sm text-gray-500 leading-tight whitespace-nowrap">{{ totalItems }} artículo(s)</p>
            <p class="text-xl font-bold text-orange-500 leading-tight whitespace-nowrap">{{ formatQ(totalPrecio) }}</p>
          </div>
          <button @click="step = 3" :disabled="cart.length === 0"
            class="shrink-0 min-h-11 bg-orange-500 hover:bg-orange-600 text-white text-base font-bold px-6 rounded-xl transition disabled:opacity-40">
            Revisar →
          </button>
        </div>
      </div>
    </div>

    <!-- ───── PASO 3: Resumen + requerimientos especiales ───── -->
    <div v-if="step === 3">
      <h2 class="text-xl font-bold text-gray-800 mb-4">Resumen de orden</h2>

      <div class="bg-white border border-gray-200 rounded-2xl p-5 mb-4 shadow-sm">
        <!-- Datos del cliente: "Cambiar" los corrige aquí mismo, como lo elegido
             de un producto (pedido de Centro, 2026-12-15). -->
        <template v-if="!editandoCliente">
          <p class="font-semibold text-gray-700 mb-1">
            {{ form.tipo === 'domicilio' ? `🏠 Domicilio — ${form.cliente_nombre}`
              : enEspera ? `📞 Pasa a recoger — ${form.cliente_nombre}` : '🥡 Para llevar' }}
          </p>
          <div v-if="conDatosCliente" class="text-sm text-gray-400 mb-3 space-y-0.5">
            <p>📞 {{ form.cliente_telefono }}</p>
            <p v-if="form.tipo === 'domicilio'">📍 {{ form.cliente_direccion }}</p>
            <button @click="editandoCliente = true"
              class="mt-1 text-xs font-semibold text-orange-600 border border-orange-300 hover:bg-orange-50 rounded-lg px-2 py-1">
              ✏️ Cambiar
            </button>
          </div>
        </template>
        <div v-else class="space-y-2 mb-3">
          <p class="font-semibold text-gray-700">
            {{ form.tipo === 'domicilio' ? '🏠 Domicilio' : '📞 Pasa a recoger' }}
          </p>
          <div>
            <label class="block text-xs font-medium text-gray-600 mb-0.5" for="resumen-nombre">Nombre cliente *</label>
            <input id="resumen-nombre" v-model="form.cliente_nombre" type="text" autocomplete="off"
              class="w-full border rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-orange-400"
              :class="errorNombre ? 'border-red-300' : 'border-gray-300'" />
          </div>
          <div>
            <label class="block text-xs font-medium text-gray-600 mb-0.5" for="resumen-telefono">Teléfono *</label>
            <input id="resumen-telefono" v-model="form.cliente_telefono" type="tel" autocomplete="off"
              class="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-orange-400" />
          </div>
          <div v-if="form.tipo === 'domicilio'">
            <label class="block text-xs font-medium text-gray-600 mb-0.5" for="resumen-direccion">Dirección *</label>
            <input id="resumen-direccion" v-model="form.cliente_direccion" type="text" autocomplete="off"
              class="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-orange-400" />
          </div>
          <p v-if="!canStep1" class="text-xs text-red-500">
            {{ errorNombre || 'Completa los datos marcados con *' }}
          </p>
          <button @click="editandoCliente = false" :disabled="!canStep1"
            class="text-xs font-semibold text-white bg-orange-500 hover:bg-orange-600 rounded-lg px-3 py-1.5 disabled:opacity-40">
            ✓ Listo
          </button>
        </div>
        <hr class="mb-3">

        <!-- Items del carrito: cantidad con − y +, y "Cambiar" para corregir lo
             elegido de un combo sin agregar otra línea (pedido de Centro, 2026-12-13). -->
        <div class="divide-y divide-gray-100">
          <div v-for="entry in cart" :key="entry.cartKey" class="flex items-center gap-3 py-2 text-sm">
            <div class="flex items-center gap-1 shrink-0">
              <button @click="quitarCartEntry(entry.cartKey)" :aria-label="'Quitar uno de ' + entry.nombre"
                class="w-9 h-9 rounded-full bg-red-100 hover:bg-red-200 text-red-600 text-lg font-bold flex items-center justify-center">−</button>
              <span class="w-6 text-center font-bold text-gray-800">{{ entry.cantidad }}</span>
              <button @click="entry.cantidad++" :aria-label="'Agregar otro ' + entry.nombre"
                class="w-9 h-9 rounded-full bg-orange-100 hover:bg-orange-200 text-orange-600 text-lg font-bold flex items-center justify-center">+</button>
            </div>
            <div class="min-w-0 flex-1">
              <p class="text-gray-700">{{ entry.nombre }}</p>
              <button v-if="puedeCambiarEleccion(entry)" @click="editarCartEntry(entry)"
                class="mt-1 text-xs font-semibold text-orange-600 border border-orange-300 hover:bg-orange-50 rounded-lg px-2 py-1">
                ✏️ Cambiar
              </button>
            </div>
            <span class="font-semibold text-gray-700 shrink-0">{{ formatQ(entry.cantidad * entry.precio) }}</span>
          </div>
        </div>
        <template v-if="esDomicilio">
          <hr class="my-3">
          <CargoEntregaCampo :estado="cargoEntrega" :tope="topeCargo" :es-responsable="esResponsable" />
        </template>
        <hr class="my-3">
        <div v-if="montoEntrega > 0" class="flex justify-between text-sm text-gray-600 mb-1">
          <span>Cargo de entrega</span>
          <span class="font-semibold">{{ formatQ(montoEntrega) }}</span>
        </div>
        <div class="flex justify-between font-bold text-lg">
          <span>TOTAL</span>
          <span class="text-orange-500">{{ formatQ(totalPrecio) }}</span>
        </div>
      </div>

      <!-- Preview de componentes a descontar de inventario -->
      <div v-if="componentesPreview.length" class="bg-blue-50 border border-blue-200 rounded-2xl p-4 mb-4">
        <p class="font-semibold text-blue-800 text-sm mb-2">📦 Al confirmar, se registrarán estos componentes:</p>
        <ul class="text-sm text-blue-700 space-y-0.5">
          <li v-for="c in componentesPreview" :key="c.item_id">
            {{ c.cantidad }} {{ c.unidad || '' }} {{ c.nombre }}
          </li>
        </ul>
      </div>

      <!-- Requerimientos especiales -->
      <div class="bg-amber-50 border border-amber-200 rounded-2xl p-4 mb-4">
        <label class="block font-semibold text-amber-800 mb-2">⚠️ Requerimientos especiales</label>
        <p class="text-xs text-amber-600 mb-2">Instrucciones para cocina (sin picante, extra cebollín, bien cocido...)</p>
        <textarea v-model="form.notas_especiales" rows="3"
          placeholder="Ej: Sin jalapeño en combo, extra cebollín, bien cocido"
          class="w-full border border-amber-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-amber-400 bg-white resize-none"></textarea>
      </div>

      <div class="flex gap-3">
        <button @click="step = 2" class="flex-1 border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl hover:bg-gray-50">
          ← Agregar productos
        </button>
        <!-- En espera no se cobra ahora: se guarda y se cobra al llegar el cliente -->
        <button v-if="enEspera" @click="confirmarOrden" :disabled="loading || editandoCliente || !canStep1"
          class="flex-1 bg-violet-600 hover:bg-violet-700 text-white font-bold py-3 rounded-xl transition disabled:opacity-40">
          {{ loading ? 'Guardando...' : `⏸ Guardar en espera — ${formatQ(totalPrecio)}` }}
        </button>
        <button v-else @click="step = 4" :disabled="!!avisoCargo || editandoCliente"
          class="flex-1 bg-orange-500 hover:bg-orange-600 text-white font-bold py-3 rounded-xl transition disabled:opacity-40">
          Pagar →
        </button>
      </div>
      <p v-if="enEspera && errorMsg" class="text-red-500 text-sm mt-3">{{ errorMsg }}</p>
    </div>

    <!-- ───── PASO 4: Método de pago ───── -->
    <div v-if="step === 4">
      <h2 class="text-xl font-bold text-gray-800 mb-2">¿Cómo paga?</h2>
      <p class="text-2xl font-black text-orange-500 mb-5">Total: {{ formatQ(totalPrecio) }}</p>

      <!-- Nombre obligatorio: el personal llama al cliente con él al entregar -->
      <div class="mb-4">
        <label class="block text-sm font-medium text-gray-700 mb-1">Nombre del cliente *</label>
        <input v-model="form.cliente_nombre" type="text" placeholder="Juan Pérez" autocomplete="off"
          :maxlength="CLIENTE_NOMBRE_MAX + 20"
          class="w-full border rounded-xl px-3 py-3 text-lg focus:outline-none focus:ring-2 focus:ring-orange-400"
          :class="errorNombre ? 'border-red-300' : 'border-gray-300'" />
      </div>

      <div class="space-y-3 mb-4">
        <button v-for="m in metodos" :key="m.value" @click="form.metodo_pago = m.value; form.dinero_recibido = ''"
          class="w-full p-5 border-2 rounded-2xl flex items-center gap-4 transition-all"
          :class="form.metodo_pago === m.value ? 'border-orange-500 bg-orange-50' : 'border-gray-200 hover:border-gray-300'">
          <span class="text-3xl">{{ m.emoji }}</span>
          <span class="font-bold text-xl">{{ m.label }}</span>
        </button>
      </div>

      <!-- Panel de efectivo -->
      <transition name="slide">
        <div v-if="form.metodo_pago === 'efectivo'" class="bg-green-50 border border-green-200 rounded-2xl p-5 mb-4">
          <label class="block text-sm font-bold text-green-800 mb-3">💵 Efectivo recibido</label>
          <div class="flex items-center gap-3 mb-4">
            <span class="text-lg font-bold text-gray-500">Q</span>
            <input v-model.number="form.dinero_recibido" type="number" min="0" step="1"
              placeholder="0.00" autofocus
              class="flex-1 text-3xl font-black text-center border-2 border-green-300 rounded-xl px-4 py-3 focus:outline-none focus:border-green-500 bg-white" />
          </div>

          <!-- Botones rápidos de billetes -->
          <div class="grid grid-cols-4 gap-2 mb-4">
            <button v-for="b in billetes" :key="b" @click="form.dinero_recibido = b"
              class="py-2 rounded-xl text-sm font-bold border-2 transition-all"
              :class="form.dinero_recibido === b ? 'border-green-500 bg-green-500 text-white' : 'border-gray-200 bg-white text-gray-700 hover:border-green-400'">
              {{ formatQ(b) }}
            </button>
          </div>

          <!-- Vuelto -->
          <div v-if="form.dinero_recibido > 0" class="rounded-xl p-4 text-center"
            :class="vuelto >= 0 ? 'bg-white border border-green-300' : 'bg-red-50 border border-red-300'">
            <p class="text-xs font-bold uppercase tracking-wide mb-1"
              :class="vuelto >= 0 ? 'text-green-700' : 'text-red-600'">
              {{ vuelto >= 0 ? 'Vuelto' : '⚠️ Falta' }}
            </p>
            <p class="text-4xl font-black"
              :class="vuelto >= 0 ? 'text-green-600' : 'text-red-500'">
              {{ formatQ(Math.abs(vuelto)) }}
            </p>
          </div>
        </div>
      </transition>

      <DatosFacturaCampos :datos="factura" class="mb-4" />

      <!-- Por qué el botón está deshabilitado, en el mismo patrón de errores -->
      <p v-if="avisoCobro && avisoCobro !== MSG_NIT_INVALIDO" class="text-red-500 text-sm mb-3">{{ avisoCobro }}</p>
      <p v-if="errorMsg" class="text-red-500 text-sm mb-3">{{ errorMsg }}</p>

      <div class="flex gap-3">
        <button @click="step = 3" class="flex-1 border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl hover:bg-gray-50">
          ← Volver
        </button>
        <button @click="confirmarOrden" :disabled="!canConfirmar || loading"
          class="flex-1 bg-green-600 hover:bg-green-700 text-white font-bold py-3 rounded-xl transition disabled:opacity-40">
          {{ loading ? 'Creando...' : `✓ CONFIRMAR — ${formatQ(totalPrecio)}` }}
        </button>
      </div>
    </div>

    <!-- ───── ÉXITO ───── -->
    <div v-if="step === 5 && ordenCreada?.estado === 'en_espera'" class="text-center py-8">
      <div class="text-6xl mb-4">⏸</div>
      <h2 class="text-2xl font-bold text-gray-800 mb-1">Orden en espera</h2>
      <p class="text-3xl font-bold text-violet-600 mb-1">{{ ordenCreada.numero_orden }}</p>
      <p class="text-xl font-semibold text-gray-700 mb-1">👤 {{ ordenCreada.cliente_nombre }}</p>
      <p class="text-gray-500 mb-4">Total: <strong>{{ formatQ(ordenCreada.total) }}</strong></p>
      <p class="text-sm text-violet-800 bg-violet-50 border border-violet-200 rounded-xl px-4 py-3 mb-6 text-left">
        No va a Cocina todavía. Cuando el cliente llegue, búscala en <strong>"Órdenes en espera"</strong>
        en la pantalla del POS, cóbrala y envíala a cocina.
      </p>
      <div class="flex flex-col gap-3">
        <button @click="resetOrden" class="bg-orange-500 hover:bg-orange-600 text-white font-bold py-4 rounded-xl text-lg">
          🍗 Nueva Orden
        </button>
        <RouterLink to="/pos" class="border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl block hover:bg-gray-50">
          Volver al POS
        </RouterLink>
      </div>
    </div>

    <div v-else-if="step === 5" class="text-center py-8">
      <div class="text-6xl mb-4">✅</div>
      <h2 class="text-2xl font-bold text-gray-800 mb-1">¡Orden creada!</h2>
      <p class="text-3xl font-bold text-orange-500 mb-1">{{ ordenCreada?.numero_orden }}</p>
      <p class="text-xl font-semibold text-gray-700 mb-3">👤 {{ ordenCreada?.cliente_nombre }}</p>
      <p v-if="ordenCreada?.datos_factura?.requiere_factura" class="text-sm text-amber-700 mb-3">
        🧾 Factura pendiente de generar (NIT {{ ordenCreada.datos_factura.nit }})
      </p>
      <p v-if="errorFacturaGuardada" class="text-sm text-red-600 bg-red-50 border border-red-200 rounded-xl px-3 py-2 mb-4">
        ⚠ La orden se creó, pero no se guardaron los datos de factura: {{ errorFacturaGuardada }}.
        Pide al responsable que los capture desde la lista de órdenes.
      </p>

      <!-- Resumen de efectivo si aplica -->
      <div v-if="ordenCreada?.metodo_pago === 'efectivo' && ordenCreada?.dinero_recibido"
        class="bg-green-50 border border-green-200 rounded-2xl p-4 mb-5 text-left">
        <div class="flex justify-between text-sm text-gray-600 mb-1">
          <span>Total orden:</span>
          <span class="font-bold">{{ formatQ(ordenCreada.total) }}</span>
        </div>
        <div class="flex justify-between text-sm text-gray-600 mb-2">
          <span>Efectivo recibido:</span>
          <span class="font-bold">{{ formatQ(ordenCreada.dinero_recibido) }}</span>
        </div>
        <div class="flex justify-between text-base font-black border-t border-green-200 pt-2">
          <span class="text-green-700">Vuelto (lo prepara el cajero):</span>
          <span class="text-green-600 text-xl">{{ formatQ(ordenCreada.vuelto || 0) }}</span>
        </div>
      </div>
      <p v-if="ordenCreada?.metodo_pago === 'efectivo'" class="text-xs text-amber-600 mb-5 -mt-3">
        💵 Guarda el efectivo y entrégalo al cajero desde "Efectivo en mano" en el POS. El vuelto lo prepara el cajero al confirmar tu entrega.
      </p>

      <p v-else class="text-gray-500 mb-5">Total: <strong>{{ formatQ(totalPrecio) }}</strong></p>
      <p v-if="ordenCreada?.metodo_pago === 'efectivo' && esTomadorOrden" class="text-xs text-gray-500 mb-5 -mt-3">
        🗄️ El cajón lo abre el responsable de la tienda.
      </p>

      <div class="flex flex-col gap-3">
        <button @click="imprimirTicket" :disabled="impresion.enviando" class="bg-gray-800 hover:bg-gray-900 text-white font-bold py-4 rounded-xl text-lg flex items-center justify-center gap-2 disabled:opacity-60">
          🖨️ Imprimir ticket
        </button>
        <EstadoImpresionTicket :impresion="impresion" class="text-center" />
        <button @click="resetOrden" class="bg-orange-500 hover:bg-orange-600 text-white font-bold py-4 rounded-xl text-lg">
          🍗 Nueva Orden
        </button>
        <RouterLink to="/pos" class="border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl block hover:bg-gray-50">
          Volver al POS
        </RouterLink>
        <RouterLink to="/cocina" target="_blank" class="border border-gray-300 text-gray-600 font-semibold py-3 rounded-xl block hover:bg-gray-50">
          🍳 Ver en cocina
        </RouterLink>
      </div>
    </div>

    <!-- Modal de selección de pieza -->
    <PiezaModal
      v-if="modalPieza.visible"
      :opciones="modalPieza.opciones"
      :precio="modalPieza.precio"
      :nombre="modalPieza.item?.nombre"
      @confirmar="onPiezaConfirmada"
      @cancelar="modalPieza.visible = false"
    />

    <!-- Modal de selección de componentes elegibles (guarnición / opcionales) -->
    <SelectorComponentesModal
      v-if="selectorModal.visible"
      :nombre="selectorModal.item?.nombre"
      :precio="selectorModal.item?.precio"
      :grupos="selectorModal.grupos"
      :fijos="selectorModal.fijos"
      :seleccion-inicial="selectorModal.editandoKey ? selectorModal.seleccionInicial : null"
      :cantidad-inicial="selectorModal.cantidadInicial"
      :texto-confirmar="selectorModal.editandoKey ? 'Guardar cambios' : 'Confirmar'"
      @confirmar="onSeleccionConfirmada"
      @cancelar="cerrarSelector"
    />
  </div>
</template>

<script setup>
import { formatQ } from '@/utils/moneda.js'
import { ref, reactive, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/store/index'
import { getMenu, getCategorias, cargarMenu, cargarCategorias, estadoMenu, ordenarPorPrecio } from '@/data/menu.js'
import PiezaModal from '@/components/PiezaModal.vue'
import SelectorComponentesModal from '@/components/SelectorComponentesModal.vue'
import {
  agregarEntrada, agregarEntradas, armarEntrada, entradasDesdeUnidades, reemplazarEntrada,
} from '@/utils/carrito.js'
import api from '@/services/api'
import EstadoImpresionTicket from '@/components/EstadoImpresionTicket.vue'
import { useImpresionTicket } from '@/utils/impresionTicket.js'
import DatosFacturaCampos from '@/components/DatosFacturaCampos.vue'
import CargoEntregaCampo from '@/components/CargoEntregaCampo.vue'
import { ROLES_CONFIRMAR_COBRO, tieneRol } from '@/permisos.js'
import { metodosPara } from '@/utils/ordenEnEspera.js'
import {
  TIPO_ENTREGA,
  autorizacionVigente,
  cargoEntregaVacio,
  errorCargoEntrega,
  montoCargo,
  montoTexto,
  superaTope,
} from '@/utils/cargoEntrega.js'
import { normalizarError } from '@/services/impresion.js'
import {
  CLIENTE_NOMBRE_MAX,
  MSG_NIT_INVALIDO,
  bodyDatosFactura,
  datosFacturaVacios,
  errorDatosFactura,
  errorNombreCliente,
  limpiarNombre,
} from '@/utils/factura.js'

const router = useRouter()
const auth = useAuthStore()

// Recetas (producto_menu_id -> componentes de items_inventario) para previsualizar
// qué se descontará de inventario. Si el producto no tiene receta cargada en el
// backend (p.ej. items de menú editados a mano vía Config), simplemente no aparece.
// Salen de la misma respuesta de GET /api/productos-menu que el menú (data/menu.js).
const menuItems = getMenu()
const recetas = computed(() => {
  const map = {}
  for (const p of menuItems) map[p.id] = p.componentes || []
  return map
})
// Al abrir el POS se vuelve a pedir el menú, para ver precios y contenido
// recién editados en Configuración. Si falla, sigue lo último en memoria.
onMounted(() => { cargarMenu({ forzar: true }); cargarCategorias({ forzar: true }) })
// /me trae el tope del cargo de entrega de la tienda; el usuario guardado en
// localStorage puede ser de antes de que existiera. Si falla, el backend
// igual exige la autorización (403) y entonces se pide.
onMounted(() => { auth.fetchMe().catch(() => {}) })

const step = ref(1)

// La barra fija del paso de productos mide 64px (+ zona segura en teléfonos
// con gestos). El pie de página de App.vue queda fuera de esta vista, así que
// el espacio se reserva en el body: así se ven los últimos productos y el pie
// al final del scroll.
const ESPACIO_BARRA = 'calc(64px + env(safe-area-inset-bottom))'
function reservarEspacioBarra(activo) {
  document.body.style.paddingBottom = activo ? ESPACIO_BARRA : ''
}
watch(step, (s) => reservarEspacioBarra(s === 2), { immediate: true })
onUnmounted(() => reservarEspacioBarra(false))

const loading = ref(false)
const errorMsg = ref('')
const ordenCreada = ref(null)
// Si la orden se creó pero el PUT de datos de factura falló: la venta no
// se deshace, solo se avisa.
const errorFacturaGuardada = ref('')
// Interruptor "¿Requiere factura?" (apagado por defecto) y sus campos.
const factura = reactive(datosFacturaVacios())
// Cargo de entrega (solo domicilio) y, si supera el tope, la autorización
// del responsable. Ver CargoEntregaCampo.vue y utils/cargoEntrega.js.
const cargoEntrega = reactive(cargoEntregaVacio())
const esResponsable = computed(() => tieneRol(auth.user, ROLES_CONFIRMAR_COBRO))
const topeCargo = computed(() => auth.user?.tope_cargo_entrega ?? null)

// Tienda que se muestra en el encabezado de productos. Un rol de tienda
// trae su tienda en /me; gerencia, la elegida en el selector de la barra.
const tiendasGerencia = ref([])
const nombreTiendaPos = computed(() => {
  if (!auth.veTodasLasTiendas) return auth.nombrePuntoActual || 'Sin tienda'
  if (auth.puntoActivo == null) return 'Todas las tiendas'
  return tiendasGerencia.value.find((t) => t.id === auth.puntoActivo)?.nombre || '…'
})
onMounted(async () => {
  if (!auth.veTodasLasTiendas) return
  try {
    const { data } = await api.get('/api/puntos-venta')
    tiendasGerencia.value = data
  } catch {
    tiendasGerencia.value = []
  }
})

// Orden de la tabla categorias_menu; sin productos, la categoría no se muestra.
const todasLasCategorias = getCategorias()
const categorias = computed(() => todasLasCategorias.filter((c) => menuItems.some((i) => i.categoria === c.key)))

const form = reactive({
  tipo: '',
  cliente_nombre: '',
  cliente_telefono: '',
  cliente_direccion: '',
  metodo_pago: '',
  notas_especiales: '',
  dinero_recibido: '',
})

const billetes = [20, 50, 100, 200]

const vuelto = computed(() => {
  if (!form.dinero_recibido) return 0
  return Number(form.dinero_recibido) - totalPrecio.value
})

const esDomicilio = computed(() => form.tipo === 'domicilio')
// Pasa a recoger y paga al llegar: la orden se guarda en espera, sin pago.
const enEspera = computed(() => form.tipo === 'recoger')
// Domicilio y pasa a recoger llevan nombre y teléfono desde el paso 1; en el
// resumen se corrigen con "Cambiar".
const conDatosCliente = computed(() => form.tipo === 'domicilio' || enEspera.value)
const editandoCliente = ref(false)
const montoEntrega = computed(() => (esDomicilio.value ? montoCargo(cargoEntrega.monto) : 0))
// Motivo por el que el cargo impide seguir: monto inválido o falta la
// autorización del responsable.
const avisoCargo = computed(() => {
  if (!esDomicilio.value) return ''
  const err = errorCargoEntrega(cargoEntrega.monto)
  if (err) return err
  if (superaTope(montoEntrega.value, topeCargo.value) && !esResponsable.value
      && !autorizacionVigente(cargoEntrega.autorizacion, montoEntrega.value)) {
    return 'El cargo de entrega supera el tope: falta la autorización de un responsable (en el Resumen)'
  }
  return ''
})

const errorNombre = computed(() => errorNombreCliente(form.cliente_nombre))
const errorFactura = computed(() => errorDatosFactura(factura))
// Primer motivo por el que no se puede confirmar (nombre, luego factura).
// El de formato del NIT ya se muestra bajo el campo; junto al botón no se repite.
const avisoCobro = computed(() => avisoCargo.value || errorNombre.value || errorFactura.value)

const canConfirmar = computed(() => {
  if (!form.metodo_pago) return false
  if (avisoCobro.value) return false
  if (form.metodo_pago === 'efectivo' && form.dinero_recibido) {
    return Number(form.dinero_recibido) >= totalPrecio.value
  }
  return true
})

// Carrito: cada entrada es un item con cantidad
const cart = ref([])

const modalPieza = reactive({
  visible: false,
  item: null,
  opciones: [],
  precio: 0,
})

const selectorModal = reactive({
  visible: false,
  item: null,
  tipoPieza: null,
  grupos: [],
  fijos: [],
  // Al editar una línea del carrito: su cartKey y lo que ya tenía elegido.
  editandoKey: null,
  seleccionInicial: [],
  // Unidades con que abre: 1 al agregar, la cantidad de la línea al editar.
  cantidadInicial: 1,
})

// Agrupa los componentes elegible=true de una receta usando el grupo_elegible
// formal (grupo_elegible + nombre_grupo, asignado desde ConfigView) cuando
// existe: cada número de grupo es un "elige 1" independiente (p.ej. Pieza de
// Pollo vs Guarnición). Para componentes elegibles legacy sin grupo asignado
// (datos previos a esta feature) se mantiene el heurístico anterior por
// items_inventario.tipo como fallback, así no dejan de mostrarse.
function agruparElegibles(componentes) {
  const elegibles = componentes.filter((c) => c.elegible)
  const conGrupo = elegibles.filter((c) => c.grupo_elegible != null)
  const sinGrupo = elegibles.filter((c) => c.grupo_elegible == null)

  const porGrupo = {}
  for (const c of conGrupo) {
    if (!porGrupo[c.grupo_elegible]) {
      porGrupo[c.grupo_elegible] = {
        label: c.nombre_grupo || `Grupo ${c.grupo_elegible}`,
        items: [],
        min: c.cantidad_elegible_minima ?? 1,
        max: c.cantidad_elegible_maxima ?? 1,
      }
    }
    porGrupo[c.grupo_elegible].items.push(c)
  }

  const porTipo = {}
  for (const c of sinGrupo) {
    if (!porTipo[c.tipo]) porTipo[c.tipo] = []
    porTipo[c.tipo].push(c)
  }
  // Grupos legacy sin grupo_elegible formal: mismo heurístico de siempre
  // (varios items -> elige 1 obligatorio; un solo item -> opcional).
  const gruposHeuristicos = Object.entries(porTipo).map(([tipo, items]) => ({
    label: tipo === 'insumo' ? 'Guarnición' : 'Opcionales',
    items,
    min: items.length > 1 ? 1 : 0,
    max: 1,
  }))

  return [...Object.values(porGrupo), ...gruposHeuristicos]
}

// Admin y gerente general no cobran en efectivo (el backend responde 422).
const metodos = computed(() => metodosPara(auth.user))

const canStep1 = computed(() => {
  if (!form.tipo) return false
  if (form.tipo === 'domicilio') return !errorNombre.value && form.cliente_telefono && form.cliente_direccion
  if (form.tipo === 'recoger') return !errorNombre.value && !!form.cliente_telefono
  return true
})

const totalItems = computed(() => cart.value.reduce((acc, i) => acc + i.cantidad, 0))
const totalProductos = computed(() => cart.value.reduce((acc, i) => acc + i.cantidad * i.precio, 0))
// Igual que el backend: productos + cargo de entrega. El total que vale es
// el que devuelve el servidor; este es para mostrar y calcular el vuelto.
const totalPrecio = computed(() => Math.round((totalProductos.value + montoEntrega.value) * 100) / 100)

// Orden de despliegue: el pollo siempre primero (por nombre del item o de su
// grupo, p.ej. "Pollo Entero" o cualquier pieza del grupo "Pieza de Pollo"),
// luego el resto de la proteína, luego guarnición, luego el resto de
// ingredientes (condimentos/fijos).
function esPollo(c) {
  return `${c.nombre} ${c.nombre_grupo || ''}`.toLowerCase().includes('pollo')
}
function ordenComponente(c) {
  if (esPollo(c)) return 0
  if (c.tipo === 'vendible') return 1
  if (c.nombre_grupo && c.nombre_grupo !== 'Guarnición') return 2
  if (c.nombre_grupo === 'Guarnición') return 3
  return 4
}

const componentesPreview = computed(() => {
  const acumulado = {}
  for (const entry of cart.value) {
    const receta = recetas.value[entry.id] || []
    const fijos = receta.filter((c) => !c.elegible)
    const elegidos = entry.componentesSeleccionados || []
    for (const c of [...fijos, ...elegidos]) {
      if (!acumulado[c.item_id]) {
        acumulado[c.item_id] = {
          item_id: c.item_id, nombre: c.nombre, unidad: c.unidad, cantidad: 0,
          tipo: c.tipo, nombre_grupo: c.nombre_grupo,
        }
      }
      acumulado[c.item_id].cantidad += c.cantidad * entry.cantidad
    }
  }
  return Object.values(acumulado).sort((a, b) => ordenComponente(a) - ordenComponente(b))
})

function itemsPorCategoria(cat) {
  return ordenarPorPrecio(menuItems.filter(i => i.categoria === cat))
}

function getTotalQty(id) {
  return cart.value.filter(i => i.id === id).reduce((acc, i) => acc + i.cantidad, 0)
}

// PiezaModal (requiereSeleccion/opciones en menu.js) es el mecanismo legacy
// de "elegir pieza": es solo una etiqueta de texto, no está ligado a
// items_inventario ni afecta transaccion_componentes. Si la receta del
// producto ya tiene un grupo_elegible formal (p.ej. "Pieza de Pollo"), ese
// grupo cubre la misma decisión pero correctamente ligado a stock, así que
// se ignora requiereSeleccion para no preguntar dos veces por lo mismo.
// Esto también autocorrige menús viejos guardados en localStorage que aún
// traigan requiereSeleccion=true de antes de que existiera el grupo formal.
function tieneGrupoElegibleFormal(itemId) {
  const receta = recetas.value[itemId] || []
  return receta.some((c) => c.elegible && c.grupo_elegible != null)
}

function agregarItem(item) {
  if (item.requiereSeleccion && !tieneGrupoElegibleFormal(item.id)) {
    modalPieza.item = item
    modalPieza.opciones = item.opciones
    modalPieza.precio = item.precio
    modalPieza.visible = true
    return
  }
  procesarSeleccionOAgregar(item, null)
}

function onPiezaConfirmada(tipo) {
  modalPieza.visible = false
  procesarSeleccionOAgregar(modalPieza.item, tipo)
}

// Si el producto tiene componentes elegible=true, abre el selector antes de
// agregarlo al carrito; si no, lo agrega directo (comportamiento previo).
function procesarSeleccionOAgregar(item, tipoPieza) {
  const receta = recetas.value[item.id] || []
  const grupos = agruparElegibles(receta)
  if (grupos.length) {
    selectorModal.item = item
    selectorModal.tipoPieza = tipoPieza
    selectorModal.grupos = grupos
    selectorModal.fijos = receta.filter((c) => !c.elegible)
    selectorModal.cantidadInicial = 1
    selectorModal.visible = true
    return
  }
  agregarAlCarrito(item, tipoPieza, [])
}

// unidades: lo elegido para cada una (Personalizar con cantidad). Las que
// quedaron iguales van en la misma línea.
function onSeleccionConfirmada(unidades) {
  const editandoKey = selectorModal.editandoKey
  cerrarSelector()
  const entradas = entradasDesdeUnidades(selectorModal.item, selectorModal.tipoPieza, unidades)
  if (editandoKey) cart.value = reemplazarEntrada(cart.value, editandoKey, entradas)
  else cart.value = agregarEntradas(cart.value, entradas)
}

function cerrarSelector() {
  selectorModal.visible = false
  selectorModal.editandoKey = null
  selectorModal.seleccionInicial = []
  selectorModal.cantidadInicial = 1
}

// "Cambiar" solo en productos con opciones para elegir (combos, ¼ Pollo...).
function puedeCambiarEleccion(entry) {
  return agruparElegibles(recetas.value[entry.id] || []).length > 0
}

// Abre el selector con lo que la línea ya tenía elegido.
function editarCartEntry(entry) {
  const item = menuItems.find((m) => m.id === entry.id)
  if (!item) return
  const receta = recetas.value[item.id] || []
  selectorModal.item = item
  selectorModal.tipoPieza = entry.tipoPieza
  selectorModal.grupos = agruparElegibles(receta)
  selectorModal.fijos = receta.filter((c) => !c.elegible)
  selectorModal.editandoKey = entry.cartKey
  selectorModal.seleccionInicial = entry.componentesSeleccionados || []
  // Abre con todas las unidades de la línea: se corrige el total de cada
  // opción y puede quedar en varias líneas (o sumarse a otra igual).
  selectorModal.cantidadInicial = entry.cantidad
  selectorModal.visible = true
}

function agregarAlCarrito(item, tipoPieza, componentesSeleccionados) {
  cart.value = agregarEntrada(cart.value, armarEntrada(item, tipoPieza, componentesSeleccionados))
}

function quitarItem(item) {
  // Quita el último agregado de ese producto
  const entries = cart.value.filter(i => i.id === item.id)
  if (!entries.length) return
  const last = entries[entries.length - 1]
  if (last.cantidad > 1) last.cantidad--
  else cart.value = cart.value.filter(i => i.cartKey !== last.cartKey)
}

function quitarCartEntry(cartKey) {
  const entry = cart.value.find(i => i.cartKey === cartKey)
  if (!entry) return
  if (entry.cantidad > 1) entry.cantidad--
  else cart.value = cart.value.filter(i => i.cartKey !== cartKey)
}

function goBack() {
  if (step.value > 1) step.value--
  else router.push('/pos')
}

function getCostosConfig() {
  try {
    return {
      simples: JSON.parse(localStorage.getItem('foodops_costos') || '{}'),
      combos:  JSON.parse(localStorage.getItem('foodops_combo_costos') || '{}'),
    }
  } catch { return { simples: {}, combos: {} } }
}

function getCostoItem(cartItem, config) {
  // Si tiene desglose de combo, usar ese total
  const combo = config.combos[cartItem.id]
  if (combo?.total) return combo.total
  // Si no, usar costo simple por unidad
  return config.simples[cartItem.id] || 0
}

async function confirmarOrden() {
  errorMsg.value = ''
  loading.value = true
  try {
    const dineroRecibido = !enEspera.value && form.metodo_pago === 'efectivo' && form.dinero_recibido
      ? Number(form.dinero_recibido) : null
    const vueltoCalc = dineroRecibido !== null ? dineroRecibido - totalPrecio.value : null
    const conTelefono = form.tipo === 'domicilio' || enEspera.value

    const payload = {
      cliente_nombre:    limpiarNombre(form.cliente_nombre),
      cliente_telefono:  conTelefono ? form.cliente_telefono : null,
      cliente_direccion: form.tipo === 'domicilio' ? form.cliente_direccion : null,
      // En espera el método se elige al cobrar, cuando el cliente llega.
      metodo_pago:       enEspera.value ? null : form.metodo_pago,
      en_espera:         enEspera.value,
      es_domicilio:      form.tipo === 'domicilio',
      notas_especiales:  form.notas_especiales || null,
      dinero_recibido:   dineroRecibido,
      vuelto:            vueltoCalc,
      items: cart.value.map(i => ({
        producto:        i.nombre,
        cantidad:        i.cantidad,
        precio_unitario: i.precio,
        especiales:      null,
      })),
    }
    // Cargo de entrega: nombre y cantidad los fija el servidor. Q0 = sin cargo.
    if (montoEntrega.value > 0) {
      payload.items.push({
        producto:        'Cargo de entrega',
        cantidad:        1,
        precio_unitario: montoTexto(montoEntrega.value),
        tipo:            TIPO_ENTREGA,
      })
      if (autorizacionVigente(cargoEntrega.autorizacion, montoEntrega.value)) {
        payload.autorizacion_cargo = cargoEntrega.autorizacion.token
      }
    }
    let data
    try {
      ({ data } = await api.post('/api/ordenes/', payload))
    } catch (e) {
      // 403 de la autorización (vencida, ya usada, otro monto, falta): se
      // descarta la que había para que el responsable la vuelva a dar.
      if (e.response?.status === 403 && montoEntrega.value > 0) {
        cargoEntrega.autorizacion = null
        if (!auth.user?.tope_cargo_entrega) auth.fetchMe().catch(() => {})
      }
      throw e
    }
    ordenCreada.value = data

    // Datos de factura: solo si se pidió. Va después de crear la orden y un
    // fallo no la deshace (la venta no depende de esto); el responsable
    // puede capturarlos después.
    errorFacturaGuardada.value = ''
    if (factura.requiere_factura) {
      try {
        const { data: df } = await api.put(`/api/ordenes/${data.id}/datos-factura`, bodyDatosFactura(factura))
        ordenCreada.value = { ...data, datos_factura: df }
      } catch (e) {
        errorFacturaGuardada.value = normalizarError(e).mensaje
      }
    }

    // Registrar transacción financiera con costo correcto por tipo
    const config = getCostosConfig()
    const itemsTransaccion = cart.value.map(i => {
      const costoU = getCostoItem(i, config)
      return {
        nombre:            i.nombre,
        cantidad:          i.cantidad,
        unidad:            'pieza',
        precio_unitario:   i.precio,
        costo_unitario:    costoU,
        subtotal:          i.cantidad * i.precio,
        tipo_pieza:        i.tipoPieza || null,
        producto_menu_id:  i.id,
        componentes_elegidos: i.componentesSeleccionados?.length
          ? i.componentesSeleccionados.map((c) => c.item_id)
          : null,
      }
    })
    const costoTotal  = itemsTransaccion.reduce((s, i) => s + i.costo_unitario * i.cantidad, 0)
    const margenBruto = totalPrecio.value - costoTotal
    const margenPct   = totalPrecio.value > 0 ? Math.round((margenBruto / totalPrecio.value) * 100) : 0

    // La tienda no se manda: el backend la toma del token y descarta
    // cualquier punto_id del body. El fallback "|| 2" que había aquí cableaba
    // Local Centro para cualquier usuario sin tienda.
    api.post('/api/ordenes/transacciones/', {
      orden_id:                  data.id,
      tipo_venta:                'individual',
      cliente_nombre:            limpiarNombre(form.cliente_nombre),
      cliente_telefono:          conTelefono ? form.cliente_telefono : null,
      cliente_direccion:         form.tipo === 'domicilio' ? form.cliente_direccion : null,
      tipo_cliente:              form.tipo === 'domicilio' ? 'domicilio' : 'para_llevar',
      precio_venta:              totalPrecio.value,
      costo_total:               costoTotal,
      margen_bruto:              margenBruto,
      margen_pct:                margenPct,
      // En espera va sin método: no es venta hasta que se envía a cocina.
      metodo_pago:               enEspera.value ? null : form.metodo_pago,
      items:                     itemsTransaccion,
      requerimientos_especiales: form.notas_especiales || null,
    }).catch(() => {})

    step.value = 5
  } catch (e) {
    errorMsg.value = e.response ? normalizarError(e).mensaje : 'Error al crear la orden'
  } finally {
    loading.value = false
  }
}

// Impresión de ticket: por el agente de la tienda si está activo, si no con
// window.print() de siempre (ver src/utils/impresionTicket.js). ordenCreada
// ya viene con la forma completa que devuelve el backend, que es lo que
// necesita ticket.js para el fallback.
const impresion = reactive(useImpresionTicket())
// El tomador no abre el cajón (no está en ROLES_ABRIR_CAJON): solo se le
// avisa quién lo hace, sin botón.
const esTomadorOrden = computed(() => auth.user?.rol === 'tomador_orden')
function imprimirTicket() {
  impresion.imprimir(ordenCreada.value)
}

function resetOrden() {
  step.value = 1
  editandoCliente.value = false
  cart.value = []
  Object.assign(form, { tipo: '', cliente_nombre: '', cliente_telefono: '', cliente_direccion: '', metodo_pago: '', notas_especiales: '', dinero_recibido: '' })
  Object.assign(factura, datosFacturaVacios())
  Object.assign(cargoEntrega, cargoEntregaVacio())
  ordenCreada.value = null
  errorMsg.value = ''
  errorFacturaGuardada.value = ''
  impresion.limpiar()
}
</script>

<style scoped>
.slide-enter-active, .slide-leave-active { transition: all 0.2s ease; }
.slide-enter-from, .slide-leave-to { opacity: 0; transform: translateY(-8px); }

/* 2 columnas en teléfono y tablet vertical; desde 900px, tantas como quepan
   de 200px mínimo (4 en 1024px horizontal). */
.grid-productos { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
@media (min-width: 900px) {
  .grid-productos { grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); }
}
</style>
