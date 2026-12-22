import { radio, type LinkState, type Peer } from './android'
import { ApiError, post } from './api'
import type { PrinterPlan } from './peripherals'
import type { Settings } from './session'
import { toast } from './ui'

export const available = (s: LinkState, peer?: Peer) => peer && s.connected && s.transport === peer.transport && s.address === peer.address

/** 把指令发给选好的蓝牙打印机。已经连着同一台就不重连 */
export async function transmit(plan: PrinterPlan, data: string) {
  const { peer, channel } = plan
  if (!peer || !radio) throw new ApiError(422, '请先配对蓝牙打印机')
  let state = await radio.status()
  if (!available(state, peer)) state = await radio.connect(peer)
  if (peer.transport === 'ble' && (!channel || !state.channels?.includes(channel))) throw new ApiError(422, '请连接设备并选择正确的写入通道')
  await radio.send({ address: peer.address, transport: peer.transport, channel, data, pacing: plan.pacing })
}

/** 单据上的抬头、地址和页脚。选了常用抬头用它的，没选用企业设置；custom 是在打印页临时换的抬头 */
export function headingOf(plan: PrinterPlan, settings: Settings, company: string, custom = plan.title) {
  const heading = settings.headings?.find((h) => h.title === custom)
  return {
    title: custom || settings.print_title || company,
    address: heading?.address ?? settings.print_address,
    footer: (custom === plan.title && plan.footer) || (heading?.note ?? settings.print_foot),
  }
}

/** 结账后能不能自动出小票。能就是空的，不能就说还差什么。系统打印要人点，不算 */
export function printProblem(plan: PrinterPlan, cloud: boolean): string {
  const ways = [radio && '蓝牙小票机', cloud && '云打印盒子'].filter(Boolean).join('或')
  if (!ways) return '这台设备要接云打印盒子才能自动打小票，请让管理员开通云打印权限'
  let missing = `还没有给销售单设好${ways}`
  if (plan.mode === 'bluetooth' && radio) missing = !plan.peer ? '还没有选小票机' : plan.peer.transport === 'ble' && !plan.channel ? '还没有选小票机的写入通道' : ''
  if (plan.mode === 'cloud' && cloud) missing = plan.box ? '' : '还没有选打印盒子'
  return missing && `${missing}，请先到“更多 → 扫码与打印”设置`
}

async function send(plan: PrinterPlan, sale: { doc: number; title: string; address?: string; footer?: string }, key: string) {
  const request = {
    ...sale, width: plan.paper === 'r58' ? 32 : 48, font: plan.font, protocol: 'escpos',
    template: plan.template, sizes: plan.sizes, attributes: plan.attributes,
  }
  if (plan.mode === 'cloud') return post('/print/jobs', { ...request, box: plan.box, key })
  await transmit(plan, (await post('/print/render', request)).data)
  await post(`/docs/${sale.doc}/act`, { do: 'printed' }).catch(() => {})      // 小票已经出来了，次数没记上不值得打断收银
}

let last: Promise<unknown> = Promise.resolve()

/**
 * 收银结账后自动出小票，不预览、不追问，一张一张来。key 用结账的编号：云打印断网重试也只有一个任务。
 * 没打出来只提示，不挡下一单，也不自己重发，免得出两张
 */
export const autoReceipt = (...job: Parameters<typeof send>) =>
  (last = last.then(() => send(...job)).catch((e) => toast(`小票没打出来：${(e as Error).message}`, 'bad')))
