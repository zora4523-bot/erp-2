/**
 * 登录、当前企业和代次。凭证只在这个对象的内存里，任何方法都不返回它。
 *
 * 两个代次：epoch 是服务器给的，每切一次企业加一；generation 是本机的，登录、切换、锁屏、退出都加一。
 * 每个请求发出时记下本机代次，回来时变了就作废，旧企业的答复、错误和 401 影响不到新的登录。
 */
import type { Reply } from './contract'
import { Broken, type Http, jsonOf, type Raw } from './http'

export type Identity = {
  account: number; company: number; book: string
  role: string; perms: string[]; see_cost: boolean; own_only: boolean
  warehouses: number[] | null; scopes: string
}
export type SessionEvent = 'changed' | 'signed_out' | 'scope' | 'upgrade'

export class Stale extends Error { constructor() { super('登录状态已改变') } }

type Options = { method: string; path: string; body?: string | Uint8Array<ArrayBuffer>; type?: string; signal?: AbortSignal; timeout?: number; limit?: number }

export class Session {
  generation = 1
  private token: string | null = null
  private epoch = 0
  private bound: number | null = null           // 服务器上这个登录绑着哪家，受阻时也有
  private who: Identity | null = null
  private stop = new AbortController()
  private switching = 0                         // 正在登录或切换的那个代次；代次一变，那次就不算数了
  need = ''

  constructor(private readonly http: Http, private readonly version: string, private readonly emit: (e: SessionEvent) => void) {}

  get signedIn() { return this.token !== null }
  /** 正在登录或换企业，还没有结果 */
  get moving() { return this.switching === this.generation }
  get identity() { return this.who }
  get origin() { return this.http.origin }
  /** 本机的记录、草稿和偏好按这个分开放 */
  get scope() { return this.who ? `${this.origin}|${this.who.account}|${this.who.company}` : '' }

  private headers(business: boolean): Record<string, string> {
    return {
      'X-ERP': '1', 'X-ERP-App': 'windows', 'X-ERP-Version': this.version, 'X-ERP-Native': '1',
      ...(this.token ? { Authorization: 'Bearer ' + this.token, 'X-ERP-Epoch': String(this.epoch) } : {}),
      ...(business && this.who ? { 'X-ERP-Context': `${this.who.account}/${this.who.company}`, 'X-ERP-Book': this.who.book } : {}),
    }
  }

  /** 登录、切换、退出时调用：没回来的查询全部取消，旧代次的结果全部作废 */
  private advance() {
    this.generation++
    this.stop.abort()
    this.stop = new AbortController()
  }

  /** 发一个请求。business 要已经进了企业。写入不受切换取消，由调用方等结果 */
  async call(o: Options, { business = true, write = false } = {}): Promise<Raw> {
    if (business && !this.who) throw new Stale()
    const at = this.generation
    const signal = write ? o.signal : o.signal ? AbortSignal.any([o.signal, this.stop.signal]) : this.stop.signal
    let raw: Raw
    try {
      raw = await this.http.send({ ...o, signal, headers: { ...this.headers(business), ...(o.body !== undefined ? { 'Content-Type': o.type ?? 'application/json' } : {}) } })
    } catch (e) {
      if (at !== this.generation && !write) throw new Stale()
      throw e
    }
    if (at !== this.generation) {
      if (write) return raw         // 已经送到原企业的写入，结果记在原企业名下
      throw new Stale()
    }
    this.watch(raw)
    return raw
  }

  /** 每个回复都看一眼：没登录、版本太旧、企业或账套变了 */
  private watch(raw: Raw) {
    if (raw.status < 400) return
    const body = jsonOf(raw)
    if (raw.status === 426) {
      this.need = String(body?.need ?? '')
      this.emit('upgrade')
    } else if (raw.status === 401 && this.token) {
      this.forget()
      this.emit('signed_out')
    } else if (raw.status === 409 && ['scope_changed', 'context_changed', 'book_changed'].includes(body?.code)) {
      this.emit('scope')
    }
  }

  private forget() {
    this.token = null
    this.epoch = 0
    this.bound = null
    this.who = null
    this.advance()
  }

  async login(phone: string, password: string): Promise<Reply> {
    if (this.moving) return busy()
    if (this.token) void this.revoke()
    this.forget()
    const at = this.switching = this.generation
    try {
      const raw = await this.once(at, '/api/login', { phone, password })
      const body = jsonOf(raw)
      if (raw.status === 426) this.watch(raw)
      if (raw.status !== 200) return reply(raw)
      if (typeof body?.token !== 'string' || !Number.isSafeInteger(body.session_epoch)) return { status: 502, body: { error: '服务器版本太旧，请联系管理员升级' } }
      this.token = body.token
      this.epoch = body.session_epoch
      this.bound = body.session_company ?? null
      this.emit('changed')
      return { status: 200, body: { ok: true } }
    } finally { if (this.switching === at) this.switching = 0 }
  }

