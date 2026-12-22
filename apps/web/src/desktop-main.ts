/**
 * Windows 客户端页面的入口。先看主进程的桥在不在，再加载业务页面：
 * 桥不在就停在本地提示页，不读任何存储，也不会退回网页登录。
 */
import type { DesktopBridge } from '../../desktop/src/contract'

function stop(text: string) {
  const box = document.createElement('div')
  box.className = 'center-page'
  box.append(Object.assign(document.createElement('p'), { textContent: text }))
  document.getElementById('root')!.replaceChildren(box)
}

const bridge = (window as { erpDesktop?: DesktopBridge }).erpDesktop
if (typeof bridge?.app?.state !== 'function') stop('程序没有装好，请退出后重新安装。')
else import('./desktop').then((m) => m.bootDesktop()).then(() => import('./main')).catch(() => stop('程序没有启动起来，请退出后重新打开。'))
