import { useState } from 'react'
import AdminLayout from '../components/AdminLayout'
import ActionResult from '../components/common/ActionResult'
import { LoadError, Loading, Pager } from '../components/common/ServiceStates'
import { useAction } from '../components/common/useAction'
import { useResource } from '../components/common/useResource'
import { formatReportDate } from '../format'
import {
  decideOrganization, KIND_LABELS, listOrganizations, PAGE_SIZE, STATUS_LABELS, type Organization, type OrganizationStatus,
} from '../organizations/organizations'

const NEXT: Record<OrganizationStatus, { status: OrganizationStatus; label: string; danger?: boolean }[]> = {
  PENDING: [{ status: 'REJECTED', label: 'Rechazar', danger: true }, { status: 'APPROVED', label: 'Aprobar' }],
  APPROVED: [{ status: 'SUSPENDED', label: 'Suspender', danger: true }],
  SUSPENDED: [{ status: 'APPROVED', label: 'Volver a aprobar' }],
  REJECTED: [],
}

function OrganizationItem({ organization, onDecided }: { organization: Organization; onDecided: (message: string) => void }) {
  const [reason, setReason] = useState('')
  const action = useAction()
  const options = NEXT[organization.status]
  const website = /^https?:\/\//i.test(organization.website ?? '') ? organization.website! : null
  return (
    <li className="panel-item">
      <div className="panel-item-heading"><strong>{organization.name}</strong><span className="status">{STATUS_LABELS[organization.status]}</span></div>
      <p>{KIND_LABELS[organization.kind]} · {organization.locality} · Solicitud del {formatReportDate(organization.createdAt)}</p>
      {website && <p><a href={website} target="_blank" rel="noopener noreferrer nofollow">{website}</a></p>}
      {organization.about && <p>{organization.about}</p>}
      {options.length > 0 && (
        <>
          <label className="field"><span>Motivo de la decisión</span>
            <input value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} />
          </label>
          <div className="form-actions">
            {options.map((option) => (
              <button key={option.status} type="button" className={`button button-small ${option.danger ? 'button-danger' : 'button-primary'}`}
                disabled={action.busy || !reason.trim()} onClick={() => void action.run(async () => {
                  await decideOrganization(organization.id, option.status, reason.trim())
                  onDecided(`${organization.name}: ${STATUS_LABELS[option.status].toLowerCase()}.`)
                })}>{option.label}</button>
            ))}
          </div>
          <ActionResult action={action} />
        </>
      )}
    </li>
  )
}

function Organizations() {
  const [status, setStatus] = useState<OrganizationStatus>('PENDING')
  const [page, setPage] = useState(0)
  const [notice, setNotice] = useState('')
  const organizations = useResource(`${status}:${page}`, (signal) => listOrganizations(status, page, signal))
  return (
    <div className="stack">
      <p className="helper-text">Aprobar una organización no cambia su cuenta: el rol de organización se asigna aparte, en Keycloak.</p>
      <label className="field admin-filter"><span>Estado</span>
        <select value={status} onChange={(event) => { setStatus(event.target.value as OrganizationStatus); setPage(0); setNotice('') }}>
          {Object.entries(STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      {notice && <p className="message message-success" role="status">{notice}</p>}
      {organizations.cause ? <LoadError cause={organizations.cause} onRetry={organizations.reload} organization /> : null}
      {!organizations.data && !organizations.cause && <Loading>Cargando organizaciones…</Loading>}
      {organizations.data?.length === 0 && <p className="empty-state">No hay organizaciones en este estado.</p>}
      {organizations.data && organizations.data.length > 0 && (
        <ul className="panel-list">
          {organizations.data.map((organization) => (
            <OrganizationItem key={organization.id} organization={organization} onDecided={(message) => { setNotice(message); organizations.reload() }} />
          ))}
        </ul>
      )}
      {organizations.data && <Pager page={page} count={organizations.data.length} size={PAGE_SIZE} onPage={setPage} />}
    </div>
  )
}

export default function AdminOrganizationsPage() {
  return <AdminLayout title="Solicitudes de organizaciones"><Organizations /></AdminLayout>
}