  /** 登录和切换专用的一次请求。锁屏、退出会马上取消它；答复回来得再晚，也改不了已经换掉的登录 */
  private async once(at: number, path: string, body: Record<string, unknown>): Promise<Raw> {
    try {
      const raw = await this.http.send({ method: 'POST', path, headers: { ...this.headers(false), 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: this.stop.signal })
      if (at === this.generation) return raw
    } catch (e) { if (at === this.generation) throw e }
    throw new Stale()
  }

  /** 查当前是谁。企业、账套变了就发 scope，由窗口那边整页重来 */
  async me(): Promise<Reply> {
    if (!this.token) return { status: 401, body: { error: '请先登录' } }
    const raw = await this.call({ method: 'GET', path: '/api/me' }, { business: false })
    const body = jsonOf(raw)
    if (raw.status === 409) {           // 连“我是谁”都对不上代次，重试也没用，请他重新登录
      this.forget()
      this.emit('signed_out')
    }
    if (raw.status !== 200) return reply(raw)
    if (!body?.account?.id || body.session_epoch !== this.epoch || (body.company && body.company.id !== body.session_company)) {
      this.forget()
      this.emit('signed_out')
      return { status: 401, body: { error: '登录状态对不上，请重新登录' } }
    }
    this.bound = body.session_company ?? null
    const next = body.company ? identityOf(body) : null
    const old = this.who
    this.who = next
    if (old && (!next || next.company !== old.company || next.book !== old.book || next.account !== old.account)) {
      this.advance()
      this.emit('scope')
      throw new Stale()
    }
    if (old && next && !same(old, next)) this.emit('changed')
    const { session_epoch, session_company, ...rest } = body
    return { status: 200, body: rest }
  }

  choose(company: number) { return this.move('/api/choose', { company }) }
  join(company: number, code: string, password: string | null) { return this.move('/api/join', { company, code, password }) }

  /**
   * 换企业。先停掉旧代次再发；收到成功还要再查一次 /me 对上目标才算进去。
   * 超时或答复不明时不知道服务器停在哪家，不猜：丢掉这个登录，重新登录。
   */
  private async move(path: string, body: Record<string, unknown>): Promise<Reply> {
    if (this.moving) return busy()
    if (!this.token) return { status: 401, body: { error: '请先登录' } }
    const before = this.who
    this.advance()
    this.who = null
    const at = this.switching = this.generation
    try {
      const raw = await this.once(at, path, { ...body, expected_company: this.bound })
      const out = jsonOf(raw)
      if (raw.status === 200 && Number.isSafeInteger(out?.session_epoch) && out.session_company === body.company) {
        this.epoch = out.session_epoch
        this.bound = out.session_company
        this.emit('changed')
        return { status: 200, body: { ok: true } }
      }
      if (raw.status >= 400 && raw.status < 500 && out?.code !== 'scope_changed' && raw.status !== 401) {
        this.who = before           // 服务器明确没切（没有权限、加入码不对），留在原企业
        this.watch(raw)
        return reply(raw)
      }
      return this.lost()
    } catch (e) {
      if (e instanceof Broken) return this.lost()
      throw e
    } finally { if (this.switching === at) this.switching = 0 }
  }

  private lost(): Reply {
    void this.revoke()
    this.forget()
    this.emit('signed_out')
    return { status: 401, body: { error: '没有确认切换到哪家企业，请重新登录' } }
  }

  async password(old: string, fresh: string): Promise<Reply> {
    const raw = await this.call({ method: 'POST', path: '/api/password', body: JSON.stringify({ old, new: fresh }) }, { business: false })
    return reply(raw)
  }

  /** 告诉服务器这个登录不用了。本机不等它，最多给 5 秒 */
  private revoke(): Promise<boolean> {
    const headers = this.headers(false)
    return this.http.send({ method: 'POST', path: '/api/logout', headers, timeout: 5000 }).then((r) => r.status === 200 || r.status === 401, () => false)
  }

  /** 退出：本机马上清空，再把注销结果告诉调用方。没送到服务器时，那边的登录会留到自己过期 */
  logout(): Promise<boolean> {
    if (!this.token && !this.moving) return Promise.resolve(true)
    const told = this.token ? this.revoke() : Promise.resolve(true)
    this.forget()
    this.emit('signed_out')
    return told
  }
}

const busy = (): Reply => ({ status: 409, body: { error: '正在登录或切换企业，请稍候' } })

export function reply(raw: Raw): Reply {
  const body = jsonOf(raw)
  if (body === undefined) return { status: raw.status < 400 ? 502 : raw.status, body: { error: '服务器的答复看不懂，请稍后再试' } }
  if (typeof body?.token === 'string') delete body.token        // 凭证不进页面，哪个接口都一样
  return { status: raw.status, body }
}

export function identityOf(me: any): Identity {
  const m = me.company.member, sorted = (x: number[] | null) => (Array.isArray(x) ? [...x].sort((a, b) => a - b) : null)
  return {
    account: me.account.id, company: me.company.id, book: String(me.company.generation ?? 0),
    role: m.role, perms: [...m.perms].sort(), see_cost: !!m.see_cost, own_only: !!m.own_only,
    warehouses: sorted(me.company.warehouses),
    scopes: JSON.stringify(Object.entries(m.scopes ?? {}).sort(([a], [b]) => (a < b ? -1 : 1)).map(([k, v]) => [k, sorted(v as number[])])),
  }
}

/** 恢复草稿前要逐项相同：账号、企业、账套、岗位、权限、成本、本人范围、仓库和其他数据范围 */
export function same(a: Identity, b: Identity): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}
