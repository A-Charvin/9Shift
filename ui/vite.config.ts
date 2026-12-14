import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Vite dev server config for the 9Shift UI.
//
// The engine runs as a separate FastAPI process (nineshift.api.main:app). In dev,
// API calls to /api/* are proxied to it so the browser sees a single origin and
// CORS stays out of the picture. Override the target with NINESHIFT_API_URL.
export const API_TARGET = process.env.NINESHIFT_API_URL ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      // UI talks to /api/run, /api/nodes, ... ; backend serves /run, /nodes, ...
      '/api': {
        target: API_TARGET,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})