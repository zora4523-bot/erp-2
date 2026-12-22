import { RotateCcw } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { ApiError, newKey, post, refresh, useGet } from '../../api'
import { useMe } from '../../session'
import { ask, Field, Num, Pick, Sheet, Text, toast, useSubmit } from '../../ui'
import {
  applyFromFundChange,
  applyToFundChange,
  createEmptyTransferForm,
  createIdempotentMovePayloadCache,
  createInitialTransferForm,
  createSubmitGuard,
  formatFundOptionLabel,
  getActiveFunds,
  getDefaultFundId,
  hasTransferDraftInput,
  isComposingKeyEvent,
  isTopOpenDialog,
  reconcileDraftWithActiveFunds,
  resolveTransferFormShortcut,
  validateMoveTransfer,
  type FundOption,
  type TransferDraftSeed,
  type TransferFormState,
  type ValidatedTransfer,
} from './model'
import { MoveConfirmSheet } from './MoveConfirmSheet'
import './transfer-tools.css'

export type MoveTransferFormProps = {
  initial?: TransferDraftSeed | null
  onClose: () => void
}

/** 账户互转表单（与收付款/日常收支严格隔离）：支持历史带入核对、清空当前输入、Ctrl/⌘+Q 确认划款与防重复提交。 */
export function MoveTransferForm({ initial, onClose }: MoveTransferFormProps) {
  const { today, can } = useMe()
  const go = useNavigate()
  const { settings } = useMe()
  const canEdit = can('cash.edit') && (settings.auto_approve || can('cash.approve'))
  const fundsQ = useGet('/funds', undefined, { fresh: true })
  const fundsLoaded = Boolean(fundsQ.data)
  const fundsReady = fundsLoaded && !fundsQ.error

  const activeFunds = useMemo(
    () => getActiveFunds((fundsQ.data?.rows ?? []) as FundOption[]),
    [fundsQ.data],
  )

  const [draft, setDraftState] = useState<TransferFormState>(() =>
    createInitialTransferForm(initial, activeFunds, fundsLoaded),
  )
  const [fromHistory, setFromHistory] = useState(() => Boolean(initial))
  const [confirmData, setConfirmData] = useState<ValidatedTransfer | null>(null)
  const [key] = useState(newKey)
  const [payloadCache] = useState(() => createIdempotentMovePayloadCache(key))
  const [submitGuard] = useState(() => createSubmitGuard())

  const formRootRef = useRef<HTMLDivElement>(null)
  const dirtyRef = useRef(Boolean(initial))
  const defaultAppliedRef = useRef(Boolean(initial) || Boolean(draft.fromFund))
  const composingRef = useRef(false)
  const confirmOpenRef = useRef(false)
  const draftRef = useRef(draft)
  draftRef.current = draft
  const activeFundsRef = useRef(activeFunds)
  activeFundsRef.current = activeFunds

  const updateDraft = (updater: (cur: TransferFormState) => TransferFormState, markDirty = true) => {
    setDraftState((cur) => {
      const next = updater(cur)
      draftRef.current = next
      return next
    })
    if (markDirty) dirtyRef.current = true
  }

  const openConfirm = (data: ValidatedTransfer) => {
    confirmOpenRef.current = true
    setConfirmData(data)
  }

  const closeConfirm = () => {
    confirmOpenRef.current = false
    setConfirmData(null)
  }

  useEffect(() => {
    if (!fundsLoaded || defaultAppliedRef.current) return
    const defaultId = getDefaultFundId(activeFunds)
    defaultAppliedRef.current = true
    if (defaultId) {
      updateDraft((cur) => (cur.fromFund ? cur : { ...cur, fromFund: defaultId }), false)
    }
  }, [fundsLoaded, activeFunds])

  useEffect(() => {
    if (!fundsLoaded) return
    const reconciled = reconcileDraftWithActiveFunds(draftRef.current, activeFunds)
    if (!reconciled.clearedFrom && !reconciled.clearedTo) return
    draftRef.current = reconciled.draft
    setDraftState(reconciled.draft)
    if (confirmOpenRef.current) {
      confirmOpenRef.current = false
      setConfirmData(null)
    }
    if (reconciled.message) toast(reconciled.message, 'bad')
  }, [fundsLoaded, activeFunds])

  const [runSubmit, busy] = useSubmit(async () => {
    if (!confirmOpenRef.current || !confirmData) return
    if (!canEdit) throw new Error('当前没有直接登记账户互转的权限')
    if (fundsQ.error) throw new Error(fundsQ.error.message || '资金账户加载失败，请重试')
    if (!fundsQ.data) throw new Error('资金账户仍在加载，请稍候')

    const checked = validateMoveTransfer(draftRef.current, activeFundsRef.current, today)
    if (!checked.ok) {
      closeConfirm()
      throw new Error(checked.error)
    }

    const next = checked.data
    if (next.fromFundId !== confirmData.fromFundId || next.toFundId !== confirmData.toFundId
      || next.fromFundName !== confirmData.fromFundName || next.toFundName !== confirmData.toFundName
      || next.amount !== confirmData.amount || next.displayDate !== confirmData.displayDate || next.note !== confirmData.note) {
      closeConfirm()
      toast('调拨内容或账户已变化，请重新确认', 'bad')
      return
    }
    if (!submitGuard.tryEnter()) return

    const body = payloadCache.build(checked.data)
    try {
      const r = await post('/cash', body)
      submitGuard.markSucceeded()
      dirtyRef.current = false
      closeConfirm()
      await refresh()
      toast(r.repeated ? `该笔互转已保存 ${r.no}` : `已保存 ${r.no}`)
      onClose()
    } catch (e) {
      if (e instanceof ApiError && e.body.code === 'repeated') {
        submitGuard.markSucceeded()
        dirtyRef.current = false
        closeConfirm()
        await refresh()
        toast(e.message.replace('请在那张单上改', '请作废那张再重新记'), 'bad')
        onClose()
        go(`/cash?open=${e.body.id}`)
        return
      }
      submitGuard.markFailed()
      closeConfirm()
      throw e
    }
  })

  const openConfirmFromCurrentDraft = () => {
    if (!canEdit || busy || confirmOpenRef.current || submitGuard.isLocked()) return
    if (fundsQ.error) {
      toast(fundsQ.error.message || '资金账户加载失败，请重试', 'bad')
      return
    }
    if (!fundsQ.data) {
      toast('资金账户仍在加载，请稍候', 'bad')
      return
    }
    const checked = validateMoveTransfer(draftRef.current, activeFundsRef.current, today)
    if (!checked.ok) {
      toast(checked.error, 'bad')
      return
    }
    openConfirm(checked.data)
  }

  const shortcutRef = useRef({
    canEdit,
    fundsReady,
    fundsError: Boolean(fundsQ.error),
    busy,
    openConfirm: openConfirmFromCurrentDraft,
  })
  shortcutRef.current = {
    canEdit,
    fundsReady,
    fundsError: Boolean(fundsQ.error),
    busy,
    openConfirm: openConfirmFromCurrentDraft,
  }

  useEffect(() => {
    const onCompStart = () => {
      composingRef.current = true
    }
    const onCompEnd = () => {
      composingRef.current = false
    }
    const onBlur = () => {
      composingRef.current = false
    }
    const onKeyDown = (e: KeyboardEvent) => {
      const cur = shortcutRef.current
      const myDialog = formRootRef.current?.closest('dialog') ?? null
      const decision = resolveTransferFormShortcut(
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
        {
          formOpen: true,
          isTopModal: isTopOpenDialog(myDialog, document),
          confirmOpen: confirmOpenRef.current,
          canEdit: cur.canEdit,
          fundsReady: cur.fundsReady,
          busy: cur.busy || submitGuard.isLocked(),
          hasSubmitted: submitGuard.hasSucceeded(),
          composing: composingRef.current,
        },
      )
      if (decision.kind === 'ignore') return
      e.preventDefault()
      e.stopPropagation()
      if (decision.kind === 'open_confirm') {
        cur.openConfirm()
      } else if (decision.reason === 'no_permission') {
        toast('当前没有直接登记账户互转的权限', 'bad')
      } else if (decision.reason === 'funds_not_ready') {
        toast(cur.fundsError ? '资金账户加载失败，请重试' : '资金账户仍在加载，请稍候', 'bad')
      }
    }

    window.addEventListener('compositionstart', onCompStart, true)
    window.addEventListener('compositionend', onCompEnd, true)
    window.addEventListener('blur', onBlur)
    window.addEventListener('keydown', onKeyDown, true)
    return () => {
      window.removeEventListener('compositionstart', onCompStart, true)
      window.removeEventListener('compositionend', onCompEnd, true)
      window.removeEventListener('blur', onBlur)
      window.removeEventListener('keydown', onKeyDown, true)
    }
  }, [submitGuard])

  const hasInput = hasTransferDraftInput(draft)
  const enoughFunds = activeFunds.length >= 2
  const inputDisabled = !canEdit || busy || !fundsReady || !enoughFunds || submitGuard.hasSucceeded()
  const clearDisabled = !canEdit || busy || Boolean(confirmData) || !hasInput || submitGuard.hasSucceeded()
  const saveDisabled = !canEdit || busy || !fundsReady || !enoughFunds || Boolean(confirmData) || submitGuard.hasSucceeded()

  const handleClear = () => {
    if (clearDisabled || confirmOpenRef.current || submitGuard.isLocked()) return
    defaultAppliedRef.current = true
    const empty = createEmptyTransferForm()
    draftRef.current = empty
    setDraftState(empty)
    setFromHistory(false)
    dirtyRef.current = false
  }

  const requestClose = () => {
    if (busy || confirmOpenRef.current || submitGuard.isLocked()) return
    onClose()
  }

  const requestLeave = async () => {
    if (busy || confirmOpenRef.current || submitGuard.isLocked()) return
    if (!dirtyRef.current) {
      onClose()
      return
    }
    const yes = await ask({
      title: '不保存就关掉吗？',
      body: '刚才填的内容会丢掉。',
      ok: '关掉',
      danger: true,
    })
    if (yes) onClose()
  }

  const onSaveKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key !== 'Enter' && e.code !== 'NumpadEnter' && e.key !== ' ' && e.code !== 'Space') return
    e.preventDefault()
    e.stopPropagation()
    if (
      e.repeat ||
      isComposingKeyEvent(
        {
          key: e.key,
          code: e.code,
          isComposing: e.nativeEvent.isComposing,
          keyCode: e.nativeEvent.keyCode,
        },
        composingRef.current,
      )
    ) {
      return
    }
    openConfirmFromCurrentDraft()
  }

  const toFundOptions = activeFunds.filter((x) => String(x.id) !== draft.fromFund)

  return (
    <>
      <Sheet
        title="账户互转"
        onClose={requestClose}
        onLeave={requestLeave}
        foot={
          <div className="transfer-sheet-foot">
            <button type="button" className="btn" disabled={clearDisabled} onClick={handleClear}>
              <RotateCcw size={15} />
              清空
            </button>
            <span className="push" />
            <button type="button" className="btn" disabled={busy} onClick={requestClose}>
              取消
            </button>
            <button
              type="button"
              className="btn main transfer-foot-primary"
              disabled={saveDisabled}
              onKeyDown={onSaveKeyDown}
              onClick={openConfirmFromCurrentDraft}
            >
              {busy ? '保存中…' : '保存'}
            </button>
          </div>
        }
      >
        <div ref={formRootRef}>
          <form
            className="transfer-form-grid"
            onSubmit={(e) => {
              e.preventDefault()
              e.stopPropagation()
            }}
          >
            {fromHistory && (
              <div className="wide transfer-prefill-note">
                已带入调出、调入账户与金额，日期默认为今天，请核对后再保存。
              </div>
            )}

            {fundsQ.error && (
              <div className="wide transfer-warn-note">
                <span>资金账户加载失败：{fundsQ.error.message}</span>
                <button type="button" className="btn tiny" onClick={() => void fundsQ.refetch()}>
                  重试
                </button>
              </div>
            )}

            {fundsReady && !enoughFunds && (
              <div className="wide transfer-warn-note">
                当前启用资金账户不足两个，暂时无法办理账户互转。
              </div>
            )}

            <Field label="从哪个账户转出" must>
              <Pick
                aria-label="从哪个账户转出"
                value={draft.fromFund}
                empty="请选择"
                disabled={inputDisabled}
                onChange={(v) => updateDraft((cur) => applyFromFundChange(cur, v))}
                options={activeFunds.map((x) => [x.id, formatFundOptionLabel(x)])}
              />
            </Field>

            <Field label="金额" must>
              <Num
                aria-label="调拨金额"
                value={draft.amount}
                placeholder="0.00"
                disabled={inputDisabled}
                onChange={(amount) => updateDraft((cur) => ({ ...cur, amount }))}
              />
            </Field>

            <Field label="转到哪个账户" must>
              <Pick
                aria-label="转到哪个账户"
                value={draft.toFund}
                empty="请选择"
                disabled={inputDisabled}
                onChange={(v) => updateDraft((cur) => applyToFundChange(cur, v))}
                options={toFundOptions.map((x) => [x.id, formatFundOptionLabel(x)])}
              />
            </Field>

            <Field label="日期">
              <Text
                type="date"
                aria-label="调拨日期"
                value={draft.date || today}
                max={today}
                disabled={inputDisabled}
                onChange={(v) => updateDraft((cur) => ({ ...cur, date: v === today ? '' : v }))}
              />
            </Field>

            <Field label="备注" wide>
              <Text
                aria-label="备注"
                value={draft.note}
                maxLength={500}
                disabled={inputDisabled}
                onChange={(note) => updateDraft((cur) => ({ ...cur, note }))}
              />
            </Field>

            {canEdit && fundsReady && enoughFunds && (
              <p className="wide transfer-shortcut-tip">
                核对无误后可点“保存”，或按 <kbd className="transfer-kbd">Ctrl</kbd> /{' '}
                <kbd className="transfer-kbd">⌘</kbd> + <kbd className="transfer-kbd">Q</kbd>{' '}
                打开确认对话框。
              </p>
            )}

            {!canEdit && <p className="wide bad-text">当前没有直接登记账户互转的权限</p>}
          </form>
        </div>
      </Sheet>

      {confirmData && (
        <MoveConfirmSheet
          data={confirmData}
          busy={busy}
          onConfirm={() => void runSubmit()}
          onCancel={closeConfirm}
        />
      )}
    </>
  )
}
