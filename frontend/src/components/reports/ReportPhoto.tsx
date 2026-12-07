import { useRef } from 'react'
import type { ReportImage, ReportStatus, Species } from '../../api'
import { useReportPhoto } from './useReportPhoto'

function speciesEmoji(species: Species): string {
  if (species === 'DOG') return '🐕'
  if (species === 'CAT') return '🐈'
  return '🐾'
}

export function SpeciesIllustration({
  species,
  className = '',
  label,
}: {
  species: Species
  className?: string
  label?: string
}) {
  return (
    <div
      className={`card-illustration animal-${species.toLowerCase()} ${className}`.trim()}
      aria-hidden={label ? undefined : true}
      aria-label={label}
      role={label ? 'img' : undefined}
    >
      <span>{speciesEmoji(species)}</span>
    </div>
  )
}

export default function ReportPhoto({
  reportId,
  reportStatus,
  validUntil,
  species,
  image,
  alt,
  mode = 'public',
  eager = false,
  variant = 'card',
  className = '',
}: {
  reportId: string
  reportStatus: ReportStatus
  validUntil: string
  species: Species
  image?: ReportImage
  alt: string
  mode?: 'public' | 'owner'
  eager?: boolean
  variant?: 'card' | 'detail' | 'thumb'
  className?: string
}) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const { state, src, imageLoaded, handleImageLoad, handleImageError } = useReportPhoto({
    reportId,
    reportStatus,
    validUntil,
    image,
    mode,
    eager,
    containerRef,
  })

  const showFallback = !image || state === 'fallback'
  const showLoadingSkeleton = Boolean(image && !showFallback && (!src || !imageLoaded))

  return (
    <div
      ref={containerRef}
      className={`report-photo report-photo-${variant} ${className}`.trim()}
    >
      {showFallback && <SpeciesIllustration species={species} className="report-photo-fallback" />}
      {showLoadingSkeleton && (
        <div className={`report-photo-skeleton animal-${species.toLowerCase()}`} aria-hidden="true">
          <span className="spinner" />
        </div>
      )}
      {src && state !== 'fallback' && (
        <img
          className={`report-photo-img ${imageLoaded ? 'is-loaded' : 'is-loading'}`}
          src={src}
          alt={alt}
          loading={eager ? 'eager' : 'lazy'}
          decoding="async"
          referrerPolicy="no-referrer"
          onLoad={handleImageLoad}
          onError={handleImageError}
        />
      )}
    </div>
  )
}
