import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { errorInfo, type ErrorInfo } from './api'
import type { Credentials } from './types'

export type Session = { credentials: Credentials; disconnect: () => void }

const SessionContext = createContext<Session | null>(null)

export function SessionProvider({
  credentials,
  onDisconnect,
  children,
}: {
  credentials: Credentials
  onDisconnect: () => void
  children: ReactNode
}) {
  const value = useMemo(() => ({ credentials, disconnect: onDisconnect }), [credentials, onDisconnect])
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}

export function useSession(): Session {
  const session = useContext(SessionContext)
  if (!session) throw new Error('useSession requires a SessionProvider')
  return session
}

export type Resource<T> = {
  data: T | null
  error: ErrorInfo | null
  /** True only while there is nothing to show yet. */
  loading: boolean
  refreshing: boolean
  reload: () => Promise<void>
  setData: (data: T) => void
}

/**
 * Load data for `key`. A change of key discards the previous data; `reload` keeps it on screen
 * while the new copy is fetched. Late responses for an old key are ignored.
 */
export function useResource<T>(key: string, load: (signal: AbortSignal) => Promise<T>): Resource<T> {
  const [state, setState] = useState<{ key: string; data: T | null; error: ErrorInfo | null; busy: boolean }>({
    key,
    data: null,
    error: null,
    busy: true,
  })
  const loader = useRef(load)
  loader.current = load
  const active = useRef<AbortController | null>(null)

  const run = useCallback(async () => {
    active.current?.abort()
    const controller = new AbortController()
    active.current = controller
    setState((previous) =>
      previous.key === key ? { ...previous, busy: true } : { key, data: null, error: null, busy: true },
    )
    try {
      const data = await loader.current(controller.signal)
      if (!controller.signal.aborted) setState({ key, data, error: null, busy: false })
    } catch (cause) {
      if (controller.signal.aborted) return
      setState((previous) => ({
        key,
        data: previous.key === key ? previous.data : null,
        error: errorInfo(cause),
        busy: false,
      }))
    }
  }, [key])

  useEffect(() => {
    void run()
    return () => active.current?.abort()
  }, [run])

  const setData = useCallback((data: T) => setState({ key, data, error: null, busy: false }), [key])
  const current = state.key === key ? state : { key, data: null, error: null, busy: true }
  return {
    data: current.data,
    error: current.error,
    loading: current.busy && current.data === null,
    refreshing: current.busy && current.data !== null,
    reload: run,
    setData,
  }
}

type Notice = { id: number; text: string }
const NoticeContext = createContext<(text: string) => void>(() => undefined)

/** Short confirmations of something the person just did. Errors stay next to their cause instead. */
export function NoticeProvider({ children }: { children: ReactNode }) {
  const [notice, setNotice] = useState<Notice | null>(null)
  const show = useCallback((text: string) => setNotice({ id: Date.now(), text }), [])
  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(null), 6000)
    return () => window.clearTimeout(timer)
  }, [notice])
  return (
    <NoticeContext.Provider value={show}>
      {children}
      <div className="notice-region" role="status" aria-live="polite">
        {notice && (
          <div className="notice" key={notice.id}>
            {notice.text}
            <button type="button" className="notice-close" aria-label="Dismiss" onClick={() => setNotice(null)}>
              ×
            </button>
          </div>
        )}
      </div>
    </NoticeContext.Provider>
  )
}

export function useNotify() {
  return useContext(NoticeContext)
}
