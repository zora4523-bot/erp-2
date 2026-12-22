import { common } from '@kit.AbilityKit'
import { UIContext } from '@kit.ArkUI'
import { webview } from '@kit.ArkWeb'
import { scanBarcode, scanCore } from '@kit.ScanKit'
import { call } from '@kit.TelephonyKit'
import { Answer, fail, permitted, positive, RequestData, TRANSITIONS } from './Policy'
import { Transport, configured } from './Transport'
import { Files } from '../device/Files'
import { Journal } from '../device/Journal'
import { Retention } from '../device/Retention'
import { Printer } from '../device/Printer'
import { clearReminders, releasePrevious, setReminders, retireReminders, remindersActive } from '../device/Reminders'
import { KEY, TEMP_KEY, forget, label, methods, read, store } from '../device/Vault'

interface AuthResponse { token: string }
interface Account { id: number; vendor: boolean }
interface Member { role: string; perms: string[]; see_cost: boolean; own_only: boolean }
interface Company { id: number; edition?: number; generation?: number; warehouses: number[] | null; member: Member }
interface Identity { account: Account; company: Company | null; blocked?: string }
interface DeviceKey { id: number; secret: string }
interface Options { available: boolean; quick: boolean; reminders: boolean; retain: boolean }
interface OpenResponse { harmony?: number }
interface ErrorBody { code?: string }

export class Session {
  epoch: number = 0
  company: number = 0
  account: number = 0
  net: Transport = new Transport()
  token: string = ''
  private scope: string = ''
  private active: boolean = true
  private ready: boolean = false
  private transition: boolean = false
  private writing: number = -1
  private upgrade: boolean = false
  private discarded: Promise<boolean> = Promise.resolve(true)
  private reading: number = 0
  private context: common.UIAbilityContext
  private files: Files
  private printer: Printer
  private journal: Journal
  private retention: Retention
  private resuming: boolean = false

  constructor(context: common.UIAbilityContext, ui: UIContext, web: webview.WebviewController) {
    this.context = context
    this.files = new Files(context)
    this.journal = new Journal(context)
    this.retention = new Retention(this.journal)
    this.printer = new Printer(context, ui, web)
  }

  close(): void {
    this.active = false
    this.printer.stopWaiting()
    this.journal.close()
    this.rotate('')
    this.net.close()
  }

  private rotate(value: string, answer: Answer = new Answer(200)): Answer {
    if (this.active) this.discarded = this.journal.discard(this.company ? this.scope : '')
    this.epoch++
    this.company = 0
    this.account = 0
    this.scope = ''
    this.net.book = ''
    this.resuming = false
    this.token = value
    answer.next = this.epoch
    return answer
  }

  private async preferences(): Promise<Answer> {
    const alias = await label(KEY)
    const opts: Options = {
      available: methods().length > 0,
      retain: this.retention.matches(this.account, this.company),
      quick: alias.length > 0 && (!this.account || alias.startsWith(this.account.toString() + ':')),
      reminders: await remindersActive(this.account + ':' + this.company)
    }
    return new Answer(200, JSON.stringify(opts))
  }

  private async biometric(enable: boolean, valid: () => boolean): Promise<Answer> {
    if (!enable) {
      const alias = await label(KEY)
      if (!alias.startsWith(this.account.toString() + ':') || !valid()) return fail(409, '请重新登录')
      const ref = Number(alias.split(':')[1])
      if (!positive(ref)) return fail(400, '设备编号无效')
      const result = await this.net.api('DELETE', '/devices/' + ref, this.token, this.company)
      if (result.status === 200 || result.status === 404) {
        await forget(KEY)
        return new Answer(200)
      }
      return result
    }
    if (methods().length === 0) return fail(400, '请先在系统中录入指纹或面容')
    const token = this.token
    const company = this.company
    const issued = await this.net.api('POST', '/devices', token, company, '{"name":"HarmonyOS"}')
    if (issued.status !== 200) return issued
    const key = JSON.parse(issued.payload) as DeviceKey
    if (!positive(key.id) || !/^[A-Za-z0-9_-]{43}$/.test(key.secret)) return fail(502, '设备授权失败')
    try {
      if (!valid()) throw new Error('expired')
      const owner = this.account + ':' + key.id
      await store(TEMP_KEY, issued.payload, owner)
      if (await read(TEMP_KEY) !== issued.payload || !valid()) throw new Error('cancel')
      await store(KEY, issued.payload, owner)
      return new Answer(200)
    } catch {
      await this.net.api('DELETE', '/devices/' + key.id, token, company)
      return fail(499, '未开启快捷登录，请使用密码')
    } finally { await forget(TEMP_KEY).catch(() => {}) }
  }

  private notifyLogout(token: string): Promise<void> {
    if (!token) return Promise.resolve()
    return new Promise<void>((resolve) => {
      const timer = setTimeout(() => resolve(), 2000)
      const finish = (): void => { clearTimeout(timer); resolve() }
      this.net.api('POST', '/logout', token).then(finish).catch(finish)
    })
  }

