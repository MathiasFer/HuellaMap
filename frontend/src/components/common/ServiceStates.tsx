import type { ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { ApiError, UNREADABLE_RESPONSE_CODE } from '../../api'
import { signIn } from '../../auth'
import { hasOrganizationAudience, ORGANIZATION_SCOPE, scopesWith } from '../../auth/accessClaims'
import { useAuth } from '../../auth/useAuth'
import { errorMessage } from './errorMessage'

export function Loading({ children }: { children: ReactNode }) {
  return <p className="empty-state" role="status"><span className="spinner" aria-hidden="true" /> {children}</p>
}

/** Why something did not load, with the step that solves it. `organization` marks the calls to the Organization Service. */
export function LoadError({ cause, onRetry, organization = false }: { cause: unknown; onRetry: () => void; organization?: boolean }) {
  const { user } = useAuth()
  const location = useLocation()
  const token = user?.access_token
  const status = cause instanceof ApiError ? cause.status : null
  const enter = () => void signIn(`${location.pathname}${location.search}`, undefined,
    organization ? scopesWith(token, ORGANIZATION_SCOPE) : [])

  // Reports also answers 404 without a code for something that does not exist, so there it is not a missing route.
  const code = cause instanceof ApiError ? cause.code : undefined
  if (code === UNREADABLE_RESPONSE_CODE || (organization && status === 404 && !code)) {
    return <p className="message message-info" role="status">Esta sección todavía no está disponible en este entorno.</p>
  }
  // A gateway may refuse a token without the audience before adding CORS headers, which looks like a network error.
  if (organization && (status === 401 || status === 0) && !hasOrganizationAudience(token)) {
    return (
      <div className="stack">
        <p className="message message-info" role="status">Para entrar a esta sección necesitamos confirmar tu acceso con HuellaMap una vez más.</p>
        <div><button className="button button-primary" type="button" onClick={enter}>Confirmar acceso</button></div>
      </div>
    )
  }
  if (status === 401 || (!(cause instanceof ApiError) && cause instanceof Error && /sesión/.test(cause.message))) {
    return (
      <div className="stack">
        <p className="message message-error" role="alert">Tu sesión expiró. Inicia sesión nuevamente para continuar.</p>
        <div><button className="button button-primary" type="button" onClick={enter}>Iniciar sesión</button></div>
      </div>
    )
  }
  return (
    <div className="stack">
      <p className="message message-error" role="alert">{errorMessage(cause)}</p>
      <div><button className="button button-light" type="button" onClick={onRetry}>Reintentar</button></div>
    </div>
  )
}

export function Pager({ page, count, size, onPage }: { page: number; count: number; size: number; onPage: (page: number) => void }) {
  if (page === 0 && count < size) return null
  return (
    <nav className="search-pagination" aria-label="Páginas">
      <button className="button button-light button-small" type="button" disabled={page === 0} onClick={() => onPage(page - 1)}>Anterior</button>
      <span>Página {page + 1}</span>
      <button className="button button-light button-small" type="button" disabled={count < size} onClick={() => onPage(page + 1)}>Siguiente</button>
    </nav>
  )
}
