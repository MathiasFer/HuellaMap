import { useEffect, useState, type FormEvent } from 'react'
import type { User } from 'oidc-client-ts'
import {
  analyzeImage,
  closeReport,
  createReport,
  getReport,
  listMyReports,
  listReports,
  reportTypeLabel,
  speciesLabel,
  updateReport,
  type ClosureReason,
  type ImageAnalysis,
  type Report,
  type ReportPayload,
  type ReportType,
  type Sex,
  type Species,
} from './api'
import { signIn, signOut, userManager } from './auth'
import { getCurrentCoordinates, type Coordinates } from './adapters/geolocation'
import { createImagePreview, releaseImagePreview } from './adapters/imageSelection'
import './App.css'

type Screen = 'public' | 'mine' | 'detail' | 'form'

let signinCallbackTask: Promise<User | null> | null = null

function completeSignin(): Promise<User | null> {
  if (!signinCallbackTask) {
    signinCallbackTask = userManager.signinCallback().then((loaded) => loaded ?? null)
  }
  return signinCallbackTask
}

function friendlyDate(value: string): string {
  return new Intl.DateTimeFormat('es-EC', { dateStyle: 'medium' }).format(new Date(value))
}

function defaultDate(): string {
  const date = new Date()
  date.setDate(date.getDate() + 30)
  return date.toISOString().slice(0, 10)
}

function toDateInput(value?: string): string {
  return value ? new Date(value).toISOString().slice(0, 10) : defaultDate()
}

