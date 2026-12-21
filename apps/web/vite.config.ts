import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'
import pkg from './package.json' with { type: 'json' }

export default defineConfig(({ mode }) => {
  // App 的正式包把服务器地址写死，必须是 https；测试包（VITE_SERVER_EDITABLE=1）才能连本机或局域网的 http
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  if (env.VITE_SERVER && env.VITE_SERVER_EDITABLE !== '1' && !env.VITE_SERVER.startsWith('https://')) throw new Error(`正式包的服务器地址必须是 https：${env.VITE_SERVER}`)
  return {
    plugins: [react()],
    define: { __APP_VERSION__: JSON.stringify(pkg.version) },      // App 带着它去问服务器自己是不是太旧
    server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
    // 客户手机不一定新，多兼容几年前的浏览器
    build: { target: ['chrome90', 'edge90', 'safari15', 'ios15'] },
  }
})
