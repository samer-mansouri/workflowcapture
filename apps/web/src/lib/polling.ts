import { useEffect, useRef } from 'react'

/** Call `tick` again and again while `active`, waiting for each call to finish before timing the next. */
export function usePolling(active: boolean, interval: number, tick: () => Promise<void>) {
  const latest = useRef(tick)
  latest.current = tick
  useEffect(() => {
    if (!active) return
    let stopped = false
    let timer = 0
    const schedule = () => {
      timer = window.setTimeout(async () => {
        await latest.current()
        if (!stopped) schedule()
      }, interval)
    }
    schedule()
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [active, interval])
}
