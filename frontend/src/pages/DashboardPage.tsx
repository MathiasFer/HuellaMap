import { useEffect, useState } from 'react'
import { closeReport, listMyReports, type ClosureReason, type Report } from '../api'
import { isOrganizationAccount } from '../auth/accessClaims'
import { useAuth } from '../auth/useAuth'
import { CloseDialog, ReportEditor } from '../components/reports/ReportForms'
import ReportList from '../components/reports/ReportList'
import { Link, useLocation, useNavigate } from 'react-router-dom'

interface DashboardNavigationState {
  createReport?: boolean
  reportToEdit?: Report
  notice?: string
}

function readNavigationState(state: unknown): DashboardNavigationState {
  return state && typeof state === 'object' ? state as DashboardNavigationState : {}
}

export default function DashboardPage() {
  const { user } = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const navigationState = readNavigationState(location.state)
  const [reports, setReports] = useState<Report[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState(navigationState.notice ?? '')
  const [editing, setEditing] = useState<Report | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  const [closeTarget, setCloseTarget] = useState<Report | null>(null)
  const [closeBusy, setCloseBusy] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const formVisible = formOpen || Boolean(navigationState.createReport || navigationState.reportToEdit)
  const activeEditing = editing ?? navigationState.reportToEdit ?? null

  useEffect(() => {
    let active = true
    void listMyReports()
      .then((items) => {
        if (active) setReports(items)
      })
      .catch((cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : 'No se pudieron cargar tus reportes.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [user, refreshKey])

  const closeForm = () => {
    setFormOpen(false)
    setEditing(null)
    if (location.state) navigate(location.pathname, { replace: true, state: null })
  }

  const openForm = (report?: Report) => {
    setEditing(report ?? null)
    setFormOpen(true)
    setError('')
  }

  const handleSaved = (message: string) => {
    setNotice(message)
    setFormOpen(false)
    setEditing(null)
    if (location.state) navigate(location.pathname, { replace: true, state: null })
    setLoading(true)
    setRefreshKey((key) => key + 1)
  }

  const handleClose = async (reason: ClosureReason, note: string) => {
    if (!closeTarget) return
    setCloseBusy(true)
    setError('')
    try {
      await closeReport(closeTarget.id, reason, note)
      setCloseTarget(null)
      setNotice('El reporte se cerró correctamente.')
      setLoading(true)
      setRefreshKey((key) => key + 1)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'No se pudo cerrar el reporte.')
    } finally {
      setCloseBusy(false)
    }
  }

  return (
    <section className="content-section page-section">
      {formVisible ? (
        <>
          <button className="back-link" onClick={closeForm}>← Volver a mis reportes</button>
          <ReportEditor key={activeEditing?.id ?? 'new'} report={activeEditing} onCancel={closeForm} onSaved={handleSaved} />
        </>
      ) : (
        <>
          <div className="section-heading">
            <div>
              <p className="eyebrow">TU ACTIVIDAD</p>
              <h1 className="page-title">Mis reportes</h1>
            </div>
            <button className="button button-primary" onClick={() => openForm()}>+ Nuevo reporte</button>
          </div>
          {notice && <p className="message message-success" role="status">{notice}</p>}
          <ReportList
            reports={reports}
            loading={loading}
            imageAccess="owner"
            onSelect={(report) => navigate(`/reports/${encodeURIComponent(report.id)}`, { state: { from: '/dashboard' } })}
            onEdit={openForm}
            onClose={setCloseTarget}
          />
          {!isOrganizationAccount(user?.access_token) && (
            <p className="helper-text">
              ¿Representas a un refugio o grupo de rescate? <Link to="/organizations">Registra tu organización o usa una invitación</Link>.
            </p>
          )}
        </>
      )}
      {error && <p className="message message-error" role="alert">{error}</p>}
      {closeTarget && (
        <CloseDialog report={closeTarget} busy={closeBusy} onCancel={() => setCloseTarget(null)} onClose={(reason, note) => void handleClose(reason, note)} />
      )}
    </section>
  )
}
