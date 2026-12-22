import { Scan as Camera } from './harmony'

/** 和网页同名的扫码按钮，扫到以后只填条码，不把二维码当网址打开。 */
export function Scan({ onCode, disabled, compact }: { onCode: (code: string) => unknown; disabled?: boolean; compact?: boolean }) {
  return <Camera accept={onCode} disabled={disabled} compact={compact} />
}
