import React, { useEffect, useState, useCallback, useMemo } from 'react'
import MapView from './components/MapView'
import VehicleList from './components/VehicleList'
import StatsCards from './components/StatsCards'
import RoutePlayback from './components/RoutePlayback'
import AlertBell from './components/AlertBell'
import ActivityLog from './components/ActivityLog'
import VehiclesManager from './components/VehiclesManager'
import DriversManager from './components/DriversManager'
import GeofencesManager from './components/GeofencesManager'
import RouteAndReportsManager from './components/RouteAndReportsManager'
import MaintenanceManager from './components/MaintenanceManager'
import AlertSettingsModal from './components/AlertSettingsModal'
import LandingPage from './components/LandingPage'
import LoginPage from './components/LoginPage'
import { API_URL, WS_URL } from './config'
import {
  authFetch,
  clearStoredToken,
  getStoredRefreshToken,
  getStoredToken,
  logoutSession,
  refreshAccessToken,
  setStoredAuthTokens,
  setTokenRefreshedHandler,
  setUnauthorizedHandler,
} from './auth'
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
  {
    id: 'live',
    label: 'Canlı Takip',
    icon: 'M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z M15 11a3 3 0 11-6 0 3 3 0 016 0z',
  },
  {
    id: 'vehicles',
    label: 'Araçlar',
    icon: 'M9 17a2 2 0 11-4 0 2 2 0 014 0zM19 17a2 2 0 11-4 0 2 2 0 014 0z M13 16V6a1 1 0 00-1-1H4a1 1 0 00-1 1v10a1 1 0 001 1h1m8-1a1 1 0 01-1 1H9m4-1V8a1 1 0 011-1h2.586a1 1 0 01.707.293l3.414 3.414a1 1 0 01.293.707V16a1 1 0 01-1 1h-1',
  },
  {
    id: 'drivers',
    label: 'Sürücüler',
    icon: 'M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z',
  },
  {
    id: 'geofences',
    label: 'Bölgeler (Geofence)',
    icon: 'M9 20l-5.447-2.724A1 1 0 013 16.382V5.618a1 1 0 011.447-.894L9 7m0 13l6-3m-6 3V7m6 10l4.553 2.276A1 1 0 0021 18.382V7.618a1 1 0 00-.553-.894L15 4m0 13V4m0 0L9 7',
  },
  {
    id: 'reports',
    label: 'Güzergah & Raporlar',
    icon: 'M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z',
  },
  {
    id: 'maintenance',
    label: 'Bakım & Poliçe',
    icon: 'M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z',
  },
]

