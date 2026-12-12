import {
  getPublicDisplayImages,
  isPrivateReportImage,
  reportTypeLabel,
  speciesLabel,
  type Report,
} from '../../api'
import { formatReportDate, reportStatusLabel, sexLabel } from '../../format'
import ReportPhoto from './ReportPhoto'

export default function ReportList({
  reports,
  loading,
  imageAccess = 'public',
  distances,
  onSelect,
  onEdit,
  onClose,
}: {
  reports: Report[]
  loading: boolean
  imageAccess?: 'public' | 'owner'
  /** Optional human-readable distance per report ID, shown by search results. */
  distances?: Record<string, string>
  onSelect: (report: Report) => void
  onEdit?: (report: Report) => void
  onClose?: (report: Report) => void
}) {
  if (loading) return <p className="empty-state" role="status"><span className="spinner" aria-hidden="true" />Cargando reportes…</p>
  if (reports.length === 0) return <p className="empty-state">Todavía no hay reportes para mostrar.</p>
  return (
    <div className="report-grid">
      {reports.map((report) => {
        const primaryImage = imageAccess === 'owner'
          ? report.images[0]
          : getPublicDisplayImages(report)[0]
        const alt = `Fotografía de ${speciesLabel(report.species).toLowerCase()} (${reportTypeLabel(report.type).toLowerCase()})${report.locality ? ` en ${report.locality}` : ''}`
        const ownerImagePrivacyLabel = imageAccess === 'owner' && primaryImage && isPrivateReportImage(primaryImage)
          ? (primaryImage.publicDisplay && report.status === 'PUBLISHED' ? 'Foto pública' : 'Foto privada')
          : null

        return (
          <article className="report-card" key={report.id}>
            <button className="report-card-main" onClick={() => onSelect(report)}>
              <ReportPhoto
                reportId={report.id}
                reportStatus={report.status}
                validUntil={report.validUntil}
                species={report.species}
                image={primaryImage}
                alt={alt}
                mode={imageAccess}
                variant="card"
              />
              <div className="card-content">
                <div className="card-meta">
                  <span className={`tag tag-${report.type.toLowerCase()}`}>{reportTypeLabel(report.type)}</span>
                  <span className={`status status-${report.status.toLowerCase()}`}>{reportStatusLabel(report.status)}</span>
                  {ownerImagePrivacyLabel && (
                    <span className="photo-visibility-tag">{ownerImagePrivacyLabel}</span>
                  )}
                </div>
                <h3>{speciesLabel(report.species)} {report.sex === 'UNKNOWN' ? '' : `· ${sexLabel(report.sex)}`}</h3>
                {report.breed && <p className="muted">Raza indicada: {report.breed}</p>}
                <p>{report.description}</p>
                <div className="card-bottom">
                  <span>⌖ {report.locality || 'Ubicación no especificada'}{distances?.[report.id] ? ` · ${distances[report.id]}` : ''}</span>
                  <span>{formatReportDate(report.createdAt)}</span>
                </div>
              </div>
            </button>
            {onEdit && onClose && report.status === 'PUBLISHED' && (
              <div className="card-actions">
                <button className="text-button" onClick={() => onEdit(report)}>Editar</button>
                <button className="text-button" onClick={() => onClose(report)}>Cerrar</button>
              </div>
            )}
          </article>
        )
      })}
    </div>
  )
}
