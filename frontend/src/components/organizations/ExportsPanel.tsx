import { useState, type FormEvent } from 'react'
import { reportTypeLabel, speciesLabel, type ReportType, type Species } from '../../api'
import { formatDateTime } from '../../format'
import { saveFile } from '../../platform/platform'
import {
  EXPORT_LABELS, fetchExportFile, listExports, PAGE_SIZE, requestExport, type ExportFilters,
} from '../../organizations/organizations'
import ActionResult from '../common/ActionResult'
import { LoadError, Loading, Pager } from '../common/ServiceStates'
import { useAction } from '../common/useAction'
import { useResource } from '../common/useResource'

const TYPES: ReportType[] = ['LOST', 'SIGHTED', 'FOUND', 'ADOPTION']
const SPECIES: Species[] = ['DOG', 'CAT', 'OTHER']
const POLL_MS = 3000

function toggled<T>(values: T[], value: T): T[] {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value]
}

function describe(filters: ExportFilters): string {
  const parts = [...(filters.types ?? []).map(reportTypeLabel), ...(filters.species ?? []).map(speciesLabel)]
  if (filters.locality) parts.push(filters.locality)
  if (filters.publishedFrom) parts.push(`desde ${filters.publishedFrom}`)
  if (filters.publishedTo) parts.push(`hasta ${filters.publishedTo}`)
  return parts.join(' · ') || 'Todos los reportes activos'
}

export default function ExportsPanel({ organizationId, onUsed }: { organizationId: string; onUsed: () => void }) {
  const [page, setPage] = useState(0)
  const [types, setTypes] = useState<ReportType[]>([])
  const [species, setSpecies] = useState<Species[]>([])
  const [locality, setLocality] = useState('')
  const [publishedFrom, setPublishedFrom] = useState('')
  const [publishedTo, setPublishedTo] = useState('')
  const ask = useAction()
  const download = useAction()
  const exports = useResource(`${organizationId}:${page}`, (signal) => listExports(organizationId, page, signal),
    (items) => items.some((item) => item.status === 'QUEUED') ? POLL_MS : null)

  const submit = (event: FormEvent) => {
    event.preventDefault()
    void ask.run(async () => {
      if (publishedFrom && publishedTo && publishedFrom > publishedTo) throw new Error('La fecha inicial no puede ser posterior a la final.')
      await requestExport(organizationId, {
        types, species, locality: locality.trim() || null, publishedFrom: publishedFrom || null, publishedTo: publishedTo || null,
      })
      setPage(0)
      exports.reload()
      onUsed()
      return 'Estamos preparando la exportación. Aparecerá abajo cuando esté lista.'
    })
  }

  return (
    <div className="stack">
      <form className="search-filters" onSubmit={submit}>
        <h2 className="panel-title">Exportar reportes públicos</h2>
        <p className="helper-text">
          Incluye los reportes activos de HuellaMap, con ubicación aproximada. No incluye descripciones, fotografías ni datos de quien publicó.
        </p>
        <div className="search-advanced-body">
          <fieldset className="search-choice-group"><legend>Tipo (todos si no eliges)</legend>
            <div className="search-choices">{TYPES.map((type) => (
              <label className="search-choice" key={type}>
                <input type="checkbox" checked={types.includes(type)} onChange={() => setTypes(toggled(types, type))} />{reportTypeLabel(type)}
              </label>
            ))}</div>
          </fieldset>
          <fieldset className="search-choice-group"><legend>Especie (todas si no eliges)</legend>
            <div className="search-choices">{SPECIES.map((item) => (
              <label className="search-choice" key={item}>
                <input type="checkbox" checked={species.includes(item)} onChange={() => setSpecies(toggled(species, item))} />{speciesLabel(item)}
              </label>
            ))}</div>
          </fieldset>
          <div className="form-grid">
            <label className="field"><span>Publicados desde</span><input type="date" value={publishedFrom} onChange={(event) => setPublishedFrom(event.target.value)} /></label>
            <label className="field"><span>Publicados hasta</span><input type="date" value={publishedTo} onChange={(event) => setPublishedTo(event.target.value)} /></label>
            <label className="field field-wide"><span>Localidad</span><input value={locality} onChange={(event) => setLocality(event.target.value)} maxLength={100} placeholder="Todas" /></label>
          </div>
        </div>
        <div className="form-actions">
          <button className="button button-primary" type="submit" disabled={ask.busy}>{ask.busy ? 'Pidiendo…' : 'Pedir exportación'}</button>
        </div>
        <ActionResult action={ask} />
      </form>
      <section aria-labelledby="exports-title" className="stack">
        <h2 className="panel-title" id="exports-title">Exportaciones</h2>
        <ActionResult action={download} />
        {exports.cause ? <LoadError cause={exports.cause} onRetry={exports.reload} organization /> : null}
        {exports.data?.length === 0 && <p className="empty-state">No hay exportaciones en esta página.</p>}
        {!exports.data && !exports.cause && <Loading>Cargando exportaciones…</Loading>}
        {exports.data && exports.data.length > 0 && (
          <ul className="panel-list">
            {exports.data.map((item) => (
              <li className="panel-item" key={item.id}>
                <div className="panel-item-heading">
                  <strong>{describe(item.filters)}</strong><span className="status">{EXPORT_LABELS[item.status]}</span>
                </div>
                <p>{formatDateTime(item.createdAt)}{item.items != null && ` · ${item.items} ${item.items === 1 ? 'reporte' : 'reportes'}`}</p>
                {item.truncated && <p className="message message-warning">Había más reportes de los que caben. Elige un periodo más corto.</p>}
                {item.status === 'READY' && (
                  <button className="button button-light button-small" type="button" disabled={download.busy} onClick={() => void download.run(async () => {
                    await saveFile(`huellamap-${item.id}.csv`, await fetchExportFile(organizationId, item.id))
                  })}>Descargar CSV</button>
                )}
              </li>
            ))}
          </ul>
        )}
        {exports.data && <Pager page={page} count={exports.data.length} size={PAGE_SIZE} onPage={setPage} />}
      </section>
    </div>
  )
}
