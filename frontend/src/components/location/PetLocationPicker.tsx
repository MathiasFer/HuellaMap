import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import {
  GEOCODING_UNAVAILABLE_MESSAGE,
  reverseGeocode,
  searchAddresses,
  type AddressSuggestion,
} from '../../adapters/geocoding'
import {
  geolocationErrorMessage,
  getCurrentCoordinates,
} from '../../adapters/geolocation'
import {
  applyAddressText,
  applyGeolocation,
  applyMapCoordinates,
  applyReverseAddress,
  applySuggestion,
  coordinateLabel,
  EMPTY_LOCATION,
  hasCoordinates,
  MANUAL_LOCATION_ACCURACY_METERS,
  MAX_ADDRESS_LENGTH,
  type PetLocationValue,
} from './locationState'
import { LOCATION_PUBLICATION_NOTICE } from '../reports/reportFormState'
import LocationMap from './LocationMap'

type LocationStatusKind = 'idle' | 'loading' | 'success' | 'warning' | 'error'

interface LocationStatus {
  kind: LocationStatusKind
  message: string
}

const IDLE_STATUS: LocationStatus = { kind: 'idle', message: '' }
const SEARCH_DEBOUNCE_MS = 350
const MIN_SEARCH_LENGTH = 3

function CrosshairIcon() {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
      <circle cx="12" cy="12" r="6" fill="none" stroke="currentColor" strokeWidth="1.8" />
      <circle cx="12" cy="12" r="1.6" fill="currentColor" />
      <path
        d="M12 2v4M12 18v4M2 12h4M18 12h4"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  )
}

function statusClass(kind: LocationStatusKind): string {
  if (kind === 'success') return 'message message-success'
  if (kind === 'warning') return 'message message-warning'
  if (kind === 'error') return 'message message-error'
  return 'message message-info'
}

