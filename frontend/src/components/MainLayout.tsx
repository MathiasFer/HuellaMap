import { useState } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { getAccountConsoleUrl, signOut } from '../auth'
import { useAuth } from '../auth/useAuth'
import { canViewAnalytics, isAdmin, isOrganizationAccount } from '../auth/accessClaims'
import { IS_NATIVE } from '../platform/platform'

export default function MainLayout() {
  const { user, loading, error, setError, setSigningOut } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [signOutBusy, setSignOutBusy] = useState(false)
  const displayName =
    (user?.profile.name as string | undefined) ||
    (user?.profile.preferred_username as string | undefined) ||
    'Mi cuenta'

  const handleSignOut = () => {
    setSignOutBusy(true)
    setSigningOut(true)
    void signOut().then(() => {
      if (!IS_NATIVE) return
      // Native sign-out ends the Keycloak session in the system browser; the app stays open.
      setSignOutBusy(false)
      setSigningOut(false)
      navigate('/', { replace: true })
    }).catch(() => {
      setSignOutBusy(false)
      setSigningOut(false)
      setError('No se pudo cerrar la sesión. Inténtalo nuevamente.')
    })
  }

  return (
    <div className="app-shell">
      <header className="site-header">
        <Link className="brand" to="/" aria-label="Ir al inicio">
          <span className="brand-mark" aria-hidden="true">H</span>
          <span>Huella<span className="brand-accent">Map</span></span>
        </Link>
        <nav className="main-nav" aria-label="Navegación principal">
          <NavLink className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'} to="/reports">
            Reportes
          </NavLink>
          <NavLink className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'} to="/map">
            Mapa
          </NavLink>
          {user && (
            <NavLink className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'} to="/dashboard">
              Mis reportes
            </NavLink>
          )}
          {user && canViewAnalytics(user.access_token) && (
            <NavLink className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'} to="/analytics">
              Estadísticas
            </NavLink>
          )}
          {user && isOrganizationAccount(user.access_token) && (
            <NavLink className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'} to="/organizations">
              Organización
            </NavLink>
          )}
          {user && isAdmin(user.access_token) && (
            <NavLink className={() => location.pathname.startsWith('/admin') ? 'nav-link active' : 'nav-link'} to="/admin/external-posts">
              Administración
            </NavLink>
          )}
          {user && (
            <a className="nav-link" href={getAccountConsoleUrl()}>
              Mi cuenta
            </a>
          )}
        </nav>
        <div className="header-actions">
          {user ? (
            <>
              <span className="account-name">{displayName}</span>
              <button className="button button-light button-small" disabled={signOutBusy} onClick={handleSignOut}>
                Salir
              </button>
            </>
          ) : (
            <Link
              className="button button-light button-small"
              to="/login"
              state={{ returnTo: '/' }}
            >
              Iniciar sesión
            </Link>
          )}
          <button
            className="button button-primary button-small"
            onClick={() => navigate(user ? '/dashboard' : '/login', {
              state: user ? { createReport: true } : { returnTo: '/dashboard', createReport: true },
            })}
          >
            Publicar reporte
          </button>
        </div>
      </header>

      <main>
        {error && <p className="message message-error global-message" role="alert">{error}</p>}
        <Outlet />
      </main>

      <footer className="site-footer">
        <span className="footer-brand">Huella<span className="brand-accent">Map</span></span>
        <span>Una comunidad que deja huella.</span>
      </footer>
      {loading && (
        <div className="auth-loading" role="status"><span className="spinner" aria-hidden="true" />Conectando con HuellaMap…</div>
      )}
    </div>
  )
}
