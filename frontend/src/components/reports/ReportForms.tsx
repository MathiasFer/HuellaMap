import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  analyzeImage,
  createReport,
  speciesLabel,
  updateReport,
  type ClosureReason,
  type ImageAnalysis,
  type OwnerClosureReason,
  type Report,
  type ReportPayload,
  type ReportType,
  type Sex,
  type Species,
} from '../../api'
import { getCurrentCoordinates, type Coordinates } from '../../adapters/geolocation'
import { createImagePreview, releaseImagePreview } from '../../adapters/imageSelection'
import { buildCreateReportPayload, PHOTO_PUBLICATION_CONSENT_LABEL } from './reportFormState'

function defaultDate(): string {
  const date = new Date()
  date.setDate(date.getDate() + 30)
  return date.toISOString().slice(0, 10)
}

function toDateInput(value?: string): string {
  return value ? new Date(value).toISOString().slice(0, 10) : defaultDate()
}

function isSpecies(value: string): value is Species {
  return value === 'DOG' || value === 'CAT' || value === 'OTHER'
}

function isSex(value: string): value is Sex {
  return value === 'MALE' || value === 'FEMALE' || value === 'UNKNOWN'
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
  const [publishImage, setPublishImage] = useState(false)
  const [analyzing, setAnalyzing] = useState(false)
  const [analysisMessage, setAnalysisMessage] = useState('')
  const [analysisError, setAnalysisError] = useState('')
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')
  const fileInputRef = useRef<HTMLInputElement | null>(null)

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
    return () => controller.abort()
  }, [file])

  const selectImage = (nextFile: File | null) => {
    setFile(nextFile)
    setPreview(nextFile ? createImagePreview(nextFile) : '')
    setPublishImage(false)
    setAnalyzing(Boolean(nextFile))
    setAnalysisError('')
    setAnalysisMessage(nextFile ? 'Analizando fotografía…' : '')
    if (!nextFile && fileInputRef.current) {
      fileInputRef.current.value = ''
    }
  }

  const handleReset = () => {
    setType(report?.type ?? 'LOST')
    setSpecies(report?.species ?? 'DOG')
    setSex(report?.sex ?? 'UNKNOWN')
    setSize(report?.size ?? '')
    setAgeRange(report?.ageRange ?? '')
    setColors(report?.colors.join(', ') ?? '')
    setDescription(report?.description ?? '')
    setLocality(report?.locality ?? '')
    setValidUntil(toDateInput(report?.validUntil))
    setCoordinates(null)
    setLocationMessage('')
    setFormError('')
    selectImage(null)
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
    <form className="editor-card" onSubmit={(event) => void submit(event)} onReset={handleReset}>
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
          {analyzing && <p className="message message-info" role="status"><span className="spinner" /> Analizando imagen con HuellaMap…</p>}
          {analysisMessage && !analyzing && <p className="message message-info" role="status">{analysisMessage}</p>}
          {analysisError && <p className="message message-warning" role="status">No se pudo analizar la fotografía: {analysisError} Puedes completar el reporte manualmente.</p>}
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
