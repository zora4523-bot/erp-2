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
ipcRenderer.on('sample:closed', (_event, id: string) => {
  window.dispatchEvent(new CustomEvent('sample-closed', {detail:id}))
})
contextBridge.exposeInMainWorld('erpSample', Object.freeze(bridge))
