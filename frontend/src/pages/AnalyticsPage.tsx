import { useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { ApiError, getAnalyticsDashboard, isRouteUnavailable, type AnalyticsDashboard } from '../api'
import { signIn } from '../auth'
import { ANALYTICS_SCOPE, canViewAnalytics, hasAnalyticsAudience, scopesWith } from '../auth/accessClaims'
import { useAuth } from '../auth/useAuth'
import {
  parseAnalyticsParams,
  rangeError,
  toAnalyticsParams,
  toDashboardQuery,
  type AnalyticsCriteria,
} from '../analytics/analyticsCriteria'
import { formatCount, formatLongDate } from '../analytics/analyticsFormat'
import AnalyticsFilters from '../components/analytics/AnalyticsFilters'
import DataStatusPanel from '../components/analytics/DataStatusPanel'
import DistributionChart from '../components/analytics/DistributionChart'
import SummaryPanel from '../components/analytics/SummaryPanel'
import TrendChart from '../components/analytics/TrendChart'
import { reportTypeLabel, speciesLabel, type ReportType, type Species } from '../api'

type Failure =
  | { kind: 'invalid' }
  | { kind: 'forbidden' }
  | { kind: 'session' }
  | { kind: 'audience' }
  | { kind: 'not-deployed' }
  | { kind: 'unavailable'; message: string }

type Outcome = { status: 'ready'; dashboard: AnalyticsDashboard } | { status: 'error'; failure: Failure }

function classify(cause: unknown, token: string | undefined): Failure {
  if (isRouteUnavailable(cause)) return { kind: 'not-deployed' }
  if (cause instanceof ApiError) {
    if (cause.status === 400) return { kind: 'invalid' }
    if (cause.status === 403) return { kind: 'forbidden' }
    // A gateway may reject a token without the analytics audience before CORS headers are added,
    // which the browser reports as a network error.
    if ((cause.status === 401 || cause.status === 0) && !hasAnalyticsAudience(token)) return { kind: 'audience' }
    if (cause.status === 401) return { kind: 'session' }
    return { kind: 'unavailable', message: cause.message }
  }
  if (cause instanceof Error && /sesión/.test(cause.message)) return { kind: 'session' }
  return { kind: 'unavailable', message: 'No pudimos cargar las estadísticas. Inténtalo nuevamente.' }
}

function AccessDenied() {
  return (
    <section className="content-section page-section analytics-page">
      <h1 className="page-title">Estadísticas</h1>
      <div className="message message-warning" role="alert">
        <p>No tienes acceso a las estadísticas de reportes.</p>
        <p>Tu cuenta no tiene el permiso necesario. Si crees que es un error, contacta con HuellaMap.</p>
      </div>
      <Link className="button button-light" to="/reports">Ver reportes</Link>
    </section>
  )
}

function appliedFilterText(dashboard: AnalyticsDashboard): string {
  const { filters } = dashboard
  const parts = [`Del ${formatLongDate(filters.from)} al ${formatLongDate(filters.to)}`]
  if (filters.timeZone) parts[0] += ` (${filters.timeZone})`
  if (filters.type) parts.push(reportTypeLabel(filters.type as ReportType))
  if (filters.species) parts.push(speciesLabel(filters.species as Species))
  if (filters.locality) parts.push(filters.locality)
  return parts.join(' · ')
}

export default function AnalyticsPage() {
  const { user } = useAuth()
  const token = user?.access_token
  const allowed = canViewAnalytics(token)
  const [searchParams, setSearchParams] = useSearchParams()
  const location = useLocation()
  const criteria = useMemo(() => parseAnalyticsParams(searchParams), [searchParams])
  const invalidRange = rangeError(criteria)
  const query = useMemo(() => toDashboardQuery(criteria).toString(), [criteria])
  const [reloadKey, setReloadKey] = useState(0)
  const [result, setResult] = useState<{ key: string; outcome: Outcome } | null>(null)
  const requestKey = `${query}#${reloadKey}`
  const outcome = result?.key === requestKey ? result.outcome : null

  useEffect(() => {
    if (!allowed || invalidRange) return undefined
    const controller = new AbortController()
    getAnalyticsDashboard(new URLSearchParams(query), controller.signal)
      .then((dashboard) => setResult({ key: requestKey, outcome: { status: 'ready', dashboard } }))
      .catch((cause: unknown) => {
        if (cause instanceof Error && cause.name === 'AbortError') return
        setResult({ key: requestKey, outcome: { status: 'error', failure: classify(cause, token) } })
      })
    return () => controller.abort()
    // The token is read for error classification only; a renewed token must not refetch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [allowed, invalidRange, query, requestKey])

  if (!allowed) return <AccessDenied />
  if (outcome?.status === 'error' && outcome.failure.kind === 'forbidden') return <AccessDenied />

  const apply = (next: AnalyticsCriteria) => setSearchParams(toAnalyticsParams(next))
  const returnTo = `${location.pathname}${location.search}`
  const dashboard = outcome?.status === 'ready' ? outcome.dashboard : null
  const failure = outcome?.status === 'error' ? outcome.failure : null

  return (
    <section className="content-section page-section analytics-page">
      <div className="section-heading">
        <div>
          <p className="eyebrow">INDICADORES DESCRIPTIVOS</p>
          <h1 className="page-title">Estadísticas de reportes</h1>
        </div>
      </div>

      <AnalyticsFilters key={searchParams.toString()} criteria={criteria} onApply={apply} />

      {invalidRange ? (
        <p className="message message-error" role="alert">{invalidRange}</p>
      ) : failure ? (
        <div className="analytics-error">
          {failure.kind === 'invalid' && (
            <p className="message message-error" role="alert">Los filtros no son válidos. Revisa el rango de meses y la localidad.</p>
          )}
          {failure.kind === 'not-deployed' && (
            <p className="message message-info" role="status">Las estadísticas todavía no están disponibles en este entorno.</p>
          )}
          {failure.kind === 'audience' && (
            <>
              <p className="message message-info" role="status">
                Para ver las estadísticas necesitamos confirmar tu acceso con HuellaMap una vez más.
              </p>
              <button className="button button-primary" type="button" onClick={() => void signIn(returnTo, undefined, scopesWith(token, ANALYTICS_SCOPE))}>
                Confirmar acceso
              </button>
            </>
          )}
          {failure.kind === 'session' && (
            <>
              <p className="message message-error" role="alert">Tu sesión expiró. Inicia sesión nuevamente para continuar.</p>
              <button className="button button-primary" type="button" onClick={() => void signIn(returnTo, undefined, scopesWith(token, ANALYTICS_SCOPE))}>
                Iniciar sesión
              </button>
            </>
          )}
          {failure.kind === 'unavailable' && (
            <>
              <p className="message message-error" role="alert">{failure.message}</p>
              <button className="button button-light" type="button" onClick={() => setReloadKey((key) => key + 1)}>Reintentar</button>
            </>
          )}
        </div>
      ) : !dashboard ? (
        <p className="empty-state" role="status"><span className="spinner" aria-hidden="true" /> Cargando estadísticas…</p>
      ) : (
        <div className="analytics-content">
          <p className="analytics-range" role="status">
            <strong>Periodo analizado:</strong> {appliedFilterText(dashboard)}
          </p>
          <DataStatusPanel dashboard={dashboard} />
          {dashboard.privacy.suppressed || !dashboard.data ? (
            <div className="message message-info privacy-suppressed" role="status">
              <p><strong>No mostramos cifras para esta selección.</strong></p>
              <p>
                Para proteger la privacidad, no publicamos resultados cuando la selección, alguno de sus meses o su
                diferencia con una consulta más amplia incluye menos de {dashboard.privacy.minimumGroupSize} reportes.
                Prueba con un rango más amplio o menos filtros.
              </p>
            </div>
          ) : (
            <>
              {(dashboard.privacy.withheldValues ?? 0) > 0 && (
                <p className="message message-info" role="status">
                  {formatCount(dashboard.privacy.withheldValues)} {dashboard.privacy.withheldValues === 1 ? 'cifra aparece' : 'cifras aparecen'} como «Reservado»:
                  {' '}describen menos de {dashboard.privacy.minimumGroupSize} reportes o permitirían deducir otra cifra reservada. No son ceros.
                </p>
              )}
              <SummaryPanel summary={dashboard.data.summary} />
              <section aria-labelledby="analytics-trend-title">
                <h2 id="analytics-trend-title" className="analytics-section-title">Tendencia</h2>
                <TrendChart trend={dashboard.data.trend} />
              </section>
              <section aria-labelledby="analytics-distributions-title">
                <h2 id="analytics-distributions-title" className="analytics-section-title">Distribuciones</h2>
                <div className="distribution-grid">
                  {dashboard.data.distributions.map((distribution) => (
                    <DistributionChart key={distribution.dimension} distribution={distribution} />
                  ))}
                </div>
              </section>
            </>
          )}
          <p className="analytics-notice">{dashboard.notice}</p>
        </div>
      )}
    </section>
  )
}
