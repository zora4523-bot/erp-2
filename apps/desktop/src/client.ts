/** Windows 客户端的主进程。窗口、登录、写入、打印、文件、托盘都从这里接起来，页面只能走 handlers 里列出的方法。 */
import { app, BrowserWindow, dialog, ipcMain, Menu, nativeImage, Notification, powerMonitor, safeStorage, screen, shell, Tray, type IpcMainEvent, type IpcMainInvokeEvent } from 'electron'
import { randomUUID } from 'node:crypto'
import { existsSync } from 'node:fs'
import { basename, dirname, join } from 'node:path'
import { older, type Config } from './config'
import type { AppState, Conclusion, LeaveReply, PendingRow, Reply, SheetView } from './contract'
import { Drafts } from './draft'
import { checkUpload, cloudFolder, folderProblem, imageType, isWorkbook, nameProblem, pathProblem, safeName, Taken, Vault } from './files'
import { Broken, Http, jsonOf, type Fetcher } from './http'
import { Damaged, Ledger, type Crypto, type Entry } from './ledger'
import { transport } from './net'
import { exact, OPS, Refused, resolve, text } from './ops'
import { Printing, SIZES, type Sheet } from './printing'
import { details, type Detail } from './queues'
import { Reminders } from './reminders'
import { reply, Session, Stale } from './session'
import { Store } from './store'
import { HOME, PAPER, partition, preferences, protect } from './ui'
import { Writes } from './writes'

const NAME = '进销存'
const PAPERS: Record<SheetView['size'], string> = { a4: 'A4', triple: '三联单 241×140', r80: '小票 80 毫米', r58: '小票 58 毫米' }
const XLSX_FILTER = [{ name: 'Excel 工作簿', extensions: ['xlsx'] }]

/** 本机加密。用不了就不许做要留记录的事，不降级成明文 */
const crypto: Crypto = {
  encrypt(value) {
    if (!safeStorage.isEncryptionAvailable()) throw new Error('这台电脑的凭证保护不可用，不能保存和打印，请联系管理员')
    return safeStorage.encryptString(value)
  },
  decrypt: (data) => safeStorage.decryptString(data),
}

export type Client = { root(): BrowserWindow | null; session: Session; lock(why?: string): void; show(): void; quit(): void }

