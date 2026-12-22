import { RotateCcw } from 'lucide-react'
import { useId, useMemo, useRef, useState } from 'react'
import type { Row } from '../../api'
import { ask, Field, Pick, Sheet, Text, toast, Toggle, useNarrow } from '../../ui'
import {
  cleanTitleInput,
  createSubmitGuard,
  DEFAULT_POS_PREFERENCES,
  isDefaultPreferences,
  isPreferredFundAvailable,
  MAX_TITLE_LENGTH,
  sanitizePreferences,
  systemDefaultFund,
  titleLength,
  usableFunds,
  validatePreferences,
  type PosPreferencesData,
} from './pos-preferences'

export type PosPreferencesProps = {
  /** 当前本机偏好 */
  value: PosPreferencesData
  /** 当前可用的收款账户列表 */
  funds: readonly Row[]
  /** 现在为什么不能自动打印小票，能打就是空的 */
  printProblem: string
  /** 保存本机偏好回调（返回 false 或抛出错误时视为保存失败，保留对话框） */
  onSave: (next: PosPreferencesData) => boolean | void | Promise<boolean | void>
  /** 关闭对话框回调 */
  onClose: () => void
}

export function PosPreferences({ value, funds, printProblem, onSave, onClose }: PosPreferencesProps) {
  const small = useNarrow()
  const formId = useId()

  const activeFunds = useMemo(() => usableFunds(funds), [funds])
  const sysDefault = useMemo(() => systemDefaultFund(activeFunds), [activeFunds])

  const initial = useMemo(() => sanitizePreferences(value), [value])
  const initialFundInvalid = initial.defaultFundId !== null && !isPreferredFundAvailable(activeFunds, initial.defaultFundId)
  const inactiveMatched = useMemo(
    () => (initialFundInvalid && Array.isArray(funds)
      ? funds.find((f) => f && f.id === initial.defaultFundId && typeof f.name === 'string' && f.name.trim())
      : undefined),
    [funds, initial.defaultFundId, initialFundInvalid],
  )
  const baselineFundId = initialFundInvalid ? null : initial.defaultFundId

  const [title, setTitle] = useState(() => initial.title)
  const [defaultFundId, setDefaultFundId] = useState<number | null>(() => baselineFundId)
  const [promptPrint, setPromptPrint] = useState(() => initial.promptPrint)
  const [autoPrint, setAutoPrint] = useState(() => initial.autoPrint)
  const [autoFocusScan, setAutoFocusScan] = useState(() => initial.autoFocusScan)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const guard = useRef(createSubmitGuard())
  const done = useRef(false)

  const selectedValid = defaultFundId === null || activeFunds.some((f) => f.id === defaultFundId)
  const selectedFundLost = defaultFundId !== null && !selectedValid
  const usedTitleLen = titleLength(title)

  const dirty =
    cleanTitleInput(title) !== initial.title
    || defaultFundId !== baselineFundId
    || promptPrint !== initial.promptPrint
    || autoPrint !== initial.autoPrint
    || autoFocusScan !== initial.autoFocusScan

  const atDefaults = isDefaultPreferences({
    title: cleanTitleInput(title),
    defaultFundId,
    promptPrint,
    autoPrint,
    autoFocusScan,
  })

  const closeNow = () => {
    if (!busy) onClose()
  }

  const leave = async () => {
    if (busy) return
    if (!dirty || (await ask({ title: '不保存就关掉吗？', body: '刚才调整的本机偏好尚未保存。', ok: '关掉', danger: true }))) {
      onClose()
    }
  }

  const resetDefaults = () => {
    if (busy) return
    setTitle(DEFAULT_POS_PREFERENCES.title)
    setDefaultFundId(DEFAULT_POS_PREFERENCES.defaultFundId)
    setPromptPrint(DEFAULT_POS_PREFERENCES.promptPrint)
    setAutoPrint(DEFAULT_POS_PREFERENCES.autoPrint)
    setAutoFocusScan(DEFAULT_POS_PREFERENCES.autoFocusScan)
    setErr('')
  }

  const submit = async () => {
    if (done.current || guard.current.busy) return
    const check = validatePreferences({ title, defaultFundId, promptPrint, autoPrint, autoFocusScan }, activeFunds)
    if (!check.ok) {
      setErr(check.error)
      toast(check.error, 'bad')
      return
    }

    setErr('')
    setBusy(true)
    let saved = false
    try {
      const outcome = await guard.current.run(() => onSave(check.value))
      if (!outcome.ran) return
      if (outcome.value === false) {
        const msg = '当前浏览器无法保存本机偏好，请检查隐私模式或存储设置'
        setErr(msg)
        toast(msg, 'bad')
        return
      }
      saved = true
      done.current = true
      onClose()
    } catch (e) {
      const msg = e instanceof Error && e.message ? e.message : '保存本机偏好失败'
      setErr(msg)
      toast(msg, 'bad')
    } finally {
      if (!saved) setBusy(false)
    }
  }

  const foot = (
    <>
      {!small && (
        <button type="button" className="btn" disabled={busy || atDefaults} onClick={resetDefaults}>
          <RotateCcw size={15} />恢复默认
        </button>
      )}
      <span className="push" />
      <button type="button" className="btn" disabled={busy} onClick={closeNow}>取消</button>
      <button type="submit" form={formId} className="btn main" disabled={busy}>
        {busy ? '保存中…' : '保存'}
      </button>
    </>
  )

  return (
    <Sheet title="收银本机偏好" onClose={closeNow} onLeave={leave} foot={foot}>
      <form
        id={formId}
        style={{ display: 'grid', gap: 14, minWidth: 0 }}
        onSubmit={(e) => {
          e.preventDefault()
          e.stopPropagation()
          void submit()
        }}
      >
        <p className="soft" style={{ fontSize: 13 }}>
          仅保存在当前浏览器的本账号下，不影响系统设置、企业权限、积分比例、打印策略或记账规则。
        </p>

        {err && (
          <div
            role="alert"
            style={{
              background: 'var(--bad-l)',
              color: 'var(--bad)',
              borderRadius: 'var(--r)',
              padding: '9px 12px',
              fontSize: 13,
            }}
          >
            {err}
          </div>
        )}

        <Field
          label="本机窗口标题"
          hint={`仅显示在当前收银窗口，留空使用默认标题（${usedTitleLen}/${MAX_TITLE_LENGTH}）。`}
        >
          <Text
            value={title}
            maxLength={MAX_TITLE_LENGTH}
            autoComplete="off"
            disabled={busy}
            placeholder="例如：一楼 1 号收银台（留空用默认标题）"
            aria-label="本机窗口标题"
            onChange={(v) => {
              setTitle(v)
              setErr('')
            }}
          />
        </Field>

        <div className="field">
          <div className="line" style={{ alignItems: 'center' }}>
            <span style={{ fontSize: 13, color: 'var(--ink-2)' }}>新空单默认收款账户</span>
            {defaultFundId !== null && (
              <button
                type="button"
                className="link"
                style={{ fontSize: 13 }}
                disabled={busy}
                onClick={() => {
                  setDefaultFundId(null)
                  setErr('')
                }}
              >
                恢复系统默认
              </button>
            )}
          </div>
          <Pick
            aria-label="新空单默认收款账户"
            value={selectedValid ? (defaultFundId ?? '') : ''}
            disabled={busy || !activeFunds.length}
            empty={sysDefault ? `跟随系统默认（${sysDefault.name}）` : '跟随系统默认'}
            options={activeFunds.map((f) => [f.id as number, f.is_default ? `${f.name}（系统默认）` : String(f.name)] as const)}
            onChange={(v) => {
              setDefaultFundId(v ? Number(v) : null)
              setErr('')
            }}
          />
          {initialFundInvalid && defaultFundId === null && (
            <div
              role="status"
              style={{
                background: 'var(--warn-l)',
                color: 'var(--warn)',
                borderRadius: 'var(--r)',
                padding: '8px 11px',
                fontSize: 12.5,
              }}
            >
              {inactiveMatched
                ? `原偏好收款账户“${inactiveMatched.name}”已停用，新空单不会继续沿用，已切回系统默认。`
                : '原偏好收款账户已停用或不存在，新空单不会继续沿用，已切回系统默认。'}
            </div>
          )}
          {selectedFundLost && (
            <div
              role="alert"
              style={{
                background: 'var(--warn-l)',
                color: 'var(--warn)',
                borderRadius: 'var(--r)',
                padding: '8px 11px',
                fontSize: 12.5,
              }}
            >
              当前所选收款账户已停用或不可用，请重新选择可用账户或恢复系统默认。
            </div>
          )}
          <small>
            {activeFunds.length
              ? '仅作用于之后新建的空单，不改变当前已有商品的单据；若偏好账户停用，将自动回退系统默认。'
              : '当前没有可用的收款账户，暂按系统默认处理。'}
          </small>
        </div>

        <div>
          <Toggle
            label="结算成功后自动打印小票"
            hint={printProblem ? `${printProblem}，请先到“更多 → 扫码与打印”设置。` : '直接用“扫码与打印”里给销售单设好的小票机打，不再确认。没打出来会提示，不影响下一单。'}
            on={autoPrint}
            disabled={busy || (!!printProblem && !autoPrint)}
            onChange={(v) => {
              setAutoPrint(v)
              setErr('')
            }}
          />
          <Toggle
            label="结算成功后提示打印"
            hint={autoPrint ? '已经设成自动打印，不用再提示。' : '结账完成后弹出打印确认提示，须手动确认后才打开打印页，不会自动发出物理打印。'}
            on={promptPrint && !autoPrint}
            disabled={busy || autoPrint}
            onChange={(v) => {
              setPromptPrint(v)
              setErr('')
            }}
          />
          <Toggle
            label="扫码后自动聚焦条码框"
            hint="扫码加入商品后自动把焦点放回条码输入框，方便连续扫码；触控录单时可关闭。"
            on={autoFocusScan}
            disabled={busy}
            onChange={(v) => {
              setAutoFocusScan(v)
              setErr('')
            }}
          />
        </div>

        {small && (
          <button type="button" className="btn block" disabled={busy || atDefaults} onClick={resetDefaults}>
            <RotateCcw size={15} />恢复默认偏好
          </button>
        )}
      </form>
    </Sheet>
  )
}

export default PosPreferences
