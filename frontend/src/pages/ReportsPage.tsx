import { useCallback, useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { ApiError, searchReports, type PublicReport, type SearchPage, type SearchReportItem } from '../api'
import { geolocationErrorMessage, getCurrentCoordinates } from '../adapters/geolocation'
import SearchFilters from '../components/search/SearchFilters'
import SearchResultsMap from '../components/search/SearchResultsMap'
import ReportFeed from '../components/reports/ReportFeed'
import ReportList from '../components/reports/ReportList'
import {
  availableSorts,
  EMPTY_CRITERIA,
  effectiveSort,
  formatDistance,
  formatRadius,
  hasActiveFilters,
  parseSearchParams,
  RADIUS_OPTIONS_METERS,
  sortLabel,
  toApiQuery,
  toSearchParams,
  type SearchCenter,
  type SearchCriteria,
  type SearchSort,
} from '../search/searchCriteria'

type Outcome =
  | { status: 'ready'; page: SearchPage }
  | { status: 'error'; message: string; retryable: boolean }
  // The Search route is not deployed behind this origin (it falls through to another service).
  | { status: 'unavailable' }

type LoadState = { status: 'loading' } | Outcome

function errorState(cause: unknown): Outcome {
  if (cause instanceof ApiError && cause.status === 404) return { status: 'unavailable' }
  if (cause instanceof ApiError && cause.status === 400) {
    return {
      status: 'error',
      message: 'Algunos filtros no son válidos. Revisa la búsqueda e inténtalo nuevamente.',
      retryable: false,
    }
  }
  if (cause instanceof ApiError) return { status: 'error', message: cause.message, retryable: true }
  return {
    status: 'error',
    message: 'No pudimos completar la búsqueda. Revisa tu conexión e inténtalo nuevamente.',
    retryable: true,
  }
}

function toListReport(item: SearchReportItem): PublicReport {
  return { ...item, breed: item.breed ?? undefined, status: 'PUBLISHED' }
}

export default function ReportsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const criteria = useMemo(() => parseSearchParams(searchParams), [searchParams])
  const [result, setResult] = useState<{ key: string; outcome: Outcome } | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [locating, setLocating] = useState(false)
  const [locationError, setLocationError] = useState('')
  const navigate = useNavigate()
  const location = useLocation()
  const apiQuery = useMemo(() => toApiQuery(criteria).toString(), [criteria])
  const requestKey = `${apiQuery}#${reloadKey}`
  // A result only belongs to the request that produced it; any other request is still loading.
  const state: LoadState = result && result.key === requestKey ? result.outcome : { status: 'loading' }

  useEffect(() => {
    const controller = new AbortController()
    searchReports(new URLSearchParams(apiQuery), controller.signal)
      .then((page) => setResult({ key: requestKey, outcome: { status: 'ready', page } }))
      .catch((cause: unknown) => {
        if (cause instanceof Error && cause.name === 'AbortError') return
        setResult({ key: requestKey, outcome: errorState(cause) })
      })
    return () => controller.abort()
  }, [apiQuery, requestKey])

  const apply = useCallback((next: SearchCriteria) => {
    setSearchParams(toSearchParams(next))
  }, [setSearchParams])

  const setCenter = useCallback((center: SearchCenter | null) => {
    setLocationError('')
    const sort: SearchSort | null = center ? criteria.sort : (criteria.sort === 'DISTANCE' ? null : criteria.sort)
    apply({ ...criteria, center, sort, page: 0 })
  }, [apply, criteria])

  const locateMe = async () => {
    setLocating(true)
    setLocationError('')
    try {
      const coordinates = await getCurrentCoordinates({ highAccuracy: false })
      setCenter({ latitude: coordinates.latitude, longitude: coordinates.longitude })
    } catch (cause) {
      const reason = geolocationErrorMessage(cause).split('.')[0]
      setLocationError(`${reason}. Puedes elegir el centro haciendo clic en el mapa.`)
    } finally {
      setLocating(false)
    }
  }

  const openReport = useCallback((id: string) => {
    navigate(`/reports/${encodeURIComponent(id)}`, { state: { from: `${location.pathname}${location.search}` } })
  }, [location.pathname, location.search, navigate])

  const page = state.status === 'ready' ? state.page : null
  const items = useMemo(() => (page?.items ?? []).filter((item) => item.status === 'PUBLISHED'), [page])
  const listReports = useMemo(() => items.map(toListReport), [items])
  const distances = useMemo(() => Object.fromEntries(items
    .filter((item) => typeof item.distanceMeters === 'number')
    .map((item) => [item.id, formatDistance(item.distanceMeters as number)])), [items])
  const totalPages = page ? Math.max(page.totalPages, 0) : 0
  const sort = effectiveSort(criteria)

  if (state.status === 'unavailable') {
    // Degraded mode for environments without Search: keep the plain Reports listing working.
    return (
      <>
        <div className="content-section search-unavailable">
          <p className="message message-info" role="status">
            La búsqueda y los filtros no están disponibles en este momento. Te mostramos los reportes más recientes.
          </p>
          {(hasActiveFilters(criteria) || criteria.sort !== null || criteria.page > 0) && (
            <div className="search-unavailable-ignored">
              <p className="message message-warning">
                No se aplicaron tu búsqueda, filtros, ubicación, orden ni página: la lista muestra todos los reportes
                publicados, del más reciente al más antiguo.
              </p>
              <button className="button button-light" type="button" onClick={() => apply(EMPTY_CRITERIA)}>
                Quitar criterios no aplicados
              </button>
            </div>
          )}
        </div>
        <ReportFeed />
      </>
    )
  }

  return (
    <section className="content-section page-section search-page">
      <div className="section-heading">
        <div>
          <p className="eyebrow">REPORTES DE LA COMUNIDAD</p>
          <h1 className="page-title">Reportes</h1>
        </div>
      </div>

      <SearchFilters key={searchParams.toString()} criteria={criteria} onApply={apply} />

      <div className="search-location" aria-label="Búsqueda por cercanía" role="group">
        <div className="search-location-row">
          <button className="button button-light location-locate-button" type="button" disabled={locating} onClick={() => void locateMe()}>
            {locating ? 'Buscando tu ubicación…' : 'Usar mi ubicación'}
          </button>
          <label className="field search-radius-field">
            Radio
            <select
              name="radius"
              value={criteria.radiusMeters}
              disabled={!criteria.center}
              onChange={(event) => apply({ ...criteria, radiusMeters: Number(event.target.value), page: 0 })}
            >
              {(RADIUS_OPTIONS_METERS.includes(criteria.radiusMeters) ? RADIUS_OPTIONS_METERS : [...RADIUS_OPTIONS_METERS, criteria.radiusMeters].sort((a, b) => a - b))
                .map((radius) => <option key={radius} value={radius}>{formatRadius(radius)}</option>)}
            </select>
          </label>
          {criteria.center && (
            <button className="text-button" type="button" onClick={() => setCenter(null)}>Quitar ubicación</button>
          )}
          <label className="field search-sort-field">
            Ordenar por
            <select
              name="sort"
              value={sort}
              onChange={(event) => apply({ ...criteria, sort: event.target.value as SearchSort, page: 0 })}
            >
              {availableSorts(criteria).map((option) => <option key={option} value={option}>{sortLabel(option)}</option>)}
            </select>
          </label>
        </div>
        <p className="helper-text">
          {criteria.center
            ? `Mostrando reportes a menos de ${formatRadius(criteria.radiusMeters)} del centro elegido.`
            : 'Usa tu ubicación o haz clic en el mapa para buscar reportes cercanos.'}
        </p>
        {locationError && <p className="message message-warning" role="alert">{locationError}</p>}
      </div>

      <div className="search-results-layout">
        <SearchResultsMap
          items={items}
          center={criteria.center}
          radiusMeters={criteria.radiusMeters}
          onOpenReport={openReport}
          onSelectCenter={(center) => setCenter(center)}
        />

        <div className="search-results">
          {state.status === 'error' ? (
            <div className="report-feed-error">
              <p className="message message-error" role="alert">{state.message}</p>
              {state.retryable && (
                <button className="button button-light" type="button" onClick={() => setReloadKey((key) => key + 1)}>Reintentar</button>
              )}
            </div>
          ) : state.status === 'loading' ? (
            <ReportList reports={[]} loading onSelect={() => undefined} />
          ) : items.length === 0 && (page?.totalElements ?? 0) > 0 ? (
            <div className="search-empty">
              <p className="empty-state">Esta página no tiene resultados.</p>
              <button className="button button-light" type="button" onClick={() => apply({ ...criteria, page: 0 })}>Ir a la primera página</button>
            </div>
          ) : items.length === 0 ? (
            <div className="search-empty">
              <p className="empty-state">
                {hasActiveFilters(criteria)
                  ? 'No encontramos reportes con estos criterios. Prueba con menos filtros o un radio mayor.'
                  : 'Todavía no hay reportes para mostrar.'}
              </p>
              {hasActiveFilters(criteria) && (
                <button className="button button-light" type="button" onClick={() => apply(EMPTY_CRITERIA)}>Ver todos los reportes</button>
              )}
            </div>
          ) : (
            <>
              <p className="search-summary" role="status">
                {page?.totalElements === 1 ? '1 reporte encontrado' : `${page?.totalElements ?? items.length} reportes encontrados`}
              </p>
              <ReportList reports={listReports} loading={false} distances={distances} onSelect={(report) => openReport(report.id)} />
            </>
          )}

          {state.status === 'ready' && totalPages > 1 && (
            <nav className="search-pagination" aria-label="Paginación de resultados">
              <button
                className="button button-light"
                type="button"
                disabled={criteria.page === 0}
                onClick={() => apply({ ...criteria, page: criteria.page - 1 })}
              >
                Anterior
              </button>
              <span aria-current="page">Página {criteria.page + 1} de {totalPages}</span>
              <button
                className="button button-light"
                type="button"
                disabled={criteria.page + 1 >= totalPages}
                onClick={() => apply({ ...criteria, page: criteria.page + 1 })}
              >
                Siguiente
              </button>
            </nav>
          )}
        </div>
      </div>
    </section>
  )
}
