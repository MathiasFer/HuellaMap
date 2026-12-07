import { Navigate, useLocation } from 'react-router-dom'
import type { ReactNode } from 'react'
import { useAuth } from './useAuth'

export default function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading, signingOut } = useAuth()
  const location = useLocation()

  if (signingOut) {
    return <p className="empty-state" role="status">Cerrando sesión…</p>
  }
  if (loading) {
    return <p className="empty-state" role="status">Conectando con HuellaMap…</p>
  }
  if (!user) {
    return (
      <Navigate
        to="/login"
        state={{ returnTo: `${location.pathname}${location.search}${location.hash}` }}
        replace
      />
    )
  }
  return children
}