  private async leave(): Promise<Answer> {
    // Invalidate the current page before awaiting I/O. On a cold 426, a retained token can only be used to log out.
    const old = this.token
    const recovering = !this.ready || this.resuming
    this.printer.stopWaiting()
    const result = this.rotate('', new Answer(200, '{"local":true}'))
    const saved = this.ready ? old : await this.retention.restore()
    const notified = this.notifyLogout(saved)
    if (recovering && saved) this.discarded = this.retention.discardRemembered()
    const removed = await this.retention.clear(!this.ready)
    const retired = await retireReminders(this.net)
    const discarded = await this.discarded
    await notified
    if (removed && retired && discarded) return result
    const warning = fail(507, removed && discarded ?
      '已退出，待办授权清理未完成，请联网重试后再交还设备' : '本机授权或草稿清理失败，请检查安全存储后再交还设备')
    warning.next = result.next
    return warning
  }

  private async enter(request: RequestData, valid: () => boolean): Promise<Answer> {
    const quick = request.op === 'quickLogin'
    const path = quick ? '/login/device' : request.path
    const login = quick || path === '/login' || path === '/signup'
    if (login === !!this.token) return fail(409, '请先刷新登录状态')
    if (!await this.retention.clear()) return fail(507, '无法清理之前的本机授权，请检查安全存储')
    if (login && !await releasePrevious(this.net)) return fail(503, '上次的待办授权尚未关闭，请联网后重试')
    const content = quick ? await read(KEY) : request.body
    if (!valid()) return fail(409, '页面已失效')
    const reply = await this.net.api('POST', path, this.token, this.company, content)
    if (!valid()) return fail(409, '请求已失效')
    if (quick && reply.status === 401) await forget(KEY)
    if (reply.status !== 200) {
      if (!login && (reply.status === 0 || reply.status >= 500)) {
        await retireReminders(this.net)
        return this.rotate('', fail(409, '企业切换结果未知，请重新登录核对', 'scope'))
      }
      return reply
    }
    let value = this.token
    if (login) {
      value = (JSON.parse(reply.payload) as AuthResponse).token
      if (typeof value !== 'string' || !/^[\w-]{43}$/.test(value)) return fail(502, '请核对服务器版本')
    }
    if (!valid()) return fail(409, '登录状态已变化')
    await clearReminders().catch(() => {})
    return this.rotate(value)
  }

  private async identify(): Promise<Answer> {
    if (!this.token) return new Answer(200, 'null')
    const before = this.epoch
    const reply = await this.net.api('GET', '/me', this.token, this.company)
    if (this.transition || before !== this.epoch) return fail(409, '正在变更登录')
    if (reply.status !== 200) return reply
    const who = JSON.parse(reply.payload) as Identity
    if (!positive(who.account.id) || (who.company && !positive(who.company.id))) return fail(502, '身份响应异常')
    const company = who.company
    if (this.resuming && !this.retention.matches(who.account.id, company?.id ?? 0)) {
      const changed = this.rotate('', fail(409, '保留的登录与当前企业不一致，请重新登录', 'scope'))
      await this.retention.clear()
      await retireReminders(this.net)
      return changed
    }
    this.resuming = false
    const scope = who.account.id.toString() + ':' + who.account.vendor.toString() + ':' +
      (company ? company.id.toString() + ':' + company.member.role + ':' +
        JSON.stringify(company.member.perms) + ':' + company.member.see_cost.toString() + ':' +
        company.member.own_only.toString() + ':' + JSON.stringify(company.warehouses) + ':' +
        (company.edition ?? 0).toString() + ':' + (company.generation ?? 0).toString() : '')
    if (this.scope && this.scope !== scope) {
      const updated = this.rotate(this.token, fail(409, '企业或权限已变化', 'reload'))
      await this.retention.clear()
      await retireReminders(this.net)
      return updated
    }
    this.account = who.account.id
    this.company = company?.id ?? 0
    this.net.book = company ? (company.generation ?? 0).toString() : ''
    this.scope = scope
    return reply
  }

