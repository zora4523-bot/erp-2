import { useRef, useState } from 'react'

/** 扫码枪可以连续输入。等所有条码按输入顺序查完，再允许提交或替换当前单据。 */
export function useScanQueue() {
  const tail = useRef<Promise<unknown>>(Promise.resolve())
  const [pending, setPending] = useState(0)
  const enqueue = (lookup: () => Promise<boolean>) => {
    setPending(n => n + 1)
    const result = tail.current.then(lookup, lookup).finally(() => setPending(n => n - 1))
    tail.current = result
    return result
  }
  return { enqueue, pending, scanning: pending > 0 }
}
