import AdminLayout from '../components/AdminLayout'
import ActionResult from '../components/common/ActionResult'
import { LoadError, Loading } from '../components/common/ServiceStates'
import { useAction } from '../components/common/useAction'
import { useResource } from '../components/common/useResource'
import { formatReportDate } from '../format'
import { getCollectionStatus, reasonText, RUN_LABELS, startCollection, type CollectionRun } from '../moderation/collections'

const REFRESH_MS = 5000

function Run({ run }: { run: CollectionRun }) {
  return (
    <li className="panel-item">
      <div className="panel-item-heading"><strong>{formatReportDate(run.requestedAt)}</strong><span className="status">{RUN_LABELS[run.state]}</span></div>
      <p>{run.postsStored} publicaciones nuevas de {run.postsFound} leídas · {run.sourcesDone} de {run.sourcesTotal} fuentes · {run.failures} fallos</p>
      {run.reason && <p className="helper-text">{reasonText(run.reason)}</p>}
    </li>
  )
}

function Collections() {
  const status = useResource('collections', getCollectionStatus, (data) => data.active ? REFRESH_MS : null)
  const action = useAction()
  const data = status.data
  const start = () => void action.run(async () => {
    try {
      await startCollection()
      return 'Pedimos la recolección. El avance se actualiza solo.'
    } finally {
      status.reload()
    }
  })
  return (
    <div className="stack">
      <p className="helper-text">Las publicaciones solo se recolectan cuando un administrador lo pide. Ninguna se publica sin revisión.</p>
      {status.cause ? <LoadError cause={status.cause} onRetry={status.reload} /> : null}
      {!data && !status.cause && <Loading>Cargando el estado…</Loading>}
      {data && (
        <>
          <div className="panel-item">
            <div className="panel-item-heading"><strong>Estado</strong><span className="status">{data.active ? RUN_LABELS[data.active.state] : 'Sin actividad'}</span></div>
            {data.active && <p role="status">{data.active.sourcesDone} de {data.active.sourcesTotal} fuentes · {data.active.postsStored} publicaciones nuevas</p>}
            {data.pending
              ? <p>Pendiente de leer: desde {formatReportDate(data.pending.since)} hasta ahora, en {data.sources} fuentes autorizadas.</p>
              : <p>No hay fuentes con autorización vigente.</p>}
            {data.missed && (
              <p className="message message-warning">
                Lo publicado entre {formatReportDate(data.missed.since)} y {formatReportDate(data.missed.until)} no se leyó en alguna fuente y
                ya no se puede recolectar: el máximo es de {data.windowHours} horas.
              </p>
            )}
          </div>
          <div className="form-actions">
            <button className="button button-primary" type="button" onClick={start} disabled={action.busy || !!data.active || !data.sources}>
              Recolectar publicaciones
            </button>
          </div>
          <ActionResult action={action} />
          <h2>Últimas recolecciones</h2>
          {data.recent.length === 0
            ? <p className="empty-state">Todavía no hay recolecciones.</p>
            : <ul className="panel-list">{data.recent.map((run) => <Run key={run.runId} run={run} />)}</ul>}
        </>
      )}
    </div>
  )
}

export default function AdminCollectionsPage() {
  return <AdminLayout title="Recolección de publicaciones"><Collections /></AdminLayout>
}
