import { useEffect } from 'react'
import { Sheet } from '../../ui'
import { resolveConfirmDialogKey, type ValidatedTransfer } from './model'
import './transfer-tools.css'

export type MoveConfirmSheetProps = {
  data: ValidatedTransfer
  busy: boolean
  onConfirm: () => void
  onCancel: () => void
}

export function MoveConfirmSheet({ data, busy, onConfirm, onCancel }: MoveConfirmSheetProps) {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const decision = resolveConfirmDialogKey(
        {
          key: e.key,
          code: e.code,
          ctrlKey: e.ctrlKey,
          metaKey: e.metaKey,
          altKey: e.altKey,
          shiftKey: e.shiftKey,
          repeat: e.repeat,
          isComposing: e.isComposing,
          keyCode: e.keyCode,
          defaultPrevented: e.defaultPrevented,
        },
        { open: true, busy },
      )
      if (decision.kind === 'block') {
        e.preventDefault()
        e.stopPropagation()
      }
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [busy])

  const safeCancel = () => {
    if (!busy) onCancel()
  }

  const blockKeyboardActivate = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === 'Enter' || e.code === 'NumpadEnter' || e.key === ' ' || e.code === 'Space') {
      e.preventDefault()
      e.stopPropagation()
    }
  }

  return (
    <Sheet
      title="确认账户互转"
      small
      onClose={safeCancel}
      onLeave={safeCancel}
      foot={
        <div className="transfer-sheet-foot">
          <button type="button" className="btn" disabled={busy} onClick={safeCancel}>
            取消
          </button>
          <button
            type="button"
            className="btn main"
            disabled={busy}
            onKeyDown={blockKeyboardActivate}
            onClick={() => {
              if (!busy) onConfirm()
            }}
          >
            {busy ? '提交中…' : '确定'}
          </button>
        </div>
      }
    >
      <div className="transfer-confirm-box">
        <div className="transfer-confirm-amount">
          <span>调拨金额</span>
          <b>{data.amountText}</b>
        </div>

        <div className="transfer-confirm-rows">
          <div className="transfer-confirm-row">
            <span>调出账户</span>
            <span className="transfer-confirm-val">
              <b>{data.fromFundName}</b>
              {data.fromFundBalance !== undefined && (
                <span className="transfer-confirm-sub">当前余 {data.fromFundBalance}</span>
              )}
            </span>
          </div>
          <div className="transfer-confirm-row">
            <span>调入账户</span>
            <span className="transfer-confirm-val">
              <b>{data.toFundName}</b>
              {data.toFundBalance !== undefined && (
                <span className="transfer-confirm-sub">当前余 {data.toFundBalance}</span>
              )}
            </span>
          </div>
          <div className="transfer-confirm-row">
            <span>日期</span>
            <span className="transfer-confirm-val n">{data.displayDate}</span>
          </div>
          {data.note.trim() && (
            <div className="transfer-confirm-row">
              <span>备注</span>
              <span className="transfer-confirm-val">{data.note.trim()}</span>
            </div>
          )}
        </div>

        <p className="transfer-confirm-hint">
          请核对调出账户、调入账户和金额后点击“确定”完成划款。按 Esc 或点“取消”返回修改，回车或连续快捷键不会直接划款。
        </p>
      </div>
    </Sheet>
  )
}
