import { window } from '@kit.ArkUI'
import { common, Want } from '@kit.AbilityKit'
import { DEBUG } from 'BuildProfile'

let recovered: boolean = false

export function identifyLaunch(want: Want): void {
  recovered = want.parameters?.['erp2EmptyRecovery'] === true
  if (recovered) console.info('ERP2Probe recovery launch')
}

export function allowRecovery(): boolean {
  if (recovered || !DEBUG) return false
  recovered = true
  return true
}

// Only the disposable emulator build can enter this gate, while the empty form is inert.
// Check a handful of points on the static pale background. Never export or retain pixels.
export async function blankSurface(ctx: common.UIAbilityContext, confirm: boolean = false): Promise<boolean> {
  if (!DEBUG) return false
  try {
    const win = await window.getLastWindow(ctx)
    const map = await win.snapshot()
    try {
      const size = (await map.getImageInfo()).size
      const pixels = new ArrayBuffer(4)
      const value = new Uint8Array(pixels)
      for (const column of [0.2, 0.8]) {
        for (const row of [0.2, 0.4, 0.6]) {
          map.readPixelsSync({ pixels: pixels, offset: 0, stride: 4,
            region: { x: Math.floor(size.width * column), y: Math.floor(size.height * row), size: { width: 1, height: 1 } }
          })
          if (value[0] + value[1] + value[2] > 45) {
            console.info('ERP2Probe bright initial surface')
            return false
          }
        }
      }
      if (confirm) console.info('ERP2Probe rebuild empty form')
      return true
    } finally { await map.release() }
  } catch {
    console.info('ERP2Probe unsupported')
    return false
  }
}
