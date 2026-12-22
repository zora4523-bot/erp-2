import { UIAbility, Want } from '@kit.AbilityKit'
import { identifyLaunch } from '../pages/Startup'
import { webview } from '@kit.ArkWeb'
import { window } from '@kit.ArkUI'

export default class EntryAbility extends UIAbility {
  onCreate(want: Want): void {
    identifyLaunch(want)
  }

  onWindowStageCreate(stage: window.WindowStage): void {
    try { webview.WebviewController.initializeWebEngine() } catch {}
    try { stage.getMainWindowSync().setWindowLayoutFullScreen(false).catch(() => {}) } catch {}
    try {
      stage.loadContent('pages/Index').catch(() => { this.context.terminateSelf().catch(() => {}) })
    } catch { this.context.terminateSelf().catch(() => {}) }
  }
}
