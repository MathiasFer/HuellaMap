import { useEffect, useRef } from 'react'
import type { Circle, LayerGroup, Map as LeafletMap, Marker } from 'leaflet'
import { reportTypeLabel, speciesLabel, type SearchReportItem } from '../../api'
import { mappableResults, type SearchCenter } from '../../search/searchCriteria'

const DEFAULT_CENTER: [number, number] = [-0.1807, -78.4678]
const DEFAULT_ZOOM = 12
const TILE_URL =
  import.meta.env.VITE_MAP_TILE_URL || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
const ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> y colaboradores'

type LeafletModule = typeof import('leaflet')

/**
 * Shows the current result page on the existing Leaflet/OpenStreetMap base map. Only the
 * coordinates returned by Search are drawn; they are already approximated by the backend and are
 * never displayed as text. Reports without public coordinates stay in the list only.
 */
export default function SearchResultsMap({
  items,
  center,
  radiusMeters,
  onOpenReport,
  onSelectCenter,
}: {
  items: SearchReportItem[]
  center: SearchCenter | null
  radiusMeters: number
  onOpenReport: (id: string) => void
  onSelectCenter: (center: SearchCenter) => void
}) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const mapRef = useRef<LeafletMap | null>(null)
  const leafletRef = useRef<LeafletModule | null>(null)
  const resultsLayerRef = useRef<LayerGroup | null>(null)
  const centerMarkerRef = useRef<Marker | null>(null)
  const radiusRef = useRef<Circle | null>(null)
  const onOpenRef = useRef(onOpenReport)
  const onSelectCenterRef = useRef(onSelectCenter)
  const stateRef = useRef({ items, center, radiusMeters })

  useEffect(() => {
    onOpenRef.current = onOpenReport
    onSelectCenterRef.current = onSelectCenter
  }, [onOpenReport, onSelectCenter])

  function render() {
    const L = leafletRef.current
    const map = mapRef.current
    const layer = resultsLayerRef.current
    if (!L || !map || !layer) return
    const { items: currentItems, center: currentCenter, radiusMeters: currentRadius } = stateRef.current

    layer.clearLayers()
    const bounds: [number, number][] = []
    for (const item of mappableResults(currentItems)) {
      const position: [number, number] = [item.latitude as number, item.longitude as number]
      const title = `${reportTypeLabel(item.type)}: ${speciesLabel(item.species)}${item.locality ? ` en ${item.locality}` : ''}`
      const marker = L.marker(position, {
        title,
        alt: title,
        keyboard: true,
        icon: L.divIcon({
          className: `search-map-marker search-map-marker-${item.type.toLowerCase()}`,
          html: '<span></span>',
          iconSize: [24, 24],
          iconAnchor: [12, 12],
        }),
      })
      marker.on('click', () => onOpenRef.current(item.id))
      marker.on('keypress', (event) => {
        const key = (event.originalEvent as KeyboardEvent).key
        if (key === 'Enter' || key === ' ') onOpenRef.current(item.id)
      })
      marker.addTo(layer)
      bounds.push(position)
    }

    centerMarkerRef.current?.remove()
    centerMarkerRef.current = null
    radiusRef.current?.remove()
    radiusRef.current = null
    if (currentCenter) {
      const position: [number, number] = [currentCenter.latitude, currentCenter.longitude]
      centerMarkerRef.current = L.marker(position, {
        title: 'Centro de búsqueda',
        alt: 'Centro de búsqueda',
        interactive: false,
        icon: L.divIcon({
          className: 'location-map-marker',
          html: '<span></span>',
          iconSize: [26, 26],
          iconAnchor: [13, 13],
        }),
      }).addTo(map)
      radiusRef.current = L.circle(position, {
        radius: currentRadius,
        color: '#4f7754',
        weight: 2,
        fillOpacity: 0.08,
        interactive: false,
      }).addTo(map)
      map.fitBounds(radiusRef.current.getBounds(), { padding: [16, 16], maxZoom: 16 })
    } else if (bounds.length > 0) {
      map.fitBounds(bounds, { padding: [28, 28], maxZoom: 15 })
    }
  }

  useEffect(() => {
    let disposed = false
    const container = containerRef.current
    if (!container) return undefined

    void import('leaflet').then((module) => {
      if (disposed) return
      const L = ((module as { default?: LeafletModule }).default ?? module) as LeafletModule
      leafletRef.current = L
      const map = L.map(container, {
        center: DEFAULT_CENTER,
        zoom: DEFAULT_ZOOM,
        attributionControl: true,
        zoomControl: false,
      })
      L.control.zoom({ zoomInTitle: 'Acercar', zoomOutTitle: 'Alejar' }).addTo(map)
      L.tileLayer(TILE_URL, { attribution: ATTRIBUTION, maxZoom: 19 }).addTo(map)
      map.on('click', (event) => {
        onSelectCenterRef.current({ latitude: event.latlng.lat, longitude: event.latlng.lng })
      })
      resultsLayerRef.current = L.layerGroup().addTo(map)
      mapRef.current = map
      render()
    })

    return () => {
      disposed = true
      mapRef.current?.remove()
      mapRef.current = null
      resultsLayerRef.current = null
      centerMarkerRef.current = null
      radiusRef.current = null
      leafletRef.current = null
    }
    // The map is created once; later result and centre updates are synchronized below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    stateRef.current = { items, center, radiusMeters }
    render()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, center, radiusMeters])

  const mapped = mappableResults(items).length
  return (
    <div className="search-map">
      <div
        ref={containerRef}
        className="location-map search-map-canvas"
        role="application"
        aria-label="Mapa de resultados. Haz clic en el mapa para fijar el centro de búsqueda."
      />
      <p className="helper-text" aria-live="polite">
        {mapped === items.length
          ? `${mapped} ${mapped === 1 ? 'resultado ubicado' : 'resultados ubicados'} en el mapa.`
          : `${mapped} de ${items.length} resultados tienen una ubicación pública aproximada; el resto aparece solo en la lista.`}
      </p>
    </div>
  )
}
