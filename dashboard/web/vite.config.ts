import { fileURLToPath, URL } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  // DASHBOARD_URL comes from the repo's .env (or the shell); the dev server listens on its host and port,
  // so a tailnet address keeps it on this machine and the tailnet
  const env = { ...loadEnv(mode, fileURLToPath(new URL('../..', import.meta.url)), 'DASHBOARD_'), ...process.env }
  const url = new URL(env.DASHBOARD_URL || 'http://localhost:5180')
  // keep the Host header: the API checks it before sending people to Discord
  const api = { target: `http://127.0.0.1:${env.DASHBOARD_API_PORT || 5181}`, changeOrigin: false }
  return {
    root: fileURLToPath(new URL('.', import.meta.url)),
    // VITE_POSTHOG_KEY (optional) comes from the repo's .env too
    envDir: fileURLToPath(new URL('../..', import.meta.url)),
    plugins: [vue()],
    server: {
      // in the dev container it listens on every interface and Docker publishes it on the tailnet IP only
      host: env.DASHBOARD_LISTEN || url.hostname,
      allowedHosts: [url.hostname],
      port: Number(url.port) || 5180,
      strictPort: true,
      proxy: { '/api': api, '/auth': api, '/activity': api }
    },
    build: {
      outDir: fileURLToPath(new URL('./dist', import.meta.url)),
      emptyOutDir: true,
      rollupOptions: {
        input: {
          main: fileURLToPath(new URL('./index.html', import.meta.url)),
          activity: fileURLToPath(new URL('./activity.html', import.meta.url))
        }
      }
    }
  }
})
