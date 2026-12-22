import { useLayoutEffect, type RefObject } from 'react'
import { useOutletContext } from 'react-router'
import { BACK, useBack, useLeave } from './native'

export type ExitGuard = RefObject<(() => boolean) | null>

/** 同页切换和新窗口保留现有页面。只阻止会卸载它的应用内跳转和返回。 */
export function useExitGuard(block: () => boolean) {
  const guard = useOutletContext<ExitGuard | null>()
  useLayoutEffect(() => {
    if (!guard) return
    guard.current = block
    return () => { if (guard.current === block) guard.current = null }
  }, [guard, block])
  useBack(BACK.guard, block)
  useLeave(() => !block())
}
