import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import ActionResult from '../components/common/ActionResult'
import { LoadError, Loading } from '../components/common/ServiceStates'
import { useAction } from '../components/common/useAction'
import { useResource } from '../components/common/useResource'
import ProfileForm from '../components/organizations/ProfileForm'
import { acceptInvitation, applyOrganization, KIND_LABELS, myOrganizations, STATUS_LABELS } from '../organizations/organizations'

/** Any account can apply or accept an invitation. The operations of an organization live in its own page. */
export default function OrganizationsPage() {
  const navigate = useNavigate()
  const organizations = useResource('mine', myOrganizations)
  const application = useAction()
  const invitation = useAction()
  const [code, setCode] = useState('')
  const pending = organizations.data?.some((organization) => organization.status === 'PENDING')

  const accept = (event: FormEvent) => {
    event.preventDefault()
    void invitation.run(async () => {
      const organization = await acceptInvitation(code.trim())
      navigate(`/organizations/${organization.id}`)
    })
  }

  return (
    <section className="content-section page-section">
      <div className="section-heading"><div>
        <p className="eyebrow">REFUGIOS Y GRUPOS</p>
        <h1 className="page-title">Organizaciones</h1>
      </div></div>
      {organizations.cause ? <LoadError cause={organizations.cause} onRetry={organizations.reload} organization /> : null}
      {!organizations.data && !organizations.cause && <Loading>Cargando organizaciones…</Loading>}
      {organizations.data && (
        <div className="stack">
          {organizations.data.length === 0
            ? <p className="empty-state">Todavía no perteneces a ninguna organización.</p>
            : (
              <ul className="panel-list">
                {organizations.data.map((organization) => (
                  <li className="panel-item" key={organization.id}>
                    <div className="panel-item-heading">
                      <Link to={`/organizations/${organization.id}`}><strong>{organization.name}</strong></Link>
                      <span className="status">{STATUS_LABELS[organization.status]}</span>
                    </div>
                    <p>{KIND_LABELS[organization.kind]} · {organization.locality}</p>
                  </li>
                ))}
              </ul>
            )}
          <section className="search-filters">
            <h2 className="panel-title">Tengo una invitación</h2>
            <form className="search-query-row" onSubmit={accept}>
              <label className="field search-query-field"><span>Código de invitación</span>
                <input value={code} onChange={(event) => setCode(event.target.value)} maxLength={100} required autoComplete="off" />
              </label>
              <button className="button button-light search-submit" type="submit" disabled={invitation.busy}>Unirme</button>
            </form>
            <ActionResult action={invitation} />
          </section>
          <section className="search-filters">
            <h2 className="panel-title">Registrar una organización</h2>
            {pending
              ? <p className="message message-info">Ya tienes una solicitud en revisión. Podrás enviar otra cuando un administrador responda.</p>
              : <>
                <p className="helper-text">Un administrador de HuellaMap revisará la solicitud antes de que puedas publicar por lotes o exportar.</p>
                <ProfileForm busy={application.busy} submitLabel="Enviar solicitud" onSubmit={(profile) => void application.run(async () => {
                  const organization = await applyOrganization(profile)
                  navigate(`/organizations/${organization.id}`)
                })} />
                <ActionResult action={application} />
              </>}
          </section>
        </div>
      )}
    </section>
  )
}
