import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { isOrganizationAccount } from '../auth/accessClaims'
import { useAuth } from '../auth/useAuth'
import ActionResult from '../components/common/ActionResult'
import { LoadError, Loading } from '../components/common/ServiceStates'
import { useAction } from '../components/common/useAction'
import { useResource } from '../components/common/useResource'
import BatchesPanel from '../components/organizations/BatchesPanel'
import ExportsPanel from '../components/organizations/ExportsPanel'
import MembersPanel from '../components/organizations/MembersPanel'
import ProfileForm from '../components/organizations/ProfileForm'
import WebhookPanel from '../components/organizations/WebhookPanel'
import { getOrganization, getQuota, KIND_LABELS, listMembers, STATUS_LABELS, updateOrganization } from '../organizations/organizations'

const TABS = [['lotes', 'Lotes'], ['exportaciones', 'Exportaciones'], ['miembros', 'Miembros'], ['datos', 'Datos']] as const

function QuotaLine({ organizationId, version }: { organizationId: string; version: number }) {
  const quota = useResource(`${organizationId}:${version}`, (signal) => getQuota(organizationId, signal))
  if (!quota.data) return null
  const { BATCHES, BATCH_ROWS, EXPORTS } = quota.data
  return (
    <p className="helper-text">
      Uso de hoy: {BATCHES.used} de {BATCHES.limit} lotes · {BATCH_ROWS.used} de {BATCH_ROWS.limit} reportes en lotes · {EXPORTS.used} de {EXPORTS.limit} exportaciones
    </p>
  )
}

export default function OrganizationPage() {
  const { id = '' } = useParams()
  const { user } = useAuth()
  const [params, setParams] = useSearchParams()
  const profile = useAction()
  const [used, setUsed] = useState(0)
  const countUse = () => setUsed((value) => value + 1)
  const page = useResource(id, async (signal) => {
    const [organization, members] = await Promise.all([getOrganization(id, signal), listMembers(id, signal)])
    return { organization, members }
  })

  if (!page.data) {
    return (
      <section className="content-section page-section">
        <Link className="back-link" to="/organizations">← Volver a organizaciones</Link>
        {page.cause ? <LoadError cause={page.cause} onRetry={page.reload} organization /> : <Loading>Cargando la organización…</Loading>}
      </section>
    )
  }

  const { organization, members } = page.data
  const accountId = user?.profile.sub
  const role = members.find((member) => member.accountId === accountId)?.role
  const hasRole = isOrganizationAccount(user?.access_token)
  // The service checks the three conditions on every request; this only decides what is offered.
  const canOperate = organization.status === 'APPROVED' && Boolean(role) && hasRole
  const tabs = TABS.filter(([key]) => canOperate || key === 'miembros' || key === 'datos')
  const tab = tabs.find(([key]) => key === params.get('seccion'))?.[0] ?? (canOperate ? 'lotes' : 'datos')

  return (
    <section className="content-section page-section">
      <Link className="back-link" to="/organizations">← Volver a organizaciones</Link>
      <div className="section-heading"><div>
        <p className="eyebrow">{KIND_LABELS[organization.kind].toUpperCase()} · {organization.locality.toUpperCase()}</p>
        <h1 className="page-title">{organization.name}</h1>
      </div><span className="status">{STATUS_LABELS[organization.status]}</span></div>
      {page.cause ? <LoadError cause={page.cause} onRetry={page.reload} organization /> : null}
      {organization.status === 'PENDING' && <p className="message message-info">La solicitud está en revisión. Un administrador de HuellaMap la responderá.</p>}
      {organization.status === 'REJECTED' && <p className="message message-warning">La solicitud fue rechazada. Puedes enviar otra desde la página de organizaciones.</p>}
      {organization.status === 'SUSPENDED' && <p className="message message-warning">La organización está suspendida: no puede publicar por lotes ni exportar.</p>}
      {organization.status === 'APPROVED' && role && !hasRole && (
        <p className="message message-warning">
          La organización está aprobada, pero tu cuenta todavía no tiene el rol de organización. Cuando un administrador de HuellaMap lo asigne, cierra sesión y vuelve a entrar.
        </p>
      )}
      {canOperate && <QuotaLine organizationId={id} version={used} />}
      <nav className="tabs" aria-label="Secciones de la organización">
        {tabs.map(([key, label]) => (
          <button key={key} type="button" className={key === tab ? 'tab active' : 'tab'} aria-current={key === tab ? 'page' : undefined}
            onClick={() => setParams({ seccion: key }, { replace: true })}>{label}</button>
        ))}
      </nav>
      {tab === 'lotes' && <BatchesPanel organizationId={id} onUsed={countUse} />}
      {tab === 'exportaciones' && <ExportsPanel organizationId={id} onUsed={countUse} />}
      {tab === 'miembros' && (
        <MembersPanel organizationId={id} members={members} accountId={accountId} canManage={role === 'OWNER'} canOperate={canOperate} onChanged={page.reload} />
      )}
      {tab === 'datos' && (role === 'OWNER'
        ? <div className="stack">
          <ProfileForm profile={organization} identityLocked={organization.status !== 'PENDING'} busy={profile.busy} submitLabel="Guardar cambios"
            onSubmit={(next) => void profile.run(async () => {
              await updateOrganization(id, next)
              page.reload()
              return 'Los datos se guardaron.'
            })} />
          <ActionResult action={profile} />
          {canOperate && <WebhookPanel organizationId={id} configured={organization.webhookConfigured} onChanged={page.reload} />}
        </div>
        : <div className="detail-grid">
          <div className="detail-item"><span>Página web</span><strong>{organization.website ?? 'Sin página web'}</strong></div>
          <div className="detail-item"><span>Descripción</span><strong>{organization.about ?? 'Sin descripción'}</strong></div>
        </div>)}
    </section>
  )
}
