import { useEffect, useState } from 'react'

/** Draws again twice a second while something is timed. */
export function useClock(active: boolean) {
  const [, setT] = useState(0)
  useEffect(() => {
    if (!active) return
    const i = setInterval(() => setT((t) => t + 1), 500)
    return () => clearInterval(i)
  }, [active])
}
