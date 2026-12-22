import { common, abilityAccessCtrl } from '@kit.AbilityKit'
import { print } from '@kit.BasicServicesKit'
import { connection, socket } from '@kit.ConnectivityKit'
import { UIContext, promptAction, LengthMetricsUnit } from '@kit.ArkUI'
import { webview } from '@kit.ArkWeb'
import { Job, strip, validJob } from '../core/Ticket'
import { Answer, fail } from '../core/Policy'
import { Transport } from '../core/Transport'

interface ReceiptError { code?: string }

function systemPrint(start: Promise<print.PrintTask>, register: (stop: () => void) => void): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    let settled = false
    let task: print.PrintTask | undefined = undefined
    const finish = (success: boolean): void => {
      if (settled) return
      settled = true
      clearTimeout(deadline)
      try { task?.off('succeed') } catch {}
      try { task?.off('cancel') } catch {}
      try { task?.off('fail') } catch {}
      try { task?.off('block') } catch {}
      resolve(success)
    }
    const deadline = setTimeout(() => finish(false), 120000)
    register(() => finish(false))
    start.then((created: print.PrintTask) => {
      if (settled) return
      task = created
      created.on('succeed', () => finish(true))
      created.on('fail', () => finish(false))
      created.on('cancel', () => finish(false))
      created.on('block', () => finish(false))
    }).catch(() => finish(false))
  })
}

function connect(id: string): Promise<number> {
  return new Promise<number>((resolve, reject) => {
    let expired = false
    const deadline = setTimeout(() => { expired = true; reject(new Error('小票机连接超时')) }, 15000)
    try {
      socket.sppConnect(id, {
        uuid: '00001101-0000-1000-8000-00805F9B34FB', secure: true, type: socket.SppType.SPP_RFCOMM
      }, (error, fd) => {
        clearTimeout(deadline)
        if (error) reject(new Error('无法连接，请检查配对'))
        else if (expired) { try { socket.sppCloseClientSocket(fd) } catch {} }
        else resolve(fd)
      })
    } catch { clearTimeout(deadline); reject(new Error('此设备不支持蓝牙小票')) }
  })
}

function linesOf(text: string, ctx: OffscreenCanvasRenderingContext2D, width: number): string[] {
  const lines: string[] = []
  for (const line of text.replace(/[\x00-\x09\x0b-\x1f\x7f]/g, ' ').split('\n')) {
    let buffer = ''
    for (const character of line) {
      if (ctx.measureText(buffer + character).width > width - 4 && buffer.length) {
        lines.push(buffer)
        buffer = ''
      }
      buffer += character
    }
    lines.push(buffer)
    if (lines.length > 500) throw new Error('小票过长，请使用系统打印')
  }
  return lines
}

async function ticket(id: string, job: Job, current: () => boolean, writing: () => void,
  onConnect: (close: () => void) => void): Promise<void> {
  const width = job.paper === 'r58' ? 384 : 576
  const ctx = new OffscreenCanvasRenderingContext2D(width, 32, new RenderingContextSettings(true), LengthMetricsUnit.PX)
  ctx.font = '22px sans-serif'
  ctx.textBaseline = 'middle'
  const lines = linesOf(job.text, ctx, width)
  const fd = await connect(id)
  let closed = false
  const close = (): void => {
    if (!closed) {
      closed = true
      try { socket.sppCloseClientSocket(fd) } catch {}
    }
  }
  onConnect(close)
  const timer = setTimeout(close, 60000)
  try {
    for (const line of lines) {
      if (closed || !current()) throw new Error('任务已中止')
      ctx.fillStyle = '#ffffff'
      ctx.fillRect(0, 0, width, 32)
      ctx.fillStyle = '#000000'
      ctx.fillText(line, 2, 16)
      writing()
      await socket.sppWriteAsync(fd, strip(ctx.getImageData(0, 0, width, 32).data, width, 32))
    }
    if (closed || !current()) throw new Error('任务已中止')
    await socket.sppWriteAsync(fd, new Uint8Array([10, 10, 10]).buffer as ArrayBuffer)
  } catch {
    throw new Error('打印中断，请核对出纸')
  } finally { clearTimeout(timer); close() }
}

export class Printer {
  private endWatch?: () => void
  private stopped: boolean = false

  // Ending the watch cannot cancel a job already handed to the system. Do not count a late callback.
  stopWaiting(): void {
    this.stopped = true
    this.endWatch?.()
    this.endWatch = undefined
  }

  private context: common.UIAbilityContext
  private ui: UIContext
  private web: webview.WebviewController
  constructor(context: common.UIAbilityContext, ui: UIContext, web: webview.WebviewController) {
    this.context = context
    this.ui = ui
    this.web = web
  }

