import { common } from '@kit.AbilityKit'
import { relationalStore } from '@kit.ArkData'
import { Answer, fail, positive } from '../core/Policy'
import { ORIGIN } from '../core/Target'

const KINDS: string[] = ['paper', 'pos', 'sale', 'sale_order', 'sale_return', 'purchase', 'purchase_order',
  'purchase_return', 'count', 'transfer', 'stock_in', 'stock_out', 'assemble', 'disassemble', 'opening']
const WEEK = 7 * 86400000

interface Item { kind: string; value: string }
interface Draft { key: string; lines: Object[]; head: Object }
interface TerminalScope { server: string; accountId: number; companyId: number }
interface TerminalPreferences {
  v: number
  title: string
  scope: TerminalScope
  defaultFundId: number | null
  promptPrint: boolean
  autoPrint?: boolean
  autoFocusScan: boolean
}

// Preference ownership is stable across ACL edits. Only a verified /me produces scope.
function terminalOwner(scope: string): string {
  const match = /^([1-9]\d*):(?:true|false):([1-9]\d*):/.exec(scope)
  return match ? match[1] + ':' + match[2] : ''
}

function terminalConfig(value: string, identity: string): boolean {
  let config: TerminalPreferences
  try { config = JSON.parse(value) as TerminalPreferences } catch { return false }
  // 旧版本存下的没有 autoPrint
  if (!config || Object.keys(config).filter((name: string): boolean => name !== 'autoPrint').sort().join() !==
    'autoFocusScan,defaultFundId,promptPrint,scope,title,v' ||
    (config.autoPrint !== undefined && typeof config.autoPrint !== 'boolean') ||
    config.v !== 1 || typeof config.title !== 'string' || config.title.length > 80 ||
    Array.from(config.title).length > 40 || /[\x00-\x1f\x7f]/.test(config.title) ||
    typeof config.promptPrint !== 'boolean' || typeof config.autoFocusScan !== 'boolean' ||
    (config.defaultFundId !== null && !positive(config.defaultFundId))) return false
  const owner = config.scope
  if (!owner || Object.keys(owner).sort().join() !== 'accountId,companyId,server' ||
    owner.server !== 'packaged' || !positive(owner.accountId) || !positive(owner.companyId)) return false
  return identity === owner.accountId.toString() + ':' + owner.companyId.toString()
}

// A crash-recovery copy only. Never a replay queue. The web side cannot specify the account or enterprise.
export class Journal {
  private context: common.UIAbilityContext
  private connection?: relationalStore.RdbStore
  private chain: Promise<void> = Promise.resolve()
  private pendingDiscard: string[] = []
  private pendingOwners: string[] = []

  constructor(context: common.UIAbilityContext) {
    this.context = context
  }

  private async open(): Promise<relationalStore.RdbStore> {
    try {
      if (this.connection) return this.connection
      const options: relationalStore.StoreConfig = {
        name: 'erp_recovery.db', securityLevel: relationalStore.SecurityLevel.S3, encrypt: true
      }
      const db = await relationalStore.getRdbStore(this.context, options)
      try {
        await db.executeSql('CREATE TABLE IF NOT EXISTS recent (scope TEXT, kind TEXT, value TEXT NOT NULL, touched INTEGER, PRIMARY KEY(scope,kind))')
        await db.executeSql("DELETE FROM recent WHERE kind NOT IN ('paper','pos') AND touched < ?", [Date.now() - WEEK])
        this.connection = db
        return db
      } catch {
        await db.close()
        throw new Error('无法打开本地草稿')
      }
    } catch { throw new Error('本机草稿存储未就绪') }
  }

  // Migrate the most recent role-qualified record once. A stable record always wins.
  // Insert precedes deletion so an interrupted migration can be repeated safely.
  private async migrateTerminal(db: relationalStore.RdbStore, identity: string, owner: string): Promise<void> {
    const pair = identity.split(':')
    const prefix = ORIGIN + '|' + pair[0] + ':'
    const suffix = ':' + pair[1] + ':'
    const oldA = prefix + 'false' + suffix
    const oldB = prefix + 'true' + suffix
    const clause = " WHERE kind='pos' AND (instr(scope,?)=1 OR instr(scope,?)=1)"
    await db.executeSql('INSERT OR IGNORE INTO recent(scope,kind,value,touched) SELECT ?,kind,value,touched FROM recent' +
      clause + ' ORDER BY touched DESC,rowid DESC LIMIT 1', [owner, oldA, oldB])
    await db.executeSql('DELETE FROM recent' + clause, [oldA, oldB])
  }

