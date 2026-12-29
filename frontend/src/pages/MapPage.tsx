import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import {
  ApiError,
  getMapDensity,
  getMapReports,
  isRouteUnavailable,
  reportTypeLabel,
  speciesLabel,
  type MapBounds,
  type MapDensity,
  type MapGroup,
  type MapPin,
  type MapReports,
} from '../api'
import ExploreMap from '../components/map/ExploreMap'
import { formatReportDate } from '../format'
import {
  countLabel,
  DENSITY_STEPS,
  hasInvalidPeriod,
  parseMapCriteria,
  parseMapPosition,
  toMapQuery,
  withCriteria,
  withPosition,
  type MapCriteria,
  type MapPosition,
  type MapView,
  type MapViewport,
} from '../map/mapCriteria'
import { REPORT_TYPES, SPECIES } from '../search/searchCriteria'

const REFRESH_MILLISECONDS = 15_000
const LISTED_REPORTS = 20

interface MapData {
  reports: MapReports
  density: MapDensity
}

type Problem = { kind: 'unavailable' } | { kind: 'error'; message: string }

const VIEWS: readonly { value: MapView; label: string }[] = [
  { value: 'markers', label: 'Reportes' },
  { value: 'heat', label: 'Mapa de calor' },
]

function toggle<T>(values: T[], value: T): T[] {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value]
}

function placeKey(place: MapGroup): string {
  return `${place.latitude},${place.longitude}`
}

