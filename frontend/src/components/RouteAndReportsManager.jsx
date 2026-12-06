import React, { useState, useEffect, useRef, useCallback } from 'react'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { API_URL } from '../config'
import { authFetch } from '../auth'

const formatDateTimeLocal = (date) => {
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

const formatTrDateTime = (isoStr) => {
  if (!isoStr) return '-'
  const d = new Date(isoStr.endsWith('Z') ? isoStr : `${isoStr}Z`)
  if (Number.isNaN(d.getTime())) return isoStr
  return d.toLocaleString('tr-TR', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

const formatDuration = (minutes) => {
  const total = Math.max(0, Math.round(Number(minutes || 0)))
  if (total < 60) return `${total} dk`
  const h = Math.floor(total / 60)
  const m = total % 60
  return m > 0 ? `${h} sa ${m} dk` : `${h} sa`
}

const escapeCsv = (val) => {
  const str = val == null ? '' : String(val)
  if (/[",;\n\r]/.test(str)) return `"${str.replace(/"/g, '""')}"`
  return str
}

const downloadCsvFile = (headers, rows, filename) => {
  const lines = [
    headers.map(escapeCsv).join(';'),
    ...rows.map((r) => r.map(escapeCsv).join(';')),
  ]
  const blob = new Blob(['\uFEFF' + lines.join('\r\n')], {
    type: 'text/csv;charset=utf-8;',
  })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

const renderExpiryBadge = (label, status, daysLeft, dateStr) => {
  if (status === 'expired') {
    return (
      <span className="inline-flex px-2 py-0.5 text-[10px] font-bold rounded-full bg-rose-500/20 text-rose-300 border border-rose-500/50">
        {label}: Süresi Doldu
      </span>
    )
  }
  if (status === 'critical') {
    return (
      <span className="inline-flex px-2 py-0.5 text-[10px] font-bold rounded-full bg-rose-500/20 text-rose-300 border border-rose-500/50">
        {label}: {daysLeft}g (Kritik)
      </span>
    )
  }
  if (status === 'expiring') {
    return (
      <span className="inline-flex px-2 py-0.5 text-[10px] font-bold rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/50">
        {label}: {daysLeft}g
      </span>
    )
  }
  return <span className="text-[11px] text-slate-400 font-mono">{dateStr || '-'}</span>
}

const ALERT_TYPE_TR = {
  GEOFENCE_ENTER: 'Bölge Giriş',
  GEOFENCE_EXIT: 'Bölge Çıkış',
  MOCK_GPS: 'Sahte GPS',
  SIGNAL_LOST: 'Sinyal Kaybı',
  SPEED_VIOLATION: 'Hız İhlali',
}

const RouteAndReportsManager = ({ vehicles = [] }) => {
  const safeVehicles = Array.isArray(vehicles) ? vehicles : []
  const now = new Date()
  const dayAgo = new Date(now.getTime() - 24 * 60 * 60 * 1000)
  const weekAgo = new Date(now.getTime() - 7 * 24 * 60 * 60 * 1000)

  const [subTab, setSubTab] = useState('route') // 'route' | 'fleet' | 'alerts'

  // --- Route History Playback State ---
  const [selectedVehicleId, setSelectedVehicleId] = useState(
    safeVehicles[0]?.id ? String(safeVehicles[0].id) : ''
  )
  const [routeStart, setRouteStart] = useState(formatDateTimeLocal(dayAgo))
  const [routeEnd, setRouteEnd] = useState(formatDateTimeLocal(now))
  const [routeLoading, setRouteLoading] = useState(false)
  const [routeError, setRouteError] = useState('')
  const [routeData, setRouteData] = useState({
    vehicle: null,
    summary: {},
    stops: [],
    points: [],
  })
  const [isPlaying, setIsPlaying] = useState(false)
  const [playIndex, setPlayIndex] = useState(0)
  const [speedMult, setSpeedMult] = useState(1) // 1 | 2 | 4

  const mapContainerRef = useRef(null)
  const mapRef = useRef(null)
  const routeLayerRef = useRef(null)
  const stopLayerRef = useRef(null)
  const playMarkerRef = useRef(null)

  // --- Fleet KM & Fuel Summary State ---
  const [fleetStart, setFleetStart] = useState(formatDateTimeLocal(weekAgo))
  const [fleetEnd, setFleetEnd] = useState(formatDateTimeLocal(now))
  const [fleetLoading, setFleetLoading] = useState(false)
  const [fleetError, setFleetError] = useState('')
  const [fleetSummary, setFleetSummary] = useState({ totals: {}, vehicles: [] })

  // --- Alerts Report State ---
  const [alertsVehicleId, setAlertsVehicleId] = useState('')
  const [alertsStart, setAlertsStart] = useState(formatDateTimeLocal(weekAgo))
  const [alertsEnd, setAlertsEnd] = useState(formatDateTimeLocal(now))
  const [alertsLoading, setAlertsLoading] = useState(false)
  const [alertsData, setAlertsData] = useState({ summary: {}, rows: [] })

  // Keep default vehicle synced once vehicles load
  useEffect(() => {
    if (!selectedVehicleId && safeVehicles.length > 0) {
      setSelectedVehicleId(String(safeVehicles[0].id))
    }
  }, [safeVehicles, selectedVehicleId])

  // Load route history from GET /api/reports/route-history
  const loadRouteHistory = useCallback(
    async (vidOverride, startOverride, endOverride) => {
      const vid = vidOverride ?? selectedVehicleId
      if (!vid) return
      setRouteLoading(true)
      setRouteError('')
      setIsPlaying(false)
      setPlayIndex(0)
      try {
        const params = new URLSearchParams({ vehicle_id: String(vid) })
        const sVal = startOverride ?? routeStart
        const eVal = endOverride ?? routeEnd
        if (sVal) {
          const d = new Date(sVal)
          if (!Number.isNaN(d.getTime())) params.set('start', d.toISOString())
        }
        if (eVal) {
          const d = new Date(eVal)
          if (!Number.isNaN(d.getTime())) params.set('end', d.toISOString())
        }
        const res = await authFetch(`${API_URL}/api/reports/route-history?${params.toString()}`)
        const data = await res.json().catch(() => ({}))
        if (!res.ok) {
          setRouteError(data.detail || 'Güzergah geçmişi alınamadı.')
          setRouteData({ vehicle: null, summary: {}, stops: [], points: [] })
          return
        }
        setRouteData({
          vehicle: data.vehicle || null,
          summary: data.summary || {},
          stops: Array.isArray(data.stops) ? data.stops : [],
          points: Array.isArray(data.points) ? data.points : [],
        })
      } catch {
        setRouteError('Sunucuya bağlanılamadı.')
      } finally {
        setRouteLoading(false)
      }
    },
    [selectedVehicleId, routeStart, routeEnd]
  )

  // Load Fleet Summary from GET /api/reports/fleet-summary
  const loadFleetSummary = useCallback(async () => {
    setFleetLoading(true)
    setFleetError('')
    try {
      const params = new URLSearchParams()
      if (fleetStart) {
        const d = new Date(fleetStart)
        if (!Number.isNaN(d.getTime())) params.set('start', d.toISOString())
      }
      if (fleetEnd) {
        const d = new Date(fleetEnd)
        if (!Number.isNaN(d.getTime())) params.set('end', d.toISOString())
      }
      const res = await authFetch(`${API_URL}/api/reports/fleet-summary?${params.toString()}`)
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setFleetError(data.detail || 'Filo özet raporu alınamadı.')
        return
      }
      setFleetSummary({
        totals: data.totals || {},
        vehicles: Array.isArray(data.vehicles) ? data.vehicles : [],
      })
    } catch {
      setFleetError('Sunucuya bağlanılamadı.')
    } finally {
      setFleetLoading(false)
    }
  }, [fleetStart, fleetEnd])

  // Load Alerts Report
  const loadAlertsReport = useCallback(async () => {
    setAlertsLoading(true)
    try {
      const params = new URLSearchParams()
      if (alertsVehicleId) params.set('vehicle_id', alertsVehicleId)
      if (alertsStart) {
        const d = new Date(alertsStart)
        if (!Number.isNaN(d.getTime())) params.set('start_date', d.toISOString())
      }
      if (alertsEnd) {
        const d = new Date(alertsEnd)
        if (!Number.isNaN(d.getTime())) params.set('end_date', d.toISOString())
      }
      const res = await authFetch(`${API_URL}/api/reports/alerts?${params.toString()}`)
      if (res.ok) {
        const data = await res.json()
        setAlertsData({
          summary: data.summary || {},
          rows: Array.isArray(data.rows) ? data.rows : [],
        })
      }
    } catch {
      // Quiet fallback
    } finally {
      setAlertsLoading(false)
    }
  }, [alertsVehicleId, alertsStart, alertsEnd])

  // Auto-load when switching sub-tabs
  useEffect(() => {
    if (subTab === 'route' && selectedVehicleId) {
      loadRouteHistory(selectedVehicleId)
    } else if (subTab === 'fleet') {
      loadFleetSummary()
    } else if (subTab === 'alerts') {
      loadAlertsReport()
    }
  }, [subTab])

  // Initialize Leaflet Map when Route sub-tab is active
  useEffect(() => {
    if (subTab !== 'route') return
    if (!mapContainerRef.current || mapRef.current) return

    const map = L.map(mapContainerRef.current, { zoomControl: false }).setView(
      [37.0662, 37.3833],
      12
    )
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 19,
    }).addTo(map)
    L.control.zoom({ position: 'bottomright' }).addTo(map)

    routeLayerRef.current = L.layerGroup().addTo(map)
    stopLayerRef.current = L.layerGroup().addTo(map)
    mapRef.current = map

    return () => {
      map.remove()
      mapRef.current = null
      routeLayerRef.current = null
      stopLayerRef.current = null
      playMarkerRef.current = null
    }
  }, [subTab])

  // Draw colored route polyline + P (X dk duraklama) stop markers
  useEffect(() => {
    const map = mapRef.current
    const routeLayer = routeLayerRef.current
    const stopLayer = stopLayerRef.current
    if (!map || !routeLayer || !stopLayer) return

    routeLayer.clearLayers()
    stopLayer.clearLayers()
    if (playMarkerRef.current) {
      map.removeLayer(playMarkerRef.current)
      playMarkerRef.current = null
    }

    const pts = (routeData.points || []).filter(
      (p) =>
        p &&
        p.latitude != null &&
        p.longitude != null &&
        Number.isFinite(Number(p.latitude)) &&
        Number.isFinite(Number(p.longitude))
    )

    if (pts.length > 0) {
      const coords = pts.map((p) => [Number(p.latitude), Number(p.longitude)])
      if (coords.length >= 2) {
        L.polyline(coords, {
          color: '#10b981',
          weight: 5,
          opacity: 0.9,
        }).addTo(routeLayer)
      }

      L.circleMarker(coords[0], {
        radius: 7,
        color: '#ffffff',
        weight: 2,
        fillColor: '#10b981',
        fillOpacity: 1,
      })
        .bindPopup('<b>Başlangıç Noktası</b>')
        .addTo(routeLayer)

      L.circleMarker(coords[coords.length - 1], {
        radius: 7,
        color: '#ffffff',
        weight: 2,
        fillColor: '#f43f5e',
        fillOpacity: 1,
      })
        .bindPopup('<b>Bitiş Noktası</b>')
        .addTo(routeLayer)

      map.fitBounds(L.latLngBounds(coords), { padding: [50, 50], maxZoom: 15 })
    }

    // Draw "P (X dk duraklama)" stop markers
    const stops = Array.isArray(routeData.stops) ? routeData.stops : []
    stops.forEach((st) => {
      if (st.latitude == null || st.longitude == null) return
      const mins = Math.round(Number(st.duration_minutes || 0))
      const stopIcon = L.divIcon({
        className: 'route-stop-marker',
        html: `
          <div style="
            display: inline-flex;
            align-items: center;
            gap: 4px;
            background: #f59e0b;
            color: #0f172a;
            font-weight: 800;
            font-size: 11px;
            font-family: system-ui, sans-serif;
            padding: 3px 8px;
            border-radius: 999px;
            border: 2px solid #ffffff;
            box-shadow: 0 2px 10px rgba(0,0,0,0.45);
            white-space: nowrap;
          ">
            <span style="background:#0f172a;color:#fbbf24;border-radius:50%;width:16px;height:16px;display:inline-flex;align-items:center;justify-content:center;font-size:10px;">P</span>
            <span>(${mins} dk duraklama)</span>
          </div>
        `,
        iconSize: [120, 26],
        iconAnchor: [60, 13],
      })

      L.marker([Number(st.latitude), Number(st.longitude)], { icon: stopIcon })
        .bindPopup(
          `<div style="font-family:sans-serif;font-size:12px;color:#0f172a;">
            <b>Duraklama Noktası (${mins} dk)</b><br/>
            Başlangıç: ${formatTrDateTime(st.start_time)}<br/>
            Bitiş: ${formatTrDateTime(st.end_time)}
          </div>`
        )
        .addTo(stopLayer)
    })
  }, [routeData, subTab])

  // Animate vehicle playback marker along the route
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    const pts = routeData.points || []
    if (pts.length === 0) return

    const idx = Math.min(playIndex, pts.length - 1)
    const pt = pts[idx]
    if (!pt || pt.latitude == null || pt.longitude == null) return

    const latLng = [Number(pt.latitude), Number(pt.longitude)]
    const spdStr = `${Number(pt.speed || 0).toFixed(1)} km/s`

    if (playMarkerRef.current) {
      playMarkerRef.current.setLatLng(latLng)
      playMarkerRef.current.setTooltipContent(spdStr)
    } else {
      const vehicleIcon = L.divIcon({
        className: 'playback-vehicle-icon',
        html: `
          <div style="
            width: 28px; height: 28px; border-radius: 50%;
            background: #38bdf8; border: 3px solid #ffffff;
            box-shadow: 0 0 18px #38bdf8;
            display: flex; align-items: center; justify-content: center;
          ">
            <div style="width: 8px; height: 8px; border-radius: 50%; background: #ffffff;"></div>
          </div>
        `,
        iconSize: [28, 28],
        iconAnchor: [14, 14],
      })
      playMarkerRef.current = L.marker(latLng, { icon: vehicleIcon })
        .bindTooltip(spdStr, { permanent: true, direction: 'top', offset: [0, -14] })
        .addTo(map)
    }
  }, [playIndex, routeData.points])

  // Playback timer loop (1x / 2x / 4x)
  useEffect(() => {
    const pts = routeData.points || []
    if (!isPlaying) return
    if (playIndex >= pts.length - 1) {
      setIsPlaying(false)
      return
    }
    const delayMs = Math.max(90, Math.round(600 / speedMult))
    const timer = setTimeout(() => {
      setPlayIndex((prev) => Math.min(prev + 1, pts.length - 1))
    }, delayMs)
    return () => clearTimeout(timer)
  }, [isPlaying, playIndex, speedMult, routeData.points])

  const applyQuickRouteRange = (hours) => {
    const end = new Date()
    const start = new Date(end.getTime() - hours * 60 * 60 * 1000)
    const sStr = formatDateTimeLocal(start)
    const eStr = formatDateTimeLocal(end)
    setRouteStart(sStr)
    setRouteEnd(eStr)
    loadRouteHistory(selectedVehicleId, sStr, eStr)
  }

  const handleExportFleetCsv = () => {
    const headers = [
      'Plaka',
      'Marka / Model',
      'Sürücü',
      'Dönem Mesafesi (km)',
      'Toplam KM (Odometer)',
      'Yakıt Tüketimi (L/100km)',
      'Tahmini Yakıt (Litre)',
      'Sürüş Süresi (dk)',
      'Park Süresi (dk)',
      'Maks Hız (km/s)',
      'Sonraki Bakım KM',
      'Kalan Bakım KM',
      'Sigorta Bitiş',
      'Muayene Bitiş',
    ]
    const rows = (fleetSummary.vehicles || []).map((v) => [
      v.plate,
      `${v.brand || ''} ${v.model || ''}`.trim(),
      v.driver || '-',
      Number(v.period_distance_km || 0).toFixed(2),
      Number(v.total_odometer_km || 0).toFixed(1),
      Number(v.fuel_consumption_per_100km || 8.5).toFixed(1),
      Number(v.estimated_fuel_liters || 0).toFixed(2),
      Number(v.driving_minutes || 0).toFixed(0),
      Number(v.parked_minutes || 0).toFixed(0),
      Number(v.max_speed || 0).toFixed(1),
      v.next_maintenance_km != null ? Number(v.next_maintenance_km).toFixed(0) : '-',
      v.maintenance_remaining_km != null ? Number(v.maintenance_remaining_km).toFixed(0) : '-',
      v.insurance_expiry_date || '-',
      v.inspection_expiry_date || '-',
    ])
    downloadCsvFile(headers, rows, `km-yakit-bakim-raporu-${new Date().toISOString().slice(0, 10)}.csv`)
  }

  const handleExportAlertsCsv = () => {
    const headers = ['Tarih / Saat', 'Plaka', 'Olay Türü', 'Önem', 'Açıklama']
    const rows = (alertsData.rows || []).map((a) => [
      formatTrDateTime(a.created_at),
      a.plate || '-',
      ALERT_TYPE_TR[a.alert_type] || a.alert_type,
      a.severity || '-',
      a.message || '-',
    ])
    downloadCsvFile(headers, rows, `alarm-ihlal-raporu-${new Date().toISOString().slice(0, 10)}.csv`)
  }

  const pts = routeData.points || []
  const currentPt = pts[Math.min(playIndex, Math.max(0, pts.length - 1))]

  return (
    <div className="flex flex-col h-full overflow-hidden">
      {/* Sub-tab Navigation Header */}
      <div className="px-4 sm:px-6 pt-4 pb-3 border-b border-slate-800 bg-slate-950/60 flex flex-wrap items-center justify-between gap-3 shrink-0">
        <div>
          <h2 className="text-lg font-bold text-white">Güzergah &amp; Raporlar</h2>
          <p className="text-xs text-slate-400">
            Rota oynatma, duraklama noktaları, KM &amp; tahmini yakıt tüketimi ve Excel/CSV dışa aktarma
          </p>
        </div>

        <div className="flex flex-wrap gap-1.5 bg-slate-900 p-1 rounded-xl border border-slate-800">
          {[
            { id: 'route', label: 'Güzergah Geçmişi' },
            { id: 'fleet', label: 'KM & Yakıt Raporu' },
            { id: 'alerts', label: 'Alarmlar & İhlaller' },
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setSubTab(t.id)}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold transition-colors ${
                subTab === t.id
                  ? 'bg-emerald-600 text-white shadow'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {/* SUB-TAB 1: ROUTE HISTORY PLAYBACK MAP */}
      {subTab === 'route' && (
        <div className="flex-1 flex flex-col overflow-hidden min-h-0">
          {/* Controls Bar */}
          <div className="p-3 sm:px-6 border-b border-slate-800 bg-slate-950/90 space-y-3 shrink-0">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5 items-end">
              <div>
                <label className="block text-[10px] uppercase font-bold text-slate-400 mb-1">
                  Araç Seçin
                </label>
                <select
                  value={selectedVehicleId}
                  onChange={(e) => setSelectedVehicleId(e.target.value)}
                  className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-emerald-500"
                >
                  {safeVehicles.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.plate} - {v.brand} {v.model}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-[10px] uppercase font-bold text-slate-400 mb-1">
                  Başlangıç
                </label>
                <input
                  type="datetime-local"
                  value={routeStart}
                  onChange={(e) => setRouteStart(e.target.value)}
                  className="w-full bg-slate-900 border border-slate-700 rounded-xl px-2.5 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div>
                <label className="block text-[10px] uppercase font-bold text-slate-400 mb-1">
                  Bitiş
                </label>
                <input
                  type="datetime-local"
                  value={routeEnd}
                  onChange={(e) => setRouteEnd(e.target.value)}
                  className="w-full bg-slate-900 border border-slate-700 rounded-xl px-2.5 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div className="flex gap-1.5">
                <button
                  type="button"
                  onClick={() => applyQuickRouteRange(24)}
                  className="flex-1 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold"
                >
                  Son 24s
                </button>
                <button
                  type="button"
                  onClick={() => applyQuickRouteRange(168)}
                  className="flex-1 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold"
                >
                  Son 7g
                </button>
              </div>

              <button
                type="button"
                disabled={routeLoading || !selectedVehicleId}
                onClick={() => loadRouteHistory()}
                className="w-full py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-bold shadow"
              >
                {routeLoading ? 'Yükleniyor...' : 'Güzergahı Göster'}
              </button>
            </div>

            {routeError && (
              <div className="p-2.5 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
                {routeError}
              </div>
            )}

            {/* Route Summary KPIs */}
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
              <div className="bg-slate-900 border border-slate-800 rounded-xl px-3 py-2">
                <div className="text-[10px] text-slate-500 uppercase font-bold">Toplam Mesafe</div>
                <div className="text-base font-black text-emerald-400 font-mono">
                  {Number(routeData.summary?.total_distance_km || 0).toFixed(2)} km
                </div>
              </div>
              <div className="bg-slate-900 border border-slate-800 rounded-xl px-3 py-2">
                <div className="text-[10px] text-slate-500 uppercase font-bold">Tahmini Yakıt</div>
                <div className="text-base font-black text-amber-400 font-mono">
                  {Number(routeData.summary?.estimated_fuel_liters || 0).toFixed(2)} L
                </div>
              </div>
              <div className="bg-slate-900 border border-slate-800 rounded-xl px-3 py-2">
                <div className="text-[10px] text-slate-500 uppercase font-bold">Ortalama Hız</div>
                <div className="text-base font-black text-sky-400 font-mono">
                  {Number(routeData.summary?.avg_speed || 0).toFixed(1)} km/s
                </div>
              </div>
              <div className="bg-slate-900 border border-slate-800 rounded-xl px-3 py-2">
                <div className="text-[10px] text-slate-500 uppercase font-bold">Maksimum Hız</div>
                <div className="text-base font-black text-rose-400 font-mono">
                  {Number(routeData.summary?.max_speed || 0).toFixed(1)} km/s
                </div>
              </div>
              <div className="bg-slate-900 border border-slate-800 rounded-xl px-3 py-2">
                <div className="text-[10px] text-slate-500 uppercase font-bold">
                  Duraklama (&gt;5 dk)
                </div>
                <div className="text-base font-black text-white font-mono">
                  {routeData.summary?.stop_count ?? 0} adet
                </div>
              </div>
            </div>
          </div>

          {/* Interactive Route Map */}
          <div className="flex-1 relative min-h-[260px] bg-[#0f172a]">
            <div ref={mapContainerRef} className="w-full h-full map-dark-tiles z-0" />
            {pts.length === 0 && !routeLoading && (
              <div className="absolute inset-0 flex items-center justify-center pointer-events-none z-[800]">
                <div className="bg-slate-950/90 border border-slate-700 rounded-2xl px-5 py-3 text-xs text-slate-300 shadow-xl">
                  Seçilen tarih aralığında rota kaydı bulunamadı. Canlı Simülasyonu açarak veya farklı bir tarih seçerek test edebilirsiniz.
                </div>
              </div>
            )}
          </div>

          {/* Bottom Playback Control Bar (Oynat / Duraklat / 1x-2x-4x) */}
          <div className="px-4 py-3 border-t border-slate-800 bg-slate-950 flex flex-col sm:flex-row items-center gap-3 shrink-0">
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                disabled={pts.length === 0}
                onClick={() => {
                  setIsPlaying(false)
                  setPlayIndex(0)
                }}
                className="px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 text-xs font-bold"
              >
                Sıfırla
              </button>
              <button
                type="button"
                disabled={pts.length < 2}
                onClick={() => setIsPlaying((p) => !p)}
                className={`px-4 py-2 rounded-xl text-white text-xs font-extrabold transition-colors disabled:opacity-40 ${
                  isPlaying
                    ? 'bg-rose-600 hover:bg-rose-500'
                    : 'bg-emerald-600 hover:bg-emerald-500'
                }`}
              >
                {isPlaying ? '⏸ Duraklat' : '▶ Oynat'}
              </button>

              <div className="flex bg-slate-900 border border-slate-800 rounded-xl p-0.5 text-xs">
                {[1, 2, 4].map((mult) => (
                  <button
                    key={mult}
                    type="button"
                    onClick={() => setSpeedMult(mult)}
                    className={`px-2.5 py-1.5 rounded-lg font-mono font-bold transition-colors ${
                      speedMult === mult
                        ? 'bg-sky-600 text-white'
                        : 'text-slate-400 hover:text-white'
                    }`}
                  >
                    {mult}x
                  </button>
                ))}
              </div>
            </div>

            <div className="flex-1 w-full flex items-center gap-3">
              <input
                type="range"
                min="0"
                max={Math.max(0, pts.length - 1)}
                value={Math.min(playIndex, Math.max(0, pts.length - 1))}
                disabled={pts.length === 0}
                onChange={(e) => setPlayIndex(Number(e.target.value))}
                className="flex-1 accent-emerald-500"
              />
              <div className="text-xs font-mono text-slate-300 shrink-0 text-right min-w-[165px]">
                {pts.length > 0 ? (
                  <>
                    <span className="text-emerald-400 font-bold">
                      {Number(currentPt?.speed || 0).toFixed(1)} km/s
                    </span>{' '}
                    · {playIndex + 1}/{pts.length}
                    <div className="text-[10px] text-slate-500">
                      {formatTrDateTime(currentPt?.recorded_at)}
                    </div>
                  </>
                ) : (
                  <span className="text-slate-500">0 / 0 nokta</span>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* SUB-TAB 2: KM & FUEL FLEET SUMMARY REPORT */}
      {subTab === 'fleet' && (
        <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-5">
          <div className="bg-slate-950 border border-slate-800 rounded-2xl p-4 flex flex-wrap items-end justify-between gap-3">
            <div className="flex flex-wrap gap-3 items-end">
              <div>
                <label className="block text-[10px] uppercase font-bold text-slate-400 mb-1">
                  Başlangıç
                </label>
                <input
                  type="datetime-local"
                  value={fleetStart}
                  onChange={(e) => setFleetStart(e.target.value)}
                  className="bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
                />
              </div>
              <div>
                <label className="block text-[10px] uppercase font-bold text-slate-400 mb-1">
                  Bitiş
                </label>
                <input
                  type="datetime-local"
                  value={fleetEnd}
                  onChange={(e) => setFleetEnd(e.target.value)}
                  className="bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
                />
              </div>
              <button
                type="button"
                onClick={loadFleetSummary}
                disabled={fleetLoading}
                className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-bold"
              >
                {fleetLoading ? 'Hesaplanıyor...' : 'Raporu Güncelle'}
              </button>
            </div>

            <button
              type="button"
              disabled={(fleetSummary.vehicles || []).length === 0}
              onClick={handleExportFleetCsv}
              className="px-4 py-2.5 rounded-xl bg-sky-600 hover:bg-sky-500 disabled:opacity-40 text-white text-xs font-bold shadow"
            >
              Excel (CSV) İndir
            </button>
          </div>

          {fleetError && (
            <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
              {fleetError}
            </div>
          )}

          {/* Fleet Totals KPIs */}
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
            <div className="bg-slate-950 border border-slate-800 rounded-xl p-3.5">
              <div className="text-[10px] uppercase text-slate-500 font-bold">Dönem Toplam KM</div>
              <div className="text-xl font-black text-emerald-400 font-mono">
                {Number(fleetSummary.totals?.total_distance_km || 0).toFixed(2)} km
              </div>
            </div>
            <div className="bg-slate-950 border border-slate-800 rounded-xl p-3.5">
              <div className="text-[10px] uppercase text-slate-500 font-bold">Tahmini Yakıt</div>
              <div className="text-xl font-black text-amber-400 font-mono">
                {Number(fleetSummary.totals?.total_fuel_liters || 0).toFixed(2)} L
              </div>
            </div>
            <div className="bg-slate-950 border border-slate-800 rounded-xl p-3.5">
              <div className="text-[10px] uppercase text-slate-500 font-bold">Toplam Sürüş</div>
              <div className="text-xl font-black text-sky-400 font-mono">
                {formatDuration(fleetSummary.totals?.total_driving_minutes || 0)}
              </div>
            </div>
            <div className="bg-slate-950 border border-slate-800 rounded-xl p-3.5">
              <div className="text-[10px] uppercase text-slate-500 font-bold">Toplam Park</div>
              <div className="text-xl font-black text-slate-300 font-mono">
                {formatDuration(fleetSummary.totals?.total_parked_minutes || 0)}
              </div>
            </div>
            <div className="bg-slate-950 border border-slate-800 rounded-xl p-3.5">
              <div className="text-[10px] uppercase text-slate-500 font-bold">
                Bakım / Poliçe Uyarısı
              </div>
              <div className="text-xl font-black text-rose-400 font-mono">
                {fleetSummary.totals?.warning_vehicles_count ?? 0} araç
              </div>
            </div>
          </div>

          {/* Fleet Summary Table */}
          <div className="bg-slate-950 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs sm:text-sm">
                <thead className="bg-slate-900/90 text-[11px] uppercase tracking-wider text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="px-4 py-3">Plaka / Sürücü</th>
                    <th className="px-4 py-3">Dönem KM</th>
                    <th className="px-4 py-3">Toplam KM</th>
                    <th className="px-4 py-3">Tahmini Yakıt</th>
                    <th className="px-4 py-3">Çalışma / Park</th>
                    <th className="px-4 py-3">Kalan Bakım</th>
                    <th className="px-4 py-3">Sigorta &amp; Muayene</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/80">
                  {(fleetSummary.vehicles || []).map((v) => (
                    <tr key={v.vehicle_id} className="hover:bg-slate-900/60">
                      <td className="px-4 py-3 whitespace-nowrap">
                        <div className="font-mono font-bold text-white">{v.plate}</div>
                        <div className="text-[11px] text-slate-400">{v.driver || '-'}</div>
                      </td>
                      <td className="px-4 py-3 font-mono font-bold text-emerald-400">
                        {Number(v.period_distance_km || 0).toFixed(2)} km
                      </td>
                      <td className="px-4 py-3 font-mono text-slate-200">
                        {Number(v.total_odometer_km || 0).toLocaleString('tr-TR', {
                          maximumFractionDigits: 1,
                        })}{' '}
                        km
                      </td>
                      <td className="px-4 py-3 font-mono">
                        <div className="text-amber-400 font-bold">
                          {Number(v.estimated_fuel_liters || 0).toFixed(2)} L
                        </div>
                        <div className="text-[10px] text-slate-500">
                          {Number(v.fuel_consumption_per_100km || 8.5).toFixed(1)} L/100km
                        </div>
                      </td>
                      <td className="px-4 py-3 text-xs font-mono text-slate-300 whitespace-nowrap">
                        <div>Sürüş: {formatDuration(v.driving_minutes)}</div>
                        <div className="text-slate-500">Park: {formatDuration(v.parked_minutes)}</div>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        {v.maintenance_remaining_km != null ? (
                          <span
                            className={`inline-flex px-2 py-0.5 text-[10px] font-bold rounded-full border font-mono ${
                              v.maintenance_status === 'expired' || v.maintenance_status === 'critical'
                                ? 'bg-rose-500/20 text-rose-300 border-rose-500/50'
                                : v.maintenance_status === 'expiring'
                                  ? 'bg-amber-500/20 text-amber-300 border-amber-500/50'
                                  : 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
                            }`}
                          >
                            {Number(v.maintenance_remaining_km).toFixed(0)} km
                          </span>
                        ) : (
                          <span className="text-xs text-slate-500">-</span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-col gap-1 items-start">
                          {renderExpiryBadge(
                            'Sigorta',
                            v.insurance_status,
                            v.insurance_days_left,
                            v.insurance_expiry_date
                          )}
                          {renderExpiryBadge(
                            'Muayene',
                            v.inspection_status,
                            v.inspection_days_left,
                            v.inspection_expiry_date
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* SUB-TAB 3: ALERTS & VIOLATIONS REPORT */}
      {subTab === 'alerts' && (
        <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-4">
          <div className="bg-slate-950 border border-slate-800 rounded-2xl p-4 flex flex-wrap items-end justify-between gap-3">
            <div className="flex flex-wrap gap-3 items-end">
              <div>
                <label className="block text-[10px] uppercase font-bold text-slate-400 mb-1">
                  Araç
                </label>
                <select
                  value={alertsVehicleId}
                  onChange={(e) => setAlertsVehicleId(e.target.value)}
                  className="bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
                >
                  <option value="">Tüm Araçlar</option>
                  {safeVehicles.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.plate}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[10px] uppercase font-bold text-slate-400 mb-1">
                  Başlangıç
                </label>
                <input
                  type="datetime-local"
                  value={alertsStart}
                  onChange={(e) => setAlertsStart(e.target.value)}
                  className="bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
                />
              </div>
              <div>
                <label className="block text-[10px] uppercase font-bold text-slate-400 mb-1">
                  Bitiş
                </label>
                <input
                  type="datetime-local"
                  value={alertsEnd}
                  onChange={(e) => setAlertsEnd(e.target.value)}
                  className="bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
                />
              </div>
              <button
                type="button"
                onClick={loadAlertsReport}
                disabled={alertsLoading}
                className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold"
              >
                {alertsLoading ? 'Yükleniyor...' : 'Filtrele'}
              </button>
            </div>

            <button
              type="button"
              disabled={(alertsData.rows || []).length === 0}
              onClick={handleExportAlertsCsv}
              className="px-4 py-2 rounded-xl bg-sky-600 hover:bg-sky-500 disabled:opacity-40 text-white text-xs font-bold"
            >
              Excel (CSV) İndir
            </button>
          </div>

          <div className="bg-slate-950 border border-slate-800 rounded-2xl overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs sm:text-sm">
                <thead className="bg-slate-900/90 text-[11px] uppercase text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="px-4 py-3">Tarih / Saat</th>
                    <th className="px-4 py-3">Plaka</th>
                    <th className="px-4 py-3">Olay</th>
                    <th className="px-4 py-3">Önem</th>
                    <th className="px-4 py-3">Açıklama</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/80">
                  {(alertsData.rows || []).length === 0 ? (
                    <tr>
                      <td colSpan="5" className="px-4 py-10 text-center text-slate-500">
                        Bu aralıkta alarm kaydı bulunamadı.
                      </td>
                    </tr>
                  ) : (
                    (alertsData.rows || []).map((a) => (
                      <tr key={a.id} className="hover:bg-slate-900/60">
                        <td className="px-4 py-2.5 font-mono text-xs text-slate-300 whitespace-nowrap">
                          {formatTrDateTime(a.created_at)}
                        </td>
                        <td className="px-4 py-2.5 font-mono font-bold text-white whitespace-nowrap">
                          {a.plate || '-'}
                        </td>
                        <td className="px-4 py-2.5 text-xs font-semibold text-slate-200 whitespace-nowrap">
                          {ALERT_TYPE_TR[a.alert_type] || a.alert_type}
                        </td>
                        <td className="px-4 py-2.5">
                          <span
                            className={`px-2 py-0.5 text-[10px] font-bold rounded border ${
                              a.severity === 'CRITICAL'
                                ? 'bg-rose-500/20 text-rose-300 border-rose-500/40'
                                : a.severity === 'WARNING'
                                  ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                                  : 'bg-sky-500/20 text-sky-300 border-sky-500/40'
                            }`}
                          >
                            {a.severity}
                          </span>
                        </td>
                        <td className="px-4 py-2.5 text-slate-300">{a.message}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default RouteAndReportsManager
