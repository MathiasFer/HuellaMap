import { createContext } from 'react'
import type { User } from 'oidc-client-ts'

export interface AuthContextValue {
  user: User | null
  loading: boolean
  error: string
  signingOut: boolean
  setUser: (user: User | null) => void
  setLoading: (loading: boolean) => void
  setError: (error: string) => void
  setSigningOut: (signingOut: boolean) => void
}

export const AuthContext = createContext<AuthContextValue | null>(null)
