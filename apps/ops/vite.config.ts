import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': process.env.OPS_API_ORIGIN || 'http://127.0.0.1:8001',
    },
  },
  build: {
    target: ['chrome90', 'edge90', 'safari15'],
    license: { fileName: 'third-party-licenses.txt' },
  },
})
