import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    watch: { usePolling: process.env.VITE_USE_POLLING === 'true' },
    // More specific prefixes first. Search, Analytics, Map and Organization default to the general API target so
    // existing local setups keep working; point them at the service ports when running them.
    proxy: {
      '/api/search': {
        target: process.env.VITE_SEARCH_PROXY_TARGET || process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8082',
        changeOrigin: true,
      },
      '/api/analytics': {
        target: process.env.VITE_ANALYTICS_PROXY_TARGET || process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8082',
        changeOrigin: true,
      },
      '/api/map': {
        target: process.env.VITE_MAP_PROXY_TARGET || process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8082',
        changeOrigin: true,
      },
      '/api/organizations': {
        target: process.env.VITE_ORGANIZATION_PROXY_TARGET || process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8082',
        changeOrigin: true,
        // For the browser this is the same origin. The service only accepts HTTPS origins, so the local one is not sent.
        configure: (proxy) => proxy.on('proxyReq', (request) => request.removeHeader('origin')),
      },
      '/api/scraper': {
        target: process.env.VITE_SCRAPER_PROXY_TARGET || process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8082',
        changeOrigin: true,
      },
      '/api': {
        target: process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8082',
        changeOrigin: true,
      },
    },
  },
})
