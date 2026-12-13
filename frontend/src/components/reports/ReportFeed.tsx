import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { listReports, REPORTS_PAGE_SIZE, type Report } from '../../api'
import ReportList from './ReportList'

export default function ReportFeed({ compact = false }: { compact?: boolean }) {
  const [reports, setReports] = useState<Report[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [reloadKey, setReloadKey] = useState(0)
  const [page, setPage] = useState(0)
  const [hasMore, setHasMore] = useState(false)
  const navigate = useNavigate()
  const location = useLocation()

  useEffect(() => {
    let active = true
    void listReports(page)
      .then((items) => {
        if (active) {
          setReports((current) => page === 0 ? items : [...current, ...items])
          setHasMore(!compact && items.length === REPORTS_PAGE_SIZE)
        }
      })
      .catch(() => {
        if (active) setError('No se pudieron cargar los reportes. Inténtalo nuevamente.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [compact, page, reloadKey])

  const visibleReports = compact ? reports.slice(0, 3) : reports
  const retry = () => {
    setLoading(true)
    setError('')
    setReloadKey((key) => key + 1)
  }

  return (
    <section className={compact ? 'content-section landing-reports' : 'content-section page-section'}>
      <div className="section-heading">
        <div>
          <p className="eyebrow">{compact ? 'COMUNIDAD HUELLAMAP' : 'REPORTES DE LA COMUNIDAD'}</p>
          {compact
            ? <h2>Reportes recientes</h2>
            : <h1 className="page-title">Reportes</h1>}
        </div>
      </div>
      {error && reports.length === 0 ? (
        <div className="report-feed-error">
          <p className="message message-error" role="alert">{error}</p>
          <button className="button button-light" onClick={retry}>Reintentar</button>
        </div>
      ) : (
        <>
          <ReportList
            reports={visibleReports}
            loading={loading && reports.length === 0}
            onSelect={(report) => navigate(`/reports/${encodeURIComponent(report.id)}`, { state: { from: location.pathname } })}
          />
          {error && (
            <div className="report-feed-error">
              <p className="message message-error" role="alert">{error}</p>
              <button className="button button-light" onClick={retry}>Reintentar</button>
            </div>
          )}
          {loading && reports.length > 0 && (
            <p className="empty-state" role="status"><span className="spinner" aria-hidden="true" />Cargando más reportes…</p>
          )}
          {!compact && hasMore && !error && (
            <button
              className="button button-light landing-all-reports"
              disabled={loading}
              onClick={() => {
                setLoading(true)
                setPage((current) => current + 1)
              }}
            >
              Cargar más reportes
            </button>
          )}
        </>
      )}
      {compact && (
        <Link className="button button-light landing-all-reports" to="/reports">
          Ver todos los reportes
        </Link>
      )}
    </section>
  )
}
