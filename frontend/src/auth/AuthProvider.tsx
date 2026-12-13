import { useEffect, useState, type ReactNode } from 'react'
import type { User } from 'oidc-client-ts'
import { restoreSession, userManager } from '../auth'
import { AuthContext } from './AuthContext'

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [signingOut, setSigningOut] = useState(false)

  useEffect(() => {
    let active = true
    const handleUserLoaded = (loaded: User) => {
      if (active) setUser(loaded)
    }
    const handleUserUnloaded = () => {
      if (active) setUser(null)
    }

    userManager.events.addUserLoaded(handleUserLoaded)
    userManager.events.addUserUnloaded(handleUserUnloaded)
    if (window.location.pathname === '/oidc/callback') {
      return () => {
        active = false
        userManager.events.removeUserLoaded(handleUserLoaded)
        userManager.events.removeUserUnloaded(handleUserUnloaded)
      }
    }

    void restoreSession()
      .then((loaded) => {
        if (active) setUser(loaded)
      })
      .catch(() => {
        if (active) setError('No se pudo cargar el estado de la sesión.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
      userManager.events.removeUserLoaded(handleUserLoaded)
      userManager.events.removeUserUnloaded(handleUserUnloaded)
    }
  }, [])

  return (
    <AuthContext.Provider value={{ user, loading, error, signingOut, setUser, setLoading, setError, setSigningOut }}>
      {children}
    </AuthContext.Provider>
  )
}
