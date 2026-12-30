import { useCallback, useEffect, useRef, useState } from 'react'

export interface Resource<T> {
  data: T | null
  cause: unknown
  reload: () => void
}

/**
 * Loads data that belongs to a key. Reloading keeps what is on the screen, and another key never shows the previous data.
 * `again` returns the milliseconds until the next automatic load, or null to stop.
 */
export function useResource<T>(
  key: string,
  load: (signal: AbortSignal) => Promise<T>,
  again?: (data: T) => number | null,
): Resource<T> {
  const [version, setVersion] = useState(0)
  const [state, setState] = useState<{ key: string; data: T | null; cause: unknown }>({ key, data: null, cause: null })
  const latest = useRef({ load, again })
  const waiting = useRef<number | null>(null)

  useEffect(() => {
    latest.current = { load, again }
  })

  useEffect(() => {
    waiting.current = null
  }, [key])

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    const schedule = () => {
      if (waiting.current != null) timer = setTimeout(() => setVersion((value) => value + 1), waiting.current)
    }
    latest.current.load(controller.signal).then((data) => {
      if (controller.signal.aborted) return
      waiting.current = latest.current.again?.(data) ?? null
      setState({ key, data, cause: null })
      schedule()
    }).catch((cause: unknown) => {
      if (controller.signal.aborted) return
      setState((current) => ({ key, data: current.key === key ? current.data : null, cause }))
      // A short failure must not stop the progress of a work that continues.
      schedule()
    })
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [key, version])

  const reload = useCallback(() => setVersion((value) => value + 1), [])
  return state.key === key ? { data: state.data, cause: state.cause, reload } : { data: null, cause: null, reload }
}
