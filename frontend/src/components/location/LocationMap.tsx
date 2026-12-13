import { useEffect, useRef } from 'react'
import type { Map as LeafletMap, Marker } from 'leaflet'

const DEFAULT_CENTER: [number, number] = [-0.1807, -78.4678]
const DEFAULT_ZOOM = 12
const SELECTED_ZOOM = 15
const TILE_URL =
  import.meta.env.VITE_MAP_TILE_URL || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
const ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> y colaboradores'

type LeafletModule = typeof import('leaflet')

export default function LocationMap({
  latitude,
  longitude,
  onSelect,
}: {
  latitude: number | null
  longitude: number | null
  onSelect: (latitude: number, longitude: number) => void
}) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const mapRef = useRef<LeafletMap | null>(null)
  const markerRef = useRef<Marker | null>(null)
  const leafletRef = useRef<LeafletModule | null>(null)
  const onSelectRef = useRef(onSelect)

  useEffect(() => {
    onSelectRef.current = onSelect
  }, [onSelect])

  function syncMarker(nextLatitude: number | null, nextLongitude: number | null) {
    const L = leafletRef.current
    const map = mapRef.current
    if (!L || !map) return
    if (nextLatitude == null || nextLongitude == null) {
      markerRef.current?.remove()
      markerRef.current = null
      return
    }
    if (!markerRef.current) {
      const marker = L.marker([nextLatitude, nextLongitude], {
        draggable: true,
        icon: L.divIcon({
          className: 'location-map-marker',
          html: '<span></span>',
          iconSize: [26, 26],
          iconAnchor: [13, 13],
        }),
      }).addTo(map)
      marker.on('dragend', () => {
        const position = marker.getLatLng()
        onSelectRef.current(position.lat, position.lng)
      })
      markerRef.current = marker
    } else {
      markerRef.current.setLatLng([nextLatitude, nextLongitude])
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
        center: [latitude ?? DEFAULT_CENTER[0], longitude ?? DEFAULT_CENTER[1]],
        zoom: DEFAULT_ZOOM,
        attributionControl: true,
        zoomControl: false,
      })
      L.control.zoom({ zoomInTitle: 'Acercar', zoomOutTitle: 'Alejar' }).addTo(map)
      L.tileLayer(TILE_URL, { attribution: ATTRIBUTION, maxZoom: 19 }).addTo(map)
      map.on('click', (event) => {
        const { lat, lng } = event.latlng
        syncMarker(lat, lng)
        onSelectRef.current(lat, lng)
      })
      mapRef.current = map
      syncMarker(latitude, longitude)
    })

    return () => {
      disposed = true
      mapRef.current?.remove()
      mapRef.current = null
      markerRef.current = null
      leafletRef.current = null
    }
    // The map is created once; later coordinate updates are synchronized below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    syncMarker(latitude, longitude)
    if (latitude != null && longitude != null) {
      map.setView([latitude, longitude], Math.max(map.getZoom(), SELECTED_ZOOM))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latitude, longitude])

  return (
    <div
      ref={containerRef}
      className="location-map"
      role="application"
      aria-label="Mapa para ajustar la ubicación de la mascota"
    />
  )
}
