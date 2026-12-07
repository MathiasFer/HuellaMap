import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { ApiError, closeReport, getReport, reportTypeLabel, speciesLabel, type ClosureReason, type Report } from '../api'
import { useAuth } from '../auth/useAuth'
import { CloseDialog } from '../components/reports/ReportForms'

function friendlyDate(value: string): string {
  return new Intl.DateTimeFormat('es-EC', { dateStyle: 'medium' }).format(new Date(value))
}

function statusLabel(status: Report['status']): string {
  if (status === 'PUBLISHED') return 'Activo'
  if (status === 'CLOSED') return 'Cerrado'
  return 'Retirado'
}

function sexLabel(sex: Report['sex']): string {
  if (sex === 'MALE') return 'Macho'
  if (sex === 'FEMALE') return 'Hembra'
  return 'No identificado'
}

function coordinateLabel(report: Report): string {
  return report.latitude === null || report.longitude === null
    ? 'No especificada'
    : `${report.latitude.toFixed(3)}, ${report.longitude.toFixed(3)}`
}

function DetailItem({ label, value }: { label: string; value: string }) {
  return <div className="detail-item"><span>{label}</span><strong>{value || 'No especificado'}</strong></div>
}

export default function ReportDetailPage() {
  const { id = '' } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const { user } = useAuth()
  const [result, setResult] = useState<{
    id: string
    report: Report | null
    error: string
    status: 'loading' | 'ready' | 'not-found' | 'error'
  }>({
    id: '',
    report: null,
    error: '',
    status: 'loading',
  })
  const [closeBusy, setCloseBusy] = useState(false)
  const [closeTarget, setCloseTarget] = useState<Report | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [actionError, setActionError] = useState('')

  useEffect(() => {
    let active = true
    void getReport(id)
      .then((loaded) => {
        if (active) setResult({ id, report: loaded, error: '', status: 'ready' })
      })
      .catch((cause: unknown) => {
        if (active) {
          setResult({
            id,
            report: null,
            error: 'No se pudo cargar el reporte. Inténtalo nuevamente.',
            status: cause instanceof ApiError && cause.status === 404 ? 'not-found' : 'error',
          })
        }
      })
    return () => {
      active = false
    }
  }, [id, reloadKey])

  const returnToDashboard = location.state && typeof location.state === 'object' && 'from' in location.state
    && location.state.from === '/dashboard' ? '/dashboard' : '/reports'

  const handleClose = async (reason: ClosureReason, note: string) => {
    if (!closeTarget) return
    setCloseBusy(true)
    setActionError('')
    try {
      await closeReport(closeTarget.id, reason, note)
      setCloseTarget(null)
      navigate('/dashboard', { state: { notice: 'El reporte se cerró correctamente.' } })
    } catch {
      setActionError('No se pudo cerrar el reporte. Inténtalo nuevamente.')
    } finally {
      setCloseBusy(false)
    }
  }

  const status = result.id === id ? result.status : 'loading'
  const report = result.id === id ? result.report : null
  const error = result.id === id ? result.error : ''

  return (
    <section className="content-section page-section">
      <div className="detail-return-links">
        <Link className="back-link" to="/reports">← Volver a reportes</Link>
        {returnToDashboard === '/dashboard' && (
          <Link className="back-link" to="/dashboard">Volver a mis reportes</Link>
        )}
      </div>
      {status === 'loading' && <p className="empty-state" role="status">Cargando reporte…</p>}
      {status === 'not-found' && (
        <div className="detail-card detail-state">
          <h1>No encontramos ese reporte</h1>
          <p>Es posible que ya no esté disponible o que la dirección no sea correcta.</p>
          <Link className="button button-primary" to="/reports">Ver reportes públicos</Link>
        </div>
      )}
      {status === 'error' && (
        <div className="detail-card detail-state">
          <p className="message message-error" role="alert">{error || 'No se pudo cargar el reporte.'}</p>
          <button
            className="button button-light"
            onClick={() => {
              setResult({ id, report: null, error: '', status: 'loading' })
              setReloadKey((key) => key + 1)
            }}
          >
            Reintentar
          </button>
        </div>
      )}
      {status === 'ready' && report && (
        <article className="detail-card">
          <div className="detail-topline">
            <span className={`tag tag-${report.type.toLowerCase()}`}>{reportTypeLabel(report.type)}</span>
            <span className={`status status-${report.status.toLowerCase()}`}>{statusLabel(report.status)}</span>
          </div>
          <h1>{speciesLabel(report.species)} {report.sex === 'UNKNOWN' ? '' : `· ${sexLabel(report.sex)}`}</h1>
          <p className="detail-description">{report.description}</p>
          <div className="detail-grid">
            <DetailItem label="Tamaño" value={report.size} />
            <DetailItem label="Edad aproximada" value={report.ageRange} />
            <DetailItem label="Colores" value={report.colors.join(', ')} />
            <DetailItem label="Ubicación" value={report.locality || coordinateLabel(report)} />
            <DetailItem label="Publicado" value={friendlyDate(report.createdAt)} />
            <DetailItem label="Vigente hasta" value={friendlyDate(report.validUntil)} />
          </div>
          {report.images.length > 0 && (
            <p className="private-image-note">Este reporte incluye una fotografía. Las imágenes se mantienen privadas para proteger a sus titulares.</p>
          )}
          {user && report.publisherId === user.profile.sub && report.status === 'PUBLISHED' && (
            <div className="detail-actions">
              <button
                className="button button-light"
                onClick={() => navigate('/dashboard', { state: { reportToEdit: report } })}
              >
                Editar reporte
              </button>
              <button className="button button-danger" onClick={() => setCloseTarget(report)}>Cerrar reporte</button>
            </div>
          )}
        </article>
      )}
      {actionError && <p className="message message-error" role="alert">{actionError}</p>}
      {closeTarget && (
        <CloseDialog report={closeTarget} busy={closeBusy} onCancel={() => setCloseTarget(null)} onClose={(reason, note) => void handleClose(reason, note)} />
      )}
    </section>
  )
}
