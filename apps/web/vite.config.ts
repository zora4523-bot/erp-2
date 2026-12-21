import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'
import pkg from './package.json' with { type: 'json' }

export default defineConfig(({ mode }) => {
  // App 的正式包把服务器地址写死，必须是 https；测试包（VITE_SERVER_EDITABLE=1）能改地址。安卓只允许本机 HTTP
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  const fixed = env.VITE_SERVER_EDITABLE !== '1' && env.VITE_SERVER
  if (fixed && (!fixed.startsWith('https://') || new URL(fixed).origin !== fixed)) throw new Error('正式包必须设置不含路径、账号、尾斜杠的 HTTPS 服务器根地址')
  return {
    plugins: [react(), {
      name: 'app-server',
      generateBundle() {
        // 随同一批静态资源写入，安卓 release 构建用它检查是否误用了上次同步的测试页面。
        if (fixed) this.emitFile({ type: 'asset', fileName: 'app-server.json', source: JSON.stringify({ server: fixed, version: pkg.version }) })
      },
    }],
    define: { __APP_VERSION__: JSON.stringify(pkg.version) },      // App 带着它去问服务器自己是不是太旧
    server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
    // 客户手机不一定新，多兼容几年前的浏览器
    build: { target: ['chrome90', 'edge90', 'safari15', 'ios15'], license: { fileName: 'third-party-licenses.txt' } },
  }
})
