import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Served by FastAPI under /ui/ (StaticFiles html=True). API stays at root /api.
export default defineConfig({
  plugins: [react()],
  base: '/ui/',
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/health': 'http://127.0.0.1:8000',
    },
  },
})