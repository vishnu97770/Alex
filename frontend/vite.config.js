import process from 'node:process'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    port: Number(process.env.VITE_PORT) || 5173,
    proxy: { '/api': process.env.VITE_BACKEND_URL || 'http://localhost:8000' },
  },
  test: { environment: 'jsdom', globals: true, setupFiles: ['./src/test/setup.js'] },
})
