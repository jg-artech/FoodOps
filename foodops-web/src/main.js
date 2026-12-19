import { createApp } from 'vue'
import { createPinia } from 'pinia'
import router from './router'
import App from './App.vue'
import './style.css'
import { registerSW } from 'virtual:pwa-register'
import { iniciarAvisoVersion } from './utils/versionNueva.js'

// Versión nueva: se revisa cada pocos minutos y sale un aviso con
// "Actualizar" (AvisoVersionNueva.vue). No se recarga sola: un vendedor
// podría perder la orden que está tomando. Antes, la versión nueva quedaba
// esperando hasta cerrar todas las ventanas de la app (2026-12-19).
iniciarAvisoVersion(registerSW)

createApp(App).use(createPinia()).use(router).mount('#app')
