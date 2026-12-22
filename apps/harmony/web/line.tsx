import { useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { Field, Num, Text } from './ui'
import { big, qty } from './format'

// Keep the same controlled fields and editing rules as the desktop order table.
// Only the expanded rows need extra inputs, including on a 500-line order.
export function LineOptions({ note, rate, locked, onNote, onRate }: {
  note: string; rate?: string; locked: boolean; onNote: (value: string) => void; onRate: (value: string) => void
}) {
  const [open, setOpen] = useState(false)
  const discounted = rate !== undefined && rate !== '' && !big(rate).eq(100)
  const label = rate === undefined ? '行备注' : '折扣和行备注'
  return <div className="h-line">
    <button type="button" className="h-line-toggle" aria-label={label} aria-expanded={open} onClick={() => setOpen(!open)}>
      <ChevronDown size={15} aria-hidden="true" />
      <span>{discounted ? '折扣 ' + qty(rate) + '%' : label}</span>
      {note && <span className="ell">{note}</span>}
    </button>
    {open && <div className="h-line-fields">
      {rate !== undefined && <Field label="折扣 %"><Num aria-label="折扣 %" places={2} value={rate} disabled={locked}
        onChange={value => onRate(big(value).gt(100) ? '100' : value)} /></Field>}
      <Field label="行备注"><Text aria-label="行备注" value={note} maxLength={200} onChange={onNote} /></Field>
    </div>}
  </div>
}
