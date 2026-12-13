import { useState } from 'react'
import { reportTypeLabel, speciesLabel, type ReportImage, type ReportStatus, type ReportType, type Species } from '../../api'
import ReportPhoto, { SpeciesIllustration } from './ReportPhoto'

export default function ReportPhotoGallery({
  reportId,
  reportStatus,
  validUntil,
  type,
  species,
  locality,
  images,
  mode = 'public',
}: {
  reportId: string
  reportStatus: ReportStatus
  validUntil: string
  type: ReportType
  species: Species
  locality?: string | null
  images: ReportImage[]
  mode?: 'public' | 'owner'
}) {
  const [selectedIndex, setSelectedIndex] = useState(0)
  const safeIndex = selectedIndex < images.length ? selectedIndex : 0
  const activeImage = images[safeIndex]

  const speciesName = speciesLabel(species).toLowerCase()
  const typeName = reportTypeLabel(type).toLowerCase()
  const localitySuffix = locality ? ` en ${locality}` : ''

  if (images.length === 0) {
    return (
      <div className="detail-photo-section">
        <div className="detail-photo-frame detail-photo-empty">
          <SpeciesIllustration
            species={species}
            className="detail-photo-fallback"
            label={`Ilustración de ${speciesName} sin fotografía pública`}
          />
        </div>
      </div>
    )
  }

  const mainAlt = images.length === 1
    ? `Fotografía de ${speciesName} en reporte de ${typeName}${localitySuffix}`
    : `Fotografía ${safeIndex + 1} de ${images.length} de ${speciesName} en reporte de ${typeName}${localitySuffix}`

  return (
    <div className="detail-photo-section">
      <div className="detail-photo-frame">
        <ReportPhoto
          key={activeImage.id}
          reportId={reportId}
          reportStatus={reportStatus}
          validUntil={validUntil}
          species={species}
          image={activeImage}
          alt={mainAlt}
          mode={mode}
          eager
          variant="detail"
        />
      </div>
      {images.length > 1 && (
        <div className="detail-gallery-thumbs" role="group" aria-label="Galería de fotografías del reporte">
          {images.map((image, index) => {
            const active = index === safeIndex
            return (
              <button
                key={image.id}
                type="button"
                className={`detail-gallery-thumb ${active ? 'is-active' : ''}`}
                aria-label={`Ver fotografía ${index + 1} de ${images.length}`}
                aria-pressed={active}
                onClick={() => setSelectedIndex(index)}
              >
                <ReportPhoto
                  reportId={reportId}
                  reportStatus={reportStatus}
                  validUntil={validUntil}
                  species={species}
                  image={image}
                  alt={`Miniatura ${index + 1} de ${speciesName}`}
                  mode={mode}
                  variant="thumb"
                />
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
