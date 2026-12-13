import { useEffect, useState } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import type { User } from 'oidc-client-ts'
import { clearPendingSignInState, getPendingSignInState, signIn, userManager } from '../auth'
import { getSafeReturnTo } from '../auth/returnDestination'
import { useAuth } from '../auth/useAuth'
import { IS_NATIVE } from '../platform/platform'

let signinCallbackTask: Promise<User | undefined> | null = null

function completeSignin(): Promise<User | undefined> {
  if (!signinCallbackTask) {
    signinCallbackTask = userManager.signinCallback()
  }
  return signinCallbackTask
}

function readSignInState(state: unknown): { returnTo?: string; createReport: boolean } {
  if (!state || typeof state !== 'object') return { createReport: false }
  const returnTo = 'returnTo' in state
    ? getSafeReturnTo(state.returnTo, window.location.origin)
    : undefined
  const nestedRouteState = 'routeState' in state ? state.routeState : undefined
  const createReport = 'createReport' in state && state.createReport === true
    || nestedRouteState && typeof nestedRouteState === 'object'
      && 'createReport' in nestedRouteState && nestedRouteState.createReport === true
  return { returnTo, createReport: Boolean(createReport) }
}

export function LoginPage() {
  const { user, loading } = useAuth()
  const location = useLocation()
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [browserOpened, setBrowserOpened] = useState(false)
  const { returnTo, createReport } = readSignInState(location.state)

  useEffect(() => {
    if (loading || user) return
    let active = true
    void signIn(returnTo, createReport ? { createReport: true } : undefined)
      .then(() => {
        if (active && IS_NATIVE) {
          setBusy(false)
          setBrowserOpened(true)
        }
      })
      .catch(() => {
        if (active) {
          setBusy(false)
          setError('No se pudo iniciar sesión. Revisa tu conexión e inténtalo nuevamente.')
        }
      })
    return () => {
      active = false
    }
  }, [attempt, createReport, loading, returnTo, user])

  if (!loading && user) {
    return (
      <Navigate
        to={returnTo || '/dashboard'}
        state={createReport ? { createReport: true } : null}
        replace
      />
    )
  }

  const handleRetry = () => {
    setBusy(true)
    setError('')
    setAttempt((current) => current + 1)
  }

  return (
    <section className="content-section page-section auth-page">
      <div className="detail-card">
        <p className="eyebrow">HUELLAMAP</p>
        <h1>Iniciar sesión</h1>
        {error && <p className="message message-error" role="alert">{error}</p>}
        {error
          ? <button className="button button-primary" disabled={busy} onClick={handleRetry}>Reintentar</button>
          : browserOpened
            ? <>
              <p className="message message-info" role="status">
                Completa el inicio de sesión en el navegador. Al terminar volverás a HuellaMap automáticamente.
              </p>
              <button className="button button-light" disabled={busy} onClick={handleRetry}>Abrir el navegador de nuevo</button>
            </>
            : <p className="empty-state" role="status">Redirigiendo al inicio de sesión seguro…</p>}
      </div>
    </section>
  )
}

export function OidcCallbackPage() {
  const { setUser, setLoading } = useAuth()
  const navigate = useNavigate()
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    void completeSignin()
      .then((loaded) => {
        if (!active) return
        if (!loaded && window.parent !== window) return
        if (!loaded || loaded.expired) {
          setLoading(false)
          setError('No se pudo completar el inicio de sesión. Inténtalo nuevamente.')
          return
        }
        setUser(loaded)
        setLoading(false)
        const { returnTo, createReport } = readSignInState(loaded.state)
        clearPendingSignInState()
        navigate(returnTo || '/', {
          replace: true,
          state: createReport ? { createReport: true } : null,
        })
      })
      .catch(() => {
        if (active) {
          setLoading(false)
          setError('No se pudo completar el inicio de sesión. Inténtalo nuevamente.')
        }
      })
    return () => {
      active = false
    }
  }, [navigate, setLoading, setUser])

  return (
    <section className="content-section page-section auth-page">
      {error
        ? <div className="message message-error" role="alert">
          <p>{error}</p>
          <Link to="/login" state={getPendingSignInState()}>Reintentar inicio de sesión</Link>
        </div>
        : <p className="empty-state" role="status">Conectando con HuellaMap…</p>}
    </section>
  )
}

export function NotFoundPage() {
  return (
    <section className="content-section page-section auth-page">
      <div className="detail-card">
        <p className="eyebrow">PÁGINA NO ENCONTRADA</p>
        <h1>Esta página no existe</h1>
        <p>Revisa la dirección o vuelve al inicio.</p>
        <Link className="button button-primary" to="/">Ir al inicio</Link>
      </div>
    </section>
  )
}
