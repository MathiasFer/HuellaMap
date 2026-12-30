import { useEffect, useRef, useState } from 'react'
import type { LayerGroup, Map as LeafletMap } from 'leaflet'
import { reportTypeLabel, speciesLabel, type MapBounds, type MapDensity, type MapGroup } from '../../api'
import {
  countLabel,
  densityColor,
  MAX_ZOOM,
  MIN_ZOOM,
  type MapPosition,
  type MapView,
  type MapViewport,
} from '../../map/mapCriteria'

const TILE_URL = import.meta.env.VITE_MAP_TILE_URL || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
const ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> y colaboradores'
const NO_GROUPS: MapGroup[] = []
const NO_CELLS: MapDensity['cells'] = []

type LeafletModule = typeof import('leaflet')
type Corners = [[number, number], [number, number]]

const corners = ({ south, west, north, east }: MapBounds): Corners => [[south, west], [north, east]]

/**
 * Draws what the Map service returned for the visible area: clusters, places and reports, or
 * density cells. It never groups or counts anything itself, and never separates reports that share
 * an approximate location, which would suggest a precision that does not exist.
 */
export default function ExploreMap({
  initialPosition,
  view,
  groups = NO_GROUPS,
  cells = NO_CELLS,
  focus,
  onMove,
  onOpenReport,
  onOpenPlace,
}: {
  initialPosition: MapPosition
  view: MapView
  groups?: MapGroup[]
  cells?: MapDensity['cells']
  /** An area to show; a new object moves the map again. */
  focus: { bounds: MapBounds } | null
  onMove: (viewport: MapViewport, position: MapPosition) => void
  onOpenReport: (id: string) => void
  onOpenPlace: (place: MapGroup) => void
}) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [ready, setReady] = useState<{ L: LeafletModule; map: LeafletMap; layer: LayerGroup } | null>(null)
  const [failed, setFailed] = useState(false)
  const callbacks = useRef({ onMove, onOpenReport, onOpenPlace })
  const initial = useRef(initialPosition)

  useEffect(() => {
    callbacks.current = { onMove, onOpenReport, onOpenPlace }
  }, [onMove, onOpenReport, onOpenPlace])

  useEffect(() => {
    let disposed = false
    let map: LeafletMap | null = null
    const container = containerRef.current
    if (!container) return undefined

    void import('leaflet').then((module) => {
      if (disposed) return
      const L = ((module as { default?: LeafletModule }).default ?? module) as LeafletModule
      const created = L.map(container, {
        center: [initial.current.latitude, initial.current.longitude],
        zoom: initial.current.zoom,
        minZoom: MIN_ZOOM,
        maxZoom: MAX_ZOOM,
        maxBounds: [[-85, -180], [85, 180]],
        zoomControl: false,
      })
      map = created
      L.control.zoom({ zoomInTitle: 'Acercar', zoomOutTitle: 'Alejar' }).addTo(created)
      L.tileLayer(TILE_URL, { attribution: ATTRIBUTION, maxZoom: MAX_ZOOM, noWrap: true }).addTo(created)
      const report = () => {
        const bounds = created.getBounds()
        const center = created.getCenter()
        callbacks.current.onMove(
          { bounds: { west: bounds.getWest(), south: bounds.getSouth(), east: bounds.getEast(), north: bounds.getNorth() }, zoom: created.getZoom() },
          { latitude: center.lat, longitude: center.lng, zoom: created.getZoom() },
        )
      }
      created.on('moveend resize', report)
      setReady({ L, map: created, layer: L.layerGroup().addTo(created) })
      report()
    }).catch(() => {
      if (!disposed) setFailed(true)
    })

    return () => {
      disposed = true
      map?.remove()
    }
  }, [])

  useEffect(() => {
    if (ready && focus) ready.map.fitBounds(corners(focus.bounds), { maxZoom: 16 })
  }, [ready, focus])

  useEffect(() => {
    if (!ready || view !== 'markers') return undefined
    const { L, map, layer } = ready
    // A periodic update replaces the markers; the keyboard focus must not be lost with them.
    const focusedKey = (document.activeElement as HTMLElement | null)?.dataset?.place
    for (const group of groups) {
      const single = group.count === 1 ? group.reports[0] : undefined
      const place = !group.bounds
      const title = single
        ? `${reportTypeLabel(single.type)}: ${speciesLabel(single.species)}${single.locality ? ` en ${single.locality}` : ''}`
        : place ? `${countLabel(group.count)} en este lugar. Ver lista` : `${countLabel(group.count)}. Acercar`
      const size = single ? 24 : group.count < 10 ? 34 : group.count < 100 ? 42 : 50
      const marker = L.marker([group.latitude, group.longitude], {
        title,
        alt: title,
        keyboard: true,
        icon: L.divIcon({
          className: single
            ? `search-map-marker search-map-marker-${single.type.toLowerCase()}`
            : `map-group ${place ? 'map-group-place' : 'map-group-cluster'}`,
          html: single ? '<span></span>' : `<span>${group.count > 999 ? '999+' : group.count}</span>`,
          iconSize: [size, size],
          iconAnchor: [size / 2, size / 2],
        }),
      })
      const open = () => {
        if (single) callbacks.current.onOpenReport(single.id)
        else if (!group.bounds) callbacks.current.onOpenPlace(group)
        else {
          const zoom = Math.max(map.getBoundsZoom(corners(group.bounds)), map.getZoom() + 1)
          map.setView([group.latitude, group.longitude], Math.min(MAX_ZOOM, zoom))
        }
      }
      marker.on('click', open)
      marker.on('keypress', (event) => {
        const { key } = event.originalEvent as KeyboardEvent
        if (key === 'Enter' || key === ' ') open()
      })
      marker.addTo(layer)
      const element = marker.getElement()
      if (element) {
        element.dataset.place = `${group.latitude},${group.longitude}`
        element.setAttribute('aria-label', title)
        if (element.dataset.place === focusedKey) element.focus({ preventScroll: true })
      }
    }
    return () => { layer.clearLayers() }
  }, [ready, view, groups])

  useEffect(() => {
    if (!ready || view !== 'heat') return undefined
    const { L, layer } = ready
    for (const cell of cells) {
      L.rectangle(corners(cell.bounds), { stroke: false, fillColor: densityColor(cell.count), fillOpacity: 0.62 })
        .bindTooltip(countLabel(cell.count), { sticky: true })
        .addTo(layer)
    }
    return () => { layer.clearLayers() }
  }, [ready, view, cells])

  return (
    <>
      {failed && <p className="message message-error" role="alert">No pudimos cargar el mapa. Recarga la página.</p>}
      <div
        ref={containerRef}
        className="location-map explore-map-canvas"
        role="application"
        aria-label="Mapa de reportes activos. Usa las flechas para moverlo y las teclas más y menos para acercar o alejar."
      />
    </>
  )
}
