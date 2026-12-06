import React, { useState, useEffect, useRef } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'

const RoutePlayback = ({ vehicleId, history }) => {
  const [mapRef, setMapRef] = useState(null)
  const [playbackRef, setPlaybackRef] = useState(null)
  const [speedMultiplier, setSpeedMultiplier] = useState(1)
  const [currentIndex, setCurrentIndex] = useState(0)
  const [isPlaying, setIsPlaying] = useState(false)
  const [totalDistance, setTotalDistance] = useState(0)
  const [maxSpeed, setMaxSpeed] = useState(0)
  const [idleTime, setIdleTime] = useState(0)
  const [pointRefs, setPointRefs] = useState([])
  const markerRef = useRef(null)

  // Calculate total distance and stats
  useEffect(() => {
    if (history.length < 2) {
      setTotalDistance(0)
      setMaxSpeed(0)
      setIdleTime(0)
      return
    }

    let totalDist = 0
    let maxSpeedVal = 0
    let idleTimeMs = 0

    for (let i = 1; i < history.length; i++) {
      const prev = history[i - 1]
      const curr = history[i]

      // Distance calculation (Haversine approximation)
      const R = 6371 // Earth radius in km
      const lat1 = prev.latitude * Math.PI / 180
      const lat2 = curr.latitude * Math.PI / 180
      const dLat = (curr.latitude - prev.latitude) * Math.PI / 180
      const dLng = (curr.longitude - prev.longitude) * Math.PI / 180

      const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLng / 2) ** 2
      const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a))
      const dist = R * c // km
      totalDist += dist

      if (curr.speed > maxSpeedVal) {
        maxSpeedVal = curr.speed
      }

      // Idle detection: speed < 5 km/h for consecutive points
      if (curr.speed < 5 && prev.speed < 5) {
        // Estimate time difference
        const timeDiff = new Date(curr.recorded_at).getTime() - new Date(prev.recorded_at).getTime()
        if (timeDiff > 0) {
          idleTimeMs += timeDiff
        }
      }
    }

    setTotalDistance(parseFloat(totalDist.toFixed(2)))
    setMaxSpeed(parseInt(maxSpeedVal, 10))
    // Idle time in minutes
    setIdleTime(Math.round(idleTimeMs / 60000))
  }, [history])

  // Add all route points to map
  useEffect(() => {
    if (!mapRef || history.length < 2) return

    // Clear existing polyline and markers
    if (mapRef.current) {
      const layers = mapRef.current.getLayers()
      layers.forEach(layer => {
        if (layer instanceof L.Polyline || layer instanceof L.Marker) {
          mapRef.current.removeLayer(layer)
        }
      })
    }

    // Create polyline from all history points
    const coords = history.map(h => [h.latitude, h.longitude])
    const polyline = L.polyline(coords, {
      color: '#10b981',
      weight: 4,
      opacity: 0.8,
      className: 'custom-route-polyline'
    }).addTo(mapRef.current)

    // Fit map to route bounds
    const bounds = L.latLngBounds(coords)
    mapRef.current.fitBounds(bounds, { padding: [50, 50] })

    // Add start/end markers
    L.marker([coords[0]]).addTo(mapRef.current).bindPopup('<b>Başlangıç</b>')
    L.marker([coords[coords.length - 1]]).addTo(mapRef.current).bindPopup('<b>Bitiş</b>')
  }, [mapRef, history])

  // Update vehicle marker position during playback
  useEffect(() => {
    if (!mapRef || currentIndex >= history.length || !isPlaying) return

    const point = history[currentIndex]
    if (markerRef.current) {
      markerRef.current.setLatLng([point.latitude, point.longitude])
    }

    // Calculate stats incrementally
    if (currentIndex > 0) {
      const prev = history[currentIndex - 1]
      const curr = point
      const R = 6371
      const lat1 = prev.latitude * Math.PI / 180
      const lat2 = curr.latitude * Math.PI / 180
      const dLat = (curr.latitude - prev.latitude) * Math.PI / 180
      const dLng = (curr.longitude - prev.longitude) * Math.PI / 180
      const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLng / 2) ** 2
      const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a))
      const dist = R * c
      const prevTotal = parseFloat(totalDistance || '0')
      setTotalDistance(prevTotal + dist)

      if (curr.speed > maxSpeed) {
        setMaxSpeed(curr.speed)
      }
    }
  }, [currentIndex, isPlaying, totalDistance, maxSpeed])

  // Control handlers
  const handlePlay = () => setIsPlaying(true)
  const handlePause = () => setIsPlaying(false)
  const handleReset = () => {
    setCurrentIndex(0)
    setIsPlaying(false)
    setSpeedMultiplier(1)
  }
  const handleSpeedChange = (e) => setSpeedMultiplier(Number(e.target.value))

  // Playback interval
  useEffect(() => {
    if (!isPlaying || currentIndex >= history.length - 1) return

    const interval = 1000 / (60 * speedMultiplier) // ms per step
    const timeout = setTimeout(() => {
      setCurrentIndex(prev => Math.min(prev + 1, history.length - 1))
      if (currentIndex < history.length - 1) {
        handlePlay() // Continue playing
      }
    }, interval)

    return () => clearTimeout(timeout)
  }, [isPlaying, currentIndex, speedMultiplier, history.length])

  if (history.length === 0) {
    return null
  }

  return (
    <div className="bg-slate-900/90 border border-slate-800 rounded-xl p-4 shadow-sm max-w-md">
      {/* Playback Controls */}
      <div className="flex flex-col sm:flex-row gap-2 mb-4">
        <button
          onClick={handleReset}
          disabled={currentIndex === 0 && !isPlaying}
          className="flex-1 py-2 bg-emerald-600/20 text-emerald-400 rounded hover:bg-emerald-500/30 transition-colors text-sm font-medium"
        >
          Sıfırla
        </button>
        <button
          onClick={handlePlay}
          disabled={isPlaying || currentIndex >= history.length - 1}
          className="flex-1 py-2 bg-emerald-600 text-white rounded hover:bg-emerald-500/30 transition-colors text-sm font-medium"
        >
          ▶ {isPlaying ? 'Durdur' : 'Oynat'}
        </button>
        <button
          onClick={handlePause}
          disabled={!isPlaying}
          className="flex-1 py-2 bg-rose-600 text-white rounded hover:bg-rose-500/30 transition-colors text-sm font-medium"
        >
          ⏸ Duraklat
        </button>
        <span className="text-sm text-slate-400 flex-1">
          Hız: {speedMultiplier}x
        </span>
        <input
          type="range"
          min="1"
          max="4"
          value={speedMultiplier}
          onChange={handleSpeedChange}
          className="w-24"
        />
      </div>

      {/* Summary Card */}
      <div className="grid grid-cols-2 gap-3 text-xs text-slate-400 mt-3">
        <div>
          <div className="font-bold">{totalDistance} km</div>
          <div>Toplam Mesafe</div>
        </div>
        <div>
          <div className="font-bold">{maxSpeed} km/h</div>
          <div>Maks Hız</div>
        </div>
        <div>
          <div className="font-bold">{idleTime} dk</div>
          <div>Rölanti</div>
        </div>
      </div>

      {/* Playback Area */}
      <div className="mt-3">
        {/* Map Container */}
        {mapRef ? (
          <div
            ref={setMapRef}
            className="w-full h-64 bg-slate-950 rounded-md overflow-hidden"
          />
        ) : (
          <div
            className="w-full h-64 bg-slate-950 rounded-md overflow-hidden text-center text-slate-500"
          >
            Harita yükleniyor...
          </div>
        )}

        {/* Time/Progress Display */}
        {isPlaying && currentIndex < history.length && (
          <div className="mt-2 text-xs text-emerald-400">
            {currentIndex + 1} / {history.length} nokta ·
            {new Date(history[currentIndex].recorded_at).toLocaleTimeString()}
          </div>
        )}
      </div>
    </div>
  )
}

export default RoutePlayback