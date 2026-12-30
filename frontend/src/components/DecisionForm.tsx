import { useState, type FormEvent } from 'react'
import type { ReportType, Sex, Species } from '../api'
import ActionResult from './common/ActionResult'
import { useAction } from './common/useAction'
import { hasCoordinates, locationFromReport } from './location/locationState'
import PetLocationPicker from './location/PetLocationPicker'
import {
  ACTION_HELP, ACTION_LABELS, actionsFor, decideExternalPost, readReportId, type DecisionAction, type ExternalPost, type PostChanges,
} from '../moderation/externalPosts'

const UNKNOWN = 'No especificado'

/** What the administrator decides about one post. It starts from what the pipeline proposed and never decides by itself. */
export default function DecisionForm({ post, onDecided }: { post: ExternalPost; onDecided: (message: string) => void }) {
  const found = post.proposal ?? {}
  const [action, setAction] = useState<DecisionAction | ''>('')
  const [note, setNote] = useState('')
  const [reference, setReference] = useState(post.duplicateOf?.kind === 'NATIVE' ? post.duplicateOf.id : '')
  const [type, setType] = useState<ReportType | ''>(found.type ?? '')
  const [species, setSpecies] = useState<Species | ''>(found.species ?? '')
  const [sex, setSex] = useState<Sex>(found.sex ?? 'UNKNOWN')
  const [size, setSize] = useState(found.size ?? '')
  const [ageRange, setAgeRange] = useState(found.ageRange ?? '')
  const [colors, setColors] = useState((found.colors ?? []).join(', '))
  const [description, setDescription] = useState(found.description ?? '')
  const [location, setLocation] = useState(() => locationFromReport(found))
  const decision = useAction()
  const actions = actionsFor(post.state)
  if (actions.length === 0) return <p className="message message-info">Esta publicación ya no admite decisiones.</p>

  // The service can find the report of another external post by itself.
  const resolvable = action === 'ADD_SOURCE' && post.duplicateOf?.kind === 'EXTERNAL'
  const dangerous = action === 'REJECT' || action === 'WITHDRAW'

  const changes = (): PostChanges => {
    const list = colors.split(',').map((color) => color.trim()).filter(Boolean)
    if (list.length > 5 || list.some((color) => color.length > 32)) throw new Error('Indica hasta 5 colores de 32 caracteres como máximo.')
    // The service completes what is missing with the proposal, so a value that was erased must not come back in silence.
    if (hasCoordinates(locationFromReport(found)) && !hasCoordinates(location)) {
      throw new Error('Marca el lugar corregido en el mapa o elige una dirección de la lista.')
    }
    if (found.locality && !location.address.trim()) throw new Error('Escribe el lugar corregido.')
    return {
      type: type || undefined,
      species: species || undefined,
      sex,
      size: size.trim() || UNKNOWN,
      ageRange: ageRange.trim() || UNKNOWN,
      colors: list.length ? list : [UNKNOWN],
      description: description.trim(),
      locality: location.address.trim() || undefined,
      ...(hasCoordinates(location) ? { latitude: location.latitude, longitude: location.longitude } : {}),
    }
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!action) return
    void decision.run(async () => {
      let reportId: string | undefined
      if (action === 'ADD_SOURCE' || action === 'LINK') {
        reportId = readReportId(reference) ?? undefined
        if (reference.trim() ? !reportId : !resolvable) throw new Error('Escribe la dirección o el código del reporte de HuellaMap.')
      }
      await decideExternalPost(post.postId, {
        action,
        revision: post.revision,
        note: note.trim(),
        reportId,
        changes: action === 'PUBLISH' ? changes() : action === 'ADD_SOURCE' && type ? { type } : undefined,
      })
      onDecided(`Decisión guardada: ${ACTION_LABELS[action].toLowerCase()}.`)
    })
  }

  return (
    <form className="search-filters" onSubmit={submit}>
      <h2 className="panel-title">Decisión</h2>
      <fieldset className="search-choice-group"><legend>Qué hacer con esta publicación</legend>
        <div className="search-choices">{actions.map((item) => (
          <label className="search-choice" key={item}>
            <input type="radio" name="action" value={item} checked={action === item} onChange={() => setAction(item)} required />{ACTION_LABELS[item]}
          </label>
        ))}</div>
      </fieldset>
      {action && <p className={dangerous ? 'message message-warning' : 'message message-info'}>{ACTION_HELP[action]}</p>}
      {(action === 'ADD_SOURCE' || action === 'LINK') && (
        <div className="form-grid">
          <label className="field field-wide"><span>Reporte de HuellaMap{resolvable ? ' (opcional)' : ''}</span>
            <input value={reference} onChange={(event) => setReference(event.target.value)} placeholder="Pega la dirección del reporte" required={!resolvable} />
          </label>
          {action === 'ADD_SOURCE' && !found.type && (
            <label className="field"><span>Tipo del caso</span>
              <TypeSelect value={type} onChange={setType} />
            </label>
          )}
        </div>
      )}
      {action === 'PUBLISH' && (
        <div className="form-grid">
          <label className="field"><span>Tipo de reporte</span><TypeSelect value={type} onChange={setType} /></label>
          <label className="field"><span>Especie</span>
            <select value={species} onChange={(event) => setSpecies(event.target.value as Species | '')} required>
              <option value="">Elige una opción</option><option value="DOG">Perro</option><option value="CAT">Gato</option><option value="OTHER">Otro</option>
            </select>
          </label>
          <label className="field"><span>Sexo</span>
            <select value={sex} onChange={(event) => setSex(event.target.value as Sex)}>
              <option value="UNKNOWN">No identificado</option><option value="MALE">Macho</option><option value="FEMALE">Hembra</option>
            </select>
          </label>
          <label className="field"><span>Tamaño</span><input value={size} onChange={(event) => setSize(event.target.value)} maxLength={80} placeholder="No especificado" /></label>
          <label className="field"><span>Edad aproximada</span><input value={ageRange} onChange={(event) => setAgeRange(event.target.value)} maxLength={80} placeholder="No especificado" /></label>
          <label className="field"><span>Colores (separados por coma)</span><input value={colors} onChange={(event) => setColors(event.target.value)} maxLength={170} placeholder="No especificado" /></label>
          <label className="field field-wide"><span>Descripción</span>
            <textarea value={description} onChange={(event) => setDescription(event.target.value)} maxLength={2000} rows={4} required />
          </label>
          <p className="helper-text field-wide">No escribas nombres, teléfonos, correos ni enlaces. El reporte muestra el enlace a la publicación original.</p>
          <div className="field-wide"><PetLocationPicker value={location} onChange={setLocation} disabled={decision.busy} /></div>
        </div>
      )}
      <label className="field"><span>Motivo de la decisión</span>
        <textarea value={note} onChange={(event) => setNote(event.target.value)} maxLength={1000} rows={2} required />
      </label>
      <div className="form-actions">
        <button className={`button ${dangerous ? 'button-danger' : 'button-primary'}`} type="submit" disabled={!action || !note.trim() || decision.busy}>
          {decision.busy ? 'Guardando…' : action ? ACTION_LABELS[action] : 'Elige una decisión'}
        </button>
      </div>
      <ActionResult action={decision} />
    </form>
  )
}

function TypeSelect({ value, onChange }: { value: ReportType | ''; onChange: (type: ReportType | '') => void }) {
  return (
    <select value={value} onChange={(event) => onChange(event.target.value as ReportType | '')} required>
      <option value="">Elige una opción</option><option value="LOST">Perdido</option><option value="SIGHTED">Avistado</option>
      <option value="FOUND">Encontrado</option><option value="ADOPTION">En adopción</option>
    </select>
  )
}
