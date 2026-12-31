import { useState } from 'react'
import { KIND_LABELS, type OrganizationKind, type OrganizationProfile } from '../../organizations/organizations'

export default function ProfileForm({ profile, identityLocked = false, busy, submitLabel, onSubmit }: {
  profile?: OrganizationProfile
  /** The approved name and kind cannot change. */
  identityLocked?: boolean
  busy: boolean
  submitLabel: string
  onSubmit: (profile: OrganizationProfile) => void
}) {
  const [name, setName] = useState(profile?.name ?? '')
  const [kind, setKind] = useState<OrganizationKind>(profile?.kind ?? 'SHELTER')
  const [locality, setLocality] = useState(profile?.locality ?? '')
  const [website, setWebsite] = useState(profile?.website ?? '')
  const [about, setAbout] = useState(profile?.about ?? '')
  return (
    <form onSubmit={(event) => {
      event.preventDefault()
      onSubmit({ name: name.trim(), kind, locality: locality.trim(), website: website.trim() || null, about: about.trim() || null })
    }}>
      <div className="form-grid">
        <label className="field"><span>Nombre</span>
          <input value={name} onChange={(event) => setName(event.target.value)} maxLength={120} required disabled={identityLocked} />
        </label>
        <label className="field"><span>Tipo de organización</span>
          <select value={kind} onChange={(event) => setKind(event.target.value as OrganizationKind)} disabled={identityLocked}>
            {Object.entries(KIND_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label className="field"><span>Ciudad o localidad</span>
          <input value={locality} onChange={(event) => setLocality(event.target.value)} maxLength={100} required />
        </label>
        <label className="field"><span>Página web (opcional)</span>
          <input type="url" value={website} onChange={(event) => setWebsite(event.target.value)} maxLength={200} pattern="https?://.+" placeholder="https://" />
        </label>
        <label className="field field-wide"><span>Qué hace la organización (opcional)</span>
          <textarea value={about} onChange={(event) => setAbout(event.target.value)} maxLength={1000} rows={3} />
        </label>
      </div>
      {identityLocked && <p className="helper-text">El nombre y el tipo ya se aprobaron y no se pueden cambiar.</p>}
      <div className="form-actions">
        <button className="button button-primary" type="submit" disabled={busy}>{busy ? 'Guardando…' : submitLabel}</button>
      </div>
    </form>
  )
}