const ROLE_LABELS = {
  admin: { label: 'Yönetici', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40' },
  fleet_manager: { label: 'Filo Yöneticisi', cls: 'bg-sky-500/15 text-sky-300 border-sky-500/40' },
  viewer: { label: 'İzleyici', cls: 'bg-slate-700/80 text-slate-300 border-slate-600' },
}

function App() {
  const [authToken, setAuthToken] = useState(() => getStoredToken())
  const [currentUser, setCurrentUser] = useState(null)
  const [authChecking, setAuthChecking] = useState(() =>
    Boolean(getStoredToken() || getStoredRefreshToken())
  )
  const [guestView, setGuestView] = useState('landing') // 'landing' | 'login'
  const [prefillDemo, setPrefillDemo] = useState(false)

  const [activeTab, setActiveTab] = useState('live')
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [wsConnected, setWsConnected] = useState(false)
  const [simulationRunning, setSimulationRunning] = useState(false)
  const [simulationBusy, setSimulationBusy] = useState(false)
  const [settingsModalOpen, setSettingsModalOpen] = useState(false)
  const [alertSettings, setAlertSettings] = useState(null)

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

  const handleLogout = useCallback(async (showLogin = false, { notifyServer = false } = {}) => {
    if (notifyServer) {
      await logoutSession()
    } else {
      clearStoredToken()
    }
    setAuthToken('')
    setCurrentUser(null)
    setWsConnected(false)
    setSettingsModalOpen(false)
    setAlertSettings(null)
    setVehicles([])
    setDrivers([])
    setGeofences([])
    setAlerts([])
    setUnreadCount(0)
    setSelectedVehicle(null)
    setVehicleHistory([])
    setPlaybackPoint(null)
    setGuestView(showLogin ? 'login' : 'landing')
  }, [])

  // Register global 401 & background token refresh handlers
  useEffect(() => {
    setUnauthorizedHandler(() => {
      handleLogout(true, { notifyServer: false })
    })
    setTokenRefreshedHandler((newToken, refreshedUser) => {
      setAuthToken(newToken)
      if (refreshedUser && refreshedUser.id) {
        setCurrentUser(refreshedUser)
      }
    })
    return () => {
      setUnauthorizedHandler(null)
      setTokenRefreshedHandler(null)
    }
  }, [handleLogout])

  // Validate stored token (or refresh silently via stored refresh token) on mount
  useEffect(() => {
    if (!authToken && !getStoredRefreshToken()) {
      setAuthChecking(false)
      return
    }
    if (currentUser) {
      setAuthChecking(false)
      return
    }
    let cancelled = false
    setAuthChecking(true)
    authFetch(`${API_URL}/api/auth/me`)
      .then((res) => (res.ok ? res.json() : null))
      .then((user) => {
        if (cancelled) return
        if (user && user.id) {
          setAuthToken(getStoredToken())
          setCurrentUser(user)
        } else {
          handleLogout(false, { notifyServer: false })
        }
      })
      .catch(() => {
        if (!cancelled) handleLogout(false, { notifyServer: false })
      })
      .finally(() => {
        if (!cancelled) setAuthChecking(false)
      })

    return () => {
      cancelled = true
    }
  }, [authToken, currentUser, handleLogout])

  const handleLoginSuccess = (token, user, refreshToken = '') => {
    setStoredAuthTokens(token, refreshToken)
    setAuthToken(token)
    setCurrentUser(user || null)
    setPrefillDemo(false)
    setActiveTab('live')
  }

  // Protected Data Loaders
  const fetchVehicles = useCallback(async () => {
    try {
      const res = await authFetch(`${API_URL}/api/vehicles`)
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
      const res = await authFetch(`${API_URL}/api/drivers`)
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
      const res = await authFetch(`${API_URL}/api/geofences`)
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
      const res = await authFetch(`${API_URL}/api/alerts?limit=50`)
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

  const fetchAlertSettings = useCallback(async () => {
    try {
      const res = await authFetch(`${API_URL}/api/settings/alerts`)
      if (res.ok) {
        const data = await res.json()
        setAlertSettings(data)
      }
    } catch {
      // Quiet fallback
    }
  }, [])

  const fetchSimulationStatus = useCallback(async () => {
    try {
      const res = await authFetch(`${API_URL}/api/simulation/status`)
      if (res.ok) {
        const data = await res.json()
        setSimulationRunning(Boolean(data?.running))
      }
    } catch {
      // Quiet fallback
    }
  }, [])

  const handleToggleSimulation = async () => {
    if (simulationBusy) return
    setSimulationBusy(true)
    try {
      const res = await authFetch(`${API_URL}/api/simulation/toggle`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !simulationRunning }),
      })
      if (res.ok) {
        const data = await res.json()
        setSimulationRunning(Boolean(data?.running))
        await Promise.all([fetchVehicles(), fetchAlerts()])
      }
    } catch {
      // Quiet fallback
    } finally {
      setSimulationBusy(false)
    }
  }

  const userRole = currentUser?.role || 'viewer'
  const isAdmin = userRole === 'admin'
  const canManage = userRole === 'admin' || userRole === 'fleet_manager'

  const refreshAllManagementData = useCallback(async () => {
    const tasks = [
      fetchVehicles(),
      fetchDrivers(),
      fetchGeofences(),
      fetchAlerts(),
    ]
    if (isAdmin) tasks.push(fetchSimulationStatus())
    if (canManage) tasks.push(fetchAlertSettings())
    await Promise.all(tasks)
  }, [
    fetchVehicles,
    fetchDrivers,
    fetchGeofences,
    fetchAlerts,
    fetchSimulationStatus,
    fetchAlertSettings,
    isAdmin,
    canManage,
  ])

  // Authenticated Dashboard Bootstrap + Token-Protected WebSocket Auto-Reconnect
  useEffect(() => {
    if (!authToken || !currentUser) return

    let isUnmounted = false
    let ws = null
    let reconnectTimer = null
    let toastTimer = null
    const RECONNECT_DELAY_MS = 4000

    refreshAllManagementData()

    const connectWebSocket = () => {
      if (isUnmounted) return
      const token = getStoredToken()
      if (!token) return

      try {
        ws = new WebSocket(`${WS_URL}/ws/tracking?token=${encodeURIComponent(token)}`)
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
          // Ignore malformed frames
        }
      }

      ws.onerror = () => {
        try {
          ws?.close()
        } catch {
          // Ignore close errors
        }
      }

      ws.onclose = async (ev) => {
        if (isUnmounted) return
        setWsConnected(false)
        if (ev?.code === 4401) {
          const refreshed = await refreshAccessToken()
          if (isUnmounted) return
          if (!refreshed) {
            handleLogout(true, { notifyServer: false })
            return
          }
          clearTimeout(reconnectTimer)
          reconnectTimer = setTimeout(connectWebSocket, 500)
          return
        }
        clearTimeout(reconnectTimer)
        reconnectTimer = setTimeout(connectWebSocket, RECONNECT_DELAY_MS)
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
  }, [authToken, currentUser, refreshAllManagementData, handleLogout])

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
      const res = await authFetch(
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
      const res = await authFetch(`${API_URL}/api/alerts/${alertId}/read`, {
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
      const res = await authFetch(`${API_URL}/api/alerts/read-all`, {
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

  // Vehicles with expiring (<30 days), critical (<7 days), or expired inspection/insurance/maintenance
  const maintenanceAlertVehicles = useMemo(() => {
    const safe = Array.isArray(vehicles) ? vehicles : []
    return safe.filter(
      (v) =>
        v &&
        (['expired', 'critical', 'expiring'].includes(v.inspection_status) ||
          ['expired', 'critical', 'expiring'].includes(v.insurance_status) ||
          ['expired', 'critical', 'expiring'].includes(v.maintenance_status))
    )
  }, [vehicles])

  // --- Guest / Auth Loading Views ---
  if (authChecking) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-300 flex items-center justify-center">
        <div className="flex items-center gap-3 text-sm">
          <span className="w-3 h-3 rounded-full bg-emerald-500 animate-ping" />
          <span>Oturum doğrulanıyor...</span>
        </div>
      </div>
    )
  }

  if (!authToken || !currentUser) {
    if (guestView === 'login') {
      return (
        <LoginPage
          prefillDemo={prefillDemo}
          onLoginSuccess={handleLoginSuccess}
          onBackToLanding={() => {
            setPrefillDemo(false)
            setGuestView('landing')
          }}
        />
      )
    }
    return (
      <LandingPage
        onOpenLogin={() => {
          setPrefillDemo(false)
          setGuestView('login')
        }}
        onOpenDemo={() => {
          setPrefillDemo(true)
          setGuestView('login')
        }}
      />
    )
  }

  const currentTabMeta = NAV_TABS.find((t) => t.id === activeTab) || NAV_TABS[0]

  const renderSidebarNav = () => (
    <div className="flex flex-col h-full bg-slate-950 border-r border-slate-800 w-60 shrink-0">
      <div className="p-4 border-b border-slate-800 bg-slate-900/90 flex items-center justify-between">
        <div className="flex items-center space-x-2.5">
          <div className="w-3 h-3 rounded-full bg-emerald-500 animate-pulse" />
          <div>
            <h1 className="text-sm font-extrabold tracking-wider text-white">NIMBALYST FLEET</h1>
            <span className="text-[10px] text-slate-400 font-mono">Enterprise SaaS</span>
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
              className={`w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-sm font-semibold transition-all ${
                isActive
                  ? 'bg-emerald-600 text-white shadow-lg shadow-emerald-950/50'
                  : 'text-slate-400 hover:text-slate-100 hover:bg-slate-900'
              }`}
            >
              <span className="flex items-center gap-3">
                <svg className="w-4 h-4 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d={tab.icon} />
                </svg>
                <span>{tab.label}</span>
              </span>
              {tab.id === 'maintenance' && maintenanceAlertVehicles.length > 0 && (
                <span className="text-[10px] font-bold px-1.5 py-0.5 rounded-full bg-rose-500/20 text-rose-300 border border-rose-500/40">
                  {maintenanceAlertVehicles.length}
                </span>
              )}
            </button>
          )
        })}
      </nav>

      <div className="p-3 border-t border-slate-800 space-y-2">
        <div className="px-2.5 py-2 rounded-xl bg-slate-900 border border-slate-800 space-y-1">
          <div className="flex items-center justify-between gap-1.5">
            <div className="text-xs font-bold text-white truncate">{currentUser.full_name}</div>
            <span
              className={`text-[9px] font-bold px-1.5 py-0.5 rounded-full border shrink-0 ${
                (ROLE_LABELS[userRole] || ROLE_LABELS.viewer).cls
              }`}
            >
              {(ROLE_LABELS[userRole] || ROLE_LABELS.viewer).label}
            </span>
          </div>
          <div className="text-[10px] text-slate-400 truncate font-mono">{currentUser.email}</div>
        </div>
        <div className="flex items-center justify-between text-[11px] text-slate-500 px-1">
          <span>v3.0 Enterprise</span>
          <span className="font-mono text-emerald-400">{vehicles.length} Araç</span>
        </div>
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

          <div className="flex items-center gap-2.5">
            <a
              href="/kurulum"
              target="_blank"
              rel="noreferrer"
              title="Şoförler için Android APK / iOS kurulum sayfasını aç"
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-sky-600/20 hover:bg-sky-600/35 border border-sky-500/50 text-sky-300 hover:text-white text-xs font-bold transition-colors"
            >
              <svg className="w-4 h-4 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth="2"
                  d="M12 18h.01M8 21h8a2 2 0 002-2V5a2 2 0 00-2-2H8a2 2 0 00-2 2v14a2 2 0 002 2z"
                />
              </svg>
              <span className="hidden sm:inline">Mobil Uygulama / Kurulum</span>
              <span className="sm:hidden">Kurulum</span>
            </a>

            {isAdmin && (
              <button
                type="button"
                onClick={handleToggleSimulation}
                disabled={simulationBusy}
                title="Sunum Modu: Araçları Gaziantep merkez ve Geofence bölgelerinde canlı hareket ettirir"
                className={`flex items-center gap-2 px-3 py-1.5 rounded-xl border text-xs font-bold transition-all disabled:opacity-50 ${
                  simulationRunning
                    ? 'bg-emerald-500/20 border-emerald-500/60 text-emerald-300 shadow-[0_0_12px_rgba(16,185,129,0.25)]'
                    : 'bg-slate-900 border-slate-700 text-slate-300 hover:border-emerald-500/40 hover:text-white'
                }`}
              >
                <span
                  className={`w-2.5 h-2.5 rounded-full ${
                    simulationRunning ? 'bg-emerald-400 animate-ping' : 'bg-slate-500'
                  }`}
                />
                <span className="hidden sm:inline">Canlı Simülasyon:</span>
                <span>{simulationRunning ? 'Açık' : 'Kapalı'}</span>
              </button>
            )}

            <div className="hidden xl:flex items-center gap-2 px-3 py-1 rounded-full bg-slate-900 border border-slate-800 text-xs">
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

            {canManage && (
              <button
                type="button"
                onClick={() => setSettingsModalOpen(true)}
                title="Hız Limiti, E-posta ve WhatsApp Bildirim Ayarları"
                className="p-2 rounded-xl bg-slate-800/90 hover:bg-slate-700 border border-slate-700 text-slate-200 transition-colors flex items-center justify-center"
              >
                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth="2"
                    d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"
                  />
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth="2"
                    d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"
                  />
                </svg>
              </button>
            )}

            <button
              type="button"
              onClick={() => handleLogout(false, { notifyServer: true })}
              className="px-3 py-2 rounded-xl bg-slate-800 hover:bg-rose-600/20 hover:text-rose-300 hover:border-rose-500/40 border border-slate-700 text-slate-200 text-xs font-bold transition-colors"
            >
              Çıkış Yap
            </button>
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
                  userRole={userRole}
                />
              </div>

              {/* Right Side: Stats + Maintenance Alert Bar + Map + Activity Logs */}
              <div className="flex-1 flex flex-col overflow-hidden min-w-0 min-h-0">
                <div className="p-3 bg-slate-900/60 border-b border-slate-800 shrink-0 space-y-2">
                  <StatsCards />

                  {maintenanceAlertVehicles.length > 0 && (
                    <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 rounded-xl bg-amber-500/10 border border-amber-500/30 text-xs">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-bold text-amber-300">Evrak / Bakım Uyarıları:</span>
                        {maintenanceAlertVehicles.slice(0, 4).map((v) => {
                          const urgent =
                            ['expired', 'critical'].includes(v.inspection_status) ||
                            ['expired', 'critical'].includes(v.insurance_status) ||
                            ['expired', 'critical'].includes(v.maintenance_status)
                          const label =
                            v.inspection_status === 'expired'
                              ? 'Muayene Doldu'
                              : v.insurance_status === 'expired'
                                ? 'Sigorta Doldu'
                                : v.inspection_status === 'critical'
                                  ? `Muayene (${v.inspection_days_left}g)`
                                  : v.insurance_status === 'critical'
                                    ? `Sigorta (${v.insurance_days_left}g)`
                                    : v.maintenance_status === 'expired' || v.maintenance_status === 'critical'
                                      ? `Bakım KM`
                                      : v.inspection_status === 'expiring'
                                        ? `Muayene (${v.inspection_days_left}g)`
                                        : `Sigorta (${v.insurance_days_left}g)`
                          return (
                            <span
                              key={v.id}
                              className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                                urgent
                                  ? 'bg-rose-500/20 text-rose-300 border-rose-500/50'
                                  : 'bg-amber-500/20 text-amber-200 border-amber-500/40'
                              }`}
                            >
                              {v.plate}: {label}
                            </span>
                          )
                        })}
                        {maintenanceAlertVehicles.length > 4 && (
                          <span className="text-[11px] text-amber-300">
                            +{maintenanceAlertVehicles.length - 4} araç daha
                          </span>
                        )}
                      </div>
                      <button
                        type="button"
                        onClick={() => setActiveTab('maintenance')}
                        className="text-amber-300 hover:text-amber-200 font-bold underline shrink-0"
                      >
                        Bakım &amp; Poliçe →
                      </button>
                    </div>
                  )}
                </div>

                <div className="flex-1 relative min-h-[280px]">
                  <MapView
                    vehicles={vehicles}
                    filter={filter}
                    selectedVehicle={selectedVehicle}
                    history={vehicleHistory}
                    playbackPoint={playbackPoint}
                    userRole={userRole}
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
            <VehiclesManager
              vehicles={vehicles}
              userRole={userRole}
              onRefresh={refreshAllManagementData}
            />
          )}

          {activeTab === 'drivers' && (
            <DriversManager
              drivers={drivers}
              vehicles={vehicles}
              userRole={userRole}
              onRefresh={refreshAllManagementData}
            />
          )}

          {activeTab === 'geofences' && (
            <GeofencesManager
              geofences={geofences}
              userRole={userRole}
              onRefresh={fetchGeofences}
            />
          )}

          {activeTab === 'reports' && (
            <RouteAndReportsManager
              vehicles={vehicles}
              alertSettings={alertSettings}
              userRole={userRole}
              onOpenSettings={canManage ? () => setSettingsModalOpen(true) : null}
            />
          )}

          {activeTab === 'maintenance' && (
            <MaintenanceManager
              vehicles={vehicles}
              userRole={userRole}
              onRefresh={refreshAllManagementData}
            />
          )}
        </main>

        <AlertSettingsModal
          isOpen={canManage && settingsModalOpen}
          onClose={() => setSettingsModalOpen(false)}
          drivers={drivers}
          userRole={userRole}
          onSaved={async (updated) => {
            setAlertSettings(updated)
            await refreshAllManagementData()
          }}
        />
      </div>
    </div>
  )
}

export default App
