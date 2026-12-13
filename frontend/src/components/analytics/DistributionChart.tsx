import type { AnalyticsDistribution } from '../../api'
import { bucketLabel, dimensionTitle, formatCount, formatPercentage, isWithheld, WITHHELD_HELP } from '../../analytics/analyticsFormat'

/**
 * Share of the cohort per value as horizontal bars of one hue. Bars use the percentages the
 * service returned; withheld buckets show no bar and no number, and nothing is derived from the
 * other buckets or the total.
 */
export default function DistributionChart({ distribution }: { distribution: AnalyticsDistribution }) {
  const title = dimensionTitle(distribution.dimension)
  return (
    <figure className="analytics-chart distribution-chart">
      <figcaption className="analytics-chart-title">
        {title}
        <span className="analytics-chart-meta">Total: {formatCount(distribution.total)}</span>
      </figcaption>
      {distribution.buckets.length === 0 ? (
        <p className="empty-state">Sin datos para esta selección.</p>
      ) : (
        <table className="bar-table" aria-label={title}>
          <thead className="visually-hidden">
            <tr><th scope="col">Valor</th><th scope="col">Distribución</th><th scope="col">Reportes</th><th scope="col">Porcentaje</th></tr>
          </thead>
          <tbody>
            {distribution.buckets.map((bucket) => {
              const withheld = isWithheld(bucket.count) || isWithheld(bucket.percentage)
              const width = withheld ? 0 : Math.max(0, Math.min(100, bucket.percentage as number))
              return (
                <tr key={bucket.key} className={withheld ? 'bar-row bar-row-withheld' : 'bar-row'}>
                  <th scope="row">{bucketLabel(distribution.dimension, bucket.key)}</th>
                  <td className="bar-cell" aria-hidden="true">
                    {withheld
                      ? null
                      : <span className="bar" style={{ width: `${width}%` }} title={`${formatCount(bucket.count)} reportes`} />}
                  </td>
                  <td className="bar-value" title={withheld ? WITHHELD_HELP : undefined}>{formatCount(bucket.count)}</td>
                  <td className="bar-value">{withheld ? '' : formatPercentage(bucket.percentage)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
    </figure>
  )
}
