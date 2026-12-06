import React, { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'

const MapView = ({ vehicles, filter }) => {
  const mapContainerRef = useRef(null)
  const mapInstanceRef = useRef(null)
  const markersRef = useRef({})

  // Tile layer seçenekleri
  const [tileLayer, setTileLayer] = useState('osm')
  const [baseLayers] = useState({
    'osm': L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 19,
    }),
    'dark': L.tileLayer('https://{s}.tile.opencyclemap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 19,
    }),
    'satellite': L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{x}/{y}', {
      attribution: 'Tiles © Esri',
      maxZoom: 19,
    }),
  })

  // Initialize Map once
  useEffect(() => {
    if (!mapContainerRef.current) return

    if (!mapInstanceRef.current) {
      const map = L.map(mapContainerRef.current, {
        zoomControl: false
      }).setView([37.0662, 37.3833], 13)

      // Varsayılan olarak OpenStreetMap katmanını ekle
      baseLayers.osm.addTo(map)

      // Kontrol çubuğu - katman seçici
      L.control.layers(baseLayers, {}, {
        position: 'topright',
        collapsible: false
      }).addTo(map)

      L.control.zoom({ position: 'bottomright' }).addTo(map)
      mapInstanceRef.current = map
    }

    return () => {
      if (mapInstanceRef.current) {
        mapInstanceRef.current.remove()
        mapInstanceRef.current = null
      }
    }
  }, [])

  // Update Markers when vehicles or filter changes
  useEffect(() => {
    const map = mapInstanceRef.current
    if (!map) return

    const safeVehicles = Array.isArray(vehicles) ? vehicles : []
    const filteredVehicles = safeVehicles.filter(v => {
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

    const currentIds = new Set(filteredVehicles.map(v => v.id))

    // Remove old markers not in current filter/list
    Object.keys(markersRef.current).forEach(id => {
      if (!currentIds.has(Number(id))) {
        map.removeLayer(markersRef.current[id])
        delete markersRef.current[id]
      }
    })

    // Add or update markers
    filteredVehicles.forEach(v => {
      const statusColors = {
        active: '#10b981',    // Emerald Green
        idle: '#f59e0b',      // Amber Yellow
        alarm: '#ef4444',     // Red Alarm
        stopped: '#64748b'    // Slate Grey
      }
      const color = statusColors[v.status] || '#3b82f6'

      const svgIcon = L.divIcon({
        className: 'custom-vehicle-marker',
        html: `
          <div style="
            background-color: ${color};
            width: 36px;
            height: 36px;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            box-shadow: 0 0 15px ${color};
            border: 2px solid #ffffff;
            transform: rotate(${v.heading || 0}deg);
            transition: all 0.5s ease-in-out;
            filter: invert(100%) hue-rotate(180deg); /* Harita filtresini ikon için geri al */
          ">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 2L19 21L12 17L5 21L12 2Z"></path>
            </svg>
          </div>
        `,
        iconSize: [36, 36],
        iconAnchor: [18, 18],
        popupAnchor: [0, -20]
      })

      const lat = Number(v.latitude)
      const lng = Number(v.longitude)
      const safeSpeed = Number(v.speed || 0).toFixed(1)
      const safeAccuracy = Number(v.accuracy || 0).toFixed(1)

      const popupContent = `
        <div style="font-family: sans-serif; color: #1e293b; min-width: 180px; filter: invert(100%) hue-rotate(180deg);">
          <div style="font-weight: bold; font-size: 14px; border-bottom: 1px solid #cbd5e1; padding-bottom: 4px; margin-bottom: 6px; display: flex; justify-content: space-between;">
            <span>${v.plate || '-'}</span>
            <span style="color: ${color}; text-transform: uppercase; font-size: 11px;">${v.status || 'offline'}</span>
          </div>
          <div style="font-size: 12px; line-height: 1.5;">
            <div><b>Sürücü:</b> ${v.driver || 'Atanmadı'}</div>
            <div><b>Marka/Model:</b> ${v.brand || ''} ${v.model || ''} (${v.year || '-'})</div>
            <div><b>Hız:</b> <span style="font-size: 14px; font-weight: bold; color: #0284c7;">${safeSpeed} km/s</span></div>
            <div><b>Kontak:</b> ${v.ignition ? 'Açık' : 'Kapalı'}</div>
            <div><b>Hata Payı:</b> ${safeAccuracy} m</div>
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

  }, [vehicles, filter])

  return (
    <div className="w-full h-full relative overflow-hidden bg-[#0f172a]">
      <div ref={mapContainerRef} className="w-full h-full z-0" />
      {/* Katman Seçici UI */}
      <div className="absolute top-2 left-2 flex gap-2 bg-slate-900/90 rounded-xl p-2 border border-slate-800 text-sm">
        <button
          onClick={() => setTileLayer('osm')}
          className={tileLayer === 'osm' ? 'bg-emerald-600 text-white font-bold rounded px-3 py-1' : 'text-slate-300 hover:text-emerald-400 rounded px-3 py-1 hover:bg-emerald-500/20 transition-colors'}
        >
          Koyu Harita
        </button>
        <button
          onClick={() => setTileLayer('dark')}
          className={tileLayer === 'dark' ? 'bg-emerald-600 text-white font-bold rounded px-3 py-1' : 'text-slate-300 hover:text-emerald-400 rounded px-3 py-1 hover:bg-emerald-500/20 transition-colors'}
        >
          Açık Sokak
        </button>
        <button
          onClick={() => setTileLayer('satellite')}
          className={tileLayer === 'satellite' ? 'bg-emerald-600 text-white font-bold rounded px-3 py-1' : 'text-slate-300 hover:text-emerald-400 rounded px-3 py-1 hover:bg-emerald-500/20 transition-colors'}
        >
          Gerçek Uydu
        </button>
      </div>
    </div>
  )
}

export default MapView
