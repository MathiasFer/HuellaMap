import { useEffect, useId, useState } from 'react'
import type { AnalyticsTrend, AnalyticsTrendPoint } from '../../api'
import { formatCount, formatPeriod, isWithheld, periodTitle, WITHHELD_LABEL } from '../../analytics/analyticsFormat'

const DEFAULT_WIDTH = 640
const HEIGHT = 240
const MARGIN = { top: 14, right: 16, bottom: 30, left: 44 }

type SeriesKey = 'created' | 'declaredResolutions'

const SERIES: { key: SeriesKey; label: string; className: string }[] = [
  { key: 'created', label: 'Reportes creados', className: 'trend-created' },
  { key: 'declaredResolutions', label: 'Resoluciones declaradas', className: 'trend-resolved' },
]

function niceMax(value: number): number {
  if (value <= 4) return 4
  const magnitude = 10 ** Math.floor(Math.log10(value))
  const step = [1, 2, 2.5, 5, 10].map((factor) => factor * magnitude).find((candidate) => candidate * 4 >= value)!
  return step * 4
}

/** Splits a series into runs of published values; a withheld value breaks the line. */
function segments(points: AnalyticsTrendPoint[], key: SeriesKey): number[][] {
  const runs: number[][] = []
  let current: number[] = []
  points.forEach((point, index) => {
    if (isWithheld(point[key])) {
      if (current.length) runs.push(current)
      current = []
    } else {
      current.push(index)
    }
  })
  if (current.length) runs.push(current)
  return runs
}