function App() {
  const [user, setUser] = useState<User | null>(null)
  const [authLoading, setAuthLoading] = useState(true)
  const [screen, setScreen] = useState<Screen>('public')
  const [reports, setReports] = useState<Report[]>([])
  const [selected, setSelected] = useState<Report | null>(null)
  const [editing, setEditing] = useState<Report | null>(null)
  const [returnScreen, setReturnScreen] = useState<'public' | 'mine'>('public')
  const [loading, setLoading] = useState(true)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [detailLoading, setDetailLoading] = useState(false)
  const [closeTarget, setCloseTarget] = useState<Report | null>(null)

  useEffect(() => {
    let active = true
    const handleUserLoaded = (loaded: User) => {
      if (active) setUser(loaded)
    }
    const handleUserUnloaded = () => {
      if (active) {
        setUser(null)
        setLoading(true)
        setScreen('public')
      }
    }
    userManager.events.addUserLoaded(handleUserLoaded)
    userManager.events.addUserUnloaded(handleUserUnloaded)

    const initialize = async () => {
      try {
        if (window.location.pathname === '/oidc/callback') {
          const loaded = await completeSignin()
          window.history.replaceState({}, document.title, '/')
          if (active) setUser(loaded)
        } else {
          const loaded = await userManager.getUser()
          if (active) setUser(loaded)
        }
      } catch {
        if (active) setError('No se pudo completar el inicio de sesión. Inténtalo nuevamente.')
        window.history.replaceState({}, document.title, '/')
      } finally {
        if (active) setAuthLoading(false)
      }
    }
    void initialize()

    return () => {
      active = false
      userManager.events.removeUserLoaded(handleUserLoaded)
      userManager.events.removeUserUnloaded(handleUserUnloaded)
    }
  }, [])

  useEffect(() => {
    if (screen !== 'public' && screen !== 'mine') return
    if (screen === 'mine' && !user) return
    let active = true
    const load = screen === 'mine' ? listMyReports : listReports
    void load()
      .then((items) => {
        if (active) setReports(items)
      })
      .catch((cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : 'No se pudieron cargar los reportes.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [screen, user])

  const openDetail = async (report: Report) => {
    setReturnScreen(screen === 'mine' ? 'mine' : 'public')
    setSelected(report)
    setScreen('detail')
    setDetailLoading(true)
    setError('')
    try {
      setSelected(await getReport(report.id))
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'No se pudo abrir el reporte.')
    } finally {
      setDetailLoading(false)
    }
  }

  const openForm = (report?: Report) => {
    setEditing(report ?? null)
    setError('')
    setNotice('')
    setScreen('form')
  }

  const showReports = (next: 'public' | 'mine') => {
    setLoading(true)
    setError('')
    setScreen(next)
  }

  const handleSignIn = () => {
    void signIn().catch((cause: unknown) => {
      setError(cause instanceof Error ? cause.message : 'No se pudo iniciar sesión.')
    })
  }

  const handleSignOut = () => {
    void signOut().catch((cause: unknown) => {
      setError(cause instanceof Error ? cause.message : 'No se pudo cerrar la sesión.')
    })
  }

  const handleSaved = (message: string) => {
    setNotice(message)
    setLoading(true)
    setScreen(editing ? 'mine' : 'public')
    setEditing(null)
  }

  const handleClose = async (reason: ClosureReason, note: string) => {
    if (!closeTarget) return
    setLoading(true)
    setError('')
    try {
      await closeReport(closeTarget.id, reason, note)
      setCloseTarget(null)
      setNotice('El reporte se cerró correctamente.')
      setScreen('mine')
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'No se pudo cerrar el reporte.')
    } finally {
      setLoading(false)
    }
  }

  const displayName =
    (user?.profile.name as string | undefined) ||
    (user?.profile.preferred_username as string | undefined) ||
    'Mi cuenta'

  return (
    <div className="app-shell">
      <header className="site-header">
        <button className="brand" type="button" onClick={() => showReports('public')} aria-label="Ir al inicio">
          <span className="brand-mark" aria-hidden="true">H</span>
          <span>Huella<span className="brand-accent">Map</span></span>
        </button>
        <nav className="main-nav" aria-label="Navegación principal">
          <button className={screen === 'public' ? 'nav-link active' : 'nav-link'} onClick={() => showReports('public')}>
            Reportes
          </button>
          {user && (
            <button className={screen === 'mine' ? 'nav-link active' : 'nav-link'} onClick={() => showReports('mine')}>
              Mis reportes
            </button>
          )}
        </nav>
        <div className="header-actions">
          {user ? (
            <>
              <span className="account-name">{displayName}</span>
              <button className="button button-light button-small" onClick={handleSignOut}>Salir</button>
            </>
          ) : (
            <button className="button button-light button-small" onClick={handleSignIn}>Iniciar sesión</button>
          )}
          <button className="button button-primary button-small" onClick={() => user ? openForm() : handleSignIn()}>
            Publicar reporte
          </button>
        </div>
      </header>

      <main>
        {screen === 'public' && (
          <>
            <section className="hero">
              <div className="hero-copy">
                <p className="eyebrow">CUIDAMOS A QUIENES NOS ACOMPAÑAN</p>
                <h1>Una huella puede<br /><span>volver a casa.</span></h1>
                <p className="hero-intro">Ayúdanos a reunir mascotas con sus familias y a encontrarles un hogar lleno de cariño.</p>
                <button className="button button-primary" onClick={() => user ? openForm() : handleSignIn()}>
                  Crear un reporte <span aria-hidden="true">→</span>
                </button>
              </div>
              <div className="hero-art" aria-label="Ilustración de una mascota" role="img">
                <span className="sun-shape" />
                <span className="paw paw-one">✦</span>
                <span className="pet-face"><span className="ear ear-left" /><span className="ear ear-right" /><span className="eyes"><i /><i /></span><span className="muzzle"><i /></span></span>
                <span className="hero-caption">Juntos, cada encuentro cuenta.</span>
              </div>
            </section>
            <section className="content-section">
              <div className="section-heading">
                <div>
                  <p className="eyebrow">COMUNIDAD HUELLAMAP</p>
                  <h2>Reportes recientes</h2>
                </div>
                <span className="result-count">{reports.length} reportes</span>
              </div>
              {error && <p className="message message-error" role="alert">{error}</p>}
              <ReportList reports={reports} loading={loading} onSelect={openDetail} />
            </section>
          </>
        )}

        {screen === 'mine' && (
          <section className="content-section page-section">
            <div className="section-heading">
              <div>
                <p className="eyebrow">TU ACTIVIDAD</p>
                <h1 className="page-title">Mis reportes</h1>
              </div>
              <button className="button button-primary" onClick={() => openForm()}>+ Nuevo reporte</button>
            </div>
            {notice && <p className="message message-success" role="status">{notice}</p>}
            {error && <p className="message message-error" role="alert">{error}</p>}
            <ReportList
              reports={reports}
              loading={loading}
              onSelect={openDetail}
              onEdit={(report) => openForm(report)}
              onClose={setCloseTarget}
            />
          </section>
        )}

        {screen === 'detail' && selected && (
          <section className="content-section page-section">
            <button className="back-link" onClick={() => showReports(returnScreen)}>
              ← Volver a reportes
            </button>
            {detailLoading ? <p className="empty-state">Cargando reporte…</p> : (
              <article className="detail-card">
                <div className="detail-topline">
                  <span className={`tag tag-${selected.type.toLowerCase()}`}>{reportTypeLabel(selected.type)}</span>
                  <span className={`status status-${selected.status.toLowerCase()}`}>{statusLabel(selected.status)}</span>
                </div>
                <h1>{speciesLabel(selected.species)} {selected.sex === 'UNKNOWN' ? '' : `· ${sexLabel(selected.sex)}`}</h1>
                <p className="detail-description">{selected.description}</p>
                <div className="detail-grid">
                  <DetailItem label="Tamaño" value={selected.size} />
                  <DetailItem label="Edad aproximada" value={selected.ageRange} />
                  <DetailItem label="Colores" value={selected.colors.join(', ')} />
                  <DetailItem label="Ubicación" value={selected.locality || coordinateLabel(selected)} />
                  <DetailItem label="Publicado" value={friendlyDate(selected.createdAt)} />
                  <DetailItem label="Vigente hasta" value={friendlyDate(selected.validUntil)} />
                </div>
                {selected.images.length > 0 && (
                  <p className="private-image-note">Este reporte incluye una fotografía. Las imágenes se mantienen privadas para proteger a sus titulares.</p>
                )}
                {user && selected.publisherId === user.profile.sub && selected.status === 'PUBLISHED' && (
                  <div className="detail-actions">
                    <button className="button button-light" onClick={() => openForm(selected)}>Editar reporte</button>
                    <button className="button button-danger" onClick={() => setCloseTarget(selected)}>Cerrar reporte</button>
                  </div>
                )}
              </article>
            )}
            {error && <p className="message message-error" role="alert">{error}</p>}
          </section>
        )}

        {screen === 'form' && (
          <section className="content-section page-section">
            <button className="back-link" onClick={() => showReports(editing ? 'mine' : 'public')}>← Volver</button>
            <ReportEditor
              key={editing?.id ?? 'new'}
              report={editing}
              onCancel={() => setScreen(editing ? 'mine' : 'public')}
              onSaved={handleSaved}
            />
            {error && <p className="message message-error" role="alert">{error}</p>}
          </section>
        )}
      </main>

      {closeTarget && (
        <CloseDialog
          report={closeTarget}
          busy={loading}
          onCancel={() => setCloseTarget(null)}
          onClose={(reason, note) => void handleClose(reason, note)}
        />
      )}

      <footer className="site-footer">
        <span className="footer-brand">Huella<span className="brand-accent">Map</span></span>
        <span>Una comunidad que deja huella.</span>
      </footer>
      {authLoading && <div className="auth-loading" role="status">Conectando con HuellaMap…</div>}
    </div>
  )
}

function statusLabel(status: Report['status']): string {
  if (status === 'PUBLISHED') return 'Activo'
  if (status === 'CLOSED') return 'Cerrado'
  return 'Retirado'
}

function sexLabel(sex: Sex): string {
  if (sex === 'MALE') return 'Macho'
  if (sex === 'FEMALE') return 'Hembra'
  return 'No identificado'
}

function coordinateLabel(report: Report): string {
  return report.latitude === null || report.longitude === null
    ? 'No especificada'
    : `${report.latitude.toFixed(3)}, ${report.longitude.toFixed(3)}`
}

function ReportList({
  reports,
  loading,
  onSelect,
  onEdit,
  onClose,
}: {
  reports: Report[]
  loading: boolean
  onSelect: (report: Report) => void
  onEdit?: (report: Report) => void
  onClose?: (report: Report) => void
}) {
  if (loading) return <p className="empty-state">Cargando reportes…</p>
  if (reports.length === 0) return <p className="empty-state">Todavía no hay reportes para mostrar.</p>
  return (
    <div className="report-grid">
      {reports.map((report) => (
        <article className="report-card" key={report.id}>
          <button className="report-card-main" onClick={() => onSelect(report)}>
            <div className={`card-illustration animal-${report.species.toLowerCase()}`} aria-hidden="true">
              <span>{report.species === 'DOG' ? '🐕' : report.species === 'CAT' ? '🐈' : '🐾'}</span>
            </div>
            <div className="card-content">
              <div className="card-meta">
                <span className={`tag tag-${report.type.toLowerCase()}`}>{reportTypeLabel(report.type)}</span>
                <span className={`status status-${report.status.toLowerCase()}`}>{statusLabel(report.status)}</span>
              </div>
              <h3>{speciesLabel(report.species)} {report.sex === 'UNKNOWN' ? '' : `· ${sexLabel(report.sex)}`}</h3>
              <p>{report.description}</p>
              <div className="card-bottom">
                <span>⌖ {report.locality || 'Ubicación no especificada'}</span>
                <span>{friendlyDate(report.createdAt)}</span>
              </div>
            </div>
          </button>
          {onEdit && onClose && report.status === 'PUBLISHED' && (
            <div className="card-actions">
              <button className="text-button" onClick={() => onEdit(report)}>Editar</button>
              <button className="text-button" onClick={() => onClose(report)}>Cerrar</button>
            </div>
          )}
        </article>
      ))}
    </div>
  )
}

function DetailItem({ label, value }: { label: string; value: string }) {
  return <div className="detail-item"><span>{label}</span><strong>{value || 'No especificado'}</strong></div>
}

function ReportEditor({
  report,
  onCancel,
  onSaved,
}: {
  report: Report | null
  onCancel: () => void
  onSaved: (message: string) => void
}) {
  const [type, setType] = useState<ReportType>(report?.type ?? 'LOST')
  const [species, setSpecies] = useState<Species | 'UNKNOWN'>(report?.species ?? 'DOG')
  const [sex, setSex] = useState<Sex>(report?.sex ?? 'UNKNOWN')
  const [size, setSize] = useState(report?.size ?? '')
  const [ageRange, setAgeRange] = useState(report?.ageRange ?? '')
  const [colors, setColors] = useState(report?.colors.join(', ') ?? '')
  const [description, setDescription] = useState(report?.description ?? '')
  const [locality, setLocality] = useState(report?.locality ?? '')
  const [validUntil, setValidUntil] = useState(toDateInput(report?.validUntil))
  const [coordinates, setCoordinates] = useState<Coordinates | null>(null)
  const [locationMessage, setLocationMessage] = useState('')
  const [locationBusy, setLocationBusy] = useState(false)
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState('')
  const [analyzing, setAnalyzing] = useState(false)
  const [analysisMessage, setAnalysisMessage] = useState('')
  const [analysisError, setAnalysisError] = useState('')
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')

  useEffect(() => {
    if (!preview) return
    return () => releaseImagePreview(preview)
  }, [preview])

  useEffect(() => {
    if (!file) return
    const controller = new AbortController()
    void analyzeImage(file, controller.signal)
      .then((analysis: ImageAnalysis) => {
        if (controller.signal.aborted) return
        setSpecies(isSpecies(analysis.species) ? analysis.species : 'UNKNOWN')
        setSex(isSex(analysis.sex) ? analysis.sex : 'UNKNOWN')
        setSize(analysis.size)
        setAgeRange(analysis.ageRange)
        setColors(analysis.colors.join(', '))
        setDescription(analysis.description)
        setAnalysisMessage(
          analysis.humanReviewRequired
            ? `Sugerencias listas (${Math.round(analysis.confidence * 100)}% de confianza). Revisa cada campo antes de publicar.`
            : 'Sugerencias listas. Puedes editar todos los campos antes de publicar.',
        )
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return
        setAnalysisMessage('')
        setAnalysisError(cause instanceof Error ? cause.message : 'No se pudo analizar la imagen.')
      })
      .finally(() => {
        if (!controller.signal.aborted) setAnalyzing(false)
      })
    return () => {
      controller.abort()
    }
  }, [file])

  const selectImage = (nextFile: File | null) => {
    setFile(nextFile)
    setPreview(nextFile ? createImagePreview(nextFile) : '')
    setAnalyzing(Boolean(nextFile))
    setAnalysisError('')
    setAnalysisMessage(nextFile ? 'Analizando fotografía…' : '')
  }

  const captureLocation = async () => {
    setLocationBusy(true)
    setLocationMessage('')
    try {
      const current = await getCurrentCoordinates()
      setCoordinates(current)
      setLocationMessage('Ubicación agregada. Se publica con precisión reducida para proteger tu privacidad.')
    } catch (cause) {
      setLocationMessage(cause instanceof Error ? cause.message : 'No se pudo obtener la ubicación. Puedes continuar sin ella.')
    } finally {
      setLocationBusy(false)
    }
  }

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setFormError('')
    if (species === 'UNKNOWN') {
      setFormError('El análisis no pudo identificar la especie. Selecciónala manualmente para continuar.')
      return
    }
    const payload: ReportPayload = {
      species,
      sex,
      size: size.trim(),
      ageRange: ageRange.trim(),
      colors: colors.split(',').map((color) => color.trim()).filter(Boolean),
      description: description.trim(),
      validUntil: new Date(`${validUntil}T23:59:59`).toISOString(),
      locality: locality.trim() || null,
    }
    if (coordinates) {
      payload.latitude = coordinates.latitude
      payload.longitude = coordinates.longitude
      payload.locationAccuracyMeters = coordinates.accuracy
    }
    setSaving(true)
    try {
      if (report) {
        await updateReport(report.id, payload)
        onSaved('Los cambios se guardaron correctamente.')
      } else {
        await createReport({ ...payload, type }, file ?? undefined)
        onSaved('Tu reporte se publicó correctamente.')
      }
    } catch (cause) {
      setFormError(cause instanceof Error ? cause.message : 'No se pudo guardar el reporte.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="editor-card" onSubmit={(event) => void submit(event)}>
      <div className="editor-heading">
        <p className="eyebrow">{report ? 'ACTUALIZA LA INFORMACIÓN' : 'AYÚDANOS A COMPARTIRLO'}</p>
        <h1>{report ? 'Editar reporte' : 'Publicar un reporte'}</h1>
        <p>Completa la información que tengas. La ubicación es opcional.</p>
      </div>
      {formError && <p className="message message-error" role="alert">{formError}</p>}
      <div className="form-grid">
        <label className="field">
          <span>Tipo de reporte</span>
          <select value={type} onChange={(event) => setType(event.target.value as ReportType)} disabled={!!report}>
            <option value="LOST">Mascota perdida</option>
            <option value="SIGHTED">Mascota avistada</option>
            <option value="FOUND">Mascota encontrada</option>
            <option value="ADOPTION">En adopción</option>
          </select>
        </label>
        <label className="field">
          <span>Especie</span>
          <select value={species} onChange={(event) => setSpecies(event.target.value as Species | 'UNKNOWN')} required>
            {species === 'UNKNOWN' && <option value="UNKNOWN">Sin identificar — selecciona una</option>}
            <option value="DOG">Perro</option><option value="CAT">Gato</option><option value="OTHER">Otro</option>
          </select>
        </label>
        <label className="field">
          <span>Sexo</span>
          <select value={sex} onChange={(event) => setSex(event.target.value as Sex)}>
            <option value="UNKNOWN">No identificado</option><option value="MALE">Macho</option><option value="FEMALE">Hembra</option>
          </select>
        </label>
        <label className="field"><span>Tamaño</span><input value={size} onChange={(event) => setSize(event.target.value)} maxLength={80} required placeholder="Ej. mediano" /></label>
        <label className="field"><span>Edad aproximada</span><input value={ageRange} onChange={(event) => setAgeRange(event.target.value)} maxLength={80} required placeholder="Ej. adulto" /></label>
        <label className="field"><span>Colores (separados por coma)</span><input value={colors} onChange={(event) => setColors(event.target.value)} maxLength={164} required placeholder="Ej. café, blanco" /></label>
        <label className="field field-wide"><span>Descripción</span><textarea value={description} onChange={(event) => setDescription(event.target.value)} maxLength={2000} rows={4} required placeholder="Describe sus características y cualquier detalle útil." /></label>
        <label className="field"><span>Sector o localidad (opcional)</span><input value={locality} onChange={(event) => setLocality(event.target.value)} maxLength={100} placeholder="Ej. La Floresta, Quito" /></label>
        <label className="field"><span>Vigente hasta</span><input type="date" value={validUntil} onChange={(event) => setValidUntil(event.target.value)} required /></label>
      </div>

      {!report && (
        <section className="form-subsection">
          <h2>Fotografía</h2>
          <p>Selecciona una imagen o toma una foto. El análisis es una sugerencia editable.</p>
          <label className="file-picker">
            <input type="file" accept="image/*" capture="environment" onChange={(event) => selectImage(event.target.files?.[0] ?? null)} />
            <span aria-hidden="true">＋</span> Elegir o tomar fotografía
          </label>
          {preview && <img className="image-preview" src={preview} alt="Vista previa de la fotografía seleccionada" />}
          {analyzing && <p className="message message-info" role="status"><span className="spinner" /> Analizando imagen con HuellaMap…</p>}
          {analysisMessage && !analyzing && <p className="message message-info" role="status">{analysisMessage}</p>}
          {analysisError && <p className="message message-warning" role="status">No se pudo analizar la fotografía: {analysisError} Puedes completar el reporte manualmente.</p>}
        </section>
      )}

      <section className="form-subsection">
        <h2>Ubicación</h2>
        <p>Permite que el navegador comparta tu ubicación. Si no está disponible, publica sin coordenadas.</p>
        <button className="button button-light" type="button" disabled={locationBusy} onClick={() => void captureLocation()}>
          {locationBusy ? 'Obteniendo ubicación…' : coordinates ? 'Actualizar ubicación' : 'Usar mi ubicación'}
        </button>
        {coordinates && <span className="location-value">Ubicación lista</span>}
        {locationMessage && <p className="helper-text" role="status">{locationMessage}</p>}
      </section>

      <div className="form-actions">
        <button className="button button-light" type="button" onClick={onCancel}>Cancelar</button>
        <button className="button button-primary" type="submit" disabled={saving || analyzing}>
          {saving ? 'Guardando…' : report ? 'Guardar cambios' : 'Publicar reporte'}
        </button>
      </div>
    </form>
  )
}

function isSpecies(value: string): value is Species {
  return value === 'DOG' || value === 'CAT' || value === 'OTHER'
}

function isSex(value: string): value is Sex {
  return value === 'MALE' || value === 'FEMALE' || value === 'UNKNOWN'
}

function CloseDialog({
  report,
  busy,
  onCancel,
  onClose,
}: {
  report: Report
  busy: boolean
  onCancel: () => void
  onClose: (reason: ClosureReason, note: string) => void
}) {
  const [reason, setReason] = useState<ClosureReason>('REUNITED')
  const [note, setNote] = useState('')
  return (
    <div className="modal-backdrop" role="presentation">
      <form className="modal-card" onSubmit={(event) => { event.preventDefault(); onClose(reason, note) }}>
        <p className="eyebrow">CERRAR REPORTE</p>
        <h2>{speciesLabel(report.species)}</h2>
        <label className="field"><span>Motivo</span>
          <select value={reason} onChange={(event) => setReason(event.target.value as ClosureReason)}>
            <option value="REUNITED">Se reunió con su familia</option>
            <option value="ADOPTED">Fue adoptado</option>
            <option value="EXPIRED">El reporte ya no está vigente</option>
          </select>
        </label>
        <label className="field"><span>Nota (opcional)</span><textarea value={note} onChange={(event) => setNote(event.target.value)} maxLength={1000} rows={3} /></label>
        <div className="form-actions">
          <button className="button button-light" type="button" onClick={onCancel}>Cancelar</button>
          <button className="button button-danger" disabled={busy}>{busy ? 'Cerrando…' : 'Cerrar reporte'}</button>
        </div>
      </form>
    </div>
  )
}

export default App
