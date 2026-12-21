import { Keyboard, Maximize2, Minimize2, RefreshCw, Settings2 } from 'lucide-react'
import { useEffect } from 'react'
import { Badge, Sheet } from '../../ui'
import {
  POS_SHORTCUTS,
  resolveConfirmModalKey,
  type PosShortcutGroup,
} from './hotkeys'
import './pos-keys.css'

const BAR_HINTS: readonly [string, string][] = [
  ['F2', '帮助'],
  ['Alt+S', '扫码'],
  ['Alt+M', '抹零'],
  ['Alt+G', '挂单'],
  ['Alt+Q', '取单'],
  ['空格', '收款确认'],
]

const GROUP_TITLES: readonly [PosShortcutGroup, string][] = [
  ['window', '窗口与帮助'],
  ['focus', '快速聚焦'],
  ['order', '收银与结账'],
]

type BarProps = {
  fullscreen: boolean
  disabled?: boolean
  title: string
  onPreferences: () => void
  onRefresh: () => void
  onHelp: () => void
  onToggleFullscreen: () => void
}

export function PosKeysBar({ title, fullscreen, disabled, onPreferences, onRefresh, onHelp, onToggleFullscreen }: BarProps) {
  return (
    <div className="pos-keys-bar" role="region" aria-label="收银快捷操作">
      {title && <strong className="pos-local-title">{title}</strong>}
      <div className="pos-keys-hints" aria-hidden="true">
        {BAR_HINTS.map(([k, label]) => (
          <span className="pos-keys-hint" key={k}>
            <kbd className="pos-kbd">{k}</kbd>
            <span>{label}</span>
          </span>
        ))}
      </div>
      <div className="pos-keys-actions">
        <button type="button" className="btn tiny" disabled={disabled} onClick={onRefresh} title="刷新资料，保留当前购物栏 (Alt+R)" aria-label="刷新收银资料">
          <RefreshCw size={14} />刷新
        </button>
        <button type="button" className="btn tiny" disabled={disabled} onClick={onPreferences} title="本机偏好 (Alt+P)" aria-label="收银本机偏好">
          <Settings2 size={14} />设置
        </button>
        <button
          type="button"
          className="btn tiny"
          disabled={disabled}
          onClick={onHelp}
          aria-label="收银快捷键帮助"
        >
          <Keyboard size={14} />
          快捷键
          <span className="pos-keys-btn-kbd">F2</span>
        </button>
        <button
          type="button"
          className={`btn tiny ${fullscreen ? 'main' : ''}`}
          disabled={disabled}
          onClick={onToggleFullscreen}
          aria-pressed={fullscreen}
          aria-label={fullscreen ? '退出全屏' : '进入全屏'}
        >
          {fullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
          {fullscreen ? '退出全屏' : '全屏'}
          <span className="pos-keys-btn-kbd">Alt+U</span>
        </button>
      </div>
    </div>
  )
}

export function PosKeysHelpSheet({ onClose }: { onClose: () => void }) {
  return (
    <Sheet
      title="收银快捷键"
      onClose={onClose}
      foot={<button type="button" className="btn main" onClick={onClose}>知道了</button>}
    >
      <div className="pos-help-tip">
        使用 <b>Alt + 字母</b> 操作收银台，单独的字母留给扫码枪。
        打字、扫码、查询和弹窗操作期间暂停快捷键。
        在输入框中按 <b>Esc</b> 可退出输入焦点，随后按 <b>空格</b> 打开待确认收款。
      </div>

      {GROUP_TITLES.map(([group, heading]) => (
        <section className="pos-help-group" key={group}>
          <h3>{heading}</h3>
          <div className="pos-help-list">
            {POS_SHORTCUTS.filter((item) => item.group === group).map((item) => (
              <div className="pos-help-row" key={item.action}>
                <kbd className="pos-kbd">{item.keys}</kbd>
                <b>{item.label}</b>
                <span>{item.note}</span>
              </div>
            ))}
          </div>
        </section>
      ))}

      <section className="pos-help-group">
        <h3>通用退出</h3>
        <div className="pos-help-list">
          <div className="pos-help-row">
            <kbd className="pos-kbd">Esc</kbd>
            <b>退出焦点 / 取消</b>
            <span>离开当前输入框回到收银台，或关闭弹窗与取消收款确认</span>
          </div>
        </div>
      </section>
    </Sheet>
  )
}

export type PosCheckoutConfirmProps = {
  partyName: string
  walkin: boolean
  warehouseName: string
  fundName: string | null
  kindCount: number
  pieceText: string
  goodsText: string
  discountText: string | null
  totalText: string
  pointsText: string | null
  note: string
  warning?: string | null
  busy: boolean
  canConfirm: boolean
  isActive: () => boolean
  onConfirm: () => void
  onCancel: () => void
}

export function PosCheckoutConfirmSheet({
  partyName,
  walkin,
  warehouseName,
  fundName,
  kindCount,
  pieceText,
  goodsText,
  discountText,
  totalText,
  pointsText,
  note,
  warning,
  busy,
  canConfirm,
  isActive,
  onConfirm,
  onCancel,
}: PosCheckoutConfirmProps) {
  useEffect(() => {
    let composing = false
    const onStart = () => { composing = true }
    const onEnd = () => { composing = false }
    const onKeyDown = (e: KeyboardEvent) => {
      const decision = resolveConfirmModalKey(
        {
          key: e.key,
          code: e.code,
          altKey: e.altKey,
          ctrlKey: e.ctrlKey,
          metaKey: e.metaKey,
          shiftKey: e.shiftKey,
          repeat: e.repeat,
          isComposing: e.isComposing,
          keyCode: e.keyCode,
          defaultPrevented: e.defaultPrevented,
        },
        {
          active: isActive(),
          canConfirm: canConfirm && !busy,
          composing,
        },
      )
      if (decision.kind === 'block') {
        e.preventDefault()
        e.stopPropagation()
      } else if (decision.kind === 'confirm') {
        e.preventDefault()
        e.stopPropagation()
        onConfirm()
      }
    }
    window.addEventListener('compositionstart', onStart, true)
    window.addEventListener('compositionend', onEnd, true)
    window.addEventListener('keydown', onKeyDown, true)
    return () => {
      window.removeEventListener('compositionstart', onStart, true)
      window.removeEventListener('compositionend', onEnd, true)
      window.removeEventListener('keydown', onKeyDown, true)
    }
  }, [busy, canConfirm, isActive, onConfirm])

  return (
    <Sheet
      title="待确认收款"
      small
      onClose={onCancel}
      foot={(
        <>
          <button type="button" className="btn" disabled={busy} onClick={onCancel}>取消</button>
          <button type="button" className="btn main" disabled={!canConfirm || busy} onClick={onConfirm}>
            {busy ? '结算中…' : `确认收款 ¥${totalText}`}
          </button>
        </>
      )}
    >
      <div className="pos-confirm-box">
        <div className="pos-confirm-total">
          <span>应收实收</span>
          <b>¥{totalText}</b>
        </div>

        <div className="pos-confirm-meta">
          <div className="pos-confirm-row">
            <span>客户</span>
            <span>{partyName}{walkin && <> <Badge>散客</Badge></>}</span>
          </div>
          <div className="pos-confirm-row">
            <span>仓库</span>
            <span>{warehouseName || '未选择'}</span>
          </div>
          <div className="pos-confirm-row">
            <span>收款账户</span>
            <span>{fundName ?? '未选择'}</span>
          </div>
          <div className="pos-confirm-row">
            <span>商品</span>
            <span>共 {kindCount} 种，{pieceText} 件</span>
          </div>
          <div className="pos-confirm-row">
            <span>货款合计</span>
            <span className="n">¥{goodsText}</span>
          </div>
          {discountText && (
            <div className="pos-confirm-row">
              <span>整单优惠</span>
              <span className="n">-¥{discountText}</span>
            </div>
          )}
          {pointsText && (
            <div className="pos-confirm-row">
              <span>预计积分</span>
              <span className="ok-text strong">+{pointsText}</span>
            </div>
          )}
          {note.trim() && (
            <div className="pos-confirm-row">
              <span>备注</span>
              <span>{note.trim()}</span>
            </div>
          )}
        </div>

        {warning && <div className="pos-confirm-warn">{warning}</div>}

        <p className="pos-confirm-hint">
          核对金额与账户后，点击“确认收款”或按 <b>Ctrl / ⌘ + 回车</b> 结账。按 <b>Esc</b> 取消。扫码枪的回车不会触发收款。
        </p>
      </div>
    </Sheet>
  )
}
