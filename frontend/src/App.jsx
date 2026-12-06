import React, { useEffect, useState } from 'react'
import MapView from './components/MapView'
import VehicleList from './components/VehicleList'
import StatsCards from './components/StatsCards'
import RoutePlayback from './components/RoutePlayback'
import { API_URL, WS_URL } from './config'
import './index.css'

function App() {
  const [vehicles, setVehicles] = useState([])
  const [filter, setFilter] = useState('all')
  const [selectedVehicle, setSelectedVehicle] = useState(null)
  const [vehicleHistory, setVehicleHistory] = useState([])

  useEffect(() => {
    let isUnmounted = false
    let ws = null
    let reconnectTimer = null
    const RECONNECT_DELAY_MS = 4000

    // Initial fetch of vehicles
    fetch(`${API_URL}/api/vehicles`)
      .then(res => (res.ok ? res.json() : []))
      .then(data => {
        if (!isUnmounted && Array.isArray(data)) {
          setVehicles(data)
        }
      })
      .catch(() => {})

    // Connect to WebSocket with quiet automatic reconnect (for Render cold starts)
    const connectWebSocket = () => {
      if (isUnmounted) return

      try {
        ws = new WebSocket(`${WS_URL}/ws/tracking`)
      } catch {
        reconnectTimer = setTimeout(connectWebSocket, RECONNECT_DELAY_MS)
        return
      }

      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data)
          if (!isUnmounted && data?.type === 'fleet_update' && Array.isArray(data.vehicles)) {
            setVehicles(data.vehicles)
          }
        } catch {
          // Ignore malformed frames
        }
      }

      ws.onerror = () => {
        // Close quietly so onclose schedules reconnect without spamming console errors
        try {
          ws?.close()
        } catch {
          // Ignore close errors
        }
      }

      ws.onclose = () => {
        if (!isUnmounted) {
          clearTimeout(reconnectTimer)
          reconnectTimer = setTimeout(connectWebSocket, RECONNECT_DELAY_MS)
        }
      }
    }

    connectWebSocket()

    return () => {
      isUnmounted = true
      clearTimeout(reconnectTimer)
      if (ws) {
        ws.onopen = null
        ws.onmessage = null
        ws.onerror = null
        ws.onclose = null
        ws.close()
      }
    }
  }, [])

  // Fetch history when vehicle selection changes
  useEffect(() => {
    if (selectedVehicle) {
      const vehicleId = typeof selectedVehicle === 'object' ? selectedVehicle?.id : selectedVehicle
      if (vehicleId == null) return
      fetch(`${API_URL}/api/vehicles/${vehicleId}/history`)
        .then(res => (res.ok ? res.json() : []))
        .then(data => {
          setVehicleHistory(Array.isArray(data) ? data : [])
        })
        .catch(() => setVehicleHistory([]))
    }
  }, [selectedVehicle])

  return (
    <div className="flex h-screen bg-slate-900 text-slate-100 overflow-hidden font-body">
      {/* Sidebar / Vehicle List */}
      <div className="w-96 flex flex-col border-r border-slate-800 bg-slate-950/80 shadow-2xl z-10">
        <div className="p-4 border-b border-slate-800 bg-slate-900/90 flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <div className="w-3 h-3 rounded-full bg-emerald-500 animate-pulse"></div>
            <h1 className="text-lg font-bold tracking-wider text-white">NIMBALYST FLEET</h1>
          </div>
          <span className="text-xs px-2 py-1 rounded bg-slate-800 text-slate-400 font-mono">v1.0.0</span>
        </div>

        <VehicleList vehicles={vehicles} filter={filter} setFilter={setFilter} onVehicleSelect={setSelectedVehicle} />
      </div>

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col h-full overflow-hidden">
        {/* Top Summary Cards */}
        <div className="p-4 bg-slate-900/50 border-b border-slate-800 z-10">
          <StatsCards />
        </div>

        {/* Map View + Route Playback */}
        <div className="flex-1 relative">
          <MapView vehicles={vehicles} filter={filter} />
          {selectedVehicle && vehicleHistory.length > 0 && (
            <RoutePlayback
              vehicleId={selectedVehicle}
              history={vehicleHistory}
              mapRef={null} // Will be connected to map ref in future
            />
          )}
        </div>
      </div>
    </div>
  )
}

export default App