export default function MapPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const criteria = useMemo(() => parseMapCriteria(searchParams), [searchParams])
  const [initialPosition] = useState(() => parseMapPosition(searchParams))
  const [viewport, setViewport] = useState<MapViewport | null>(null)
  const [data, setData] = useState<MapData | null>(null)
  const [answeredQuery, setAnsweredQuery] = useState('')
  const [problem, setProblem] = useState<Problem | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [focus, setFocus] = useState<{ bounds: MapBounds } | null>(null)
  const [openPlace, setOpenPlace] = useState<string | null>(null)
  const navigate = useNavigate()
  const location = useLocation()

  const invalidPeriod = hasInvalidPeriod(criteria)
  const query = viewport && !invalidPeriod ? toMapQuery(criteria, viewport).toString() : null
  const unavailable = problem?.kind === 'unavailable'

  useEffect(() => {
    if (query === null) return undefined
    const controller = new AbortController()
    const { signal } = controller
    Promise.all([getMapReports(new URLSearchParams(query), signal), getMapDensity(new URLSearchParams(query), signal)])
      .then(([reports, density]) => {
        if (signal.aborted) return
        const next = { reports, density }
        // An unchanged answer keeps the same object, so the map is not drawn again every time.
        setData((current) => JSON.stringify(current) === JSON.stringify(next) ? current : next)
        setAnsweredQuery(query)
        setProblem(null)
      })
      .catch((cause: unknown) => {
        if (signal.aborted) return
        controller.abort()
        setAnsweredQuery(query)
        setProblem(isRouteUnavailable(cause)
          ? { kind: 'unavailable' }
          : { kind: 'error', message: cause instanceof ApiError ? cause.message : 'No pudimos actualizar el mapa.' })
      })
    return () => controller.abort()
  }, [query, refresh])

  // Updates while the page is visible, and at once when coming back to it.
  useEffect(() => {
    if (unavailable) return undefined
    const update = () => {
      if (document.visibilityState === 'visible') setRefresh((value) => value + 1)
    }
    const timer = window.setInterval(update, REFRESH_MILLISECONDS)
    document.addEventListener('visibilitychange', update)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', update)
    }
  }, [unavailable])

  const apply = (change: Partial<MapCriteria>) => {
    setOpenPlace(null)
    setSearchParams((current) => withCriteria(current, { ...parseMapCriteria(current), ...change }), { replace: true })
  }

  const handleMove = useCallback((next: MapViewport, position: MapPosition) => {
    setViewport(next)
    setSearchParams((current) => withPosition(current, position), { replace: true })
  }, [setSearchParams])

  const origin = `${location.pathname}${location.search}`
  const openReport = useCallback((id: string) => {
    navigate(`/reports/${encodeURIComponent(id)}`, { state: { from: origin } })
  }, [navigate, origin])

  const groups = data?.reports.groups
  // Looked up again after every update, so a closed report also leaves the open list.
  const place = groups?.find((group) => !group.bounds && placeKey(group) === openPlace)
  const pins = useMemo(() => (groups ?? []).flatMap((group) => group.reports), [groups])
  const listed = place ? place.reports : pins.slice(0, LISTED_REPORTS)
  const total = place ? place.count : data?.reports.total ?? 0
  const loading = query !== null && query !== answeredQuery
  const filtered = criteria.types.length + criteria.species.length > 0 || criteria.publishedFrom || criteria.publishedTo

  return (
    <section className="content-section page-section map-page">
      <div className="section-heading">
        <div>
          <p className="eyebrow">EXPLORA TU ZONA</p>
          <h1 className="page-title">Mapa</h1>
        </div>
        <div className="map-views" role="group" aria-label="Tipo de vista">
          {VIEWS.map(({ value, label }) => (
            <button
              key={value}
              className={`button button-small ${criteria.view === value ? 'button-primary' : 'button-light'}`}
              type="button"
              aria-pressed={criteria.view === value}
              onClick={() => apply({ view: value })}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      <div className="search-filters map-filters">
        <fieldset className="search-choice-group">
          <legend>Tipo de reporte</legend>
          <div className="search-choices">
            {REPORT_TYPES.map((type) => (
              <label key={type} className="search-choice">
                <input type="checkbox" checked={criteria.types.includes(type)} onChange={() => apply({ types: toggle(criteria.types, type) })} />
                {reportTypeLabel(type)}
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset className="search-choice-group">
          <legend>Especie</legend>
          <div className="search-choices">
            {SPECIES.map((species) => (
              <label key={species} className="search-choice">
                <input type="checkbox" checked={criteria.species.includes(species)} onChange={() => apply({ species: toggle(criteria.species, species) })} />
                {speciesLabel(species)}
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset className="search-choice-group">
          <legend>Reportes activos publicados entre</legend>
          <div className="map-period">
            <label className="field">
              Desde
              <input type="date" value={criteria.publishedFrom} onChange={(event) => apply({ publishedFrom: event.target.value })} />
            </label>
            <label className="field">
              Hasta
              <input type="date" value={criteria.publishedTo} onChange={(event) => apply({ publishedTo: event.target.value })} />
            </label>
          </div>
        </fieldset>
        {filtered && (
          <button className="text-button" type="button" onClick={() => apply({ types: [], species: [], publishedFrom: '', publishedTo: '' })}>
            Quitar filtros
          </button>
        )}
      </div>
      <p className="helper-text map-notice">
        El mapa muestra solo reportes activos en ubicaciones aproximadas. La fecha es la de publicación en HuellaMap, no la del
        suceso; los casos cerrados o vencidos no aparecen aunque se publicaran en ese periodo.
      </p>

      {invalidPeriod && <p className="message message-warning" role="alert">La fecha inicial no puede ser posterior a la final.</p>}
      {problem && (
        <div className="message message-warning" role="alert">
          {problem.kind === 'unavailable'
            ? 'El mapa de reportes no está disponible en este momento. '
            : `${problem.message}${data ? ' Mostramos los últimos datos recibidos. ' : ' '}`}
          <button className="text-button" type="button" onClick={() => setRefresh((value) => value + 1)}>Reintentar</button>
          {problem.kind === 'unavailable' && <> <Link to="/reports">Ver la lista de reportes</Link></>}
        </div>
      )}

      <div className="map-layout">
        <div className="map-main">
          <ExploreMap
            initialPosition={initialPosition}
            view={criteria.view}
            groups={groups}
            cells={data?.density.cells}
            focus={focus}
            onMove={handleMove}
            onOpenReport={openReport}
            onOpenPlace={(group) => setOpenPlace(placeKey(group))}
          />
          {criteria.view === 'heat' && (
            <div className="map-legend">
              <span>Reportes activos por zona</span>
              <ul>
                {DENSITY_STEPS.map((step) => (
                  <li key={step.from}><i style={{ background: step.color }} aria-hidden="true" />{step.label}</li>
                ))}
              </ul>
            </div>
          )}
          <p className="helper-text" role="status">
            {loading ? 'Actualizando el mapa…' : data ? `${countLabel(data.reports.total)} en la zona visible.` : ''}
            {!loading && criteria.view === 'heat' && data?.density.withheld
              && ` Por privacidad, las zonas con menos de ${data.density.minimumReports} reportes no se colorean.`}
          </p>
        </div>

        <aside className="map-side">
          <section aria-labelledby="map-areas-title">
            <h2 id="map-areas-title">Zonas con más reportes</h2>
            {data && data.density.topAreas.length > 0 ? (
              <ol className="map-areas">
                {data.density.topAreas.map((area) => (
                  <li key={`${area.bounds.west},${area.bounds.south}`}>
                    <button className="text-button" type="button" onClick={() => setFocus({ bounds: area.bounds })}>
                      {area.locality ?? 'Zona sin nombre'}
                    </button>
                    <span>{area.count.toLocaleString('es-EC')}</span>
                  </li>
                ))}
              </ol>
            ) : data && (
              <p className="helper-text">Ninguna zona visible reúne al menos {data.density.minimumReports} reportes activos.</p>
            )}
          </section>

          <section aria-labelledby="map-reports-title">
            <h2 id="map-reports-title">{place ? 'Reportes en este lugar' : 'Reportes en la zona'}</h2>
            {place && <button className="text-button" type="button" onClick={() => setOpenPlace(null)}>Ver toda la zona</button>}
            <ReportLinks pins={listed} from={origin} />
            {data && total > listed.length && (
              <p className="helper-text">
                {listed.length > 0 ? `Se muestran ${listed.length} de ${total.toLocaleString('es-EC')}. ` : ''}
                {place ? 'Usa los filtros para ver los demás.' : 'Acerca el mapa para ver los demás.'}
              </p>
            )}
            {data && total === 0 && <p className="helper-text">No hay reportes activos en esta zona con esos filtros.</p>}
          </section>
        </aside>
      </div>
    </section>
  )
}

function ReportLinks({ pins, from }: { pins: MapPin[]; from: string }) {
  if (pins.length === 0) return null
  return (
    <ul className="map-reports">
      {pins.map((pin) => (
        <li key={pin.id}>
          <Link to={`/reports/${encodeURIComponent(pin.id)}`} state={{ from }}>
            {reportTypeLabel(pin.type)}: {speciesLabel(pin.species)}{pin.locality ? ` en ${pin.locality}` : ''}
          </Link>
          <span>Publicado el {formatReportDate(pin.publishedAt)}</span>
        </li>
      ))}
    </ul>
  )
}
