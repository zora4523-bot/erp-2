import { contextBridge, ipcRenderer } from 'electron'
import type { Bridge, Sample } from './domain'

const bridge: Bridge = {
  preview: async (sample: Sample) => {
    const result = await ipcRenderer.invoke('sample:preview', sample)
    if (!result) throw new Error('样张无效或窗口已关闭')
    return result
  },
  system: (id: string) => ipcRenderer.invoke('sample:system', id),
  dismiss: () => ipcRenderer.invoke('sample:dismiss')
}
// 仅确认本页按钮已切换到可用状态。标识须和主进程当前预览一致。
window.addEventListener('sample-ready', e => {
  const id = (e as CustomEvent).detail
  if (typeof id === 'string' && id.length === 36) ipcRenderer.send('sample:visible', id)
})
ipcRenderer.on('sample:closed', (_event, id: string) => {
  window.dispatchEvent(new CustomEvent('sample-closed', {detail:id}))
})
contextBridge.exposeInMainWorld('erpSample', Object.freeze(bridge))