  private async apply(scope: string, operation: string, body: string): Promise<Answer> {
    try {
      const item = JSON.parse(body) as Item
      if (!scope || !item || Object.keys(item).sort().join() !== 'kind,value' || !KINDS.includes(item.kind) ||
        typeof item.value !== 'string' || item.value.length > 512 * 1024) return fail(400, '草稿无效或过大')
      const identity = item.kind === 'pos' ? terminalOwner(scope) : scope
      if (!identity) return fail(409, '请先选择企业')
      const owner = ORIGIN + '|' + identity
      const db = await this.open()
      if (item.kind === 'pos') await this.migrateTerminal(db, identity, owner)
      if (operation === 'recall') {
        const rows = await db.querySql('SELECT value FROM recent WHERE scope=? AND kind=? AND (kind=? OR kind=? OR touched>=?)',
          [owner, item.kind, 'paper', 'pos', Date.now() - WEEK])
        try {
          const data = rows.goToFirstRow() ? rows.getString(0) : ''
          return new Answer(200, JSON.stringify(data))
        } finally { rows.close() }
      }
      if (!item.value) {
        await db.executeSql('DELETE FROM recent WHERE scope=? AND kind=?', [owner, item.kind])
      } else {
        if (item.kind === 'paper') {
          if (!['a4', 'triple', 'r58', 'r80'].includes(item.value)) return fail(400, '纸型无效')
        } else if (item.kind === 'pos') {
          if (item.value.length > 2048) return fail(400, '收银设置过大')
          if (!terminalConfig(item.value, identity)) {
            return fail(400, '收银设置格式不对')
          }
        } else {
          const draft = JSON.parse(item.value) as Draft
          if (!draft || typeof draft.key !== 'string' || !Array.isArray(draft.lines) ||
            !draft.lines.length || draft.lines.length > 500 || !draft.head) return fail(400, '草稿无效')
        }
        await db.executeSql('INSERT OR REPLACE INTO recent(scope,kind,value,touched) VALUES(?,?,?,?)',
          [owner, item.kind, item.value, Date.now()])
      }
      return new Answer(200)
    } catch { return fail(507, '本机草稿不可用，请及时存至服务器') }
  }

  run(scope: string, operation: string, body: string): Promise<Answer> {
    const action = this.chain.then((): Promise<Answer> => this.apply(scope, operation, body))
      .catch((): Answer => fail(507, '本机草稿不可用，请及时存至服务器'))
    this.chain = action.then((): void => {})
    return action
  }

  // Separate opt-in marker. No session or device secret goes into RDB or a web-accessible kind.
  consent(value?: string): Promise<string> {
    const action = this.chain.then(async (): Promise<string> => {
      const db = await this.open()
      if (value === undefined) {
        const rows = await db.querySql("SELECT value FROM recent WHERE scope=? AND kind='restore' AND touched>=?", [ORIGIN, Date.now() - WEEK])
        try { return rows.goToFirstRow() ? rows.getString(0) : '' }
        finally { rows.close() }
      }
      if (value) {
        await db.executeSql("INSERT OR REPLACE INTO recent(scope,kind,value,touched) VALUES(?,'restore',?,?)", [ORIGIN,value,Date.now()])
      } else {
        await db.executeSql("DELETE FROM recent WHERE scope=? AND kind='restore'", [ORIGIN])
      }
      return value
    })
    this.chain = action.then((): void => {}).catch(() => {})
    return action
  }

  discard(scope: string, retained: string = ''): Promise<boolean> {
    const action = this.chain.then(async (): Promise<boolean> => {
      if (scope && !this.pendingDiscard.includes(scope)) this.pendingDiscard.push(scope)
      if (retained && !this.pendingOwners.includes(retained)) {
        if (!/^[1-9]\d*:[1-9]\d*$/.test(retained)) return false
        this.pendingOwners.push(retained)
      }
      if (!this.pendingDiscard.length && !this.pendingOwners.length) return true
      const db = await this.open()
      while (this.pendingDiscard.length) {
        await db.executeSql("DELETE FROM recent WHERE scope=? AND kind NOT IN ('paper','pos')", [ORIGIN + '|' + this.pendingDiscard[0]])
        this.pendingDiscard.shift()
      }
      // A cold upgrade has no /me or permission snapshot. Target the exact environment, account
      // and company across permission changes. Never erase another operator's drafts or paper.
      while (this.pendingOwners.length) {
        const pair = this.pendingOwners[0].split(':')
        const prefix = ORIGIN + '|' + pair[0] + ':'
        const suffix = ':' + pair[1] + ':'
        await db.executeSql("DELETE FROM recent WHERE kind NOT IN ('paper','pos') AND (instr(scope,?)=1 OR instr(scope,?)=1)",
          [prefix + 'false' + suffix, prefix + 'true' + suffix])
        this.pendingOwners.shift()
      }
      return true
    }).catch((): boolean => false)
    this.chain = action.then((): void => {})
    return action
  }

  close(): void {
    this.chain = this.chain.then(async (): Promise<void> => {
      if (this.connection) await this.connection.close()
      this.connection = undefined
    }).catch(() => {})
  }
}
