import { useState, type FormEvent } from 'react'
import { reportTypeLabel, speciesLabel } from '../../api'
import {
  ANALYTICS_SPECIES,
  ANALYTICS_TYPES,
  DEFAULT_ANALYTICS_CRITERIA,
  GRANULARITIES,
  MAX_LOCALITY_LENGTH,
  rangeError,
  type AnalyticsCriteria,
} from '../../analytics/analyticsCriteria'
import { granularityLabel } from '../../analytics/analyticsFormat'

/**
 * Dashboard filters in one row above the charts. The page remounts the form when the URL changes,
 * so the draft always starts from the applied filters.
 */
export default function AnalyticsFilters({
  criteria,
  onApply,
}: {
  criteria: AnalyticsCriteria
  onApply: (criteria: AnalyticsCriteria) => void
}) {
  const [draft, setDraft] = useState(criteria)
  const [error, setError] = useState('')

  const update = <K extends keyof AnalyticsCriteria>(key: K, value: AnalyticsCriteria[K]) => {
    setDraft((current) => ({ ...current, [key]: value }))
    setError('')
  }

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const message = rangeError(draft)
    if (message) {
      setError(message)
      return
    }
    onApply({ ...draft, locality: draft.locality.trim() })
  }

  return (
    <form className="analytics-filters" aria-label="Filtros de estadísticas" onSubmit={submit} noValidate>
      <div className="analytics-filter-row">
        <label className="field">
          Desde (mes)
          <input
            type="month"
            name="from"
            value={draft.fromMonth ?? ''}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? 'analytics-filter-error' : undefined}
            onChange={(event) => update('fromMonth', event.target.value || null)}
          />
        </label>
        <label className="field">
          Hasta (mes)
          <input
            type="month"
            name="to"
            value={draft.toMonth ?? ''}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? 'analytics-filter-error' : undefined}
            onChange={(event) => update('toMonth', event.target.value || null)}
          />
        </label>
        <label className="field">
          Agrupar por
          <select name="granularity" value={draft.granularity} onChange={(event) => update('granularity', event.target.value as AnalyticsCriteria['granularity'])}>
            {GRANULARITIES.map((granularity) => <option key={granularity} value={granularity}>{granularityLabel(granularity)}</option>)}
          </select>
        </label>
        <label className="field">
          Tipo
          <select name="type" value={draft.type ?? ''} onChange={(event) => update('type', (event.target.value || null) as AnalyticsCriteria['type'])}>
            <option value="">Todos</option>
            {ANALYTICS_TYPES.map((type) => <option key={type} value={type}>{reportTypeLabel(type)}</option>)}
          </select>
        </label>
        <label className="field">
          Especie
          <select name="species" value={draft.species ?? ''} onChange={(event) => update('species', (event.target.value || null) as AnalyticsCriteria['species'])}>
            <option value="">Todas</option>
            {ANALYTICS_SPECIES.map((species) => <option key={species} value={species}>{speciesLabel(species)}</option>)}
          </select>
        </label>
        <label className="field">
          Localidad
          <input
            name="locality"
            value={draft.locality}
            maxLength={MAX_LOCALITY_LENGTH}
            placeholder="Todas"
            onChange={(event) => update('locality', event.target.value)}
          />
        </label>
      </div>
      {error && <p id="analytics-filter-error" className="message message-error" role="alert">{error}</p>}
      <div className="analytics-filter-actions">
        <button className="button button-primary" type="submit">Aplicar</button>
        <button className="text-button" type="button" onClick={() => onApply(DEFAULT_ANALYTICS_CRITERIA)}>Restablecer</button>
      </div>
      <p className="helper-text">Los rangos siempre abarcan meses completos. Cada filtro admite un solo valor.</p>
    </form>
  )
}
