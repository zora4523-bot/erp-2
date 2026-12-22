import { Bell, ScanBarcode } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { client, REMINDERS } from './api'
import { device } from './android'
import { iosScan } from './ios'
import { useMe } from './session'
import { ask, toast, useSubmit } from './ui'

/** 只填条码或复用扫码枪的精确查找，不把二维码当网址打开。 */
export function Scan({ onCode, disabled, compact }: { onCode: (code: string) => unknown; disabled?: boolean; compact?: boolean }) {
  const scanner = device ?? iosScan
  const [run, busy] = useSubmit(async () => {
    const code = (await scanner?.scan())?.code
    if (code) await onCode(code)
  })
  return scanner && <button type="button" className={compact ? 'icon-btn' : 'btn'} aria-label="相机扫码" disabled={busy || disabled} onClick={() => run()}>
    <ScanBarcode size={18} />{!compact && '扫码'}
  </button>
}

export function Reminders() {
  const { company, account } = useMe()
  const scope = `${account.id}:${company.id}`
  const queryKey = [...REMINDERS, scope]
  const [toggle, busy] = useSubmit(async (enabled: boolean) => {
    if (!device) return
    if (!enabled && !(await ask({ title: '开启待办提醒？', body: '系统约每 30 分钟检查本企业的待办。首次有待办时提醒，之后某类数量增加才通知。省电模式可能延迟，退出登录或换企业时关闭。', ok: '开启' }))) return
    const result = await device.reminders({ scope, enabled: !enabled })
    client.setQueryData(queryKey, result.enabled)
    toast(result.enabled ? '已开启待办提醒' : '已关闭待办提醒')
  })
  // 和业务页共用回到前台的刷新机制。请求通知权限时暂停，避免弹窗关闭时抢读旧状态。
  const { data: enabled } = useQuery({
    queryKey, enabled: !!device && !busy, staleTime: 0, placeholderData: undefined,
    queryFn: async () => (await device!.reminders({ scope }).catch(() => ({ enabled: false }))).enabled,
  })
  return device && <button disabled={busy || enabled === undefined} onClick={() => toggle(!!enabled)} aria-pressed={!!enabled}>
    <Bell size={20} />{enabled ? '关闭待办提醒' : '开启待办提醒'}
  </button>
}
