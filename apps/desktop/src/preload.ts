import { contextBridge, ipcRenderer } from 'electron'
import type { DesktopBridge, LeaveReply } from './contract'

const call = (name: string) => (...args: unknown[]) => ipcRenderer.invoke('erp:' + name, ...args) as Promise<any>

let ask: Parameters<DesktopBridge['window']['onLeave']>[0] | null = null
ipcRenderer.on('erp:leave', (_e, id: string) => {
  const answer = (r: LeaveReply) => ipcRenderer.send('erp:left', id, r)
  ask ? ask(answer) : answer('ready')
})

const bridge: DesktopBridge = {
  app: { state: call('app.state'), retry: call('app.retry'), update: call('app.update'), help: call('app.help'), exit: call('app.exit'), toTray: call('app.toTray'), repair: call('app.repair') },
  session: { login: call('session.login'), me: call('session.me'), choose: call('session.choose'), join: call('session.join'), password: call('session.password'), logout: call('session.logout') },
  business: { invoke: call('business.invoke') },
  intent: { begin: call('intent.begin'), submit: call('intent.submit'), discard: call('intent.discard') },
  draft: { update: call('draft.update'), clear: call('draft.clear'), info: call('draft.info'), take: call('draft.take'), discard: call('draft.discard') },
  pending: { list: call('pending.list'), lookup: call('pending.lookup'), resolve: call('pending.resolve') },
  input: { send: call('input.send') },
  media: { image: call('media.image') },
  output: {
    export: call('output.export'), saveImage: call('output.saveImage'), printers: call('output.printers'), pair: call('output.pair'), unpair: call('output.unpair'),
    preview: call('output.preview'), submit: call('output.submit'), cancel: call('output.cancel'),
  },
  prefs: { get: call('prefs.get'), set: call('prefs.set') },
  reminders: { set: call('reminders.set'), get: call('reminders.get') },
  window: { onLeave: (f) => { ask = f } },
}
contextBridge.exposeInMainWorld('erpDesktop', bridge)
