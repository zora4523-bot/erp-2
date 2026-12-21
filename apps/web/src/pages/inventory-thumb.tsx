import { Package } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useFile } from '../api'

function LoadedThumb({ id, alt }: { id: number; alt: string }) {
  const src = useFile(id)
  const [broken, setBroken] = useState(false)
  useEffect(() => setBroken(false), [src])
  if (src && !broken) {
    return <img className="thumb" src={src} alt={alt} loading="lazy" onError={() => setBroken(true)} />
  }
  return (
    <span className="thumb" aria-hidden="true">
      <Package size={16} />
    </span>
  )
}

/** 商品收发汇总与矩阵行小图：复用 useFile 取图，无图时不发起任何图片请求。 */
export function InventoryThumb({ id, alt = '' }: { id: number | null | undefined; alt?: string }) {
  if (typeof id !== 'number' || id <= 0) {
    return (
      <span className="thumb" aria-hidden="true">
        <Package size={16} />
      </span>
    )
  }
  return <LoadedThumb id={id} alt={alt} />
}
