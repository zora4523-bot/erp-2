import react from '@vitejs/plugin-react'
import { readFileSync } from 'node:fs'
import { defineConfig, loadEnv } from 'vite'
import pkg from './package.json' with { type: 'json' }

export default defineConfig(({ mode }) => {
  // App 的正式包把服务器地址写死，必须是 https；测试包（VITE_SERVER_EDITABLE=1）能改地址。安卓只允许本机 HTTP
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  const fixed = env.VITE_SERVER_EDITABLE !== '1' && env.VITE_SERVER
  if (fixed && (!fixed.startsWith('https://') || new URL(fixed).origin !== fixed)) throw new Error('正式包必须设置不含路径、账号、尾斜杠的 HTTPS 服务器根地址')
  // 远程下发的页面要用这些公钥验签。只放公钥，私钥不在打包的机器上
  const keysFile = process.env.ERP_BUNDLE_KEYS
  const keys = keysFile ? readFileSync(keysFile, 'utf8').match(/-----BEGIN PUBLIC KEY-----[\s\S]+?-----END PUBLIC KEY-----/g) ?? [] : []
  if (keysFile && !keys.length) throw new Error('ERP_BUNDLE_KEYS 指向的文件里没有公钥（-----BEGIN PUBLIC KEY-----）')
  return {
    plugins: [react(), {
      name: 'app-server',
      generateBundle() {
        // Vite 的清单没有读到 JsBarcode 的 MIT-LICENSE.txt。二维码内嵌的生成器也适用同一份 MIT 正文。
        const mit = readFileSync(new URL('./node_modules/jsbarcode/MIT-LICENSE.txt', import.meta.url), 'utf8')
        const source = ['JsBarcode', mit.trim(), '', 'QR Code generator (qrcode.react)', 'Copyright (c) Project Nayuki.', '',
          mit.slice(mit.indexOf('Permission is hereby granted')).trim(), ''].join('\n')
        this.emitFile({ type: 'asset', fileName: 'barcode-licenses.txt', source })
        // 服务器靠它知道网页现在是哪一版，远程下发的页面比它新才给
        this.emitFile({ type: 'asset', fileName: 'version.json', source: JSON.stringify({ version: pkg.version }) })
        // 随同一批静态资源写入，安卓 release 构建用它检查是否误用了上次同步的测试页面；App 下载新页面时也只认这里写的服务器和公钥
        if (fixed || keysFile) this.emitFile({ type: 'asset', fileName: 'app-server.json', source: JSON.stringify({ server: fixed || '', version: pkg.version, keys }) })
      },
    }],
    define: { __APP_VERSION__: JSON.stringify(pkg.version) },      // 带着它去问服务器自己是不是太旧、有没有新页面
    server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
    // 客户手机不一定新，多兼容几年前的浏览器
    build: { target: ['chrome90', 'edge90', 'safari15', 'ios15'], license: { fileName: 'third-party-licenses.txt' } },
  }
})
