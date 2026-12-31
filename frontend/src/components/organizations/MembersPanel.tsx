import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { formatReportDate } from '../../format'
import { changeMemberRole, inviteMember, removeMember, type Member } from '../../organizations/organizations'
import ActionResult from '../common/ActionResult'
import { useAction } from '../common/useAction'

export default function MembersPanel({ organizationId, members, accountId, canManage, canOperate, onChanged }: {
  organizationId: string
  members: Member[]
  accountId?: string
  /** Owners can remove members at any time. Invitations and roles also need an approved organization and the role. */
  canManage: boolean
  canOperate: boolean
  onChanged: () => void
}) {
  const navigate = useNavigate()
  const action = useAction()
  const [code, setCode] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)

  const remove = (member: Member) => void action.run(async () => {
    await removeMember(organizationId, member.accountId)
    setConfirming(null)
    if (member.accountId === accountId) {
      navigate('/organizations', { replace: true })
      return undefined
    }
    onChanged()
    return 'La cuenta ya no pertenece a la organización.'
  })

  return (
    <section className="stack" aria-labelledby="members-title">
      <h2 className="panel-title" id="members-title">Miembros</h2>
      <p className="helper-text">HuellaMap no muestra nombres ni correos. Cada cuenta se identifica con un código.</p>
      <ActionResult action={action} />
      <ul className="panel-list">
        {members.map((member) => {
          const own = member.accountId === accountId
          return (
            <li className="panel-item" key={member.accountId}>
              <div className="panel-item-heading">
                <strong>{own ? 'Tú' : <>Cuenta <code>{member.accountId.slice(0, 8)}</code></>}</strong>
                <span className="status">{member.role === 'OWNER' ? 'Responsable' : 'Miembro'}</span>
              </div>
              <p>Desde el {formatReportDate(member.joinedAt)}</p>
              {confirming === member.accountId ? (
                <div className="form-actions">
                  <button className="button button-light button-small" type="button" onClick={() => setConfirming(null)}>Cancelar</button>
                  <button className="button button-danger button-small" type="button" disabled={action.busy} onClick={() => remove(member)}>
                    {own ? 'Confirmar que quiero salir' : 'Confirmar que quiero quitarla'}
                  </button>
                </div>
              ) : (
                <div className="card-actions">
                  {canOperate && canManage && (
                    <button className="text-button" type="button" disabled={action.busy} onClick={() => void action.run(async () => {
                      await changeMemberRole(organizationId, member.accountId, member.role === 'OWNER' ? 'MEMBER' : 'OWNER')
                      onChanged()
                      return 'El cambio se guardó.'
                    })}>{member.role === 'OWNER' ? 'Pasar a miembro' : 'Hacer responsable'}</button>
                  )}
                  {(own || canManage) && (
                    <button className="text-button" type="button" onClick={() => setConfirming(member.accountId)}>
                      {own ? 'Salir de la organización' : 'Quitar'}
                    </button>
                  )}
                </div>
              )}
            </li>
          )
        })}
      </ul>
      {canManage && canOperate && (
        <div className="stack">
          <div>
            <button className="button button-light" type="button" disabled={action.busy} onClick={() => void action.run(async () => {
              setCode((await inviteMember(organizationId)).code)
            })}>Crear invitación</button>
          </div>
          {code && (
            <div className="message message-info" role="status">
              <p>Comparte este código con una sola persona. Sirve una vez, durante 7 días, y no se volverá a mostrar.</p>
              <p><code className="secret">{code}</code></p>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
