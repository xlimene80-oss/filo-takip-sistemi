import React, { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'

const TILE_CONFIGS = {
  dark: {
    url: 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution: '&copy; OpenStreetMap contributors',
  },
  osm: {
    url: 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution: '&copy; OpenStreetMap contributors',
  },
  satellite: {
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{x}/{y}',
    attribution: 'Tiles &copy; Esri',
  },
}

const MapView = ({
  vehicles = [],
  filter = 'all',
  selectedVehicle = null,
  history = [],
  playbackPoint = null,
  userRole = 'viewer',
}) => {
  const mapContainerRef = useRef(null)
  const mapInstanceRef = useRef(null)
  const tileLayerRef = useRef(null)
  const markersRef = useRef({})
  const historyLayerRef = useRef(null)
  const playbackMarkerRef = useRef(null)

  const [tileStyle, setTileStyle] = useState('dark')

  // Initialize free-roaming live map (no default depot/geofence overlays)
  useEffect(() => {
    if (!mapContainerRef.current || mapInstanceRef.current) return

    const map = L.map(mapContainerRef.current, {
      zoomControl: false,
    }).setView([37.0662, 37.3833], 12)

    const initial = TILE_CONFIGS.dark
    tileLayerRef.current = L.tileLayer(initial.url, {
      attribution: initial.attribution,
      maxZoom: 19,
    }).addTo(map)

    L.control.zoom({ position: 'bottomright' }).addTo(map)
    historyLayerRef.current = L.layerGroup().addTo(map)

    mapInstanceRef.current = map

    return () => {
      map.remove()
      mapInstanceRef.current = null
      markersRef.current = {}
    }
  }, [])

  // Swap tile layer when user clicks selector
  useEffect(() => {
    const map = mapInstanceRef.current
    if (!map) return
    if (tileLayerRef.current) {
      map.removeLayer(tileLayerRef.current)
    }
    const cfg = TILE_CONFIGS[tileStyle] || TILE_CONFIGS.dark
    tileLayerRef.current = L.tileLayer(cfg.url, {
      attribution: cfg.attribution,
      maxZoom: 19,
    }).addTo(map)
  }, [tileStyle])

  // Render free live Vehicle markers + Driver info popup
  useEffect(() => {
    const map = mapInstanceRef.current
    if (!map) return

    const safeVehicles = Array.isArray(vehicles) ? vehicles : []
    const filteredVehicles = safeVehicles.filter((v) => {
      if (!v) return false
      const hasValidCoords =
        v.latitude != null &&
        v.longitude != null &&
        Number.isFinite(Number(v.latitude)) &&
        Number.isFinite(Number(v.longitude))
      if (!hasValidCoords) return false

      if (filter === 'all') return true
      if (filter === 'active') return v.status === 'active'
      if (filter === 'idle') return v.status === 'idle'
      if (filter === 'alarm') return v.status === 'alarm'
      if (filter === 'offline') return v.status === 'offline' || v.status === 'stopped'
      return true
    })

    const currentIds = new Set(filteredVehicles.map((v) => v.id))

    Object.keys(markersRef.current).forEach((id) => {
      if (!currentIds.has(Number(id))) {
        map.removeLayer(markersRef.current[id])
        delete markersRef.current[id]
      }
    })

    const selectedId =
      selectedVehicle && typeof selectedVehicle === 'object'
        ? selectedVehicle.id
        : selectedVehicle

    filteredVehicles.forEach((v) => {
      const statusColors = {
        active: '#10b981',
        idle: '#f59e0b',
        alarm: '#ef4444',
        stopped: '#64748b',
        offline: '#64748b',
      }
      const color = statusColors[v.status] || '#3b82f6'
      const isSelected = selectedId != null && Number(selectedId) === Number(v.id)

      const svgIcon = L.divIcon({
        className: 'custom-vehicle-marker',
        html: `
          <div style="
            background-color: ${color};
            width: ${isSelected ? 40 : 34}px;
            height: ${isSelected ? 40 : 34}px;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            box-shadow: 0 0 ${isSelected ? 22 : 14}px ${color};
            border: ${isSelected ? '3px solid #fef08a' : '2px solid #ffffff'};
            transform: rotate(${Number(v.heading || 0)}deg);
            transition: all 0.4s ease-in-out;
          ">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 2L19 21L12 17L5 21L12 2Z"></path>
            </svg>
          </div>
        `,
        iconSize: isSelected ? [40, 40] : [34, 34],
        iconAnchor: isSelected ? [20, 20] : [17, 17],
        popupAnchor: [0, -20],
      })

      const lat = Number(v.latitude)
      const lng = Number(v.longitude)
      const safeSpeed = Number(v.speed || 0).toFixed(1)
      const safeAccuracy = Number(v.accuracy || 0).toFixed(1)

      const phoneDisplay = v.driver_phone
        ? v.driver_phone
        : v.driver && userRole === 'viewer'
          ? '***'
          : '-'

      const popupContent = `
        <div style="font-family: system-ui, sans-serif; color: #0f172a; min-width: 215px;">
          <div style="font-weight: 800; font-size: 14px; border-bottom: 1px solid #cbd5e1; padding-bottom: 6px; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center;">
            <span>${v.plate || '-'}</span>
            <span style="background: ${color}22; color: ${color}; border: 1px solid ${color}; border-radius: 999px; padding: 1px 8px; text-transform: uppercase; font-size: 10px; font-weight: 700;">${v.status || 'offline'}</span>
          </div>
          <div style="font-size: 12px; line-height: 1.65;">
            <div><b>Şoför:</b> ${v.driver || 'Atanmadı'}</div>
            <div><b>Telefon:</b> ${phoneDisplay}</div>
            <div><b>Araç:</b> ${v.brand || ''} ${v.model || ''} (${v.year || '-'})</div>
            <div><b>Anlık Hız:</b> <span style="font-size: 14px; font-weight: 800; color: #0284c7;">${safeSpeed} km/s</span></div>
            <div><b>Kontak:</b> <span style="font-weight: 700; color: ${v.ignition ? '#059669' : '#e11d48'};">${v.ignition ? 'Açık' : 'Kapalı / Park'}</span></div>
            <div><b>GPS Hassasiyeti:</b> ${safeAccuracy} m</div>
          </div>
        </div>
      `

      if (markersRef.current[v.id]) {
        const marker = markersRef.current[v.id]
        marker.setLatLng([lat, lng])
        marker.setIcon(svgIcon)
        marker.getPopup()?.setContent(popupContent)
      } else {
        const marker = L.marker([lat, lng], { icon: svgIcon }).addTo(map)
        marker.bindPopup(popupContent)
        markersRef.current[v.id] = marker
      }
    })
  }, [vehicles, filter, selectedVehicle, userRole])

  // Pan to selected vehicle and open its popup
  useEffect(() => {
    const map = mapInstanceRef.current
    if (!map || !selectedVehicle) return
    const selectedId =
      typeof selectedVehicle === 'object' ? selectedVehicle.id : selectedVehicle
    const marker = markersRef.current[selectedId]
    if (marker) {
      map.panTo(marker.getLatLng(), { animate: true })
      marker.openPopup()
    }
  }, [selectedVehicle])

  // Render History Replay polyline + start/end markers when a vehicle history is open
  useEffect(() => {
    const map = mapInstanceRef.current
    const layer = historyLayerRef.current
    if (!map || !layer) return
    layer.clearLayers()

    const safeHistory = Array.isArray(history)
      ? history.filter(
          (h) =>
            h &&
            h.latitude != null &&
            h.longitude != null &&
            Number.isFinite(Number(h.latitude)) &&
            Number.isFinite(Number(h.longitude))
        )
      : []

    if (safeHistory.length === 0) return

    const coords = safeHistory.map((h) => [Number(h.latitude), Number(h.longitude)])
    if (coords.length >= 2) {
      L.polyline(coords, {
        color: '#38bdf8',
        weight: 4,
        opacity: 0.9,
      }).addTo(layer)
    }

    L.circleMarker(coords[0], {
      radius: 7,
      color: '#ffffff',
      weight: 2,
      fillColor: '#10b981',
      fillOpacity: 1,
    })
      .bindPopup('<b>Rota Başlangıcı</b>')
      .addTo(layer)

    L.circleMarker(coords[coords.length - 1], {
      radius: 7,
      color: '#ffffff',
      weight: 2,
      fillColor: '#f43f5e',
      fillOpacity: 1,
    })
      .bindPopup('<b>Rota Bitişi</b>')
      .addTo(layer)

    map.fitBounds(L.latLngBounds(coords), { padding: [60, 60], maxZoom: 15 })
  }, [history])

  // Render animated playback point marker
  useEffect(() => {
    const map = mapInstanceRef.current
    if (!map) return

    if (
      !playbackPoint ||
      playbackPoint.latitude == null ||
      playbackPoint.longitude == null ||
      !Number.isFinite(Number(playbackPoint.latitude)) ||
      !Number.isFinite(Number(playbackPoint.longitude))
    ) {
      if (playbackMarkerRef.current) {
        map.removeLayer(playbackMarkerRef.current)
        playbackMarkerRef.current = null
      }
      return
    }

    const latLng = [Number(playbackPoint.latitude), Number(playbackPoint.longitude)]
    const safeSpeed = Number(playbackPoint.speed || 0).toFixed(1)
    if (playbackMarkerRef.current) {
      playbackMarkerRef.current.setLatLng(latLng)
      playbackMarkerRef.current.setTooltipContent(`Oynatma: ${safeSpeed} km/s`)
    } else {
      playbackMarkerRef.current = L.circleMarker(latLng, {
        radius: 9,
        color: '#ffffff',
        weight: 3,
        fillColor: '#f59e0b',
        fillOpacity: 1,
      })
        .bindTooltip(`Oynatma: ${safeSpeed} km/s`, { permanent: true, direction: 'top' })
        .addTo(map)
    }
  }, [playbackPoint])

  return (
    <div className="w-full h-full relative overflow-hidden bg-[#0f172a]">
      <div
        ref={mapContainerRef}
        className={`w-full h-full z-0 ${tileStyle === 'dark' ? 'map-dark-tiles' : ''}`}
      />

      {/* Top-Left Map Style Selector */}
      <div className="absolute top-3 left-3 z-[900] flex flex-wrap items-center gap-2">
        <div className="flex gap-1 bg-slate-900/95 rounded-xl p-1 border border-slate-800 text-xs shadow-lg">
          {[
            { id: 'dark', label: 'Koyu Harita' },
            { id: 'osm', label: 'Açık Sokak' },
            { id: 'satellite', label: 'Uydu' },
          ].map((opt) => (
            <button
              key={opt.id}
              type="button"
              onClick={() => setTileStyle(opt.id)}
              className={
                tileStyle === opt.id
                  ? 'bg-emerald-600 text-white font-bold rounded-lg px-2.5 py-1'
                  : 'text-slate-300 hover:text-emerald-400 rounded-lg px-2.5 py-1 hover:bg-slate-800 transition-colors'
              }
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}

export default MapView