/** Width of the plot container in CSS pixels, so text and marks keep their real size. */
function useContainerWidth(): [(element: HTMLDivElement | null) => void, number] {
  const [element, setElement] = useState<HTMLDivElement | null>(null)
  const [width, setWidth] = useState(DEFAULT_WIDTH)
  useEffect(() => {
    if (!element || typeof ResizeObserver === 'undefined') return undefined
    const observer = new ResizeObserver(([entry]) => {
      const next = Math.round(entry?.contentRect.width ?? 0)
      if (next > 0) setWidth(next)
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [element])
  return [setElement, width]
}

/**
 * Reports created and declared resolutions per period, on one shared count axis. Withheld values
 * are gaps, never zero, and are listed as reserved in the table view.
 */
export default function TrendChart({ trend }: { trend: AnalyticsTrend }) {
  const [active, setActive] = useState<number | null>(null)
  const titleId = useId()
  const [plotRef, width] = useContainerWidth()
  const points = trend.points
  if (points.length === 0) {
    return <p className="empty-state">No hay periodos para mostrar en este rango.</p>
  }

  const published = points.flatMap((point) => [point.created, point.declaredResolutions]).filter((value): value is number => !isWithheld(value))
  const yMax = niceMax(Math.max(0, ...published))
  const plotWidth = width - MARGIN.left - MARGIN.right
  const plotHeight = HEIGHT - MARGIN.top - MARGIN.bottom
  const step = points.length > 1 ? plotWidth / (points.length - 1) : 0
  const x = (index: number) => MARGIN.left + (points.length > 1 ? index * step : plotWidth / 2)
  const y = (value: number) => MARGIN.top + plotHeight - (value / yMax) * plotHeight
  const ticks = [0, 1, 2, 3, 4].map((index) => (yMax / 4) * index)
  const labelEvery = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(plotWidth / 70))))
  const band = points.length > 1 ? step : plotWidth
  const activePoint = active === null ? null : points[active]
  const anyWithheld = points.some((point) => isWithheld(point.created) || isWithheld(point.declaredResolutions))

  return (
    <figure className="analytics-chart trend-chart" aria-labelledby={titleId}>
      <figcaption id={titleId} className="analytics-chart-title">Reportes creados y resoluciones declaradas por periodo</figcaption>
      <ul className="chart-legend" aria-label="Series">
        {SERIES.map((series) => (
          <li key={series.key}><span className={`legend-swatch ${series.className}`} aria-hidden="true" />{series.label}</li>
        ))}
      </ul>
      <div className="trend-plot" ref={plotRef}>
        <svg width={width} height={HEIGHT} viewBox={`0 0 ${width} ${HEIGHT}`} role="img" aria-label="Gráfico de tendencia; los valores exactos están en la tabla." onMouseLeave={() => setActive(null)}>
          {ticks.map((tick) => (
            <g key={tick} className="chart-grid">
              <line x1={MARGIN.left} x2={width - MARGIN.right} y1={y(tick)} y2={y(tick)} />
              <text x={MARGIN.left - 8} y={y(tick)} dy="0.32em" textAnchor="end">{formatCount(tick)}</text>
            </g>
          ))}
          {points.map((point, index) => index % labelEvery === 0 && (
            <text
              key={point.periodStart}
              className="chart-axis-label"
              x={x(index)}
              y={HEIGHT - 8}
              textAnchor={points.length > 1 && index === 0 ? 'start' : points.length > 1 && index === points.length - 1 ? 'end' : 'middle'}
            >
              {formatPeriod(point.periodStart, trend.granularity)}
            </text>
          ))}
          {active !== null && (
            <line className="chart-crosshair" x1={x(active)} x2={x(active)} y1={MARGIN.top} y2={MARGIN.top + plotHeight} />
          )}
          {SERIES.map((series) => (
            <g key={series.key} className={series.className}>
              {segments(points, series.key).map((run) => (
                run.length > 1
                  ? <polyline key={run[0]} className="trend-line" points={run.map((index) => `${x(index)},${y(points[index]![series.key] as number)}`).join(' ')} />
                  : null
              ))}
              {points.map((point, index) => {
                const value = point[series.key]
                if (isWithheld(value)) return null
                const r = active === index ? 5 : 4
                return series.key === 'created'
                  ? <circle key={point.periodStart} className="trend-marker" cx={x(index)} cy={y(value)} r={r} />
                  : <rect key={point.periodStart} className="trend-marker" x={x(index) - r} y={y(value) - r} width={r * 2} height={r * 2} rx={1} />
              })}
            </g>
          ))}
          {points.map((point, index) => (
            <rect
              key={point.periodStart}
              className="chart-hit"
              x={x(index) - band / 2}
              y={MARGIN.top}
              width={band}
              height={plotHeight}
              onMouseEnter={() => setActive(index)}
            />
          ))}
        </svg>
        {activePoint && (
          <div
            className="chart-tooltip"
            role="presentation"
            style={{ left: `${Math.min(Math.max(x(active!), 95), width - 95)}px` }}
          >
            <strong>{periodTitle(activePoint.periodStart, trend.granularity)}</strong>
            <span><span className="legend-swatch trend-created" aria-hidden="true" />Creados: {formatCount(activePoint.created)}</span>
            <span><span className="legend-swatch trend-resolved" aria-hidden="true" />Resoluciones: {formatCount(activePoint.declaredResolutions)}</span>
          </div>
        )}
      </div>
      {anyWithheld && (
        <p className="helper-text">Los periodos con cifras reservadas aparecen como cortes en la línea y como «{WITHHELD_LABEL}» en la tabla.</p>
      )}
      {!isWithheld(trend.resolutionsWithoutTime) && (trend.resolutionsWithoutTime ?? 0) > 0 && (
        <p className="helper-text">{formatCount(trend.resolutionsWithoutTime)} resoluciones no tienen una fecha de cierre confiable y no aparecen en la tendencia.</p>
      )}
      <details className="chart-table">
        <summary>Ver tabla de datos</summary>
        <table>
          <thead>
            <tr><th scope="col">Periodo</th><th scope="col">Reportes creados</th><th scope="col">Resoluciones declaradas</th></tr>
          </thead>
          <tbody>
            {points.map((point) => (
              <tr key={point.periodStart}>
                <th scope="row">{periodTitle(point.periodStart, trend.granularity)}</th>
                <td>{formatCount(point.created)}</td>
                <td>{formatCount(point.declaredResolutions)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  )
}
