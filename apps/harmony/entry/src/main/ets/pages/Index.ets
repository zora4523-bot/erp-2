import { webview } from '@kit.ArkWeb'
import { common } from '@kit.AbilityKit'
import { Bar, emptyBar, Port } from '../core/Port'
import { BUNDLE_NAME, DEBUG } from 'BuildProfile'
import { LAB } from '../core/Target'
import { allowRecovery, blankSurface } from './Startup'
import { PAGE } from '../core/Policy'
import { Session } from '../core/Session'

const LABELS: Record<string, string> = {
  'home': '首页', 'docs': '单据', 'create': '开单', 'products': '商品', 'stock': '库存', 'cash': '资金', 'more': '更多'
}

@Entry
@Component
struct Index {
  private controller: webview.WebviewController = new webview.WebviewController()
  private port?: Port
  private watchdog: number = -1
  private ready: boolean = false
  private attempts: number = 0
  private checking?: Promise<boolean>
  @State private bar: Bar = emptyBar()
  @State private failed: boolean = false
  @State private starting: boolean = true

  aboutToAppear(): void {
    this.begin()
  }

  private begin(): void {
    this.starting = true
    this.watchdog = setTimeout(() => {
      this.open()
      this.starting = false
    }, DEBUG && LAB ? 120 : 0)
  }

  private restart(ctx: common.UIAbilityContext): void {
    // The bridge and session are already closed. Never reuse parameters from an external Want.
    try {
      this.starting = true
      ctx.getApplicationContext().restartApp({
        bundleName: BUNDLE_NAME, abilityName: 'EntryAbility', parameters: { 'erp2EmptyRecovery': true }
      })
    } catch {
      this.starting = false
      this.failed = true
    }
  }

  private async confirmBoot(ctx: common.UIAbilityContext): Promise<boolean> {
    const current = this.port
    if (DEBUG && LAB) {
      await new Promise<void>((done) => { setTimeout(done, 300) })
      if (!current || current !== this.port) return false
      if (await blankSurface(ctx)) {
        if (current !== this.port) return false
        // A single dark sample can be a compositor delay. Only probe the still-inert, empty lab form.
        await new Promise<void>((done) => { setTimeout(done, 450) })
        if (current !== this.port) return false
        if (!(await blankSurface(ctx, true))) return current === this.port
        if (current !== this.port) return false
        this.stop()
        if (++this.attempts <= 1) this.begin()
        else if (allowRecovery()) this.restart(ctx)
        return false
      }
    }
    return current !== undefined && current === this.port
  }

  private open(): void {
    try {
      webview.WebviewController.setWebDebuggingAccess(false)
      this.controller = new webview.WebviewController()
      const ui = this.getUIContext()
      const ctx = ui.getHostContext() as common.UIAbilityContext
      const session = new Session(ctx, ui, this.controller)
      this.port = new Port(this.controller, session, (state: Bar) => { this.bar = state }, () => {
        clearTimeout(this.watchdog)
        this.ready = true
      }, () => this.stop(), () => {
        if (!this.checking) this.checking = this.confirmBoot(ctx)
        return this.checking
      })
      this.watchdog = setTimeout(() => { if (!this.ready) this.stop() }, 18000)
      this.failed = false
    } catch { this.stop() }
  }

  private stop(): void {
    clearTimeout(this.watchdog)
    this.port?.close()
    this.port = undefined
    this.checking = undefined
    this.ready = false
    this.bar = emptyBar()
    this.failed = true
  }

  aboutToDisappear(): void { this.stop() }
  onPageShow(): void { if (this.ready) this.port?.event('resume') }
  onBackPress(): boolean {
    if (this.failed || !this.ready) return false
    this.port?.event('back')
    return true
  }

  build() {
    Column() {
      if (this.starting) {
        Column({ space: 12 }) {
          Image($r('app.media.app_icon')).width(56).height(56)
          Text('正在启动 ERP 2').fontSize(17).fontWeight(FontWeight.Medium).fontColor('#17304a')
        }.justifyContent(FlexAlign.Center).height('100%')
      } else if (this.failed || !this.port) {
        Column({ space: 16 }) {
          Image($r('app.media.app_icon')).width(56).height(56)
          Text('ERP 2 页面暂时不可用').fontSize(20).fontWeight(FontWeight.Medium)
          Text('重新登录后，请先核对刚才提交的单据。').fontColor('#586579').fontSize(14)
          Button('重新加载').backgroundColor('#1b62c9').onClick(() => { this.attempts = 0; this.begin() })
          Button('重新启动应用').backgroundColor('#e4eefc').fontColor('#17539f')
            .onClick(() => { this.restart(this.getUIContext().getHostContext() as common.UIAbilityContext) })
        }.justifyContent(FlexAlign.Center).height('100%')
      } else {
        Web({ src: PAGE, controller: this.controller, renderMode: RenderMode.SYNC_RENDER })
          .javaScriptAccess(true)
          .fileAccess(false)
          .domStorageAccess(false)
          .multiWindowAccess(false)
          .allowWindowOpenMethod(false)
          .mixedMode(MixedMode.None)
          .blockNetwork(true)
          .javaScriptProxy({
            object: this.port, name: 'ErpHost', methodList: ['deliver'], controller: this.controller,
            permission: '{"javascriptProxyPermission":{"urlPermissionList":[{"scheme":"resource","host":"rawfile","port":"","path":"/index.html"}]}}'
          })
          .onOverrideUrlLoading((request: WebResourceRequest) => request.getRequestUrl() !== PAGE)
          .onPermissionRequest((event: OnPermissionRequestEvent): void => event.request.deny())
          .onInterceptRequest((event: OnInterceptRequestEvent): WebResourceResponse => this.port!.resource(event.request.getRequestUrl()) as WebResourceResponse)
          .onRenderExited(() => this.stop())
          .onPageBegin((event: OnPageBeginEvent): void => { if (this.ready || event.url !== PAGE) this.stop() })
          .width('100%').layoutWeight(1)
        if (this.bar.items.length > 0) {
          Row() {
            ForEach(this.bar.items, (name: string) => {
              Column({ space: 3 }) {
                if (name === 'create') {
                  Text('＋').fontSize(25).fontColor(Color.White).width(42).height(30).borderRadius(15)
                    .backgroundColor('#1b62c9').textAlign(TextAlign.Center)
                } else {
                  Image($rawfile('tab-' + name + '.svg')).width(22).height(22)
                    .fillColor(name === this.bar.selected ? '#1b62c9' : '#596579')
                }
                Text(LABELS[name]).fontSize(12).fontWeight(name === this.bar.selected ? FontWeight.Bold : FontWeight.Regular)
                  .fontColor(name === this.bar.selected ? '#1b62c9' : '#596579')
              }.layoutWeight(1).height(60).justifyContent(FlexAlign.Center)
                .accessibilityText(LABELS[name]).onClick(() => this.port?.event(name))
            }, (name: string) => name)
          }.backgroundColor(Color.White).border({ width: { top: 1 }, color: '#e6ebf2' }).width('100%')
        }
      }
    }.width('100%').height('100%').backgroundColor('#f4f7fb')
  }
}
