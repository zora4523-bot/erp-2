import { notificationManager } from '@kit.NotificationKit'
import { workScheduler } from '@kit.BackgroundTasksKit'
import { common, wantAgent } from '@kit.AbilityKit'
import { BUNDLE_NAME } from 'BuildProfile'
import { Transport } from '../core/Transport'
import { Answer, fail } from '../core/Policy'
import { TASK, store, read, forget, label } from './Vault'

const ID = 21021
const JOB: workScheduler.WorkInfo = {
  workId: ID, bundleName: BUNDLE_NAME, abilityName: 'ReminderAbility', isRepeat: true, isPersisted: true,
  repeatCycleTime: 30 * 60 * 1000, networkType: workScheduler.NetworkType.NETWORK_TYPE_ANY
}

interface Grant { token: string; company: number; scope: string }
interface Counts { scope: string; counts: Record<string, number> }
interface Token { token: string }
const LAST = 'counts'

// A new process has no previous Bearer. Retire the old read-only grant before changing operators.
export async function releasePrevious(net: Transport): Promise<boolean> {
  if (!(await label(TASK))) return true
  const snapshot = await read(TASK)
  const grant = JSON.parse(snapshot) as Grant
  const res = await net.send('DELETE', '/reminders', grant.token, grant.company, undefined, 8192, true)
  if (res.status !== 200 && res.status !== 401) return false
  if (await label(TASK) && snapshot !== await read(TASK)) return false
  await clearReminders()
  return true
}

export async function remindersActive(scope: string): Promise<boolean> {
  try {
    if (scope !== await label(TASK) || scope !== await label(LAST)) return false
    const job = await workScheduler.getWorkStatus(ID)
    return job.workId === ID && job.abilityName === JOB.abilityName && await notificationManager.isNotificationEnabled()
  } catch { return false }
}

// Preserve the revocation handle across an offline logout. No heartbeat runs without the baseline.
export async function suspendReminders(): Promise<void> {
  try { workScheduler.stopWork(JOB, true) } catch {}
  try { await notificationManager.cancel(ID) } catch {}
  await forget(LAST)
}

// Stop local work before any network wait. Retain only the self-revocation handle on network failure.
export async function retireReminders(net: Transport): Promise<boolean> {
  try {
    await suspendReminders()
    return await releasePrevious(net)
  } catch { return false }
}

export async function clearReminders(): Promise<void> {
  try { await suspendReminders() } finally { await forget(TASK) }
}

export async function setReminders(enabled: boolean, ctx: common.UIAbilityContext, net: Transport,
  token: string, company: number, account: number, valid: () => boolean): Promise<Answer> {
  if (!enabled) {
    await suspendReminders()
    const disabled = await net.api('POST', '/reminders', token, company, '{"enabled":false}')
    if (disabled.status === 409 || disabled.status === 426) return disabled
    if (disabled.status !== 200) return fail(disabled.status, '本机提醒已关闭，联网后请核对授权')
    await forget(TASK)
    return new Answer(200)
  }
  try {
    if (!await notificationManager.isNotificationEnabled()) await notificationManager.requestEnableNotification(ctx)
    if (!await notificationManager.isNotificationEnabled() || !valid()) return fail(403, '请在系统设置允许通知，仍可查看首页待办')
  } catch { return fail(403, '通知尚未开启，仍可查看首页待办') }
  const state = await net.api('GET', '/home/reminders', token, company)
  if (state.status !== 200) return state
  const initial = JSON.parse(state.payload) as Counts
  const scope = account.toString() + ':' + company.toString()
  if (!valid() || initial.scope !== scope) return fail(409, '请重新进入企业')
  const result = await net.api('POST', '/reminders', token, company, '{"enabled":true}')
  if (result.status !== 200) return result
  const grant: Grant = { token: (JSON.parse(result.payload) as Token).token, company: company, scope: scope }
  try {
    await clearReminders()
    if (!valid()) throw new Error('expired')
    await store(TASK, JSON.stringify(grant), scope)
    await store(LAST, JSON.stringify(initial.counts), scope)
    if (!valid()) throw new Error('expired')
    workScheduler.startWork(JOB)
    if (!await remindersActive(scope)) throw new Error('work inactive')
    return new Answer(200)
  } catch {
    await clearReminders()
    await net.api('POST', '/reminders', token, company, '{"enabled":false}')
    return fail(503, '当前设备无法启用后台待办，请在首页查看')
  }
}

export async function checkReminders(net: Transport, active: () => boolean): Promise<void> {
  try {
    const snapshot = await read(TASK)
    const grant = JSON.parse(snapshot) as Grant
    if (!active() || grant.scope !== await label(LAST)) return
    if (!await notificationManager.isNotificationEnabled()) {
      await retireReminders(net)
      return
    }
    const res = (await net.send('GET', '/home/reminders', grant.token, grant.company, undefined, 8192, true)).json()
    if (!active() || snapshot !== await read(TASK)) return
    if (res.status === 401) { await clearReminders(); return }
    if ([402, 403, 409, 426].includes(res.status)) { await retireReminders(net); return }
    if (res.status !== 200) return
    const data = JSON.parse(res.payload) as Counts
    if (data.scope !== grant.scope || grant.scope !== await label(LAST)) return
    const before = JSON.parse(await read(LAST)) as Record<string, number>
    const added = Object.keys(data.counts).some((name: string) => data.counts[name] > (before[name] ?? 0))
    if (!active() || snapshot !== await read(TASK)) return
    if (added) {
      const action = await wantAgent.getWantAgent({
        wants: [{ bundleName: BUNDLE_NAME, abilityName: 'EntryAbility' }],
        actionType: wantAgent.OperationType.START_ABILITY,
        requestCode: ID, actionFlags: [wantAgent.WantAgentFlags.CONSTANT_FLAG]
      })
      if (!active() || snapshot !== await read(TASK)) return
      await notificationManager.publish({
        id: ID, wantAgent: action, notificationSlotType: notificationManager.SlotType.SERVICE_INFORMATION,
        content: {
          notificationContentType: notificationManager.ContentType.NOTIFICATION_CONTENT_BASIC_TEXT,
          normal: { title: 'ERP 2', text: '有新的待办事项，请登录后查看' }
        }
      })
      if (!active() || grant.scope !== await label(TASK)) { await notificationManager.cancel(ID); return }
    }
    if (snapshot === await read(TASK)) await store(LAST, JSON.stringify(data.counts), grant.scope)
  } catch { return }
}
