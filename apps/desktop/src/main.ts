import { app, dialog, protocol } from 'electron'
import { join } from 'node:path'
import { start } from './client'
import { readConfig } from './config'
import { prepare } from './net'

/** 能打开调试口、绕过证书、改掉服务器去向或拆掉沙箱的启动参数。带了就不启动 */
const DEBUG = ['remote-debugging-port', 'remote-debugging-pipe', 'inspect', 'inspect-brk', 'inspect-wait', 'inspect-port', 'js-flags', 'ignore-certificate-errors', 'ignore-certificate-errors-spki-list',
  'proxy-server', 'proxy-pac-url', 'host-resolver-rules', 'host-rules', 'no-sandbox', 'disable-web-security', 'ssl-key-log-file', 'log-net-log']

const blocked = DEBUG.some((s) => app.commandLine.hasSwitch(s))          // 要在 enableSandbox 之前看，它会把 no-sandbox 从命令行里拿掉

protocol.registerSchemesAsPrivileged([{ scheme: 'erpapp', privileges: { standard: true, secure: true, supportFetchAPI: true } }])
app.enableSandbox()
prepare()

try {
  const config = readConfig(process.argv)
  // 测试包和正式包的数据分开放，互不影响
  app.setPath('userData', join(app.getPath('appData'), config.channel === 'release' ? 'ERP2' : 'ERP2.Test'))
  if (!process.windowsStore) app.setAppUserModelId(config.channel === 'release' ? 'ERP2.Windows' : 'ERP2.Windows.Test')
  if (blocked) app.exit(1)
  else if (!app.requestSingleInstanceLock()) app.quit()
  else {
    const ready = app.whenReady().then(() => start(config))
    app.on('second-instance', () => void ready.then((c) => c.show()))         // 只叫出原来的窗口，不看传来的参数
    ready.catch((e) => {
      dialog.showErrorBox('进销存', e instanceof Error && /[\u4e00-\u9fa5]/.test(e.message) ? e.message : '程序没能打开，请重新安装或联系管理员')
      app.exit(1)
    })
  }
} catch (e) {
  dialog.showErrorBox('进销存', (e as Error).message)
  app.exit(1)
}
