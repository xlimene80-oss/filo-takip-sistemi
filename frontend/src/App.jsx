import React, { useEffect, useState, useCallback } from 'react'
import MapView from './components/MapView'
import VehicleList from './components/VehicleList'
import StatsCards from './components/StatsCards'
import RoutePlayback from './components/RoutePlayback'
import AlertBell from './components/AlertBell'
import ActivityLog from './components/ActivityLog'
import VehiclesManager from './components/VehiclesManager'
import DriversManager from './components/DriversManager'
import GeofencesManager from './components/GeofencesManager'
import { API_URL, WS_URL } from './config'
import './index.css'

const formatDateTimeLocal = (date) => {
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

const getDefaultHistoryRange = () => {
  const end = new Date()
  const start = new Date(end.getTime() - 24 * 60 * 60 * 1000)
  return {
    start: formatDateTimeLocal(start),
    end: formatDateTimeLocal(end),
  }
}

const NAV_TABS = [
  { id: 'live', label: 'Canlı Takip', icon: 'M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z M15 11a3 3 0 11-6 0 3 3 0 016 0z' },
  { id: 'vehicles', label: 'Araçlar', icon: 'M9 17a2 2 0 11-4 0 2 2 0 014 0zM19 17a2 2 0 11-4 0 2 2 0 014 0z M13 16V6a1 1 0 00-1-1H4a1 1 0 00-1 1v10a1 1 0 001 1h1m8-1a1 1 0 01-1 1H9m4-1V8a1 1 0 011-1h2.586a1 1 0 01.707.293l3.414 3.414a1 1 0 01.293.707V16a1 1 0 01-1 1h-1' },
  { id: 'drivers', label: 'Sürücüler', icon: 'M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z' },
  { id: 'geofences', label: 'Bölgeler (Geofence)', icon: 'M9 20l-5.447-2.724A1 1 0 013 16.382V5.618a1 1 0 011.447-.894L9 7m0 13l6-3m-6 3V7m6 10l4.553 2.276A1 1 0 0021 18.382V7.618a1 1 0 00-.553-.894L15 4m0 13V4m0 0L9 7' },
]

function App() {
  const [activeTab, setActiveTab] = useState('live')
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [wsConnected, setWsConnected] = useState(false)

  const [vehicles, setVehicles] = useState([])
  const [drivers, setDrivers] = useState([])
  const [geofences, setGeofences] = useState([])
  const [alerts, setAlerts] = useState([])
  const [unreadCount, setUnreadCount] = useState(0)
  const [liveToast, setLiveToast] = useState(null)

  const [filter, setFilter] = useState('all')
  const [selectedVehicle, setSelectedVehicle] = useState(null)
  const [vehicleHistory, setVehicleHistory] = useState([])
  const [historyLoading, setHistoryLoading] = useState(false)
  const [playbackPoint, setPlaybackPoint] = useState(null)

  const defaultRange = getDefaultHistoryRange()
  const [historyStartDate, setHistoryStartDate] = useState(defaultRange.start)
  const [historyEndDate, setHistoryEndDate] = useState(defaultRange.end)

  // Data loaders
  const fetchVehicles = useCallback(async () => {
    try {
      const res = await fetch(`${API_URL}/api/vehicles`)
      if (res.ok) {
        const data = await res.json()
        if (Array.isArray(data)) setVehicles(data)
      }
    } catch {
      // Quiet fallback
    }
  }, [])

  const fetchDrivers = useCallback(async () => {
    try {
      const res = await fetch(`${API_URL}/api/drivers`)
      if (res.ok) {
        const data = await res.json()
        if (Array.isArray(data)) setDrivers(data)
      }
    } catch {
      // Quiet fallback
    }
  }, [])

  const fetchGeofences = useCallback(async () => {
    try {
      const res = await fetch(`${API_URL}/api/geofences`)
      if (res.ok) {
        const data = await res.json()
        if (Array.isArray(data)) setGeofences(data)
      }
    } catch {
      // Quiet fallback
    }
  }, [])

  const fetchAlerts = useCallback(async () => {
    try {
      const res = await fetch(`${API_URL}/api/alerts?limit=50`)
      if (res.ok) {
        const data = await res.json()
        if (data && Array.isArray(data.alerts)) {
          setAlerts(data.alerts)
          setUnreadCount(Number(data.unread_count || 0))
        }
      }
    } catch {
      // Quiet fallback
    }
  }, [])

  const refreshAllManagementData = useCallback(async () => {
    await Promise.all([fetchVehicles(), fetchDrivers(), fetchGeofences(), fetchAlerts()])
  }, [fetchVehicles, fetchDrivers, fetchGeofences, fetchAlerts])

  // Initial load & quiet WebSocket with 4s automatic reconnect
  useEffect(() => {
    let isUnmounted = false
    let ws = null
    let reconnectTimer = null
    let toastTimer = null
    const RECONNECT_DELAY_MS = 4000

    refreshAllManagementData()

    const connectWebSocket = () => {
      if (isUnmounted) return
      try {
        ws = new WebSocket(`${WS_URL}/ws/tracking`)
      } catch {
        reconnectTimer = setTimeout(connectWebSocket, RECONNECT_DELAY_MS)
        return
      }

      ws.onopen = () => {
        if (!isUnmounted) setWsConnected(true)
      }

      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data)
          if (isUnmounted) return

          if (data?.type === 'fleet_update') {
            if (Array.isArray(data.vehicles)) {
              setVehicles(data.vehicles)
            }
          } else if (data?.type === 'ALARM') {
            const incoming = data.alert || {
              id: Date.now(),
              vehicle_id: data.vehicle_id,
              plate: data.plate,
              alert_type: data.alert_type || 'GEOFENCE_ENTER',
              severity: data.level || 'WARNING',
              message: data.message || data.title,
              is_read: false,
              created_at: new Date().toISOString(),
            }
            setAlerts((prev) => {
              if (prev.some((a) => a.id === incoming.id)) return prev
              return [incoming, ...prev].slice(0, 100)
            })
            setUnreadCount((prev) => prev + 1)
            setLiveToast(incoming)
            clearTimeout(toastTimer)
            toastTimer = setTimeout(() => {
              if (!isUnmounted) setLiveToast(null)
            }, 6000)
          }
        } catch {
          // Ignore malformed WS payloads
        }
      }

      ws.onerror = () => {
        try {
          ws?.close()
        } catch {
          // Ignore close errors
        }
      }

      ws.onclose = () => {
        if (!isUnmounted) {
          setWsConnected(false)
          clearTimeout(reconnectTimer)
          reconnectTimer = setTimeout(connectWebSocket, RECONNECT_DELAY_MS)
        }
      }
    }

    connectWebSocket()

    return () => {
      isUnmounted = true
      clearTimeout(reconnectTimer)
      clearTimeout(toastTimer)
      if (ws) {
        ws.onopen = null
        ws.onmessage = null
        ws.onerror = null
        ws.onclose = null
        ws.close()
      }
    }
  }, [refreshAllManagementData])

  // Fetch vehicle route history with optional date range
  const fetchVehicleHistory = useCallback(async (vehicleObj, startStr, endStr) => {
    if (!vehicleObj) return
    const vehicleId = typeof vehicleObj === 'object' ? vehicleObj.id : vehicleObj
    if (vehicleId == null) return

    setHistoryLoading(true)
    try {
      const params = new URLSearchParams()
      if (startStr) {
        const s = new Date(startStr)
        if (!Number.isNaN(s.getTime())) params.set('start_date', s.toISOString())
      }
      if (endStr) {
        const e = new Date(endStr)
        if (!Number.isNaN(e.getTime())) params.set('end_date', e.toISOString())
      }
      const query = params.toString()
      const res = await fetch(
        `${API_URL}/api/vehicles/${vehicleId}/history${query ? `?${query}` : ''}`
      )
      if (res.ok) {
        const data = await res.json()
        setVehicleHistory(Array.isArray(data) ? data : [])
      } else {
        setVehicleHistory([])
      }
    } catch {
      setVehicleHistory([])
    } finally {
      setHistoryLoading(false)
    }
  }, [])

  const handleSelectVehicle = (v) => {
    setSelectedVehicle(v)
    setPlaybackPoint(null)
    const range = getDefaultHistoryRange()
    setHistoryStartDate(range.start)
    setHistoryEndDate(range.end)
    fetchVehicleHistory(v, range.start, range.end)
  }

  const handleMarkAlertRead = async (alertId) => {
    try {
      const res = await fetch(`${API_URL}/api/alerts/${alertId}/read`, {
        method: 'PATCH',
      })
      if (res.ok) {
        const data = await res.json()
        setAlerts((prev) =>
          prev.map((a) => (a.id === alertId ? { ...a, is_read: true } : a))
        )
        if (typeof data.unread_count === 'number') {
          setUnreadCount(data.unread_count)
        } else {
          setUnreadCount((prev) => Math.max(0, prev - 1))
        }
      }
    } catch {
      // Quiet fallback
    }
  }

  const handleMarkAllAlertsRead = async () => {
    try {
      const res = await fetch(`${API_URL}/api/alerts/read-all`, {
        method: 'PATCH',
      })
      if (res.ok) {
        setAlerts((prev) => prev.map((a) => ({ ...a, is_read: true })))
        setUnreadCount(0)
      }
    } catch {
      // Quiet fallback
    }
  }

  const currentTabMeta = NAV_TABS.find((t) => t.id === activeTab) || NAV_TABS[0]

  const renderSidebarNav = () => (
    <div className="flex flex-col h-full bg-slate-950 border-r border-slate-800 w-60 shrink-0">
      <div className="p-4 border-b border-slate-800 bg-slate-900/90 flex items-center justify-between">
        <div className="flex items-center space-x-2.5">
          <div className="w-3 h-3 rounded-full bg-emerald-500 animate-pulse"></div>
          <div>
            <h1 className="text-sm font-extrabold tracking-wider text-white">NIMBALYST FLEET</h1>
            <span className="text-[10px] text-slate-400 font-mono">SaaS Filo Yönetim</span>
          </div>
        </div>
        <button
          type="button"
          onClick={() => setMobileMenuOpen(false)}
          className="lg:hidden text-slate-400 hover:text-white text-xl leading-none"
        >
          ×
        </button>
      </div>

      <nav className="flex-1 p-3 space-y-1.5">
        {NAV_TABS.map((tab) => {
          const isActive = activeTab === tab.id
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => {
                setActiveTab(tab.id)
                setMobileMenuOpen(false)
              }}
              className={`w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-semibold transition-all ${
                isActive
                  ? 'bg-emerald-600 text-white shadow-lg shadow-emerald-950/50'
                  : 'text-slate-400 hover:text-slate-100 hover:bg-slate-900'
              }`}
            >
              <svg className="w-4 h-4 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d={tab.icon} />
              </svg>
              <span>{tab.label}</span>
            </button>
          )
        })}
      </nav>

      <div className="p-3 border-t border-slate-800 text-[11px] text-slate-500 flex items-center justify-between">
        <span>v2.0 SaaS</span>
        <span className="font-mono text-emerald-400">{vehicles.length} Araç</span>
      </div>
    </div>
  )

  return (
    <div className="flex h-screen bg-slate-900 text-slate-100 overflow-hidden font-body">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:flex h-full">{renderSidebarNav()}</aside>

      {/* Mobile Slide-Over Sidebar */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 lg:hidden flex">
          <div className="relative z-10 h-full">{renderSidebarNav()}</div>
          <div
            className="flex-1 bg-black/60 backdrop-blur-sm"
            onClick={() => setMobileMenuOpen(false)}
          />
        </div>
      )}

      {/* Main Content Column */}
      <div className="flex-1 flex flex-col h-full overflow-hidden min-w-0">
        {/* Top Navbar */}
        <header className="h-14 px-4 border-b border-slate-800 bg-slate-950/90 flex items-center justify-between shrink-0 z-30">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Menüyü Aç"
              className="lg:hidden p-2 rounded-lg bg-slate-800 text-slate-200 hover:bg-slate-700"
            >
              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M4 6h16M4 12h16M4 18h16" />
              </svg>
            </button>
            <h2 className="text-base font-bold text-white tracking-wide">
              {currentTabMeta.label}
            </h2>
          </div>

          <div className="flex items-center gap-3">
            <div className="hidden sm:flex items-center gap-2 px-3 py-1 rounded-full bg-slate-900 border border-slate-800 text-xs">
              <span
                className={`w-2 h-2 rounded-full ${
                  wsConnected ? 'bg-emerald-500 animate-pulse' : 'bg-amber-500'
                }`}
              />
              <span className="text-slate-300 font-medium">
                {wsConnected ? 'Canlı Bağlantı' : 'Bağlanıyor...'}
              </span>
            </div>

            <AlertBell
              alerts={alerts}
              unreadCount={unreadCount}
              onMarkRead={handleMarkAlertRead}
              onMarkAllRead={handleMarkAllAlertsRead}
            />
          </div>
        </header>

        {/* Live Alarm Toast */}
        {liveToast && (
          <div className="fixed top-16 right-4 z-50 max-w-sm bg-slate-950 border border-rose-500/50 rounded-2xl p-3.5 shadow-2xl flex items-start gap-3">
            <span className="w-2.5 h-2.5 mt-1 rounded-full bg-rose-500 animate-ping shrink-0" />
            <div className="flex-1 min-w-0">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-extrabold text-rose-400">
                  {liveToast.plate || 'ALARM'}
                </span>
                <button
                  type="button"
                  onClick={() => setLiveToast(null)}
                  className="text-slate-500 hover:text-white text-xs"
                >
                  ×
                </button>
              </div>
              <p className="text-xs text-slate-200 mt-0.5">{liveToast.message}</p>
            </div>
          </div>
        )}

        {/* Active Tab Body */}
        <main className="flex-1 flex flex-col overflow-hidden min-h-0">
          {activeTab === 'live' && (
            <div className="flex-1 flex flex-col lg:flex-row overflow-hidden min-h-0">
              {/* Live Vehicle Sidebar */}
              <div className="w-full lg:w-80 border-b lg:border-b-0 lg:border-r border-slate-800 bg-slate-950/70 flex flex-col max-h-60 lg:max-h-none shrink-0">
                <VehicleList
                  vehicles={vehicles}
                  filter={filter}
                  setFilter={setFilter}
                  selectedVehicle={selectedVehicle}
                  onVehicleSelect={handleSelectVehicle}
                />
              </div>

              {/* Right Side: Stats + Map + Activity Logs */}
              <div className="flex-1 flex flex-col overflow-hidden min-w-0 min-h-0">
                <div className="p-3 bg-slate-900/60 border-b border-slate-800 shrink-0">
                  <StatsCards />
                </div>

                <div className="flex-1 relative min-h-[300px]">
                  <MapView
                    vehicles={vehicles}
                    geofences={geofences}
                    filter={filter}
                    selectedVehicle={selectedVehicle}
                    history={vehicleHistory}
                    playbackPoint={playbackPoint}
                    onGeofenceCreated={fetchGeofences}
                  />

                  {selectedVehicle && (
                    <RoutePlayback
                      vehicle={selectedVehicle}
                      history={vehicleHistory}
                      loading={historyLoading}
                      startDate={historyStartDate}
                      endDate={historyEndDate}
                      onStartDateChange={setHistoryStartDate}
                      onEndDateChange={setHistoryEndDate}
                      onFilter={(s, e) => fetchVehicleHistory(selectedVehicle, s, e)}
                      onClose={() => {
                        setSelectedVehicle(null)
                        setVehicleHistory([])
                        setPlaybackPoint(null)
                      }}
                      onPlaybackPointChange={setPlaybackPoint}
                    />
                  )}
                </div>

                <ActivityLog alerts={alerts} onMarkRead={handleMarkAlertRead} />
              </div>
            </div>
          )}

          {activeTab === 'vehicles' && (
            <VehiclesManager vehicles={vehicles} onRefresh={refreshAllManagementData} />
          )}

          {activeTab === 'drivers' && (
            <DriversManager
              drivers={drivers}
              vehicles={vehicles}
              onRefresh={refreshAllManagementData}
            />
          )}

          {activeTab === 'geofences' && (
            <GeofencesManager geofences={geofences} onRefresh={fetchGeofences} />
          )}
        </main>
      </div>
    </div>
  )
}

export default App