  // Treat permission, selection, writes and confirmation as one watch. A closed socket
  // may leave a pending write; a late callback must never attach to the next job.
  private watchTicket(job: Job, current: () => boolean): Promise<Answer> {
    return new Promise<Answer>((resolve) => {
      let finished = false
      let disconnect: (() => void) | undefined = undefined
      const finish = (result: Answer): void => {
        if (finished) return
        finished = true
        clearTimeout(timer)
        this.endWatch = undefined
        if (disconnect) disconnect()
        resolve(result)
      }
      const abandon = (): void => finish(fail(499, '已停止等待，未记次。请先核对小票，避免重复打印'))
      const timer = setTimeout(abandon, 120000)
      this.endWatch = abandon
      this.bluetooth(job, () => !finished && current(), (close: () => void) => {
        if (finished) close()
        else disconnect = close
      }).then(finish).catch(abandon)
    })
  }

  private async bluetooth(job: Job, current: () => boolean, onConnect: (close: () => void) => void): Promise<Answer> {
    let attempted = false
    const valid = (): boolean => current() && !this.stopped
    const unconfirmed = fail(499, '未确认出纸，未记次。请核对小票机后再操作')
    try {
      const grant = await abilityAccessCtrl.createAtManager().requestPermissionsFromUser(this.context, ['ohos.permission.ACCESS_BLUETOOTH'])
      if (grant.authResults[0] !== 0) return fail(403, '请允许蓝牙访问或使用系统打印')
      if (!valid()) return fail(409, '已停止打印')
      const ids = connection.getPairedDevices()
      if (ids.length === 0) return fail(400, '请先在系统设置中配对蓝牙小票机')
      const prompt = this.ui.getPromptAction()
      let index = 0
      while (index < ids.length) {
        const names: promptAction.Button[] = []
        for (const id of ids.slice(index, index + 5)) {
          names.push({ text: (connection.getRemoteDeviceName(id) || '设备') + ' · ' + id.slice(-5), color: '#1759b0' })
        }
        if (index + 5 < ids.length) names.push({ text: '下一页', color: '#1759b0' })
        const choice = await prompt.showActionMenu({ title: '仅选择已配对的 ESC/POS 小票机', buttons: names as [promptAction.Button, promptAction.Button?, promptAction.Button?, promptAction.Button?, promptAction.Button?, promptAction.Button?] })
        if (!valid() || choice.index < 0) return fail(499, '已取消选择打印机')
        if (choice.index === 5) { index += 5; continue }
        await ticket(ids[index + choice.index], job, valid, () => { attempted = true }, onConnect)
        if (!valid()) return unconfirmed
        const check = await prompt.showDialog({
          title: '请核对小票', message: '纸张、文字和金额均已完整打印吗？仅确认完整出纸后记次。',
          buttons: [{ text: '未确认', color: '#5b6473' }, { text: '已完整出纸', color: '#1759b0' }]
        })
        return check.index === 1 && valid() ? new Answer(200) : unconfirmed
      }
      return fail(499, '已取消选择打印机')
    } catch { return attempted ? unconfirmed : fail(499, '未连接蓝牙小票机，请检查蓝牙和设备或使用系统打印') }
  }

  async submit(raw: string, net: Transport, token: string, company: number, current: () => boolean): Promise<Answer> {
    this.stopped = false
    const job = JSON.parse(raw) as Job
    if (!validJob(job)) return fail(400, '无效的打印任务')
    if (job.ref) {
      const check = await net.api('GET', '/docs/' + job.ref, token, company)
      if (check.status !== 200) return check
    }
    if (!current()) return fail(409, '页面已失效')
    if (this.stopped) return fail(499, '已停止等待，未提交打印任务，未记次')
    let ok = false
    try {
      if (job.mode === 'system') {
        const name = 'ERP 2 ' + (job.ref ? '单据' : '对账单')
        const adapter = this.web.createWebPrintDocumentAdapter(name)
        const attributes: print.PrintAttributes = {}
        ok = await systemPrint(print.print(name, adapter, attributes, this.context), (end: () => void) => {
          this.endWatch = end
        })
        this.endWatch = undefined
      } else {
        const receipt = await this.watchTicket(job, current)
        if (receipt.status !== 200) return receipt
        ok = true
      }
    } catch { return fail(499, '打印取消或设备不可用，未记次。请核对出纸后再操作') }
    if (!ok || !current()) return fail(499, '未确认出纸，未记次。请核对系统任务或小票机后再操作')
    if (!job.ref) return new Answer(200)
    const receipt = await net.api('POST', '/docs/' + job.ref + '/act', token, company, '{"do":"printed"}')
    if (receipt.status === 200 || receipt.status === 401 || receipt.status === 426) return receipt
    if (receipt.status === 409 && (JSON.parse(receipt.payload) as ReceiptError).code === 'scope') {
      return fail(409, '已打印，但企业已变更，请重新登录核对记次', 'scope')
    }
    return fail(502, '已打印，记次结果待核对，请勿重复打印')
  }
}
