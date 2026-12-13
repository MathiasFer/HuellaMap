import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  analyzeImage,
  ApiError,
  createReport,
  speciesLabel,
  updateReport,
  type ClosureReason,
  type OwnerClosureReason,
  type Report,
  type ReportPayload,
  type ReportType,
  type Sex,
  type Species,
} from '../../api'
import { createImagePreview, releaseImagePreview } from '../../adapters/imageSelection'
import PetLocationPicker from '../location/PetLocationPicker'
import {
  locationFromReport,
  type PetLocationValue,
} from '../location/locationState'
import {
  buildCreateReportPayload,
  buildLocationFields,
  PHOTO_PUBLICATION_CONSENT_LABEL,
  validateReportForm,
} from './reportFormState'

function analysisErrorMessage(cause: unknown): string {
  if (cause instanceof ApiError) {
    if (cause.status === 429) return 'Alcanzaste el límite temporal de análisis.'
    if (cause.status === 400 || cause.status === 413) return 'La fotografía no tiene un formato o tamaño compatible con el análisis.'
    if (cause.status === 401 || cause.status === 403) return 'Tu sesión no permite solicitar el análisis.'
  }
  return 'El análisis no está disponible en este momento.'
}

export function ReportEditor({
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
  const [breed, setBreed] = useState(report?.breed ?? '')
  const [suggestedBreed, setSuggestedBreed] = useState<string | null>(null)
  const [ageRange, setAgeRange] = useState(report?.ageRange ?? '')
  const [colors, setColors] = useState(report?.colors.join(', ') ?? '')
  const [description, setDescription] = useState(report?.description ?? '')
  const [location, setLocation] = useState<PetLocationValue>(() => locationFromReport(report))
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState('')
  const [publishImage, setPublishImage] = useState(false)
  const [analyzing, setAnalyzing] = useState(false)
  const [analysisMessage, setAnalysisMessage] = useState('')
  const [analysisError, setAnalysisError] = useState('')
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')
  const analysisRequest = useRef<AbortController | null>(null)
  const speciesEdited = useRef(false)
  const [analysisComplete, setAnalysisComplete] = useState(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (!preview) return
    return () => releaseImagePreview(preview)
  }, [preview])

  useEffect(() => () => analysisRequest.current?.abort(), [])

  const requestAnalysis = async () => {
    if (!file || analysisRequest.current || analysisComplete) return
    const controller = new AbortController()
    analysisRequest.current = controller
    setAnalyzing(true)
    setAnalysisError('')
    setAnalysisMessage('')
    try {
      const analysis = await analyzeImage(file, controller.signal)
      if (controller.signal.aborted) return
      setAnalysisComplete(true)
      if (!analysis.animalPresent) {
        setAnalysisMessage('No se identificó un animal en la fotografía. Puedes completar el reporte manualmente.')
        return
      }
      setSuggestedBreed(analysis.breed)
      if (!speciesEdited.current && analysis.species !== 'UNKNOWN') setSpecies(analysis.species)
      setSize((current) => current.trim() ? current : analysis.size ?? '')
      setAgeRange((current) => current.trim() ? current : analysis.ageRange ?? '')
      setColors((current) => current.trim() ? current : analysis.colors.join(', '))
      setDescription((current) => current.trim() ? current : analysis.description ?? '')
      setAnalysisMessage('Sugerencias listas. Revisa y edita los campos antes de publicar.')
    } catch (cause) {
      if (controller.signal.aborted) return
      setAnalysisError(analysisErrorMessage(cause))
    } finally {
      if (analysisRequest.current === controller) {
        analysisRequest.current = null
        setAnalyzing(false)
      }
    }
  }

  const cancelAnalysis = () => {
    analysisRequest.current?.abort()
    analysisRequest.current = null
    setAnalyzing(false)
  }

  const selectImage = (nextFile: File | null) => {
    cancelAnalysis()
    setSuggestedBreed(null)
    setFile(nextFile)
    setPreview(nextFile ? createImagePreview(nextFile) : '')
    setPublishImage(false)
    setAnalysisComplete(false)
    setAnalysisError('')
    setAnalysisMessage('')
    if (!nextFile && fileInputRef.current) {
      fileInputRef.current.value = ''
    }
  }

  const handleReset = () => {
    setType(report?.type ?? 'LOST')
    speciesEdited.current = false
    setSpecies(report?.species ?? 'DOG')
    setSex(report?.sex ?? 'UNKNOWN')
    setSize(report?.size ?? '')
    setBreed(report?.breed ?? '')
    setAgeRange(report?.ageRange ?? '')
    setColors(report?.colors.join(', ') ?? '')
    setDescription(report?.description ?? '')
    setLocation(locationFromReport(report))
    setFormError('')
    selectImage(null)
  }

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    setFormError('')
    const validationError = validateReportForm({ species, size, ageRange, colors, description })
    if (validationError) {
      setFormError(validationError)
      return
    }
    if (species === 'UNKNOWN') return
    const payload: ReportPayload = {
      species,
      sex,
      size: size.trim(),
      ageRange: ageRange.trim(),
      ...(report || breed.trim() ? { breed: breed.trim() } : {}),
      colors: colors.split(',').map((color) => color.trim()).filter(Boolean),
      description: description.trim(),
      ...buildLocationFields(location, {
        editing: Boolean(report),
        hadCoordinatesInitially: report?.latitude != null && report?.longitude != null,
      }),
    }
    cancelAnalysis()
    setSaving(true)
    try {
      if (report) {
        await updateReport(report.id, payload)
        onSaved('Los cambios se guardaron correctamente.')
      } else {
        await createReport(buildCreateReportPayload(payload, type, file, publishImage), file ?? undefined)
        onSaved('Tu reporte se publicó correctamente.')
      }
    } catch (cause) {
      setFormError(cause instanceof Error ? cause.message : 'No se pudo guardar el reporte.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="editor-card" noValidate onSubmit={(event) => void submit(event)} onReset={handleReset}>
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
            <option value="LOST">Mascota perdida</option><option value="SIGHTED">Mascota avistada</option>
            <option value="FOUND">Mascota encontrada</option><option value="ADOPTION">En adopción</option>
          </select>
        </label>
        <label className="field">
          <span>Especie</span>
          <select value={species} onChange={(event) => {
            speciesEdited.current = true
            setSpecies(event.target.value as Species | 'UNKNOWN')
          }} required>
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
        <div className="field">
          <label><span>Raza (opcional)</span><input value={breed} onChange={(event) => setBreed(event.target.value)} maxLength={80} /></label>
          {suggestedBreed && !breed.trim() && (
            <div>
              <p className="helper-text">Posible raza según la IA: {suggestedBreed}. Revisa la sugerencia.</p>
              <button type="button" className="button button-light button-small"
                onClick={() => {
                  setBreed((current) => current.trim() ? current : suggestedBreed)
                  setSuggestedBreed(null)
                }}>
                Usar raza sugerida
              </button>
            </div>
          )}
        </div>
        <label className="field"><span>Edad aproximada</span><input value={ageRange} onChange={(event) => setAgeRange(event.target.value)} maxLength={80} required placeholder="Ej. adulto" /></label>
        <label className="field"><span>Colores (separados por coma)</span><input value={colors} onChange={(event) => setColors(event.target.value)} maxLength={164} required placeholder="Ej. café, blanco" /></label>
        <label className="field field-wide"><span>Descripción</span><textarea value={description} onChange={(event) => setDescription(event.target.value)} maxLength={2000} rows={4} required placeholder="Describe sus características y cualquier detalle útil." /></label>
        <div className="field-wide">
          <PetLocationPicker value={location} onChange={setLocation} disabled={saving} />
        </div>
      </div>
      {!report && (
        <section className="form-subsection">
          <h2>Fotografía</h2>
          <p>Selecciona una imagen o toma una foto. El análisis es una sugerencia editable.</p>
          <div className="file-picker-row">
            <label className="file-picker">
              <input
                ref={fileInputRef}
                type="file"
                accept="image/*"
                capture="environment"
                onChange={(event) => selectImage(event.target.files?.[0] ?? null)}
              />
              <span aria-hidden="true">＋</span> Elegir o tomar fotografía
            </label>
            {file && (
              <button
                type="button"
                className="button button-light button-small"
                onClick={() => selectImage(null)}
              >
                Quitar fotografía
              </button>
            )}
          </div>
          {preview && <img className="image-preview" src={preview} alt="Vista previa de la fotografía seleccionada" />}
          {file && (
            <div>
              <p id="photo-analysis-disclosure" className="helper-text">
                El análisis es opcional. Al solicitarlo, se enviará una copia de la fotografía a Groq,
                un proveedor externo de IA. Esta acción no publica la foto.
              </p>
              <button type="button" className="button button-light button-small"
                aria-describedby="photo-analysis-disclosure" disabled={analyzing || analysisComplete || saving}
                onClick={() => void requestAnalysis()}>
                Analizar fotografía con IA
              </button>
            </div>
          )}
          {analyzing && <p className="message message-info" role="status"><span className="spinner" /> Analizando fotografía… Puedes continuar completando el reporte.</p>}
          {analysisMessage && <p className="message message-info" role="status">{analysisMessage}</p>}
          {analysisError && <p className="message message-warning" role="status">{analysisError} Puedes completar el reporte manualmente.</p>}
          <div className="consent-box">
            <label className="consent-checkbox">
              <input
                type="checkbox"
                checked={publishImage}
                disabled={!file}
                onChange={(event) => setPublishImage(event.target.checked)}
              />
              <span>{PHOTO_PUBLICATION_CONSENT_LABEL}</span>
            </label>
            <p className="helper-text">
              <strong>Fotografía privada (predeterminada):</strong> si dejas esta casilla sin marcar, la foto solo será visible para ti y personal autorizado en tu panel; las fotografías anteriores sin autorización también permanecen privadas.
            </p>
            <p className="helper-text">
              <strong>Fotografía pública:</strong> si marcas la casilla, cualquier visitante podrá ver la imagen en los reportes públicos mientras el reporte siga activo y vigente.
            </p>
            {!file && (
              <p className="helper-text">Selecciona una fotografía para habilitar esta autorización.</p>
            )}
          </div>
        </section>
      )}
      <div className="form-actions">
        <button className="button button-light" type="button" onClick={onCancel}>Cancelar</button>
        <button className="button button-primary" type="submit" disabled={saving}>
          {saving ? 'Guardando…' : report ? 'Guardar cambios' : 'Publicar reporte'}
        </button>
      </div>
    </form>
  )
}

export function CloseDialog({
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
  const [reason, setReason] = useState<OwnerClosureReason>('REUNITED')
  const [note, setNote] = useState('')
  return (
    <div className="modal-backdrop" role="presentation">
      <form className="modal-card" onSubmit={(event) => { event.preventDefault(); onClose(reason, note) }}>
        <p className="eyebrow">CERRAR REPORTE</p>
        <h2>{speciesLabel(report.species)}</h2>
        <label className="field"><span>Motivo</span>
          <select value={reason} onChange={(event) => setReason(event.target.value as OwnerClosureReason)}>
            <option value="REUNITED">Se reunió con su familia</option><option value="ADOPTED">Fue adoptado</option>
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
