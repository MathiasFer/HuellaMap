import { useEffect, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import {
  ApiError,
  getPublicDisplayImages,
  getReport,
  reportTypeLabel,
  speciesLabel,
  type Report,
} from '../api'
import ReportOriginNote from '../components/reports/ReportOriginNote'
import ReportPhotoGallery from '../components/reports/ReportPhotoGallery'
import { formatReportDate, reportStatusLabel, sexLabel } from '../format'

function coordinateLabel(report: Report): string {
  return report.latitude == null || report.longitude == null
    ? 'No especificada'
    : `${report.latitude.toFixed(3)}, ${report.longitude.toFixed(3)}`
}

function DetailItem({ label, value }: { label: string; value: string }) {
  return <div className="detail-item"><span>{label}</span><strong>{value || 'No especificado'}</strong></div>
}

export default function ReportDetailPage() {
  const { id = '' } = useParams()
  const location = useLocation()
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
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void getReport(id, controller.signal)
      .then((loaded) => {
        if (!controller.signal.aborted) setResult({ id, report: loaded, error: '', status: 'ready' })
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) {
          const isUnavailable = cause instanceof ApiError && (cause.status === 404 || cause.status === 403)
          setResult({
            id,
            report: null,
            error: 'No se pudo cargar el reporte. Inténtalo nuevamente.',
            status: isUnavailable ? 'not-found' : 'error',
          })
        }
      })
    return () => {
      controller.abort()
    }
  }, [id, reloadKey])

  const cameFrom: unknown = location.state && typeof location.state === 'object' && 'from' in location.state
    ? location.state.from : null
  // The map keeps its position and filters in its URL, so going back restores the same view.
  const mapOrigin = typeof cameFrom === 'string' && /^\/map(\?|$)/.test(cameFrom) ? cameFrom : null

  const status = result.id === id ? result.status : 'loading'
  const report = result.id === id ? result.report : null
  const error = result.id === id ? result.error : ''

  const isPrivateReport = report !== null && 'publisherId' in report
  const galleryImages = report
    ? (isPrivateReport ? report.images : getPublicDisplayImages(report))
    : []
  const origin = report && 'origin' in report ? report.origin : undefined
  const galleryMode = isPrivateReport ? 'owner' : 'public'

  return (
    <section className="content-section page-section">
      <div className="detail-return-links">
        <Link className="back-link" to="/reports">← Volver a reportes</Link>
        {mapOrigin && <Link className="back-link" to={mapOrigin}>← Volver al mapa</Link>}
        {cameFrom === '/dashboard' && (
          <Link className="back-link" to="/dashboard">Volver a mis reportes</Link>
        )}
      </div>
      {status === 'loading' && <p className="empty-state" role="status"><span className="spinner" aria-hidden="true" />Cargando reporte…</p>}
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
          <ReportPhotoGallery
            reportId={report.id}
            reportStatus={report.status}
            validUntil={report.validUntil}
            type={report.type}
            species={report.species}
            locality={report.locality}
            images={galleryImages}
            mode={galleryMode}
          />
          <div className="detail-topline">
            <span className={`tag tag-${report.type.toLowerCase()}`}>{reportTypeLabel(report.type)}</span>
            <span className={`status status-${report.status.toLowerCase()}`}>{reportStatusLabel(report.status)}</span>
          </div>
          <h1>{speciesLabel(report.species)} {report.sex === 'UNKNOWN' ? '' : `· ${sexLabel(report.sex)}`}</h1>
          <p className="detail-description">{report.description}</p>
          <div className="detail-grid">
            <DetailItem label="Tamaño" value={report.size} />
            {report.breed && <DetailItem label="Raza indicada" value={report.breed} />}
            <DetailItem label="Edad aproximada" value={report.ageRange} />
            <DetailItem label="Colores" value={report.colors.join(', ')} />
            <DetailItem label={origin?.external ? 'Ubicación aproximada' : 'Ubicación'} value={report.locality || coordinateLabel(report)} />
            <DetailItem label="Publicado" value={formatReportDate(report.createdAt)} />
            <DetailItem label="Vigente hasta" value={formatReportDate(report.validUntil)} />
          </div>
          {origin && <ReportOriginNote origin={origin} />}
          {isPrivateReport && report.images.length > 0 && (
            <p className="private-image-note">Este reporte no es público; las fotografías solo están disponibles con acceso autorizado.</p>
          )}
        </article>
      )}
    </section>
  )
}
