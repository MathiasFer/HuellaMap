import { useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../../api'
import { formatDateTime } from '../../format'
import { saveFile } from '../../platform/platform'
import {
  BATCH_LABELS, listBatches, listRejectedRows, OPTIONAL_COLUMNS, PAGE_SIZE, REQUIRED_COLUMNS, rowErrorText, submitBatch, TEMPLATE_CSV,
  type Batch,
} from '../../organizations/organizations'
import ActionResult from '../common/ActionResult'
import { LoadError, Loading, Pager } from '../common/ServiceStates'
import { useAction } from '../common/useAction'
import { useResource } from '../common/useResource'

const MAX_BYTES = 2 * 1024 * 1024
const POLL_MS = 3000

function RejectedRows({ organizationId, batch }: { organizationId: string; batch: Batch }) {
  const rows = useResource(`${batch.id}:${batch.rejected}`, (signal) => listRejectedRows(organizationId, batch.id, signal))
  if (rows.data) {
    return (
      <ul className="row-errors">
        {rows.data.map((row) => (
          <li key={row.row}><strong>Fila {row.row}:</strong> {(row.errors ?? []).map(rowErrorText).join('; ') || 'La fila no fue aceptada'}</li>
        ))}
      </ul>
    )
  }
  return rows.cause ? <LoadError cause={rows.cause} onRetry={rows.reload} organization /> : <Loading>Cargando filas…</Loading>
}

function BatchItem({ organizationId, batch, onRetry }: { organizationId: string; batch: Batch; onRetry: () => void }) {
  const [open, setOpen] = useState(false)
  const working = batch.status === 'QUEUED' || batch.status === 'PROCESSING'
  const stopped = batch.status === 'FAILED' || batch.status === 'CANCELLED'
  return (
    <li className="panel-item">
      <div className="panel-item-heading">
        <strong>Lote del {formatDateTime(batch.createdAt)}</strong>
        <span className="status">{BATCH_LABELS[batch.status]}</span>
      </div>
      {working && <progress max={batch.total} value={batch.created + batch.rejected} aria-label="Avance del lote" />}
      <p>
        {batch.created} de {batch.total} reportes publicados
        {batch.rejected > 0 && ` · ${batch.rejected} filas con errores`}
        {batch.pending > 0 && ` · ${batch.pending} pendientes`}
      </p>
      {stopped && (
        <>
          <p className="message message-warning">El lote se detuvo. Envía el mismo archivo para continuar: los reportes ya creados no se repiten.</p>
          <button className="text-button" type="button" onClick={onRetry}>Continuar este lote</button>
        </>
      )}
      {batch.rejected > 0 && (
        <details onToggle={(event) => setOpen(event.currentTarget.open)}>
          <summary>Ver filas con errores</summary>
          {open && <RejectedRows organizationId={organizationId} batch={batch} />}
        </details>
      )}
    </li>
  )
}

export default function BatchesPanel({ organizationId, onUsed }: { organizationId: string; onUsed: () => void }) {
  const [page, setPage] = useState(0)
  const [file, setFile] = useState<File | null>(null)
  const [continuing, setContinuing] = useState<Batch | null>(null)
  // The same attempt keeps its identifier, so repeating it after a lost answer does not create another batch.
  const attempt = useRef<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const upload = useAction()
  const template = useAction()
  const batches = useResource(`${organizationId}:${page}`, (signal) => listBatches(organizationId, page, signal),
    (items) => items.some((batch) => batch.status === 'QUEUED' || batch.status === 'PROCESSING') ? POLL_MS : null)

  const choose = (next: File | null) => {
    setFile(next)
    attempt.current = null
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!file) return
    void upload.run(async () => {
      if (file.size > MAX_BYTES) throw new Error('El archivo supera los 2 MB.')
      const batch = continuing?.id ?? (attempt.current ??= crypto.randomUUID())
      try {
        await submitBatch(organizationId, batch, file)
      } catch (cause) {
        // Browsers cannot read a file that was edited after choosing it, and report it as a network error.
        if (cause instanceof ApiError && cause.status === 0) {
          throw new Error('No pudimos enviar el archivo. Revisa tu conexión y vuelve a intentarlo; si lo editaste, elígelo de nuevo.')
        }
        throw cause
      }
      choose(null)
      setContinuing(null)
      if (input.current) input.current.value = ''
      setPage(0)
      batches.reload()
      onUsed()
      return 'Recibimos el archivo. Puedes cerrar esta página: el lote continúa solo.'
    })
  }

  return (
    <div className="stack">
      <form className="search-filters" onSubmit={submit}>
        <h2 className="panel-title">{continuing ? `Continuar el lote del ${formatDateTime(continuing.createdAt)}` : 'Publicar reportes por lotes'}</h2>
        <p className="helper-text">
          Un archivo CSV UTF-8 con hasta 500 reportes y 2 MB. Los reportes quedan a tu nombre y son públicos.
          No incluyas nombres, teléfonos ni correos.
        </p>
        <details>
          <summary>Formato del archivo</summary>
          <p className="helper-text">Columnas obligatorias: <code>{REQUIRED_COLUMNS.join(', ')}</code></p>
          <p className="helper-text">Columnas opcionales: <code>{OPTIONAL_COLUMNS.join(', ')}</code></p>
          <ul className="helper-text">
            <li><code>type</code>: LOST (perdido), SIGHTED (avistado), FOUND (encontrado) o ADOPTION (en adopción).</li>
            <li><code>species</code>: DOG (perro), CAT (gato) u OTHER (otro). <code>sex</code>: MALE (macho), FEMALE (hembra) o UNKNOWN (no identificado).</li>
            <li><code>colors</code>: hasta 5, separados por el signo |. <code>validUntil</code>: último día, con formato AAAA-MM-DD.</li>
          </ul>
          <button className="text-button" type="button" onClick={() => void template.run(() =>
            saveFile('plantilla-reportes.csv', new Blob([TEMPLATE_CSV], { type: 'text/csv;charset=utf-8' })))}>Descargar plantilla</button>
          <ActionResult action={template} />
        </details>
        <label className="field"><span>Archivo CSV</span>
          <input ref={input} type="file" accept=".csv,text/csv,text/comma-separated-values" onChange={(event) => choose(event.target.files?.[0] ?? null)} />
        </label>
        <div className="form-actions">
          {continuing && <button className="button button-light" type="button" onClick={() => setContinuing(null)}>Enviar un lote nuevo</button>}
          <button className="button button-primary" type="submit" disabled={!file || upload.busy}>{upload.busy ? 'Enviando…' : 'Enviar lote'}</button>
        </div>
        <ActionResult action={upload} />
      </form>
      <section aria-labelledby="batches-title" className="stack">
        <h2 className="panel-title" id="batches-title">Lotes enviados</h2>
        {batches.cause ? <LoadError cause={batches.cause} onRetry={batches.reload} organization /> : null}
        {batches.data?.length === 0 && <p className="empty-state">No hay lotes en esta página.</p>}
        {!batches.data && !batches.cause && <Loading>Cargando lotes…</Loading>}
        {batches.data && batches.data.length > 0 && (
          <ul className="panel-list">
            {batches.data.map((batch) => (
              <BatchItem key={batch.id} organizationId={organizationId} batch={batch} onRetry={() => {
                setContinuing(batch)
                input.current?.focus()
              }} />
            ))}
          </ul>
        )}
        {batches.data && <Pager page={page} count={batches.data.length} size={PAGE_SIZE} onPage={setPage} />}
      </section>
    </div>
  )
}