  private async dispatch(req: RequestData, change: boolean, valid: () => boolean): Promise<Answer> {
    if (req.op === 'hello') {
      if (!configured()) return fail(400, '未配置正式版 HTTPS 服务')
      const info = await this.net.api('GET', '/open')
      this.upgrade = info.status === 426
      if (info.status !== 200) return info
      if ((JSON.parse(info.payload) as OpenResponse).harmony !== 1) return fail(412, '服务器需要升级，请联系管理员')
      if (!this.ready) {
        const saved = await this.retention.restore()
        if (!valid()) return fail(409, '页面已失效')
        this.token = saved
        this.resuming = saved.length > 0
        this.ready = true
      }
      return new Answer(200, this.resuming ? '{"restored":true}' : '{}')
    }
    if (req.op === 'minimize') {
      try { await this.context.moveAbilityToBackground(); return new Answer(200) }
      catch { return fail(499, '无法切换到后台') }
    }
    if (req.path === '/logout' && (this.ready || this.upgrade)) return this.leave()
    if (!this.ready) return fail(412, '请先检查服务版本')
    if (req.op === 'options') return this.preferences()
    if (change) {
      if (this.resuming) return fail(409, '请等待登录恢复')
      return this.enter(req, valid)
    }
    if (req.path === '/me') return this.identify()
    // 登录前也要能看公开信息、打客服电话，都不带登录凭证
    if (req.path === '/open' || req.path === '/public/info') return this.net.api('GET', req.path)
    if (req.op === 'dial') {
      try {
        if (!call.hasVoiceCapability()) return fail(400, '这台设备不支持通话，请使用电话拨号')
        const number = req.body.split(/[转xX]/)[0].replace(/[ ()（）-]/g, '')
        await call.makeCall(this.context, number)
        return new Answer(200)
      } catch { return fail(499, '无法打开拨号页，请手工拨号') }
    }
    if (!this.token) return fail(401, '请重新登录')
    if (!this.account) return fail(409, '请等待身份核对完成')
    if (!this.company && req.path !== '/password') return fail(409, '请先选择企业')
    if (req.op === 'retain') {
      if (!this.company) return fail(409, '请先选择企业')
      if (req.body === 'false') return await this.retention.clear() ? new Answer(200) : fail(507, '未能清除本机授权')
      const on = await this.retention.enable(this.account, this.company, this.token, valid)
      return on ? new Answer(200) : fail(507, '无法保持登录，请确认已设置锁屏密码且安全存储可用')
    }
    if (req.op === 'recall' || req.op === 'remember') return this.journal.run(this.scope, req.op, req.body)
    if (req.op === 'api') {
      const reply = await this.net.api(req.method, req.path, this.token, this.company, req.body || undefined)
      if (req.path === '/password' && reply.status === 200 && valid()) {
        const owner = this.account.toString() + ':'
        const scope = this.scope
        const removed = await this.retention.clear()
        await clearReminders().catch(() => {})
        if ((await label(KEY)).startsWith(owner)) await forget(KEY).catch(() => {})
        if (!await this.journal.discard(scope) || !removed) return fail(507, '密码已修改，本机授权或草稿清理失败，请退出后核对')
      }
      return reply
    }
    if (req.op === 'scan') {
      let result: scanBarcode.ScanResult
      try {
        result = await scanBarcode.startScanForResult(this.context, { scanTypes: [scanCore.ScanType.ALL], enableAlbum: true })
      } catch { return fail(499, '扫码取消或不可用，请手工输入') }
      if (!/^[^\x00-\x1f\x7f]{1,160}$/.test(result.originalValue)) return fail(400, '未识别到有效条码，请手工输入')
      return new Answer(200, JSON.stringify(result.originalValue))
    }
    if (req.op === 'photo') return this.files.photo(req.path, req.body, this.net, this.token, this.company, valid)
    if (req.op === 'import') return this.files.importSheet(req.path, this.net, this.token, this.company, valid)
    if (req.op === 'save') return this.files.save(req.path, this.net, this.token, this.company, valid)
    if (req.op === 'print') return this.printer.submit(req.body, this.net, this.token, this.company, valid)
    if (req.op === 'reminders') return setReminders(req.body === 'true', this.context, this.net, this.token, this.company, this.account, valid)
    if (req.op === 'biometric') return this.biometric(req.body === 'true', valid)
    return fail(403, '未开放的操作')
  }

  async run(req: RequestData, epoch: number): Promise<Answer> {
    if (!this.active || epoch !== this.epoch || !permitted(req)) return fail(400, '请求无效')
    if (req.op === 'stopPrint') {
      this.printer.stopWaiting()
      return new Answer(200)
    }
    const change = TRANSITIONS.includes(req.path) || req.op === 'quickLogin'
    const write = change || !(req.op === 'api' && req.method === 'GET' || ['options','recall','remember'].includes(req.op))
    if (this.transition || (this.writing === epoch && write && req.path !== '/logout') || (!write && this.reading >= 24)) return fail(429, '正在处理上一项操作，请稍后再试')
    if (write) this.writing = epoch
    else this.reading++
    if (change) this.transition = true
    const valid = (): boolean => this.active && epoch === this.epoch
    try {
      const answer = await this.dispatch(req, change, valid)
      if (valid() && !change && this.transition) return fail(409, '正在变更登录')
      const code = answer.status === 409 ? (JSON.parse(answer.payload) as ErrorBody).code ?? '' : ''
      // A different ledger keeps the login but drops every open form, draft and saved grant.
      const moved = code === 'book_changed' || code === 'context_changed'
      if (valid() && this.token && (answer.status === 401 || code === 'scope' || moved)) {
        this.rotate(moved ? this.token : '', answer)
        await this.retention.clear()
        await retireReminders(this.net)
      }
      if (answer.next >= 0) await this.discarded
      return answer
    } catch {
      if (req.op === 'scan') return fail(499, '扫码取消或不可用，请手工输入')
      if (req.op === 'quickLogin') return fail(499, '认证未完成，请用密码登录')
      return fail(499, '操作取消或系统服务不可用，请核对结果')
    } finally {
      if (change) this.transition = false
      if (write && this.writing === epoch) this.writing = -1
      if (!write) this.reading--
    }
  }
}
