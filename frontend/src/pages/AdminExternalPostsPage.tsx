import { Link, useSearchParams } from 'react-router-dom'
import { reportTypeLabel, speciesLabel } from '../api'
import AdminLayout from '../components/AdminLayout'
import { LoadError, Loading, Pager } from '../components/common/ServiceStates'
import { useResource } from '../components/common/useResource'
import { formatDateTime } from '../format'
import {
  getPublicationSettings, listExternalPosts, POSTS_PAGE_SIZE, reasonTexts, RESULT_LABELS, STATE_LABELS, type PostState,
} from '../moderation/externalPosts'

function Posts() {
  const [params, setParams] = useSearchParams()
  const requested = params.get('estado')
  const state = requested && requested in STATE_LABELS ? requested as PostState : null
  const page = Math.max(0, Math.min(1_000_000, Math.trunc(Number(params.get('pagina')) || 0)))
  const show = (nextState: string | null, nextPage: number) => setParams({
    ...(nextState ? { estado: nextState } : {}), ...(nextPage ? { pagina: String(nextPage) } : {}),
  })
  const posts = useResource(`${state}:${page}`, (signal) => listExternalPosts(state ? `state=${state}` : 'needsReview=true', page, signal))
  const settings = useResource('settings', getPublicationSettings)
  return (
    <div className="stack">
      {settings.data && (
        <p className={settings.data.autoPublish && settings.data.allowed ? 'message message-warning' : 'message message-info'}>
          {settings.data.autoPublish && settings.data.allowed
            ? 'La publicación automática está activada.'
            : 'La publicación automática está desactivada: nada se publica sin la decisión de un administrador.'}
        </p>
      )}
      <label className="field admin-filter"><span>Mostrar</span>
        <select value={state ?? ''} onChange={(event) => show(event.target.value || null, 0)}>
          <option value="">Por revisar</option>
          {Object.entries(STATE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      {posts.cause ? <LoadError cause={posts.cause} onRetry={posts.reload} /> : null}
      {!posts.data && !posts.cause && <Loading>Cargando publicaciones…</Loading>}
      {posts.data?.length === 0 && <p className="empty-state">No hay publicaciones en esta lista.</p>}
      {posts.data && posts.data.length > 0 && (
        <ul className="panel-list">
          {posts.data.map((post) => (
            <li className="panel-item" key={post.postId}>
              <div className="panel-item-heading">
                <Link to={`/admin/external-posts/${post.postId}`} state={{ from: params.toString() }}>
                  <strong>
                    {post.proposal?.type ? reportTypeLabel(post.proposal.type) : 'Tipo desconocido'}
                    {' · '}{speciesLabel(post.proposal?.species ?? 'UNKNOWN')}
                    {post.proposal?.locality ? ` en ${post.proposal.locality}` : ''}
                  </strong>
                </Link>
                <span className="status">{STATE_LABELS[post.state]}</span>
              </div>
              <p>{RESULT_LABELS[post.result]} · Recibida el {formatDateTime(post.receivedAt)}</p>
              {post.needsReview && <p>{reasonTexts(post.reasons).join(' · ')}</p>}
            </li>
          ))}
        </ul>
      )}
      {posts.data && <Pager page={page} count={posts.data.length} size={POSTS_PAGE_SIZE} onPage={(next) => show(state, next)} />}
    </div>
  )
}

export default function AdminExternalPostsPage() {
  return <AdminLayout title="Publicaciones externas"><Posts /></AdminLayout>
}
