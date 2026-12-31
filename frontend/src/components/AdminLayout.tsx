import type { ReactNode } from 'react'
import { Link, NavLink } from 'react-router-dom'
import { isAdmin } from '../auth/accessClaims'
import { useAuth } from '../auth/useAuth'

/** Frame of the administration pages. Every service checks the ADMIN role again on each request. */
export default function AdminLayout({ title, children }: { title: string; children: ReactNode }) {
  const { user } = useAuth()
  if (!isAdmin(user?.access_token)) {
    return (
      <section className="content-section page-section">
        <h1 className="page-title">{title}</h1>
        <p className="message message-warning" role="alert">Esta sección es solo para administradores de HuellaMap.</p>
        <p><Link className="button button-light" to="/reports">Ver reportes</Link></p>
      </section>
    )
  }
  return (
    <section className="content-section page-section">
      <div className="section-heading"><div>
        <p className="eyebrow">ADMINISTRACIÓN</p>
        <h1 className="page-title">{title}</h1>
      </div></div>
      <nav className="tabs" aria-label="Administración">
        <NavLink className={({ isActive }) => isActive ? 'tab active' : 'tab'} to="/admin/external-posts">Publicaciones externas</NavLink>
        <NavLink className={({ isActive }) => isActive ? 'tab active' : 'tab'} to="/admin/collections">Recolección</NavLink>
        <NavLink className={({ isActive }) => isActive ? 'tab active' : 'tab'} to="/admin/organizations">Organizaciones</NavLink>
      </nav>
      {children}
    </section>
  )
}
