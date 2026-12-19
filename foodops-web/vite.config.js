import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { VitePWA } from 'vite-plugin-pwa'
import path from 'path'

export default defineConfig({
  plugins: [
    vue(),
    VitePWA({
      // prompt: la versión nueva espera a que el usuario toque "Actualizar"
      // (utils/versionNueva.js), en vez de recargar la pantalla sola.
      registerType: 'prompt',
      injectRegister: false,
      devOptions: { enabled: true },
      includeAssets: ['Logo.png', 'icon-192.png', 'icon-512.png'],
      manifest: {
        name: 'FoodOps',
        short_name: 'FoodOps',
        description: 'Sistema de órdenes - Asados a la Leña',
        theme_color: '#f97316',
        background_color: '#f97316',
        display: 'standalone',
        start_url: '/',
        icons: [
          { src: 'icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: 'icon-512.png', sizes: '512x512', type: 'image/png' },
        ],
      },
    }),
  ],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 5173,
    cors: true,
  },
})
