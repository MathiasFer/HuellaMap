import { useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import { reportTypeLabel, speciesLabel } from '../api'
import AdminLayout from '../components/AdminLayout'
import DecisionForm from '../components/DecisionForm'
import { LoadError, Loading } from '../components/common/ServiceStates'
import { useResource } from '../components/common/useResource'
import { formatDateTime, formatReportDate, sexLabel } from '../format'
import {
  ACTION_LABELS, conflictText, getExternalPost, reasonTexts, RESULT_LABELS, STATE_LABELS, type DecisionAction, type ExternalPost, type PostProposal,
} from '../moderation/externalPosts'

const UNKNOWN = 'No especificado'

function Proposal({ post, found }: { post: ExternalPost; found: PostProposal }) {
  const items: [string, string][] = [
    ['Tipo', found.type ? reportTypeLabel(found.type) : UNKNOWN],
    ['Especie', found.species ? speciesLabel(found.species) : UNKNOWN],
    ['Sexo', found.sex ? sexLabel(found.sex) : UNKNOWN],
    ['Tamaño', found.size || UNKNOWN],
    ['Edad aproximada', found.ageRange || UNKNOWN],
    ['Colores', found.colors?.join(', ') || UNKNOWN],
    ['Lugar', found.locality || UNKNOWN],
    ['Publicada fuera de HuellaMap', post.postedAt ? formatReportDate(post.postedAt) : UNKNOWN],
  ]
  return (
    <section aria-labelledby="proposal-title">
      <h2 className="panel-title" id="proposal-title">Lo que se extrajo</h2>
      <p className="detail-description">{found.description || 'La publicación no tiene una descripción que se pueda usar.'}</p>
      <div className="detail-grid">{items.map(([label, value]) => <div className="detail-item" key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>
    </section>
  )
}

function Post() {
  const { postId = '' } = useParams()
  const location = useLocation()
  const from = (location.state as { from?: unknown } | null)?.from
  const [notice, setNotice] = useState('')
  const [decided, setDecided] = useState(0)
  const resource = useResource(postId, (signal) => getExternalPost(postId, signal))
  const post = resource.data
  const sources = (post?.sources ?? []).filter((source) => source.url.startsWith('https://'))
  return (
    <div className="stack">
      <Link className="back-link" to={`/admin/external-posts${typeof from === 'string' && from ? `?${from}` : ''}`}>← Volver a la lista</Link>
      {notice && <p className="message message-success" role="status">{notice}</p>}
      {resource.cause ? <LoadError cause={resource.cause} onRetry={resource.reload} /> : null}
      {!post && !resource.cause && <Loading>Cargando la publicación…</Loading>}
      {post && (
        <>
          <div className="panel-item-heading">
            <strong>{RESULT_LABELS[post.result]}</strong><span className="status">{STATE_LABELS[post.state]}</span>
          </div>
          {post.needsReview && post.reasons.length > 0 && (
            <div className="message message-warning">
              <p>Por qué necesita revisión:</p>
              <ul>{reasonTexts(post.reasons).map((reason) => <li key={reason}>{reason}</li>)}</ul>
            </div>
          )}
          {post.proposal && <Proposal post={post} found={post.proposal} />}
          {sources.length > 0 && (
            <section aria-labelledby="sources-title">
              <h2 className="panel-title" id="sources-title">Publicación original</h2>
              <ul>{sources.map((source) => (
                <li key={source.url}>
                  <a href={source.url} target="_blank" rel="noopener noreferrer nofollow">
                    Ver en {source.platform === 'FACEBOOK' ? 'Facebook' : 'otra página'}{source.name ? ` (${source.name})` : ''}
                  </a>
                </li>
              ))}</ul>
            </section>
          )}
          {post.matches.length > 0 && (
            <section aria-labelledby="matches-title">
              <h2 className="panel-title" id="matches-title">Casos parecidos</h2>
              <ul className="panel-list">{post.matches.map((match) => (
                <li className="panel-item" key={`${match.kind}:${match.id}`}>
                  <div className="panel-item-heading">
                    {match.kind === 'NATIVE'
                      ? <Link to={`/reports/${match.id}`}>Reporte de HuellaMap</Link>
                      : <Link to={`/admin/external-posts/${match.id}`}>Otra publicación externa</Link>}
                    <span className="status">{RESULT_LABELS[match.result]}</span>
                  </div>
                  {match.conflicts.length > 0 && <p>No coincide: {conflictText(match.conflicts)}</p>}
                </li>
              ))}</ul>
            </section>
          )}
          {post.reportId && <p><Link to={`/reports/${post.reportId}`}>Ver el reporte de esta publicación</Link></p>}
          <DecisionForm key={`${post.postId}:${post.revision}:${post.state}:${decided}`} post={post} onDecided={(message) => {
            setNotice(message)
            setDecided((value) => value + 1)
            resource.reload()
            window.scrollTo({ top: 0 })
          }} />
          {(post.decisions?.length ?? 0) > 0 && (
            <section aria-labelledby="decisions-title">
              <h2 className="panel-title" id="decisions-title">Decisiones anteriores</h2>
              <ul className="panel-list">{post.decisions!.map((item) => (
                <li className="panel-item" key={`${item.createdAt}:${item.action}`}>
                  <strong>{ACTION_LABELS[item.action as DecisionAction] ?? item.action}</strong>
                  <p>{formatDateTime(item.createdAt)} · {item.automatic ? 'Automática' : 'De un administrador'}</p>
                  {item.note && !item.automatic && <p>{item.note}</p>}
                </li>
              ))}</ul>
            </section>
          )}
        </>
      )}
    </div>
  )
}

export default function AdminExternalPostPage() {
  const { postId } = useParams()
  return <AdminLayout title="Revisar publicación"><Post key={postId} /></AdminLayout>
}
