<template>
  <div class="max-w-2xl mx-auto px-4 py-6">
    <div class="flex items-center justify-between mb-1">
      <h1 class="text-2xl font-bold text-gray-800">Cobros Pendientes</h1>
      <!-- gerente_punto no entra a /caja: el enlace lo mandaría a su inicio -->
      <RouterLink v-if="puedeVerCaja" to="/caja" class="text-sm text-gray-500 hover:text-gray-700">← Caja</RouterLink>
    </div>
    <p class="text-sm text-gray-400 mb-3">
      Entregas de efectivo de los vendedores: cuenta el dinero contra sus órdenes y confírmalo.
      El efectivo ya no se confirma orden por orden.
    </p>
    <EstadoAgente class="mb-3" />
    <AbrirCajon class="mb-4" />

    <!-- Cobro por lote (migración 019): solo entregas pendientes -->
    <EntregasEfectivoCaja solo-pendientes />
    <p v-if="puedeVerCaja" class="text-xs text-gray-400 mt-3">
      Los vueltos por preparar y el efectivo por vendedor están en Caja.
    </p>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import AbrirCajon from '@/components/AbrirCajon.vue'
import EstadoAgente from '@/components/EstadoAgente.vue'
import EntregasEfectivoCaja from '@/components/EntregasEfectivoCaja.vue'
import { useAuthStore } from '@/store/index'
import { ROLES_CAJA, tieneRol } from '@/permisos.js'

const auth = useAuthStore()
const puedeVerCaja = computed(() => tieneRol(auth.user, ROLES_CAJA))
</script>
