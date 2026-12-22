import { Layers, Package } from 'lucide-react'
import { useState } from 'react'
import { useFile } from '../api'

type Fallback = 'product' | 'kit' | 'none'

function Placeholder({ kind }: { kind: Fallback }) {
  if (kind === 'none') return null
  const Icon = kind === 'kit' ? Layers : Package
  return <span className="thumb" aria-hidden="true"><Icon size={18} /></span>
}

function Image({ id, alt, fallback }: { id: number; alt: string; fallback: Fallback }) {
  const src = useFile(id)
  const [failed, setFailed] = useState<string>()
  if (!src || src === failed) return <Placeholder kind={fallback} />
  return <img className="thumb" src={src} alt={alt} loading="lazy" onError={() => setFailed(src)} />
}

/** 缺图不发请求。图片变化时只丢弃旧图的加载失败状态。 */
export function ProductThumb({ id, alt = '', fallback = 'product' }: { id: unknown; alt?: string; fallback?: Fallback }) {
  if (typeof id !== 'number' || !Number.isSafeInteger(id) || id <= 0) return <Placeholder kind={fallback} />
  return <Image key={id} id={id} alt={alt} fallback={fallback} />
}
