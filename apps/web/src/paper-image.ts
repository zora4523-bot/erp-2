import { toBlob } from 'html-to-image'
import { device, saveDocument } from './android'
import { save } from './native'

export async function paperImage(title: string, share: boolean) {
  const paper = document.querySelector<HTMLElement>('.paper')
  if (!paper) throw new Error('请重新打开预览')
  // 手机预览使用 zoom。按原尺寸重新排版，避免克隆缩放后的网格时尺寸舍入，导致单号与下一行重叠。
  await document.fonts.ready
  const host = document.createElement('div'),
    copy = paper.cloneNode(true) as HTMLElement
  host.setAttribute('aria-hidden', 'true')
  Object.assign(host.style, { position: 'fixed', left: '-20000px', top: '0', pointerEvents: 'none' })
  Object.assign(copy.style, { zoom: '1', margin: '0', boxShadow: 'none' })
  copy.querySelectorAll('style').forEach((node) => node.remove())
  host.append(copy)
  document.body.append(host)
  let image: Blob | null
  try {
    const width = Math.max(copy.offsetWidth, copy.scrollWidth),
      height = copy.scrollHeight + 4
    const pixelRatio = Math.min(2, 12000 / height, Math.sqrt(6_000_000 / width / height))
    if (!width || !height || pixelRatio < 0.8) throw new Error('单据过长，请缩小对账期间或使用系统打印')
    image = await toBlob(copy, {
      width,
      height,
      pixelRatio,
      backgroundColor: '#fff',
      skipFonts: true,
      onCloneNode: (_, el) => {
        if (el instanceof HTMLElement && el !== copy) {
          el.style.height = 'auto'
          el.style.blockSize = 'auto'
          el.style.gridTemplateRows = 'none'
        }
      },
    })
  } finally {
    host.remove()
  }

  if (!image?.size) throw new Error('图片生成失败，请使用系统打印')
  const name = title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 70) + '.png'
  if (!share) return save(image, name)
  if (device) return saveDocument(image, name, true)
  const files = [new File([image], name, { type: 'image/png' })]
  if (!navigator.canShare?.({ files })) throw new Error('浏览器不支持直接分享图片，可先保存图片再发送')
  try {
    await navigator.share({ title, files })
  } catch (e) {
    if ((e as Error).name !== 'AbortError') throw e
  }
}
