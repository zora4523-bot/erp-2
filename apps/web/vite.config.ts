import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
  // 客户手机不一定新，多兼容几年前的浏览器
  build: { target: ['chrome90', 'edge90', 'safari15', 'ios15'] },
})
