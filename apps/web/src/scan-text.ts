/** 一条编码：全角的字母数字换成半角，去掉两头的空白。前导零照留，始终是文本 */
export const codeText = (raw: string) => raw.replace(/[\uff01-\uff5e]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0)).replaceAll('\u3000', ' ').trim()

/** 不是一条能查的编码：太长，或者夹着控制符 */
export const badCode = (code: string) => code.length > 40 || /[\u0000-\u001f\u007f]/.test(code)

/**
 * 认出“拼音输入法开着就扫了码”：几十毫秒一个键、连着六个以上，最后一个回车，都落在输入法里。
 * 人打拼音没有这么快，正常的中文输入不会被当成扫码。
 */
export function imeScan(gap = 50, least = 6) {
  let at = -Infinity, keys = 0
  return (e: { code: string; repeat: boolean; timeStamp: number; isComposing: boolean; keyCode: number }) => {
    const quick = e.timeStamp - at < gap, ime = e.isComposing || e.keyCode === 229
    at = e.timeStamp
    if (!ime || e.repeat) return (keys = 0), false
    if (e.code !== 'Enter' && e.code !== 'NumpadEnter') return (keys = quick ? keys + 1 : 1), false
    const hit = quick && keys >= least
    keys = 0
    return hit
  }
}
