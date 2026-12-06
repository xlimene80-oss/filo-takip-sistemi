import React, { useState, useEffect } from 'react'
// Capacitor native platform detection
import { Capacitor } from '@capacitor/core'
import { API_URL, DEVICE_API_KEY } from './config'

// IndexedDB Helper for Offline Black Box Buffer
const DB_NAME = 'FleetOfflineBuffer'
const STORE_NAME = 'pending_locations'

const initIndexedDB = () => {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1)
    request.onupgradeneeded = (e) => {
      const db = e.target.result
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: 'id', autoIncrement: true })
      }
    }
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

const saveLocationToDB = async (locationData) => {
  const db = await initIndexedDB()
  const tx = db.transaction(STORE_NAME, 'readwrite')
  tx.objectStore(STORE_NAME).add(locationData)
}

const getStoredLocations = async () => {
  const db = await initIndexedDB()
  return new Promise((resolve) => {
    const tx = db.transaction(STORE_NAME, 'readonly')
    const request = tx.objectStore(STORE_NAME).getAll()
    request.onsuccess = () => resolve(request.result)
  })
}

const clearStoredLocations = async () => {
  const db = await initIndexedDB()
  const tx = db.transaction(STORE_NAME, 'readwrite')
  tx.objectStore(STORE_NAME).clear()
}

