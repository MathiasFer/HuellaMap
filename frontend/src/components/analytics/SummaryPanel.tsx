import type { AnalyticsSummary } from '../../api'
import {
  closureReasonLabel,
  formatCount,
  formatHours,
  formatRate,
  isWithheld,
  WITHHELD_HELP,
} from '../../analytics/analyticsFormat'

function Tile({ label, value, help, withheld }: { label: string; value: string; help?: string; withheld?: boolean }) {
  return (
    <div className={withheld ? 'stat-tile stat-tile-withheld' : 'stat-tile'}>
      <dt>{label}</dt>
      <dd>
        <span className="stat-value" title={withheld ? WITHHELD_HELP : undefined}>{value}</span>
        {help && <span className="stat-help">{help}</span>}
      </dd>
    </div>
  )
}

const CLOSURE_ORDER = ['REUNITED', 'ADOPTED', 'EXPIRED', 'UNKNOWN']

function closureRank(reason: string): number {
  const index = CLOSURE_ORDER.indexOf(reason)
  return index === -1 ? CLOSURE_ORDER.length : index
}

/** Headline figures of the cohort exactly as returned; nothing is recomputed in the browser. */
export default function SummaryPanel({ summary }: { summary: AnalyticsSummary }) {
  const status = summary.status
  const resolution = summary.declaredResolution
  const time = summary.resolutionTime
  const closures = Object.entries(summary.closuresByReason ?? {})
    .sort(([a], [b]) => closureRank(a) - closureRank(b))
  const belowMinimum = time && !isWithheld(time.sampleSize) && time.sampleSize < time.minimumSample

  return (
    <section className="analytics-summary" aria-labelledby="analytics-summary-title">
      <h2 id="analytics-summary-title" className="analytics-section-title">Resumen</h2>
      <dl className="stat-grid">
        <Tile label="Reportes en el periodo" value={formatCount(summary.totalReports)} withheld={isWithheld(summary.totalReports)}
          help="Excluye los retirados por moderación." />
        <Tile label="Resoluciones declaradas" value={formatCount(resolution?.count)} withheld={isWithheld(resolution?.count)}
          help={`Tasa: ${formatRate(resolution?.rate)}. Cierres por reencuentro o adopción; no es una recuperación verificada.`} />
        <Tile label="Tiempo mediano de resolución" value={formatHours(time?.medianHours)}
          help={`p90: ${formatHours(time?.p90Hours)}`} />
        <Tile label="Retirados por moderación" value={formatCount(summary.removedByModeration)} withheld={isWithheld(summary.removedByModeration)} />
      </dl>
      {time && (
        <p className="helper-text">
          {belowMinimum || isWithheld(time.medianHours)
            ? `La mediana y el p90 se publican con al menos ${time.minimumSample} resoluciones con fecha confiable. `
            : ''}
          Muestra: {formatCount(time.sampleSize)} resoluciones con fecha confiable
          {!isWithheld(time.resolutionsWithoutTime) && (time.resolutionsWithoutTime ?? 0) > 0
            ? `; ${formatCount(time.resolutionsWithoutTime)} sin fecha confiable no se incluyen.`
            : '.'}
        </p>
      )}

      <div className="analytics-breakdowns">
        {status && (
          <div>
            <h3 className="analytics-subtitle">Estado actual</h3>
            <dl className="breakdown-list">
              <div><dt>Vigentes</dt><dd>{formatCount(status.active)}</dd></div>
              <div><dt>Vencidos sin cierre</dt><dd>{formatCount(status.expiredWithoutClosure)}</dd></div>
              <div><dt>Vigencia desconocida</dt><dd>{formatCount(status.validityUnknown)}</dd></div>
              <div><dt>Cerrados</dt><dd>{formatCount(status.closed)}</dd></div>
            </dl>
            <p className="helper-text">«Vencidos sin cierre» no indica qué pasó con el animal.</p>
          </div>
        )}
        {closures.length > 0 && (
          <div>
            <h3 className="analytics-subtitle">Motivos de cierre</h3>
            <dl className="breakdown-list">
              {closures.map(([reason, count]) => (
                <div key={reason}><dt>{closureReasonLabel(reason)}</dt><dd>{formatCount(count)}</dd></div>
              ))}
            </dl>
          </div>
        )}
      </div>
    </section>
  )
}