export async function start(config: Config, fetcher?: Fetcher): Promise<Client> {
  const dir = app.getPath('userData')
  const uiSession = partition('ui')
  partition('paper')
  const http = new Http(config.server, fetcher ?? transport())
  const ledger = new Ledger(join(dir, 'records'), crypto)
  const store = new Store(join(dir, 'settings'), crypto)
  const vault = new Vault(join(dir, 'staging'))
  const drafts = new Drafts()

  let root: BrowserWindow | null = null
  let tray: Tray | null = null
  let notice = ''                               // 登录页上告诉他为什么退回来了
  let phase: AppState['phase'] = 'offline', problem = '', need = ''
  let leaving: { id: string; settle(r: LeaveReply | 'silent'): void } | null = null
  let quitting = false, rebuilding = false, again = false, exporting = false, watching = false
  let inTray = false
  let note: Notification | null = null
  const crashes: number[] = []

  const session = new Session(http, config.version, (event) => {
    if (event === 'upgrade') {
      phase = 'upgrade'
      need = session.need
    } else if (event === 'signed_out' || event === 'scope') {
      if (event === 'signed_out' && watching) drafts.seal()             // 登录过期或锁屏：没写完的单先留着
      if (event === 'scope' && watching) notice = '企业或账套已切换，请重新核对'
      stopWork()
      if (watching) void rebuild()
    }
  })
  const reminders = new Reminders(session, remind, () => (note?.close(), (note = null)))
  const writes = new Writes(session, ledger, { draft: { sent: () => drafts.sent(), back: () => drafts.back(), done: () => drafts.done() }, changed: () => {} })
  const printing = new Printing({ session, ledger, paint, paired, confirm: confirmDirect, changed: () => {} })

  // ---------- 窗口 ----------

  function stopWork() {
    printing.abort()
    reminders.stop()
  }

  let bounds: Electron.Rectangle | null = null

  function create() {
    const area = screen.getPrimaryDisplay().workArea
    const win = new BrowserWindow({
      ...(bounds && onScreen(bounds) ? bounds : { width: Math.min(1360, area.width), height: Math.min(860, area.height) }),
      minWidth: Math.min(720, area.width), minHeight: Math.min(480, area.height),      // 1080p 开 200% 缩放时只剩 960×492
      show: false, title: NAME, icon: join(__dirname, 'icon.png'), backgroundColor: '#f5f6f8', autoHideMenuBar: true,
      webPreferences: { ...preferences, partition: 'erp-ui', preload: join(__dirname, 'preload.js') },
    })
    root = win
    protect(win, HOME)
    win.once('ready-to-show', () => { if (root === win && !inTray) win.show() })
    win.on('close', (e) => {
      if (quitting || root !== win) return
      e.preventDefault()
      void quit()
    })
    win.on('closed', () => { if (root === win) root = null })
    win.webContents.on('preload-error', () => {          // 桥没装上，页面什么都做不了，连退出都退不了
      if (quitting) return
      dialog.showErrorBox(NAME, '程序没有装好，请重新安装。')
      finish()
    })
    win.webContents.on('render-process-gone', () => {
      if (root !== win || quitting) return
      drafts.seal()
      crashes.push(Date.now())
      if (crashes.filter((t) => t > Date.now() - 60_000).length > 3) {
        dialog.showErrorBox(NAME, '页面反复出错，程序将退出。请重新打开，问题还在的话联系管理员。')
        return finish()
      }
      notice = '页面刚才出错了，已经重新打开'
      stopWork()
      void rebuild()
    })
    win.on('page-title-updated', (e, title) => {
      e.preventDefault()
      win.setTitle(title && title !== NAME ? `${title} - ${NAME}` : NAME)
    })
    void win.loadURL(HOME)
  }

  function onScreen(b: Electron.Rectangle) {
    return screen.getAllDisplays().some(({ workArea: a }) => b.x < a.x + a.width - 80 && b.x + b.width > a.x + 80 && b.y >= a.y - 8 && b.y < a.y + a.height - 60)
  }

  /** 销毁旧窗口，清空它的存储和缓存，再开一个新的。切企业、锁屏、退出登录都走这里，旧店的内容不会留在页面里 */
  async function rebuild() {
    if (rebuilding) return void (again = true)
    rebuilding = true
    try {
      do {
        again = false
        leaving?.settle('silent')
        const old = root
        root = null
        if (old && !old.isDestroyed()) {
          if (!old.isMaximized() && !old.isMinimized()) bounds = old.getBounds()
          old.destroy()
        }
        await uiSession.clearStorageData()
        await uiSession.clearCache()
      } while (again)
      if (!quitting) create()
    } finally { rebuilding = false }
  }

  function show() {
    inTray = false
    if (!root) return
    if (root.isMinimized()) root.restore()
    root.show()
    root.focus()
  }

  // ---------- 离开 ----------

  /** 问页面能不能走。页面 5 秒没答话，或者说了“正在问人”却一分钟没有下文，由人决定要不要强行离开 */
  function mayLeave(): Promise<boolean> {
    const win = root
    if (!win) return Promise.resolve(true)
    leaving?.settle('stay')
    return new Promise<boolean>((resolve) => {
      const id = randomUUID()
      let timer: NodeJS.Timeout | undefined
      const settle = (r: LeaveReply | 'silent') => {
        clearTimeout(timer)
        if (r === 'asking') return watch(60_000)
        if (leaving?.id === id) leaving = null
        resolve(r === 'ready' || r === 'silent')
      }
      const watch = (ms: number) => {
        timer = setTimeout(async () => {
          if (leaving?.id !== id) return
          const { response } = await dialog.showMessageBox(win, { type: 'warning', title: NAME, message: '页面没有回应', detail: '没保存的内容可能会丢。', buttons: ['继续等待', '强制离开'], defaultId: 0, cancelId: 0, noLink: true })
          settle(response === 1 ? 'ready' : 'stay')
        }, ms)
      }
      leaving = { id, settle }
      watch(5000)
      win.webContents.send('erp:leave', id)
    })
  }

  async function busyNow(): Promise<boolean> {
    if (!writes.active && !printing.active && !exporting) return false
    if (root) await dialog.showMessageBox(root, { type: 'info', title: NAME, message: writes.active ? '还有操作没有结果，请稍等' : printing.active ? '正在打印，请先处理完' : '正在导出文件，请稍等', buttons: ['知道了'], noLink: true })
    return true
  }

  /** 交班前提醒：这个人在这家还有没弄清楚的 */
  async function handOver(verb: string): Promise<boolean> {
    const n = session.scope ? ledger.unsettled(session.scope).length : 0
    if (!n || !root) return true
    const { response } = await dialog.showMessageBox(root, { type: 'warning', title: NAME, message: `还有 ${n} 条操作不知道结果`, detail: '请先到“待核对”里核实。继续的话，这些记录会留在本机，下次用同一个账号登录还能看到。', buttons: ['返回核对', verb], defaultId: 0, cancelId: 0, noLink: true })
    return response === 1
  }

  /** 走之前要过的三关：没有在途的、页面同意、交班提醒。问的当口锁了屏或换了人，就当没点过 */
  async function cleared(verb: string): Promise<boolean> {
    const at = session.generation
    const ok = !(await busyNow()) && (await mayLeave()) && at === session.generation && (await handOver(verb))
    if (at !== session.generation) throw new Stale()
    return ok
  }

  async function quit() {
    if (quitting) return
    if (inTray) show()
    if ((await cleared('仍然退出').catch(() => false)) && !quitting) finish()
  }

  /** 本机马上清空，注销最多等 2 秒 */
  function finish() {
    quitting = true
    watching = false
    drafts.drop()
    stopWork()
    root?.hide()
    const told = session.logout()
    void Promise.race([told, new Promise((r) => setTimeout(r, 2000))]).finally(() => {
      root?.destroy()
      tray?.destroy()
      app.quit()
    })
  }

  /** 锁屏、休眠：窗口立刻销毁，登录作废，回来要重新输密码 */
  function lock(why = '电脑锁屏或休眠过，请重新登录') {
    if (!session.signedIn && !session.moving) return          // 正在登录也算：不能锁着屏把登录做完
    notice = why
    drafts.seal()
    root?.hide()
    void session.logout()
    if (!watching) void rebuild()
  }

  // ---------- 托盘和提醒 ----------

  function toTray() {
    if (!tray) {
      const icon = nativeImage.createFromPath(join(__dirname, 'tray.png'))
      tray = new Tray(icon)
      tray.setToolTip(NAME)
      tray.setContextMenu(Menu.buildFromTemplate([{ label: '打开', click: show }, { type: 'separator' }, { label: '退出', click: () => (show(), void quit()) }]))
      tray.on('click', show)
    }
    inTray = true
    root?.hide()
  }

  function remind() {
    if (!Notification.isSupported()) return
    note?.close()
    note = new Notification({ title: NAME, body: '有新的待办，点这里查看', silent: false })
    note.on('click', show)          // 只把窗口叫出来，回到前台会重新核对身份
    note.show()
  }

  // ---------- 和服务器谈版本 ----------

  async function connect() {
    phase = 'offline'
    problem = ''
    try {
      const raw = await http.send({ method: 'GET', path: '/api/desktop/capabilities', headers: { 'X-ERP': '1', 'X-ERP-App': 'windows', 'X-ERP-Version': config.version }, timeout: 10_000, limit: 64 * 1024 })
      const c = raw.status === 200 ? jsonOf(raw) : undefined
      if (c?.contract !== 1 || typeof c.minimum !== 'string') problem = raw.status === 200 || raw.status === 404 ? '服务器还不支持 Windows 客户端，请联系管理员升级服务器' : '服务器暂时不可用，请稍后重试'
      else if (older(config.version, c.minimum)) (phase = 'upgrade', need = c.minimum)
      else phase = 'ready'
    } catch (e) { problem = e instanceof Broken ? e.message : '连不上服务器' }
  }

  const state = (): AppState => ({
    version: config.version, channel: config.channel, phase, problem, need, notice, damaged: ledger.damaged,
    ops: Object.entries(OPS).filter(([, o]) => o.kind !== 'identity').map(([op, o]) => o.kind + ' ' + op),
  })

  // ---------- 文件 ----------

  /** 选位置 → 取内容 → 核对身份没变 → 落盘。名字撞了就让他换，从不覆盖 */
  async function saveAs(suggest: string, ext: 'xlsx' | 'png', load: () => Promise<Uint8Array | Reply>): Promise<Reply> {
    const win = root
    if (!win) throw new Stale()
    if (exporting) return { status: 409, body: { error: '正在导出另一个文件，请稍候' } }
    exporting = true
    let staged = ''
    try {
      const at = session.generation
      let name = suggest, folder = app.getPath('documents'), path = ''
      for (let warn = ''; ;) {
        if (warn) await dialog.showMessageBox(win, { type: 'warning', title: NAME, message: warn, buttons: ['重新选择'], noLink: true })
        const pick = await dialog.showSaveDialog(win, { title: '另存为', defaultPath: join(folder, name), filters: ext === 'xlsx' ? XLSX_FILTER : [{ name: '图片', extensions: ['png'] }], properties: ['dontAddToRecent'] })
        if (pick.canceled || !pick.filePath) return { status: 200, body: { saved: false } }
        path = pick.filePath
        folder = dirname(path)
        name = basename(path)
        warn = nameProblem(name, ext) || (process.platform === 'win32' ? pathProblem(path) : '') || folderProblem(folder)
        if (!warn && existsSync(path)) {
          warn = '这个位置已经有同名文件，原来的文件不会改动。请换个名字'
          name = freeName(folder, name, ext)
        }
        if (warn) continue
        if (!cloudFolder(folder)) break
        const { response } = await dialog.showMessageBox(win, { type: 'warning', title: NAME, message: '这个文件夹会同步到 OneDrive', detail: '导出的内容会传到网上，同一个 OneDrive 账号的人都看得到。', buttons: ['换个位置', '仍然存在这里'], defaultId: 0, cancelId: 0, noLink: true })
        if (response === 1) break
      }
      const got = await load()
      if (!(got instanceof Uint8Array)) return got
      staged = vault.stage(got)
      if (at !== session.generation || !root) throw new Stale()
      const bad = folderProblem(folder)          // 选完到落盘之间文件夹可能被换掉
      if (bad) return { status: 0, body: { error: bad } }
      vault.publish(staged, path, got)
      return { status: 200, body: { saved: true } }
    } catch (e) {
      if (e instanceof Taken) return { status: 0, body: { error: e.message } }
      if ((e as NodeJS.ErrnoException).code) return { status: 0, body: { error: (e as NodeJS.ErrnoException).code === 'ENOSPC' ? '磁盘满了，没有存上' : '没有存上，请换个位置再试' } }
      throw e
    } finally {
      exporting = false
      if (staged) vault.drop(staged)
    }
  }

  function freeName(folder: string, name: string, ext: string) {
    const stem = name.slice(0, -ext.length - 1).replace(/ \(\d+\)$/, '')
    for (let n = 2; n < 1000; n++) if (!existsSync(join(folder, `${stem} (${n}).${ext}`))) return `${stem} (${n}).${ext}`
    return `${stem} ${Date.now()}.${ext}`
  }

  // ---------- 打印 ----------

  /** 纸样窗口：没有桥，只显示主进程给的数据。系统对话框要有个看得见的主人，所以走系统框时把纸样摆出来 */
  async function paint(sheet: Sheet) {
    const win = new BrowserWindow({
      width: sheet.source.view.size === 'triple' ? 1000 : 880, height: 760, show: false, title: '打印', backgroundColor: '#ffffff', autoHideMenuBar: true, minimizable: false,
      ...(root ? { parent: root, modal: process.platform === 'win32' } : {}),
      webPreferences: { ...preferences, partition: 'erp-paper', backgroundThrottling: false },
    })
    protect(win, PAPER)
    try {
      await win.loadURL(PAPER)
      const size: { width: number; height: number; fits: boolean } = await win.webContents.executeJavaScript(`erpPaper(JSON.parse(${JSON.stringify(JSON.stringify(sheet))}))`)
      if (!size?.fits || !(size.height > 0)) throw new Refused('内容比纸宽，请换宽一点的纸')
      if (sheet.source.view.size.startsWith('r') && size.height > 3000) throw new Refused('小票太长，请换成 A4 或三联单')      // A4、三联由系统分页，多长都行
      return {
        send(mode: 'system' | 'direct', queue: string | undefined, done: (ok: boolean, why: string) => void) {
          if (mode === 'system') win.show()
          win.once('closed', () => done(false, 'closed'))
          win.webContents.print({
            silent: mode === 'direct', ...(queue ? { deviceName: queue } : {}), copies: 1, printBackground: false,
            pageSize: sheet.source.view.size === 'a4' ? 'A4' : { width: Math.round(size.width * 1000), height: Math.round(size.height * 1000) },
          }, done)
        },
        close: () => { if (!win.isDestroyed()) win.destroy() },
      }
    } catch (e) {
      if (!win.isDestroyed()) win.destroy()
      throw e
    }
  }

  const tokens = new Map<string, string>()          // 队列名 → 给页面的编号，本次打开期间不变。页面不能自己报队列名
  const tokenOf = (queue: string) => tokens.get(queue) ?? (tokens.set(queue, randomUUID()), tokens.get(queue)!)

  type Queue = { name: string; title: string; driver: string; ready: boolean }
  /** 本机的打印机。驱动、版本、端口连在一起是它的身份，变了的话以前试过的不算数 */
  async function queues(): Promise<Queue[]> {
    if (!root) return []
    const [all, more] = await Promise.all([root.webContents.getPrintersAsync(), details().catch(() => new Map<string, Detail>())])
    return all.map((p) => { const d = more ? more.get(p.name) : { driver: 'test', ready: true }; return { name: p.name, title: p.displayName || p.name, driver: d?.driver ?? '', ready: !!d?.ready } })
  }

  async function paired(id: string, size: SheetView['size']) {
    const pair = store.pairs.find((p) => p.id === id)
    if (!pair || pair.size !== size) throw new Refused('这台打印机没有配对这种纸，请到“设备”里配对，或者用系统打印')
    const now = (await queues()).find((p) => p.name === pair.queue)
    if (!now) throw new Refused('找不到配对的打印机，请检查连接，或者用系统打印')
    if (!now.driver) throw new Refused('读不到打印机的驱动和状态，请用系统打印')
    if (now.driver !== pair.driver) throw new Refused('打印机的驱动或端口变了，请重新配对后再直接打印')
    if (!now.ready) throw new Refused('打印机离线、缺纸或有错误，请处理后再打')
    return { name: now.title, key: now.name }
  }

  async function confirmDirect(sheet: Sheet, queue: string) {
    if (!root) return false
    const { response } = await dialog.showMessageBox(root, {
      type: 'question', title: '直接打印', message: `${sheet.source.kind === 'doc' ? sheet.data.no : sheet.data.party.name + ' 对账单'}`,
      detail: `企业　${sheet.company.name}\n打印机　${queue}\n纸张　${PAPERS[sheet.source.view.size]}\n份数　1 份`, buttons: ['打印', '取消'], defaultId: 0, cancelId: 1, noLink: true,
    })
    return response === 0
  }

  async function printers(): Promise<Reply> {
    const all = await queues()
    return {
      status: 200, body: {
        printers: all.map((p) => ({ id: tokenOf(p.name), name: p.title, ready: p.ready })),
        pairs: store.pairs.map((x) => { const p = all.find((q) => q.name === x.queue); return { id: x.id, name: p?.title || x.queue, size: x.size, ready: !!p?.ready && p.driver === x.driver } }),
      },
    }
  }

  let pairing = false
  /** 配对：先打一张试纸，由人看过纸宽、裁切都对了才记下来 */
  async function pair(token: unknown, size: unknown): Promise<Reply> {
    if (pairing || printing.active) throw new Refused('正在打印，请稍候')
    pairing = true
    try { return await tryPair(token, size) } finally { pairing = false }
  }

  async function tryPair(token: unknown, size: unknown): Promise<Reply> {
    const at = session.generation
    /** 打试纸要好一会儿，中途锁屏、换人就作废，后来的人不能替前一个人确认 */
    const mine = () => { if (at !== session.generation || !root) throw new Stale(); return root }
    if (!session.identity?.perms.includes('setting.edit')) return { status: 403, body: { error: '配对打印机需要“系统设置”的权限' } }
    if (typeof token !== 'string' || !SIZES.includes(size as any)) throw new Refused('打印机不对')
    const paper = size as SheetView['size'], printer = (await queues()).find((p) => tokens.get(p.name) === token)
    if (!printer) throw new Refused('找不到这台打印机，请刷新后重试')
    if (!printer.driver) throw new Refused('读不到打印机的驱动和状态，不能配对。可以用系统打印')
    if (!printer.ready) throw new Refused('打印机离线、缺纸或有错误，请处理后再配对')
    const { title } = printer
    const ask = await dialog.showMessageBox(mine(), { type: 'question', title: '配对打印机', message: `用“${title}”打一张${PAPERS[paper]}的试纸？`, detail: '试纸上没有业务内容。请先装好对应的纸。', buttons: ['打试纸', '取消'], defaultId: 0, cancelId: 1, noLink: true })
    if (ask.response !== 0) return { status: 200, body: { paired: false } }
    mine()
    const sheet = await paint(sample(paper))
    let sent = ''
    try {
      sent = await new Promise<string>((r) => {
        const t = setTimeout(() => r('没有回音'), 30_000)
        sheet.send('direct', printer.name, (ok, why) => (clearTimeout(t), r(ok ? '' : why || '没有接单')))
      })
    } finally { sheet.close() }
    mine()
    if (sent) return { status: 0, body: { error: '试纸没有打出来，没有配对' } }
    const good = await dialog.showMessageBox(mine(), { type: 'question', title: '配对打印机', message: '试纸打得对吗？', detail: '看四边有没有被切掉、字有没有超出纸宽、纸有没有多走或少走。', buttons: ['都对，配对', '不对'], defaultId: 1, cancelId: 1, noLink: true })
    mine()
    if (good.response !== 0) return { status: 200, body: { paired: false } }
    store.addPair(printer.name, printer.driver, paper)
    return { status: 200, body: { paired: true } }
  }

  // ---------- 待核对 ----------

  function row(e: Entry): PendingRow {
    const moved = e.book !== session.identity?.book
    const base = { 'POST /docs': 'doc', 'PUT /docs/{ref}': 'doc', PRINT: 'doc' }[e.op]
    const ref = e.result?.id ?? (/^\/(?:docs|exchanges)\/(\d+)/.exec(e.target)?.[1])
    return {
      id: e.id, title: e.title, no: e.result?.no ?? '', at: e.at, state: moved ? 'restored' : e.state === 'sending' ? 'sending' : 'unknown', lookup: !moved && !!e.kind,
      link: !moved && ref && (base === 'doc' && !e.target.startsWith('/statement') || e.target.startsWith('/docs/')) ? `/doc/${ref}` : '',
    }
  }

  /** 记下结论会解开“没核对完不能再提交”的锁，改不回来，所以由系统弹窗问人，不听页面的 */
  async function conclude(id: unknown): Promise<Reply> {
    const e = ledger.get(text(id, 36), session.scope), at = session.generation
    if (!e || e.state !== 'unknown') return { status: 404, body: { error: '这条已经处理过了' } }
    if (!root) throw new Stale()
    const print = e.op === 'PRINT'
    const choices: [Conclusion, string][] = [['done', print ? '打出来了' : '已经存上了'], ['not_done', print ? '没打出来' : '确认没有存上'], ['handled', '用别的办法处理了']]
    const { response } = await dialog.showMessageBox(root, {
      type: 'question', title: '核对的结果', message: print ? '打出来了吗？' : '核对下来，存上了没有？',
      detail: `${e.title}${e.result?.no ? ' ' + e.result.no : ''}，${new Date(e.at).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short', hour12: false })}\n${print ? '请先看看打印机和它的任务列表。' : '请先对过单据、收付记录和纸单。'}这里只记结论，不改账目，也不会重新提交或打印。`,
      buttons: [...choices.map(([, say]) => say), '先不记'], defaultId: 3, cancelId: 3, noLink: true,
    })
    if (at !== session.generation) throw new Stale()
    const conclusion = choices[response]?.[0]
    if (!conclusion) return { status: 200, body: {} }
    if (ledger.get(e.id, session.scope)?.state !== 'unknown') return { status: 404, body: { error: '这条已经处理过了' } }
    ledger.resolve(e.id, conclusion)
    return { status: 200, body: { conclusion } }
  }

  async function sure(message: string, detail: string, ok: string): Promise<boolean> {
    const at = session.generation
    if (!root) throw new Stale()
    const { response } = await dialog.showMessageBox(root, { type: 'question', title: NAME, message, detail, buttons: [ok, '取消'], defaultId: 1, cancelId: 1, noLink: true })
    if (at !== session.generation) throw new Stale()
    return response === 0
  }

  // ---------- 页面能调的全部方法 ----------

  const handlers: Record<string, (...args: any[]) => unknown> = {
    'app.state': () => { const s = state(); return s },
    'app.retry': async () => (await connect(), state()),
    'app.update': async () => {
      if (config.update) {
        if (await sure('下载新版本？', '会用浏览器下载安装包。下载好以后双击打开，按提示更新，再重新打开程序。待核对的记录会留着。\n\n这台电脑不让装程序的话，请联系管理员统一安装。请不要先卸载，卸载会丢掉待核对的记录。', '去下载')) await shell.openExternal(config.update)
      } else if (root) await dialog.showMessageBox(root, { type: 'info', title: NAME, message: '请联系管理员升级', buttons: ['知道了'], noLink: true })
    },
    'app.help': async () => {
      // 地址由主进程自己向服务器要，不收页面给的
      const info = jsonOf(await http.send({ method: 'GET', path: '/api/public/info', headers: { 'X-ERP': '1', 'X-ERP-App': 'windows', 'X-ERP-Version': config.version } }))
      const help = typeof info?.help_url === 'string' ? info.help_url : ''
      let url: URL
      try { url = new URL(help) } catch { return }
      if (url.protocol !== 'https:' || !root) return
      const { response } = await dialog.showMessageBox(root, { type: 'question', title: NAME, message: '用浏览器打开使用帮助？', detail: url.href, buttons: ['打开', '取消'], defaultId: 0, cancelId: 1, noLink: true })
      if (response === 0) await shell.openExternal(url.href)
    },
    'app.exit': () => void quit(),
    'app.toTray': () => toTray(),
    'app.repair': async () => {
      if (!ledger.damaged || !root) return { status: 200, body: { ok: true } }
      // 这份记录是这台电脑上所有人、所有企业共用的，不能让没登录的人清掉
      if (!session.identity?.perms.includes('setting.edit')) return { status: 403, body: { error: '请有“系统设置”权限的人登录后处理' } }
      const { response } = await dialog.showMessageBox(root, { type: 'warning', title: NAME, message: '本机的待核对记录打不开', detail: '里面可能有不知道结果的保存和打印，用过这台电脑的人都算。请先核对最近的单据、收付款和纸单，再重新开始。打不开的文件会改名留在本机，不会删掉。', buttons: ['先去核对', '已经核对，重新开始'], defaultId: 0, cancelId: 0, noLink: true })
      if (response === 1) ledger.reset()
      return { status: 200, body: { ok: response === 1 } }
    },

    'session.login': async (phone, password) => {
      if (phase !== 'ready') await connect()
      if (phase !== 'ready') return { status: phase === 'upgrade' ? 426 : 0, body: { error: phase === 'upgrade' ? '这个版本太旧了，请先升级' : problem } }
      if (typeof phone !== 'string' || !/^1\d{10}$/.test(phone)) throw new Refused('手机号不对')
      watching = false
      const r = await session.login(phone, text(password, 100, '密码')).finally(() => { watching = true })
      if (r.status === 200) notice = ''
      return r
    },
    'session.me': () => session.me(),
    'session.choose': async (company) => {
      if (!Number.isSafeInteger(company)) throw new Refused('企业不对')
      return move(() => session.choose(company))
    },
    'session.join': async (company, code, password) => {
      if (!Number.isSafeInteger(company) || (password !== null && typeof password !== 'string')) throw new Refused('加入码不对')
      return move(() => session.join(company, text(code, 20, '加入码'), password))
    },
    'session.password': async (old, fresh) => {
      const r = await session.password(text(old, 100, '密码'), text(fresh, 100, '密码'))
      if (r.status === 200) {
        notice = '密码已修改，请用新密码登录'
        drafts.drop()
        void session.logout()
      }
      return r
    },
    'session.logout': async () => {
      if (!(await cleared('仍然退出登录'))) return stay
      drafts.drop()
      watching = false
      const told = session.logout(), at = session.generation
      watching = true
      void told.then((ok) => { if (!ok && at === session.generation) notice = '已在本机退出。网络不通，服务器上的登录会到期自动失效' })
      await Promise.race([told, new Promise((r) => setTimeout(r, 2000))])
      void rebuild()
      return { status: 200, body: { ok: true } }
    },

    'business.invoke': async (op, args) => {
      const call = resolve(op, ['read', 'query', 'public'], args)
      if (call.rule.kind === 'public') return reply(await http.send({ method: 'GET', path: call.path, headers: { 'X-ERP': '1', 'X-ERP-App': 'windows', 'X-ERP-Version': config.version } }))
      return reply(await session.call({ method: call.method, path: call.path, body: call.body, timeout: 60_000 }))
    },
    'intent.begin': (op) => writes.begin(op),
    'intent.submit': (handle, args) => writes.submit(handle, args),
    'intent.discard': (handle) => writes.discard(handle),

    'draft.update': (draft) => (drafts.update(draft, session.identity), { status: 200, body: { ok: true } }),
    'draft.clear': () => drafts.clear(),
    'draft.info': () => drafts.info(session.identity),
    'draft.take': () => drafts.take(session.identity),
    'draft.discard': () => drafts.drop(),

    'pending.list': (page) => {
      const all = session.scope ? ledger.unsettled(session.scope).toReversed() : [], from = (Math.max(1, Number(page) || 1) - 1) * 50
      return { rows: all.slice(from, from + 50).map(row), total: all.length }
    },
    'pending.lookup': async (id) => {
      const e = ledger.get(text(id, 36), session.scope)
      if (!e || e.state !== 'unknown') return { status: 404, body: { error: '这条已经处理过了' } }
      const r = await writes.lookup(e)
      if (r.state === 'failed') return { status: 0, body: { error: '没有查成：' + r.error } }
      return { status: 200, body: r.state === 'found' ? { state: r.state, no: r.no } : { state: r.state } }
    },
    'pending.resolve': (id) => conclude(id),

    'input.send': async (op, args, file) => {
      const f = exact(file, ['name', 'bytes'], '文件') as any
      if (Object.hasOwn(OPS, op) && OPS[op].kind === 'import') {          // 一次改几千条资料，不能页面说导就导
        checkUpload('import', f)
        if (!(await sure(`导入“${f.name}”？`, `${OPS[op].name}，会新增和修改资料。`, '导入'))) return { status: 0, body: { error: '没有导入', code: 'cancelled' } }
      }
      return writes.upload(op, args, f, checkUpload)
    },
    'media.image': async (ref) => {
      const call = resolve('GET /files/{ref}', ['image'], { path: { ref } })
      const raw = await session.call({ method: 'GET', path: call.path, limit: 12 * 1024 * 1024 })
      if (raw.status !== 200) return reply(raw)
      const type = imageType(raw.bytes)
      return type ? { status: 200, body: {}, type, bytes: raw.bytes.buffer } : { status: 502, body: { error: '图片打不开' } }
    },

    'output.export': (op, args) => {
      const call = resolve(op, ['export'], args)
      return saveAs(safeName(`${call.rule.file ?? '导出'} ${today()}`, 'xlsx'), 'xlsx', async () => {
        const raw = await session.call({ method: 'GET', path: call.path, timeout: 120_000, limit: 64 * 1024 * 1024 })
        if (raw.status !== 200) return reply(raw)
        if (!isWorkbook(raw.bytes)) return { status: 502, body: { error: '导出的文件不完整，没有保存，请再试一次' } }
        return raw.bytes
      })
    },
    'output.saveImage': (name, bytes) => {
      if (!(bytes instanceof ArrayBuffer) || bytes.byteLength > 20 * 1024 * 1024 || imageType(new Uint8Array(bytes)) !== 'image/png') throw new Refused('图片不对')
      return saveAs(safeName(text(name, 200, '文件名'), 'png'), 'png', async () => new Uint8Array(bytes))
    },
    'output.printers': () => printers(),
    'output.pair': (token, size) => pair(token, size),
    'output.unpair': async (id) => {
      if (!session.identity?.perms.includes('setting.edit')) return { status: 403, body: { error: '取消配对需要“系统设置”的权限' } }
      const pair = store.pairs.find((p) => p.id === id)
      if (!pair || !(await sure(`取消配对“${pair.queue}”？`, `${PAPERS[pair.size]}。取消后仍然可以用系统打印。`, '取消配对'))) return { status: 200, body: { ok: false } }
      store.dropPair(id)
      return { status: 200, body: { ok: true } }
    },
    'output.preview': (source) => printing.preview(source),
    'output.submit': (id, job) => printing.submit(id, job),
    'output.cancel': (id) => printing.cancel(id),

    'prefs.get': () => (session.scope ? store.prefs(session.scope) : {}),
    'prefs.set': (key, value) => { if (session.scope) store.setPref(session.scope, key, value) },
    'reminders.set': async (on) => {
      if (typeof on !== 'boolean') throw new Refused('参数不对')
      return on ? reminders.start() : (reminders.stop(), false)
    },
    'reminders.get': () => reminders.on,
  }
  const stay: Reply = { status: 0, body: { error: '', code: 'stay' } }

  /** 换企业、加入企业：等在途的写入和打印，问过没保存的，再切；切完整个窗口重来 */
  async function move(go: () => Promise<Reply>): Promise<Reply> {
    if (!(await cleared('仍然切换'))) return stay
    if (session.identity) drafts.drop()         // 锁屏后重新登录、还没选企业的，草稿留到选好以后核对
    stopWork()
    const r = await go()
    if (r.status === 200) {
      notice = ''
      void rebuild()
    }
    return r
  }

  const today = () => new Date().toLocaleDateString('sv-SE')

  function mine(e: IpcMainInvokeEvent | IpcMainEvent) {
    return !!root && !root.isDestroyed() && e.sender === root.webContents && e.senderFrame === root.webContents.mainFrame && !!e.senderFrame?.url.startsWith(HOME)
  }
  for (const [name, run] of Object.entries(handlers)) {
    ipcMain.handle('erp:' + name, async (e, ...args) => {
      if (!mine(e)) throw new Error('来源不符')
      if (args.length > run.length) throw new Error('参数不对')
      try {
        return await run(...args)
      } catch (x) {
        if (x instanceof Refused) return { status: 0, body: { error: x.message, code: x.code } }
        if (x instanceof Damaged) return { status: 0, body: { error: x.message, code: 'damaged' } }
        if (x instanceof Broken) return { status: 0, body: { error: x.message, code: x.why } }
        if (x instanceof Stale) return { status: 0, body: { error: x.message, code: 'stale' } }
        console.error(name, (x as Error)?.name)             // 只记方法名和错误种类，不记内容
        return { status: 0, body: { error: x instanceof Error && /[\u4e00-\u9fa5]/.test(x.message) ? x.message : '这台电脑上出了点问题，请重试' } }
      }
    })
  }
  ipcMain.on('erp:left', (e, id: unknown, r: unknown) => {
    if (mine(e) && leaving && leaving.id === id && ['ready', 'asking', 'stay'].includes(r as string)) leaving.settle(r as LeaveReply)
  })

  powerMonitor.on('lock-screen', () => lock())
  powerMonitor.on('suspend', () => lock())
  app.on('before-quit', () => { quitting = true })
  app.on('window-all-closed', () => { if (quitting) app.quit() })

  await connect()
  watching = true
  create()
  return { root: () => root, session, lock, show, quit: () => void quit() }
}

/** 试纸：边框、刻度和中文，看得出有没有切边 */
function sample(size: SheetView['size']): Sheet {
  return { source: { kind: 'doc', ref: '0', view: { size, template: 'sample', title: '打印测试', terms: '', footer: '', prices: false, debt: false, attributes: false, sizes: false, large: false, since: '', until: '', returns: true } }, data: null, company: { name: NAME, settings: {} } }
}
