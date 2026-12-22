import { Journal } from './Journal'
import { SESSION, forget, label, read, store } from './Vault'

// Default is memory only. An explicit opt-in requires an unlocked device with a lock-screen credential.
// Recovery requires both ASSET and a matching, unexpired marker in this installation's encrypted journal.
export class Retention {
  private journal: Journal
  private owner: string = ''
  private possible: boolean = false

  constructor(journal: Journal) {
    this.journal = journal
  }

  matches(account: number, company: number): boolean {
    return this.owner === account.toString() + ':' + company.toString()
  }

  // Only a verified recovery or a completed opt-in sets owner. No identity comes from the page.
  discardRemembered(): Promise<boolean> {
    return this.journal.discard('', this.owner)
  }

  async clear(force: boolean = false): Promise<boolean> {
    this.owner = ''
    if (!this.possible && !force) return true
    // Invalidate both independently. A failed erasure must remain retryable even if recovery is already blocked.
    let removed = true
    try { await forget(SESSION) } catch { removed = false }
    try { await this.journal.consent('') } catch { removed = false }
    this.possible = !removed
    return removed
  }

  async restore(): Promise<string> {
    this.possible = true
    try {
      const scope = await label(SESSION)
      if (!scope) { this.possible = false; return '' }
      if (/^[1-9]\d*:[1-9]\d*$/.test(scope) && scope === await this.journal.consent()) {
        const token = await read(SESSION)
        if (/^[\w-]{43}$/.test(token)) {
          this.owner = scope
          return token
        }
      }
    } catch {}
    await this.clear()
    return ''
  }

  async enable(account: number, company: number, token: string, current: () => boolean): Promise<boolean> {
    this.possible = true
    const scope = account.toString() + ':' + company.toString()
    try {
      await this.journal.consent('')
      if (!current()) throw new Error('stale')
      await store(SESSION, token, scope)
      if (await read(SESSION) !== token || await label(SESSION) !== scope || !current()) throw new Error('unavailable')
      await this.journal.consent(scope)
      if (!current()) throw new Error('stale')
      this.owner = scope
      return true
    } catch {
      this.possible = true
      await this.clear()
      return false
    }
  }
}
