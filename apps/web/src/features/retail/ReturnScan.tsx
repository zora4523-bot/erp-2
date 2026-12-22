import { Barcode, Check, CircleAlert, X } from 'lucide-react'
import { Scan } from '../../mobile'
import { useState, type RefObject } from 'react'
import { big, plain, price, qty } from '../../format'
import { codeText } from '../../scan-text'
import { Badge } from '../../ui'
import { formatAmbiguityTitle, type AmbiguousScan, type ScanCandidate } from './return-scan'

export type ScanFeedback = {
  tone: 'ok' | 'warn' | 'bad'
  text: string
}

type Props = {
  disabled: boolean
  small: boolean
  inputRef: RefObject<HTMLInputElement | null>
  ambiguity: AmbiguousScan | null
  feedback: ScanFeedback | null
  onScan: (rawCode: string) => void
  onPickCandidate: (lineNo: number) => void
  onFocusLine: (lineNo: number) => void
  onDismissAmbiguity: () => void
}

export function ReturnScan({
  disabled,
  small,
  inputRef,
  ambiguity,
  feedback,
  onScan,
  onPickCandidate,
  onFocusLine,
  onDismissAmbiguity,
}: Props) {
  const [text, setText] = useState('')

  const submitCurrent = () => {
    if (disabled) return
    const el = inputRef.current
    const raw = codeText(el ? el.value : text)
    if (!raw) return
    if (el) el.value = ''
    setText('')
    onScan(raw)
  }

  return (
    <div style={{ display: 'grid', gap: 8 }}>
      <div className="row" style={{ alignItems: 'stretch' }}>
        <span className="retail-scan-box" style={{ flex: '1 1 200px', opacity: disabled ? 0.6 : 1 }}>
          <Barcode size={17} style={{ flex: 'none' }} />
          <input
            ref={inputRef}
            type="text"
            value={text}
            disabled={disabled}
            autoComplete="off"
            spellCheck={false}
            enterKeyHint="done"
            placeholder={small ? '扫条码或输商品编号回车' : '扫基本单位商品条码或输入原商品编号，回车录入'}
            aria-label="扫码录入退货商品"
            data-code=""
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== 'Enter' || e.nativeEvent.isComposing || e.keyCode === 229) return
              e.preventDefault()
              e.stopPropagation()
              submitCurrent()
            }}
          />
          <Scan compact disabled={disabled || !!text.trim()} onCode={onScan} />
          {text && (
            <button
              type="button"
              aria-label="清空扫码输入"
              disabled={disabled}
              onClick={() => {
                setText('')
                if (!small) inputRef.current?.focus()
              }}
            >
              <X size={14} />
            </button>
          )}
        </span>
        <button
          type="button"
          className="btn"
          disabled={disabled || !text.trim()}
          onClick={submitCurrent}
        >
          录入
        </button>
      </div>

      <small className="mute">
        仅匹配原单行可见的基本单位条码或商品编号（保留前导零）。
        {!small && '按 Ctrl+Q 仅核算应退金额与扣回积分，不会自动退款。'}
      </small>

      {ambiguity ? (
        <div
          role="region"
          aria-label="选择原单可退行"
          style={{
            border: '1px solid #e6c48a',
            background: 'var(--warn-l)',
            borderRadius: 10,
            padding: small ? '10px 12px' : '12px 14px',
            display: 'grid',
            gap: 10,
          }}
        >
          <div className="row" style={{ alignItems: 'flex-start', flexWrap: 'nowrap' }}>
            <CircleAlert size={16} style={{ color: 'var(--warn)', flex: 'none', marginTop: 2 }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className="strong" style={{ color: 'var(--warn)', fontSize: 13.5 }}>
                {formatAmbiguityTitle(ambiguity)}
              </div>
              {ambiguity.reasons.includes('non_base_unit') && (
                <small style={{ color: 'var(--warn)', display: 'block', marginTop: 2 }}>
                  非基本单位行不自动换算数量，请点击“定位填写”后按原单单位手动输入本次退货数量。
                </small>
              )}
            </div>
            <button
              type="button"
              className="icon-btn"
              aria-label="关闭歧义选择"
              disabled={disabled}
              onClick={onDismissAmbiguity}
              style={{ width: 28, height: 28 }}
            >
              <X size={16} />
            </button>
          </div>

          <div style={{ display: 'grid', gap: 8 }}>
            {ambiguity.candidates.map((c) => (
              <CandidateRow
                key={c.line.n}
                candidate={c}
                disabled={disabled}
                onPick={() => onPickCandidate(c.line.n)}
                onFocus={() => onFocusLine(c.line.n)}
              />
            ))}
          </div>
        </div>
      ) : feedback && (
        <div
          role="status"
          aria-live="polite"
          style={{
            display: 'flex',
            alignItems: 'flex-start',
            gap: 8,
            padding: '8px 12px',
            borderRadius: 'var(--r)',
            fontSize: 13,
            background: feedback.tone === 'ok' ? 'var(--ok-l)' : feedback.tone === 'warn' ? 'var(--warn-l)' : 'var(--bad-l)',
            color: feedback.tone === 'ok' ? 'var(--ok)' : feedback.tone === 'warn' ? 'var(--warn)' : 'var(--bad)',
          }}
        >
          {feedback.tone === 'ok' ? (
            <Check size={15} style={{ flex: 'none', marginTop: 2 }} />
          ) : (
            <CircleAlert size={15} style={{ flex: 'none', marginTop: 2 }} />
          )}
          <span style={{ flex: 1, minWidth: 0 }}>{feedback.text}</span>
        </div>
      )}
    </div>
  )
}

