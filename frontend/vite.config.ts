import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  // ws: the whack-a-mole page gets its status over a WebSocket (/api/whack/ws)
  const proxy = { '/api': { target: env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8330', changeOrigin: true, ws: true } }
  return {
    plugins: [react()],
    // localhost only: the backend has no login, and this proxy would open it to the network
    server: { host: 'localhost', port: 5174, strictPort: true, proxy },
    preview: { host: 'localhost', port: 5174, strictPort: true, proxy },
  }
})