const DriverApp = () => {
  const [selectedPlate, setSelectedPlate] = useState('')
  const [vehicleId, setVehicleId] = useState(1) // Default vehicle
  const [vehicles, setVehicles] = useState([])
  const [isShiftActive, setIsShiftActive] = useState(false)
  const [isOnline, setIsOnline] = useState(navigator.onLine)
  const [wakeLock, setWakeLock] = useState(null)
  const [isIOS, setIsIOS] = useState(false)
  const [isStandalone, setIsStandalone] = useState(false)
  const [bufferCount, setBufferCount] = useState(0)
  const [lastCoords, setLastCoords] = useState(null)
  const [speed, setSpeed] = useState(0)
  const [mockAlert, setMockAlert] = useState(false)
  const [backgroundMode, setBackgroundMode] = useState(false)
  const [usingCapacitor, setUsingCapacitor] = useState(false)

  // QR URL Parameter Check
  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const plateParam = params.get('plate')
    if (plateParam) {
      setSelectedPlate(plateParam)
    }

    // iOS Detection
    const userAgent = window.navigator.userAgent.toLowerCase()
    const iosDevice = /iphone|ipad|ipod/.test(userAgent)
    setIsIOS(iosDevice)

    // PWA Standalone Detection
    const standalone = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone
    setIsStandalone(standalone)

    // Fetch vehicles list for selection (protected by X-API-Key)
    fetch(`${API_URL}/api/device/vehicles`, {
      headers: { 'X-API-Key': DEVICE_API_KEY },
    })
      .then(res => (res.ok ? res.json() : []))
      .then(data => {
        const list = Array.isArray(data) ? data : []
        setVehicles(list)
        if (plateParam) {
          const found = list.find(v => v?.plate === plateParam)
          if (found) setVehicleId(found.id)
        } else if (list.length > 0) {
          setVehicleId(list[0].id)
          setSelectedPlate(list[0].plate || '')
        }
      })
      .catch(() => {})

    // Online / Offline Listeners
    const handleOnline = () => {
      setIsOnline(true)
      syncBufferedLocations()
    }
    const handleOffline = () => setIsOnline(false)

    window.addEventListener('online', handleOnline)
    window.addEventListener('offline', handleOffline)

    return () => {
      window.removeEventListener('online', handleOnline)
      window.removeEventListener('offline', handleOffline)
    }
  }, [])

  // Sync IndexedDB Buffer to Server
  const syncBufferedLocations = async () => {
    try {
      const pending = await getStoredLocations()
      if (pending && pending.length > 0) {
        setBufferCount(pending.length)
        const res = await fetch(`${API_URL}/api/locations/batch`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-API-Key': DEVICE_API_KEY,
          },
          body: JSON.stringify(pending)
        })
        if (res.ok) {
          await clearStoredLocations()
          setBufferCount(0)
        }
      }
    } catch (err) {
      console.error('Batch sync failed:', err)
    }
  }

  // Request Screen Wake Lock API
  const requestWakeLock = async () => {
    try {
      if ('wakeLock' in navigator) {
        const lock = await navigator.wakeLock.request('screen')
        setWakeLock(lock)
      }
    } catch (err) {
      console.log('Wake Lock request failed:', err)
    }
  }

  // Release Screen Wake Lock
  const releaseWakeLock = () => {
    if (wakeLock) {
      wakeLock.release().then(() => setWakeLock(null))
    }
  }

  // Detect if running in Capacitor native environment
  useEffect(() => {
    const isCapacitor = !!(window.Capacitor || (window.Cordova && window.Cordova.platformId))
    setUsingCapacitor(isCapacitor)
  }, [])

  // HTML5 Geolocation Tracking (Web/PWA path)
  const trackLocationWeb = () => {
    if (!('geolocation' in navigator)) return

    let watchId = null

    if (isShiftActive) {
      requestWakeLock()

      watchId = navigator.geolocation.watchPosition(
        (position) => {
          const { latitude, longitude, speed: geoSpeed, heading, accuracy, isMock } = position.coords
          const currentSpeed = (geoSpeed || 0) * 3.6 // m/s to km/h
          setSpeed(currentSpeed)
          setLastCoords({ latitude, longitude, accuracy })

          // Mock Location Detection
          if (isMock || position.coords.isFromMockProvider) {
            setMockAlert(true)
          } else {
            setMockAlert(false)
          }

          const payload = {
            vehicle_id: vehicleId,
            latitude,
            longitude,
            speed: currentSpeed,
            heading: heading || 0,
            ignition: true,
            accuracy: accuracy || 5.0,
            is_mock: !!(isMock || position.coords.isFromMockProvider),
            timestamp: new Date().toISOString()
          }

          if (navigator.onLine) {
            // Online: Direct Batch Send
            fetch(`${API_URL}/api/locations/batch`, {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json',
                'X-API-Key': DEVICE_API_KEY,
              },
              body: JSON.stringify([payload])
            }).catch(() => {
              saveLocationToDB(payload)
              setBufferCount(prev => prev + 1)
            })
          } else {
            // Offline: Save to Black Box Buffer
            saveLocationToDB(payload)
            setBufferCount(prev => prev + 1)
          }
        },
        (error) => {
          console.error('GPS Watch Position Error:', error)
        },
        {
          enableHighAccuracy: true,
          maximumAge: 0,
          timeout: 10000
        }
      )
    }

    return () => {
      if (watchId) navigator.geolocation.clearWatch(watchId)
    }
  }

  // Capacitor Native Background Geolocation
  const setupCapacitorBackground = async () => {
    if (!Capacitor.isNativePlatform() || usingCapacitor) return

    setUsingCapacitor(true)
    setBackgroundMode(true)

    try {
      // Request wake lock for iOS
      await requestWakeLock()

      const config = {
        desiredAccuracy: 10,
        stationaryRadius: 5,
        distanceFilter: 10,
        debug: true,
        stopOnTerminate: false,
        startOnBoot: true,
        activityRecognition: true,
        alert: true,
        pauseUpdates: false,
        foregroundService: {
          locationNotificationColor: '#F1A433',
          locationNotificationTitle: 'Filo Takip',
          locationNotificationText: 'Canlı konum takibi aktif'
        }
      }

      BackgroundGeolocation.configure(config, (location) => {
        const { latitude, longitude, speed, heading, accuracy, isFromMockProvider } = location
        const currentSpeed = (speed || 0) * 3.6 // m/s to km/h
        setSpeed(currentSpeed)
        setLastCoords({ latitude, longitude, accuracy })

        // Mock Location Detection
        const isMock = !!isFromMockProvider
        if (isMock) {
          setMockAlert(true)
        } else {
          setMockAlert(false)
        }

        const payload = {
          vehicle_id: vehicleId,
          latitude,
          longitude,
          speed: currentSpeed,
          heading: heading || 0,
          ignition: true,
          accuracy: accuracy || 5.0,
          is_mock: isMock,
          timestamp: new Date().toISOString()
        }

        if (navigator.onLine) {
          fetch(`${API_URL}/api/locations/batch`, {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              'X-API-Key': DEVICE_API_KEY,
            },
            body: JSON.stringify([payload])
          }).catch(() => {
            saveLocationToDB(payload)
            setBufferCount(prev => prev + 1)
          })
        } else {
          saveLocationToDB(payload)
          setBufferCount(prev => prev + 1)
        }
      })

      BackgroundGeolocation.start()
    } catch (err) {
      console.error('Capacitor background geolocation error:', err)
      setBackgroundMode(false)
      // Fall back to HTML5 geolocation
      setUsingCapacitor(false)
    }
  }

  // Start shift handler
  const handleStartShift = () => {
    setIsShiftActive(true)
    setupCapacitorBackground()
    trackLocationWeb()
    requestWakeLock()
  }

  // Stop shift handler
  const handleStopShift = () => {
    setIsShiftActive(false)
    if (usingCapacitor) {
      BackgroundGeolocation.stop()
      setBackgroundMode(false)
      setUsingCapacitor(false)
    }
    releaseWakeLock()
  }

  useEffect(() => {
    // Initialize Capacitor background when shift starts
    if (isShiftActive) {
      setupCapacitorBackground()
    }
  }, [isShiftActive])

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-between p-4 font-sans">
      {/* Header */}
      <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl p-4 shadow-xl flex items-center justify-between">
        <div>
          <h1 className="text-lg font-extrabold text-emerald-400">FILO SÜRÜCÜ MODU</h1>
          <p className="text-xs text-slate-400">Hibrit Mobil Takip Terminali</p>
        </div>
        <div className="flex items-center space-x-2">
          <span className={`w-3 h-3 rounded-full ${isOnline ? 'bg-emerald-500 animate-pulse' : 'bg-rose-500'}`} />
          <span className="text-xs font-mono font-bold text-slate-300">
            {isOnline ? 'ONLINE' : 'OFFLINE (KÖR NOKTA)'}
          </span>
        </div>
      </div>

      {/* iOS PWA Notification Banner */}
      {isIOS && !isStandalone && (
        <div className="w-full max-w-md bg-amber-500/10 border border-amber-500/30 rounded-xl p-3 my-3 text-xs text-amber-300">
          <p className="font-bold mb-1">iPhone Kullanıcıları için Önemli:</p>
          <p>Kesintisiz takip için uygulamayı <b>Paylaş &gt; Ana Ekrana Ekle</b> diyerek yükleyin. Ekranı kapatmayın ve telefonu şarjda tutun.</p>
        </div>
      )}

      {/* Mock Location Warning */}
      {mockAlert && (
        <div className="w-full max-w-md bg-red-500/20 border border-red-500/50 rounded-xl p-3 my-2 text-xs text-red-400 font-bold animate-pulse text-center">
          SAHTE KONUM (FAKE GPS) TESPİT EDİLDİ! SUNUCUYA ALARM GÖNDERİLDİ.
        </div>
      )}

      {/* Main Shift Console */}
      <div className="w-full max-w-md bg-slate-900/90 border border-slate-800 rounded-2xl p-6 shadow-2xl flex flex-col items-center space-y-6 my-auto">
        {/* Vehicle Picker */}
        <div className="w-full">
          <label className="block text-xs font-semibold text-slate-400 mb-1">ATANAN ARAÇ / PLAKA</label>
          <select
            value={vehicleId}
            onChange={(e) => {
              const id = Number(e.target.value)
              setVehicleId(id)
              const v = vehicles.find(item => item.id === id)
              if (v) setSelectedPlate(v.plate)
            }}
            disabled={isShiftActive}
            className="w-full bg-slate-950 border border-slate-700 rounded-xl p-3 text-emerald-400 font-mono text-lg font-bold focus:outline-none focus:border-emerald-500"
          >
            {(Array.isArray(vehicles) ? vehicles : []).map(v => (
              <option key={v.id} value={v.id}>{v.plate || '-'} - {v.brand || ''} {v.model || ''}</option>
            ))}
          </select>
        </div>

        {/* Speedometer & Telemetry */}
        <div className="flex flex-col items-center justify-center bg-slate-950 rounded-full w-48 h-48 border-4 border-slate-800 shadow-inner relative">
          <span className="text-4xl font-extrabold text-slate-100 font-mono">{Number(speed || 0).toFixed(0)}</span>
          <span className="text-xs text-slate-400 font-bold mt-1">KM / S</span>
          {isShiftActive && (
            <span className="absolute bottom-4 text-[10px] text-emerald-400 font-semibold px-2 py-0.5 rounded-full bg-emerald-500/10 border border-emerald-500/30">
              TAKİP AKTİF
            </span>
          )}
        </div>

        {/* Offline Buffer Indicator */}
        {bufferCount > 0 && (
          <div className="text-xs text-amber-400 bg-amber-500/10 border border-amber-500/30 px-3 py-1.5 rounded-lg">
            Kör nokta tamponunda <b>{bufferCount}</b> konum bekliyor...
          </div>
        )}

        {/* Action Button */}
        {!isShiftActive ? (
          <button
            onClick={handleStartShift}
            className="w-full py-4 bg-emerald-600 hover:bg-emerald-500 active:scale-95 text-white font-extrabold rounded-xl shadow-lg transition-all text-lg tracking-wider"
          >
            VARDİYAYI BAŞLAT
          </button>
        ) : (
          <button
            onClick={handleStopShift}
            className="w-full py-4 bg-rose-600 hover:bg-rose-500 active:scale-95 text-white font-extrabold rounded-xl shadow-lg transition-all text-lg tracking-wider"
          >
            VARDİYAYI BİTİR
          </button>
        )}
      </div>

      {/* Footer Info */}
      <div className="text-center text-[11px] text-slate-500">
        Wake Lock: {wakeLock ? 'Aktif 🔒' : 'Devre Dışı 🔓'} | Mode: {usingCapacitor ? 'Capacitor Native' : 'HTML5 Web'} | Speed: {Number(speed || 0).toFixed(0)}km/h Adaptif: 5s/60s
      </div>
    </div>
  )
}

export default DriverApp