function CandidateRow({
  candidate,
  disabled,
  onPick,
  onFocus,
}: {
  candidate: ScanCandidate
  disabled: boolean
  onPick: () => void
  onFocus: () => void
}) {
  const { line, isBaseUnit, isGift, canStepOne } = candidate
  const hasRemaining = big(candidate.remaining).gt(0)
  const unitInfo = isBaseUnit
    ? `基本单位 ${line.unit}`
    : `1 ${line.unit} = ${plain(line.factor)} ${line.base_unit || '基本单位'}`
  const priceInfo = isGift
    ? '赠品 0.00'
    : `单价 ¥${price(line.price ?? 0)}${line.rate !== undefined && !big(line.rate).eq(100) ? ` × ${qty(line.rate)}%` : ''}`
  const codes = [
    line.code ? `编号 ${line.code}` : '',
    line.barcode ? `条码 ${line.barcode}` : '',
  ].filter(Boolean).join(' · ')

  return (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 10,
        background: 'var(--card)',
        border: '1px solid var(--line)',
        borderRadius: 'var(--r)',
        padding: '10px 12px',
      }}
    >
      <div style={{ flex: '1 1 200px', minWidth: 0 }}>
        <div className="row" style={{ gap: 6 }}>
          <span className="mute">#{line.n}</span>
          <b>{line.name}</b>
          {isGift && <Badge tone="main">赠品</Badge>}
          {!isBaseUnit && <Badge tone="warn">非基本单位 · {line.unit}</Badge>}
        </div>
        <span className="sub">
          {[line.spec, unitInfo, priceInfo, line.note].filter(Boolean).join(' · ')}
        </span>
        <span className="sub">
          可退 {qty(candidate.max)} {line.unit} · 已填 {qty(candidate.current)} {line.unit} · 剩 {qty(candidate.remaining)} {line.unit}
          {codes && ` · ${codes}`}
        </span>
      </div>

      <div className="row" style={{ gap: 6 }}>
        {isBaseUnit ? (
          canStepOne ? (
            <button type="button" className="btn main tiny" disabled={disabled} onClick={onPick}>
              选此行 +1 {line.unit}
            </button>
          ) : hasRemaining ? (
            <button type="button" className="btn tiny" disabled={disabled} onClick={onFocus}>
              定位填余量 ({qty(candidate.remaining)} {line.unit})
            </button>
          ) : (
            <Badge tone="mute">已达上限</Badge>
          )
        ) : hasRemaining ? (
          <button type="button" className="btn main tiny" disabled={disabled} onClick={onFocus}>
            定位填写（{line.unit}）
          </button>
        ) : (
          <Badge tone="mute">已达上限</Badge>
        )}
      </div>
    </div>
  )
}
