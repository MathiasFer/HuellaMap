import {
  getPublicDisplayImages,
  isPrivateReportImage,
  reportTypeLabel,
  speciesLabel,
  type Report,
} from '../../api'
import ReportPhoto from './ReportPhoto'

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

export default function ReportList({
  reports,
  loading,
  imageAccess = 'public',
  onSelect,
  onEdit,
  onClose,
}: {
  reports: Report[]
  loading: boolean
  imageAccess?: 'public' | 'owner'
  onSelect: (report: Report) => void
  onEdit?: (report: Report) => void
  onClose?: (report: Report) => void
}) {
  if (loading) return <p className="empty-state">Cargando reportes…</p>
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
                  <span className={`status status-${report.status.toLowerCase()}`}>{statusLabel(report.status)}</span>
                  {ownerImagePrivacyLabel && (
                    <span className="photo-visibility-tag">{ownerImagePrivacyLabel}</span>
                  )}
                </div>
                <h3>{speciesLabel(report.species)} {report.sex === 'UNKNOWN' ? '' : `· ${sexLabel(report.sex)}`}</h3>
                <p>{report.description}</p>
                <div className="card-bottom">
                  <span>⌖ {report.locality || 'Ubicación no especificada'}</span>
                  <span>{friendlyDate(report.createdAt)}</span>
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
