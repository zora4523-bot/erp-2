/**
 * 页面和 Windows 主进程之间的全部约定。页面只能调这里写的方法，没有别的通道。
 * 主进程不接收网址、请求头、文件路径、HTML 或系统命令；页面也拿不到登录凭证和文件路径。
 */

/** 主进程的回复。status 是服务器的状态码，0 表示没到服务器（断网、本机拒绝），body.error 是能直接给人看的话 */
export type Reply<T = any> = { status: number; body: T }
export type FileReply = { status: number; body: any; type?: string; bytes?: ArrayBuffer }

/** 业务接口用“方法 路径模板”点名，例如 GET /docs/{ref}。path、query 是模板里的参数，body 是 JSON 文本 */
export type Args = { path?: Record<string, string>; query?: Record<string, string>; body?: string }
export type SentFile = { name: string; bytes: ArrayBuffer }

export type AppState = {
  version: string
  channel: 'test' | 'release'
  /** offline：还没和服务器谈好；upgrade：版本太旧；ready：可以用了 */
  phase: 'offline' | 'upgrade' | 'ready'
  problem: string
  need: string
  /** 刚才因为锁屏、休眠或换人退回登录页 */
  notice: string
  /** 本机的待核对记录打不开，先处理才能继续保存和打印 */
  damaged: boolean
  ops: string[]
}

export type Draft = { kind: string; store: string; content: string }
export type DraftInfo = { kind: string; lines: number; at: string }

export type PendingRow = {
  id: string
  title: string
  no: string
  at: string
  state: 'unknown' | 'sending' | 'restored'
  /** 能按原编号查；打印和没有编号的操作只能人工核对 */
  lookup: boolean
  link: string
}
export type Conclusion = 'done' | 'not_done' | 'handled'

export type SheetView = {
  size: 'a4' | 'triple' | 'r80' | 'r58'
  template: string
  title: string
  terms: string
  footer: string
  prices: boolean
  debt: boolean
  attributes: boolean
  sizes: boolean
  large: boolean
  since: string
  until: string
  returns: boolean
}
export type SheetSource = { kind: 'doc' | 'statement'; ref: string; view: SheetView }
export type Preview = { id: string; data: any; company: any }
export type Printer = { id: string; name: string; ready: boolean }
export type Pair = { id: string; name: string; size: SheetView['size']; ready: boolean }
export type PrintJob = { mode: 'system' | 'direct'; pair?: string; again?: string; reason?: 'paper' | 'jam' | 'faint' | 'other' }

export type LeaveReply = 'ready' | 'asking' | 'stay'

export interface DesktopBridge {
  app: {
    state(): Promise<AppState>
    retry(): Promise<AppState>
    update(): Promise<void>
    help(): Promise<void>
    exit(): Promise<void>
    toTray(): Promise<void>
    repair(): Promise<Reply>
  }
  session: {
    login(phone: string, password: string): Promise<Reply>
    me(): Promise<Reply>
    choose(company: number): Promise<Reply>
    join(company: number, code: string, password: string | null): Promise<Reply>
    password(old: string, fresh: string): Promise<Reply>
    logout(): Promise<Reply>
  }
  business: { invoke(op: string, args: Args): Promise<Reply> }
  intent: {
    begin(op: string): Promise<Reply<{ handle: string }>>
    submit(handle: string, args: Args): Promise<Reply>
    discard(handle: string): Promise<void>
  }
  draft: {
    update(draft: Draft): Promise<Reply>
    clear(): Promise<void>
    info(): Promise<DraftInfo | null>
    take(): Promise<Draft | null>
    discard(): Promise<void>
  }
  pending: {
    list(page: number): Promise<{ rows: PendingRow[]; total: number }>
    /** state：found 已经存上，not_found 没查到，forbidden 现在没有权限看。没查成时 status 是 0 */
    lookup(id: string): Promise<Reply<{ state?: 'found' | 'not_found' | 'forbidden'; no?: string; error?: string }>>
    /** 由系统弹窗问人，再记下结论。关掉没选就没有 conclusion */
    resolve(id: string): Promise<Reply<{ conclusion?: Conclusion; error?: string }>>
  }
  input: { send(op: string, args: Args, file: SentFile): Promise<Reply> }
  media: { image(ref: string): Promise<FileReply> }
  output: {
    export(op: string, args: Args): Promise<Reply<{ saved: boolean; error?: string }>>
    saveImage(name: string, bytes: ArrayBuffer): Promise<Reply<{ saved: boolean; error?: string }>>
    printers(): Promise<Reply<{ printers: Printer[]; pairs: Pair[]; error?: string }>>
    pair(printer: string, size: SheetView['size']): Promise<Reply<{ paired: boolean; error?: string }>>
    /** 由系统弹窗确认。没有取消时 ok 是 false */
    unpair(pair: string): Promise<Reply<{ ok?: boolean; error?: string }>>
    preview(source: SheetSource): Promise<Reply<Preview & { error?: string; code?: string }>>
    submit(preview: string, job: PrintJob): Promise<Reply<{ result?: 'accepted' | 'cancelled' | 'unknown'; doc?: any; error?: string; code?: string; task?: string; pending?: string }>>
    cancel(preview?: string): Promise<void>
  }
  /** 允许在本机记住的显示偏好，按账号和企业分开；登录并选好企业后才读得到 */
  prefs: { get(): Promise<Record<string, string>>; set(key: string, value: string | null): Promise<void> }
  reminders: { set(enabled: boolean): Promise<boolean>; get(): Promise<boolean> }
  window: {
    onLeave(ask: (reply: (r: LeaveReply) => void) => void): void
  }
}
