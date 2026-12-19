import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { VitePWA } from 'vite-plugin-pwa'
import path from 'path'
import { execSync } from 'child_process'

// Versión que se ve en el pie de página y en Cocina (utils/versionApp.js):
// el commit compilado y su fecha en hora de Guatemala. Es la fecha del
// commit, no la de compilación, para que el mismo commit dé el mismo bundle.
// Con cambios sin commit en foodops-web lleva "-local", para no confundirla
// con la de producción.
function git(args) {
  try {
    return execSync(`git ${args}`, { cwd: __dirname, stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim()
  } catch {
    return ''
  }
}
function versionApp() {
  const hash = git('rev-parse --short HEAD')
  if (!hash) return { version: 'sin-git', fecha: '' }
  const cambios = git("status --porcelain --untracked-files=no -- . ':(exclude)dev-dist'")
  const segundos = Number(git('log -1 --format=%ct'))
  const fecha = segundos
    ? new Intl.DateTimeFormat('es-GT', {
        timeZone: 'America/Guatemala', day: '2-digit', month: '2-digit', year: 'numeric',
        hour: '2-digit', minute: '2-digit', hour12: false,
      }).format(new Date(segundos * 1000)).replace(',', '')
    : ''
  return { version: cambios ? `${hash}-local` : hash, fecha }
}
const VERSION = versionApp()

export default defineConfig({
  define: {
    __APP_VERSION__: JSON.stringify(VERSION.version),
    __APP_FECHA__: JSON.stringify(VERSION.fecha),
  },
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
