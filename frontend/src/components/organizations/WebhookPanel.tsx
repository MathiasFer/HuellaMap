import { useState, type FormEvent } from 'react'
import { removeWebhook, saveWebhook } from '../../organizations/organizations'
import ActionResult from '../common/ActionResult'
import { useAction } from '../common/useAction'

export default function WebhookPanel({ organizationId, configured, onChanged }: {
  organizationId: string
  configured: boolean
  onChanged: () => void
}) {
  const [address, setAddress] = useState('')
  const [secret, setSecret] = useState('')
  const action = useAction()
  const submit = (event: FormEvent) => {
    event.preventDefault()
    void action.run(async () => {
      setSecret('')
      setSecret((await saveWebhook(organizationId, address.trim())).secret)
      setAddress('')
      onChanged()
      return 'La dirección se guardó.'
    })
  }
  return (
    <section className="stack form-subsection" aria-labelledby="webhook-title">
      <h2 className="panel-title" id="webhook-title">Avisos a otro sistema</h2>
      <p className="helper-text">
        Opcional. HuellaMap envía un mensaje firmado a esa dirección cuando termina un lote o una exportación.
        {configured ? ' Ya hay una dirección guardada; si guardas otra, la clave cambia.' : ''}
      </p>
      <form className="search-query-row" onSubmit={submit}>
        <label className="field search-query-field"><span>Dirección HTTPS</span>
          <input type="url" value={address} onChange={(event) => setAddress(event.target.value)} pattern="https://.+" maxLength={500} required placeholder="https://" />
        </label>
        <button className="button button-light search-submit" type="submit" disabled={action.busy}>Guardar</button>
      </form>
      {secret && (
        <div className="message message-warning" role="status">
          <p>Guarda esta clave ahora: sirve para comprobar la firma y no se volverá a mostrar.</p>
          <p><code className="secret">{secret}</code></p>
        </div>
      )}
      <ActionResult action={action} />
      {configured && (
        <div>
          <button className="text-button" type="button" disabled={action.busy} onClick={() => void action.run(async () => {
            await removeWebhook(organizationId)
            setSecret('')
            onChanged()
            return 'Los avisos se desactivaron.'
          })}>Desactivar avisos</button>
        </div>
      )}
    </section>
  )
}
