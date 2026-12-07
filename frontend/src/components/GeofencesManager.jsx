import React, { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { API_URL } from '../config'
import { authFetch } from '../auth'

const GeofencesManager = ({ geofences = [], userRole = 'viewer', onRefresh }) => {
  const canManage = userRole === 'admin' || userRole === 'fleet_manager'
  const mapContainerRef = useRef(null)
  const mapRef = useRef(null)
  const geofenceLayerRef = useRef(null)
  const drawLayerRef = useRef(null)

  const [isDrawing, setIsDrawing] = useState(false)
  const [draftPoints, setDraftPoints] = useState([])
  const [name, setName] = useState('')
  const [isActive, setIsActive] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [focusedId, setFocusedId] = useState(null)

  const isDrawingRef = useRef(false)
  useEffect(() => {
    isDrawingRef.current = isDrawing
  }, [isDrawing])

  const safeGeofences = Array.isArray(geofences) ? geofences : []

  // Initialize Leaflet map
  useEffect(() => {
    if (!mapContainerRef.current || mapRef.current) return

    const map = L.map(mapContainerRef.current, {
      zoomControl: false,
    }).setView([37.0662, 37.3833], 12)

    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 19,
    }).addTo(map)

    L.control.zoom({ position: 'bottomright' }).addTo(map)

    geofenceLayerRef.current = L.layerGroup().addTo(map)
    drawLayerRef.current = L.layerGroup().addTo(map)

    map.on('click', (e) => {
      if (!isDrawingRef.current) return
      const { lat, lng } = e.latlng
      setDraftPoints((prev) => [...prev, [Number(lat.toFixed(6)), Number(lng.toFixed(6))]])
    })

    mapRef.current = map

    return () => {
      map.remove()
      mapRef.current = null
    }
  }, [])

  // Render existing geofences on map
  useEffect(() => {
    const layer = geofenceLayerRef.current
    if (!layer) return
    layer.clearLayers()

    safeGeofences.forEach((gf) => {
      const coords = Array.isArray(gf.coordinates) ? gf.coordinates : []
      if (coords.length < 3) return
      const isFocused = focusedId === gf.id
      const polygon = L.polygon(coords, {
        color: gf.is_active ? (isFocused ? '#34d399' : '#10b981') : '#64748b',
        fillColor: gf.is_active ? '#10b981' : '#64748b',
        fillOpacity: isFocused ? 0.35 : gf.is_active ? 0.2 : 0.1,
        weight: isFocused ? 3 : 2,
        dashArray: gf.is_active ? undefined : '6, 6',
      }).addTo(layer)

      polygon.bindTooltip(
        `${gf.name} (${gf.is_active ? 'Aktif' : 'Pasif'})`,
        { sticky: true }
      )
    })
  }, [geofences, focusedId])

  // Render draft drawing polygon + vertices
  useEffect(() => {
    const layer = drawLayerRef.current
    if (!layer) return
    layer.clearLayers()

    if (draftPoints.length === 0) return

    draftPoints.forEach((pt, idx) => {
      L.circleMarker(pt, {
        radius: 6,
        color: '#ffffff',
        weight: 2,
        fillColor: '#f59e0b',
        fillOpacity: 1,
      })
        .bindTooltip(`Nokta ${idx + 1}`, { direction: 'top' })
        .addTo(layer)
    })

    if (draftPoints.length >= 3) {
      L.polygon(draftPoints, {
        color: '#f59e0b',
        fillColor: '#f59e0b',
        fillOpacity: 0.25,
        weight: 2,
        dashArray: '4, 4',
      }).addTo(layer)
    } else if (draftPoints.length === 2) {
      L.polyline(draftPoints, {
        color: '#f59e0b',
        weight: 2,
        dashArray: '4, 4',
      }).addTo(layer)
    }
  }, [draftPoints])

  const startDrawing = () => {
    setIsDrawing(true)
    setDraftPoints([])
    setName('')
    setIsActive(true)
    setError('')
  }

  const cancelDrawing = () => {
    setIsDrawing(false)
    setDraftPoints([])
    setName('')
    setError('')
  }

  const handleSaveGeofence = async (e) => {
    e.preventDefault()
    setError('')
    if (!name.trim()) {
      setError('Lütfen bölge adı girin.')
      return
    }
    if (draftPoints.length < 3) {
      setError('Poligon oluşturmak için haritaya en az 3 nokta tıklayın.')
      return
    }
    setSaving(true)
    try {
      const res = await authFetch(`${API_URL}/api/geofences`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: name.trim(),
          coordinates: draftPoints,
          is_active: isActive,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        const msg = Array.isArray(data.detail)
          ? data.detail.map((d) => d.msg).join(', ')
          : data.detail || 'Bölge kaydedilemedi.'
        setError(msg)
        return
      }
      setIsDrawing(false)
      setDraftPoints([])
      setName('')
      await onRefresh?.()
    } catch {
      setError('Sunucuya bağlanılamadı.')
    } finally {
      setSaving(false)
    }
  }

  const handleToggle = async (gf) => {
    try {
      const res = await authFetch(`${API_URL}/api/geofences/${gf.id}/toggle`, {
        method: 'PATCH',
      })
      if (res.ok) {
        await onRefresh?.()
      }
    } catch {
      alert('Bölge durumu güncellenemedi.')
    }
  }

  const handleDelete = async (gf) => {
    if (!window.confirm(`"${gf.name}" bölgesini silmek istediğinize emin misiniz?`)) return
    try {
      const res = await authFetch(`${API_URL}/api/geofences/${gf.id}`, {
        method: 'DELETE',
      })
      if (res.ok) {
        if (focusedId === gf.id) setFocusedId(null)
        await onRefresh?.()
      }
    } catch {
      alert('Bölge silinemedi.')
    }
  }

  const focusGeofence = (gf) => {
    setFocusedId(gf.id)
    const map = mapRef.current
    const coords = Array.isArray(gf.coordinates) ? gf.coordinates : []
    if (map && coords.length >= 3) {
      map.fitBounds(L.latLngBounds(coords), { padding: [50, 50] })
    }
  }

  return (
    <div className="flex flex-col lg:flex-row h-full overflow-hidden">
      {/* Left Geofence List & Creation Form */}
      <div className="w-full lg:w-96 border-b lg:border-b-0 lg:border-r border-slate-800 bg-slate-950/90 flex flex-col overflow-hidden max-h-[50vh] lg:max-h-none">
        <div className="p-4 border-b border-slate-800 flex items-center justify-between">
          <div>
            <h2 className="text-base font-bold text-white">Bölgeler (Geofence)</h2>
            <p className="text-xs text-slate-400">{safeGeofences.length} tanımlı bölge</p>
          </div>
          {canManage && !isDrawing && (
            <button
              type="button"
              onClick={startDrawing}
              className="px-3 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs shadow transition-colors"
            >
              + Yeni Bölge Ekle
            </button>
          )}
        </div>

        {/* Interactive Polygon Creation Box */}
        {isDrawing && (
          <form
            onSubmit={handleSaveGeofence}
            className="p-4 border-b border-amber-500/30 bg-amber-500/5 space-y-3"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-amber-300 uppercase tracking-wider">
                Haritada Poligon Çizimi Aktif
              </span>
              <span className="text-xs font-mono px-2 py-0.5 rounded bg-amber-500/20 text-amber-300">
                {draftPoints.length} nokta
              </span>
            </div>
            <p className="text-[11px] text-slate-400">
              Sağdaki haritada köşe noktalarına tıklayarak çokgen çizin (en az 3 nokta).
            </p>

            {error && (
              <div className="p-2 rounded-lg bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
                {error}
              </div>
            )}

            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Bölge adı (örn. Gaziantep Merkez Depo)"
              className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
            />

            <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={isActive}
                onChange={(e) => setIsActive(e.target.checked)}
                className="rounded border-slate-600 bg-slate-900 accent-emerald-500"
              />
              Aktif olarak kaydet
            </label>

            <div className="flex gap-2">
              <button
                type="button"
                disabled={draftPoints.length === 0}
                onClick={() => setDraftPoints((prev) => prev.slice(0, -1))}
                className="flex-1 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 text-xs font-medium"
              >
                Geri Al
              </button>
              <button
                type="button"
                disabled={draftPoints.length === 0}
                onClick={() => setDraftPoints([])}
                className="flex-1 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 text-xs font-medium"
              >
                Temizle
              </button>
            </div>

            <div className="flex gap-2 pt-1">
              <button
                type="button"
                onClick={cancelDrawing}
                className="flex-1 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-semibold"
              >
                İptal
              </button>
              <button
                type="submit"
                disabled={saving || draftPoints.length < 3}
                className="flex-1 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white text-xs font-bold"
              >
                {saving ? 'Kaydediliyor...' : 'Bölgeyi Kaydet'}
              </button>
            </div>
          </form>
        )}

        {/* Saved Regions List */}
        <div className="flex-1 overflow-y-auto p-3 space-y-2.5">
          {safeGeofences.length === 0 ? (
            <div className="text-center py-8 text-xs text-slate-500">
              Henüz kayıtlı bölge yok. "+ Yeni Bölge Ekle" ile haritada çizim yapabilirsiniz.
            </div>
          ) : (
            safeGeofences.map((gf) => (
              <div
                key={gf.id}
                className={`p-3 rounded-xl border transition-colors ${
                  focusedId === gf.id
                    ? 'bg-slate-900 border-emerald-500/60'
                    : 'bg-slate-900/70 border-slate-800 hover:border-slate-700'
                }`}
              >
                <div className="flex items-start justify-between gap-2 mb-2">
                  <div>
                    <button
                      type="button"
                      onClick={() => focusGeofence(gf)}
                      className="text-left font-bold text-sm text-white hover:text-emerald-400 transition-colors"
                    >
                      {gf.name}
                    </button>
                    <div className="text-[11px] text-slate-500 mt-0.5">
                      {Array.isArray(gf.coordinates) ? gf.coordinates.length : 0} köşe noktası
                    </div>
                  </div>
                  <span
                    className={`text-[10px] font-bold px-2 py-0.5 rounded-full border shrink-0 ${
                      gf.is_active
                        ? 'bg-emerald-500/20 text-emerald-400 border-emerald-500/40'
                        : 'bg-slate-700 text-slate-400 border-slate-600'
                    }`}
                  >
                    {gf.is_active ? 'AKTİF' : 'PASİF'}
                  </span>
                </div>

                <div className="flex items-center gap-2 pt-2 border-t border-slate-800/80">
                  <button
                    type="button"
                    onClick={() => focusGeofence(gf)}
                    className="flex-1 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium"
                  >
                    Göster
                  </button>
                  {canManage && (
                    <>
                      <button
                        type="button"
                        onClick={() => handleToggle(gf)}
                        className="flex-1 py-1.5 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 border border-amber-500/30 text-xs font-semibold"
                      >
                        {gf.is_active ? 'Pasif Yap' : 'Aktif Yap'}
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDelete(gf)}
                        className="px-3 py-1.5 rounded-lg bg-rose-500/15 hover:bg-rose-500/25 text-rose-400 border border-rose-500/30 text-xs font-semibold"
                      >
                        Sil
                      </button>
                    </>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      </div>

      {/* Right Interactive Map */}
      <div className="flex-1 relative bg-[#0f172a] min-h-[360px]">
        <div
          ref={mapContainerRef}
          className={`w-full h-full z-0 map-dark-tiles ${isDrawing ? 'cursor-crosshair' : ''}`}
        />
        {isDrawing && (
          <div className="absolute top-3 left-1/2 -translate-x-1/2 z-[1000] px-4 py-2 rounded-full bg-amber-500 text-slate-950 font-bold text-xs shadow-xl">
            Haritaya tıklayarak köşe noktalarını ekleyin ({draftPoints.length} nokta)
          </div>
        )}
      </div>
    </div>
  )
}

export default GeofencesManager