export default function PetLocationPicker({
  value,
  onChange,
  disabled = false,
}: {
  value: PetLocationValue
  onChange: (value: PetLocationValue) => void
  disabled?: boolean
}) {
  const inputId = useId()
  const listId = useId()
  const [suggestions, setSuggestions] = useState<AddressSuggestion[]>([])
  const [open, setOpen] = useState(false)
  const [activeIndex, setActiveIndex] = useState(-1)
  const [status, setStatus] = useState<LocationStatus>(IDLE_STATUS)
  const [locating, setLocating] = useState(false)
  const [showMap, setShowMap] = useState(true)

  const valueRef = useRef(value)
  const mountedRef = useRef(true)
  const geolocationSeq = useRef(0)
  const searchSeq = useRef(0)
  const reverseSeq = useRef(0)
  const searchAbort = useRef<AbortController | null>(null)
  const reverseAbort = useRef<AbortController | null>(null)
  const debounceTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    valueRef.current = value
  }, [value])

  const commit = (next: PetLocationValue) => {
    valueRef.current = next
    onChange(next)
  }

  const cancelPendingRequests = () => {
    geolocationSeq.current += 1
    searchSeq.current += 1
    reverseSeq.current += 1
    if (debounceTimer.current) {
      clearTimeout(debounceTimer.current)
      debounceTimer.current = null
    }
    searchAbort.current?.abort()
    reverseAbort.current?.abort()
    searchAbort.current = null
    reverseAbort.current = null
  }

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      cancelPendingRequests()
    }
    // Refs and abort controllers are intentionally stable for the component lifetime.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const requestReverse = (latitude: number, longitude: number, accuracyMeters: number) => {
    const token = ++reverseSeq.current
    reverseAbort.current?.abort()
    const controller = new AbortController()
    reverseAbort.current = controller
    setStatus({ kind: 'loading', message: 'Buscando la dirección…' })

    void reverseGeocode(latitude, longitude, controller.signal)
      .then((suggestion) => {
        if (!mountedRef.current || token !== reverseSeq.current || controller.signal.aborted) return
        const next = applyReverseAddress(
          {
            ...valueRef.current,
            latitude,
            longitude,
            accuracyMeters,
          },
          suggestion?.label ?? null,
        )
        commit(next)
        setStatus(suggestion
          ? { kind: 'success', message: 'Ubicación lista. Se mostrará de forma aproximada en el reporte público.' }
          : { kind: 'warning', message: 'No encontramos una dirección para ese punto. Puedes escribirla manualmente.' })
      })
      .catch(() => {
        if (!mountedRef.current || token !== reverseSeq.current || controller.signal.aborted) return
        commit(applyReverseAddress(
          {
            ...valueRef.current,
            latitude,
            longitude,
            accuracyMeters,
          },
          null,
        ))
        setStatus({
          kind: 'warning',
          message: 'No pudimos obtener la dirección. Las coordenadas se guardaron; puedes escribir la dirección manualmente.',
        })
      })
  }

  const scheduleSearch = (text: string) => {
    const query = text.trim()
    if (query.length < MIN_SEARCH_LENGTH) {
      setSuggestions([])
      setOpen(false)
      setActiveIndex(-1)
      setStatus(IDLE_STATUS)
      return
    }
    const token = ++searchSeq.current
    searchAbort.current?.abort()
    setStatus({ kind: 'loading', message: 'Buscando direcciones…' })
    debounceTimer.current = setTimeout(() => {
      const controller = new AbortController()
      searchAbort.current = controller
      void searchAddresses(query, controller.signal)
        .then((items) => {
          if (!mountedRef.current || token !== searchSeq.current || controller.signal.aborted) return
          setSuggestions(items)
          setOpen(items.length > 0)
          setActiveIndex(-1)
          setStatus(items.length
            ? IDLE_STATUS
            : { kind: 'warning', message: 'No encontramos direcciones. Puedes escribirla y continuar.' })
        })
        .catch((cause: unknown) => {
          if (!mountedRef.current || token !== searchSeq.current || controller.signal.aborted) return
          if (cause instanceof DOMException && cause.name === 'AbortError') return
          setSuggestions([])
          setOpen(false)
          setStatus({ kind: 'warning', message: GEOCODING_UNAVAILABLE_MESSAGE })
        })
    }, SEARCH_DEBOUNCE_MS)
  }

  const handleAddressChange = (text: string) => {
    cancelPendingRequests()
    setLocating(false)
    commit(applyAddressText(valueRef.current, text))
    setSuggestions([])
    setOpen(false)
    setActiveIndex(-1)
    scheduleSearch(text)
  }

  const selectSuggestion = (suggestion: AddressSuggestion) => {
    cancelPendingRequests()
    setLocating(false)
    commit(applySuggestion(valueRef.current, suggestion))
    setSuggestions([])
    setOpen(false)
    setActiveIndex(-1)
    setStatus({ kind: 'success', message: 'Ubicación seleccionada. Puedes ajustar el punto en el mapa.' })
  }

  const handleMapSelect = (latitude: number, longitude: number) => {
    cancelPendingRequests()
    setLocating(false)
    commit(applyMapCoordinates(valueRef.current, latitude, longitude))
    setSuggestions([])
    setOpen(false)
    requestReverse(latitude, longitude, MANUAL_LOCATION_ACCURACY_METERS)
  }

  const handleUseCurrentLocation = async () => {
    cancelPendingRequests()
    const token = geolocationSeq.current
    setLocating(true)
    setSuggestions([])
    setOpen(false)
    setActiveIndex(-1)
    setStatus({ kind: 'loading', message: 'Obteniendo tu ubicación…' })
    try {
      const coordinates = await getCurrentCoordinates()
      if (!mountedRef.current || token !== geolocationSeq.current) return
      commit(applyGeolocation(valueRef.current, coordinates))
      setStatus({ kind: 'loading', message: 'Ubicación obtenida. Buscando la dirección…' })
      requestReverse(coordinates.latitude, coordinates.longitude, coordinates.accuracy)
    } catch (cause) {
      if (!mountedRef.current || token !== geolocationSeq.current) return
      setStatus({ kind: 'error', message: geolocationErrorMessage(cause) })
    } finally {
      if (mountedRef.current && token === geolocationSeq.current) setLocating(false)
    }
  }

  const handleClear = () => {
    cancelPendingRequests()
    setLocating(false)
    commit({ ...EMPTY_LOCATION })
    setSuggestions([])
    setOpen(false)
    setActiveIndex(-1)
    setStatus(IDLE_STATUS)
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Escape') {
      setOpen(false)
      setActiveIndex(-1)
      return
    }
    if (!open || suggestions.length === 0) return
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveIndex((current) => (current + 1) % suggestions.length)
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((current) => (current <= 0 ? suggestions.length - 1 : current - 1))
    } else if (event.key === 'Enter' && activeIndex >= 0) {
      event.preventDefault()
      selectSuggestion(suggestions[activeIndex])
    }
  }

  const showSuggestions = open && suggestions.length > 0 && !disabled
  const showStatus = status.kind !== 'idle' && status.message
  const hasPoint = hasCoordinates(value)

  return (
    <div
      className="location-picker"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          setOpen(false)
          setActiveIndex(-1)
        }
      }}
    >
      <div className="location-picker-heading">
        <label htmlFor={inputId}>Ubicación de la mascota</label>
        <p>{LOCATION_HELPER_TEXT}</p>
      </div>
      <div className="location-input-row">
        <div className="location-input-wrap">
          <input
            id={inputId}
            type="text"
            value={value.address}
            onChange={(event) => handleAddressChange(event.target.value)}
            onFocus={() => { if (suggestions.length > 0) setOpen(true) }}
            onKeyDown={handleKeyDown}
            maxLength={MAX_ADDRESS_LENGTH}
            disabled={disabled}
            placeholder="Ej. La Floresta, Quito o una dirección"
            autoComplete="off"
            role="combobox"
            aria-autocomplete="list"
            aria-expanded={showSuggestions}
            aria-controls={listId}
            aria-activedescendant={showSuggestions && activeIndex >= 0 ? `${listId}-${activeIndex}` : undefined}
          />
          {showSuggestions && (
            <ul className="location-suggestions" id={listId} role="listbox" aria-label="Sugerencias de dirección">
              {suggestions.map((suggestion, index) => (
                <li
                  key={`${suggestion.latitude}:${suggestion.longitude}:${index}`}
                  id={`${listId}-${index}`}
                  role="option"
                  aria-selected={index === activeIndex}
                  className={index === activeIndex ? 'location-suggestion active' : 'location-suggestion'}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => selectSuggestion(suggestion)}
                >
                  <span>{suggestion.label}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <button
          type="button"
          className="button button-light location-locate-button"
          onClick={() => void handleUseCurrentLocation()}
          disabled={disabled || locating}
          aria-label="Usar mi ubicación actual"
          title="Usar mi ubicación actual"
        >
          {locating ? <span className="spinner" aria-hidden="true" /> : <CrosshairIcon />}
          <span className="location-locate-text">{locating ? 'Ubicando…' : 'Mi ubicación'}</span>
        </button>
      </div>

      <div className="location-actions">
        <button type="button" className="text-button" onClick={() => setShowMap((current) => !current)}>
          {showMap ? 'Ocultar mapa' : 'Mostrar mapa'}
        </button>
        {(value.address || hasPoint) && !disabled && (
          <button type="button" className="text-button" onClick={handleClear}>
            Quitar ubicación
          </button>
        )}
      </div>

      {showMap && (
        <LocationMap
          latitude={value.latitude}
          longitude={value.longitude}
          onSelect={handleMapSelect}
        />
      )}

      <p className="helper-text location-privacy">{LOCATION_PUBLICATION_NOTICE}</p>
      {hasPoint && (
        <p className="location-coordinates">
          Coordenadas aproximadas: {coordinateLabel(value)}
          {value.accuracyMeters != null ? ` · Precisión ${Math.round(value.accuracyMeters)} m` : ''}
        </p>
      )}
      {showStatus && (
        <p className={statusClass(status.kind)} role={status.kind === 'error' ? 'alert' : 'status'}>
          {status.message}
        </p>
      )}
      {!hasPoint && value.address.trim().length >= MIN_SEARCH_LENGTH && status.kind === 'idle' && (
        <p className="helper-text">
          Selecciona una sugerencia o un punto en el mapa para guardar coordenadas. También puedes continuar solo con la dirección.
        </p>
      )}
    </div>
  )
}

const LOCATION_HELPER_TEXT =
  'Escribe la dirección o localidad, elige una sugerencia o marca el punto en el mapa.'
