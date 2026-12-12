import type { AnalyticsDashboard } from '../../api'
import { formatCount } from '../../analytics/analyticsFormat'

/**
 * Completeness of the projection. Incomplete data is always labelled as such, above the figures.
 */
export default function DataStatusPanel({ dashboard }: { dashboard: AnalyticsDashboard }) {
  const status = dashboard.dataStatus
  const quality = dashboard.data?.summary.dataQuality
  const issues: string[] = []
  if (!status.historyFromBeginning) {
    issues.push('El historial no está completo desde el inicio: las cifras de periodos antiguos pueden ser menores que las reales.')
  }
  const quarantined = status.openQuarantine ?? 0
  if (quarantined > 0) {
    issues.push(`Hay ${formatCount(quarantined)} ${quarantined === 1 ? 'evento' : 'eventos'} en cuarentena pendientes de revisión; algunas cifras pueden cambiar.`)
  } else if (!status.currentIntegrity) {
    issues.push('Hay eventos pendientes de revisión; algunas cifras pueden cambiar.')
  }
  if ((status.minimalDataReports ?? 0) > 0) {
    issues.push(`${formatCount(status.minimalDataReports ?? null)} reportes solo tienen datos mínimos (sin localidad, sexo, tamaño ni edad) y aparecen como «Sin dato» en esas distribuciones.`)
  }
  if ((quality?.unclassifiedReports ?? 0) > 0) {
    issues.push(`${formatCount(quality?.unclassifiedReports ?? null)} reportes conocidos solo por su cierre no forman parte de ninguna cifra.`)
  }
  const warnings = (status.warnings ?? []).filter((warning) => warning.trim())
  const complete = status.complete && issues.length === 0 && warnings.length === 0

  return (
    <section
      className={complete ? 'data-status data-status-complete' : 'data-status data-status-incomplete'}
      aria-labelledby="data-status-title"
    >
      <h2 id="data-status-title" className="analytics-subtitle">
        {complete ? 'Datos completos' : 'Datos incompletos'}
      </h2>
      {complete ? (
        <p>El historial se procesó desde el inicio y no hay eventos pendientes de revisión.</p>
      ) : (
        <ul>
          {!status.complete && issues.length === 0 && warnings.length === 0 && (
            <li>El servicio indica que los datos no están completos.</li>
          )}
          {issues.map((issue) => <li key={issue}>{issue}</li>)}
          {warnings.map((warning) => <li key={warning}>{warning}</li>)}
        </ul>
      )}
    </section>
  )
}
