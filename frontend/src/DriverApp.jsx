import React, { useState, useEffect, useRef, useCallback } from 'react'
import { API_URL, DEVICE_API_KEY } from './config'
import {
  AUTO_RESUME_DISPLAY_MS,
  BEACON_LOST_TIMEOUT_MS,
  BEACON_STATES,
  DEFAULT_SHIFT_END_TIME,
  STATE_METADATA,
  clearShiftSession,
  evaluateBeaconTimeout,
  loadShiftSession,
  saveShiftSession,
  shouldAutoEndShift,
  shouldTransmitLocation,
  transitionOnBeaconDetected,
} from './beaconStateMachine'
import {
  isNativeCapacitor,
  isWebBluetoothSupported,
  pairVehicleBeacon,
  startBeaconScanner,
  startGpsWatcher,
} from './services/beaconService'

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
  try {
    const db = await initIndexedDB()
    const tx = db.transaction(STORE_NAME, 'readwrite')
    tx.objectStore(STORE_NAME).add(locationData)
  } catch {
    // Ignore IDB errors
  }
}

const getStoredLocations = async () => {
  try {
    const db = await initIndexedDB()
    return await new Promise((resolve) => {
      const tx = db.transaction(STORE_NAME, 'readonly')
      const request = tx.objectStore(STORE_NAME).getAll()
      request.onsuccess = () => resolve(request.result || [])
      request.onerror = () => resolve([])
    })
  } catch {
    return []
  }
}

const clearStoredLocations = async () => {
  try {
    const db = await initIndexedDB()
    const tx = db.transaction(STORE_NAME, 'readwrite')
    tx.objectStore(STORE_NAME).clear()
  } catch {
    // Ignore
  }
}

const DriverApp = () => {
  const savedSession = loadShiftSession()

  const [selectedPlate, setSelectedPlate] = useState(savedSession?.selectedPlate || '')
  const [vehicleId, setVehicleId] = useState(savedSession?.vehicleId || 1)
  const [vehicles, setVehicles] = useState([])

  // 3-State Smart BLE Beacon State Machine
  const [machineState, setMachineState] = useState(
    savedSession?.state && savedSession.state !== BEACON_STATES.IDLE
      ? savedSession.state
      : BEACON_STATES.IDLE
  )
  const [pairedBeacon, setPairedBeacon] = useState(savedSession?.beacon || null)
  const [shiftEndTime, setShiftEndTime] = useState(
    savedSession?.shiftEndTime || DEFAULT_SHIFT_END_TIME
  )
  const [shiftStartedAt, setShiftStartedAt] = useState(savedSession?.startedAt || 0)
  const [lockedParkCoords, setLockedParkCoords] = useState(
    savedSession?.lockedParkCoords || null
  )
  const [lastBeaconSeenAt, setLastBeaconSeenAt] = useState(() => Date.now())
  const [beaconCountdownSec, setBeaconCountdownSec] = useState(
    Math.round(BEACON_LOST_TIMEOUT_MS / 1000)
  )
  const [lastRssi, setLastRssi] = useState(null)
  const [beaconNotice, setBeaconNotice] = useState('')
  const [eventLog, setEventLog] = useState([])

  // Telemetry & Device State
  const [isOnline, setIsOnline] = useState(navigator.onLine)
  const [wakeLockActive, setWakeLockActive] = useState(false)
  const [isIOS, setIsIOS] = useState(false)
  const [isStandalone, setIsStandalone] = useState(false)
  const [bufferCount, setBufferCount] = useState(0)
  const [lastCoords, setLastCoords] = useState(null)
  const [speed, setSpeed] = useState(0)
  const [mockAlert, setMockAlert] = useState(false)
  const [usingCapacitor] = useState(() => isNativeCapacitor())
  const [showTestControls, setShowTestControls] = useState(false)
  const [virtualBeaconPresent, setVirtualBeaconPresent] = useState(true)

  // Refs to avoid stale closures in background callbacks
  const stateRef = useRef(machineState)
  const vehicleIdRef = useRef(vehicleId)
  const lastCoordsRef = useRef(lastCoords)
  const lastBeaconSeenRef = useRef(lastBeaconSeenAt)
  const wakeLockRef = useRef(null)
  const stopGpsRef = useRef(null)
  const stopBleRef = useRef(null)
  const autoResumeTimerRef = useRef(null)

  useEffect(() => {
    stateRef.current = machineState
  }, [machineState])

  useEffect(() => {
    vehicleIdRef.current = vehicleId
  }, [vehicleId])

  useEffect(() => {
    lastCoordsRef.current = lastCoords
  }, [lastCoords])

  useEffect(() => {
    lastBeaconSeenRef.current = lastBeaconSeenAt
  }, [lastBeaconSeenAt])

  const appendLog = useCallback((message) => {
    const timeStr = new Date().toLocaleTimeString('tr-TR', {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
    setEventLog((prev) => [{ id: Date.now() + Math.random(), time: timeStr, message }, ...prev].slice(0, 12))
  }, [])

  // Persist shift session across reloads while shift is active (driving or standby parked)
  useEffect(() => {
    if (machineState === BEACON_STATES.IDLE) {
      clearShiftSession()
      return
    }
    saveShiftSession({
      vehicleId,
      selectedPlate,
      beacon: pairedBeacon
        ? { id: pairedBeacon.id, name: pairedBeacon.name, platform: pairedBeacon.platform }
        : null,
      shiftEndTime,
      startedAt: shiftStartedAt,
      lockedParkCoords,
      state: machineState,
    })
  }, [machineState, vehicleId, selectedPlate, pairedBeacon, shiftEndTime, shiftStartedAt, lockedParkCoords])

  // Send single location or park-lock packet to backend
  const sendLocationPacket = useCallback(async (payload) => {
    if (navigator.onLine) {
      try {
        const res = await fetch(`${API_URL}/api/locations/batch`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-API-Key': DEVICE_API_KEY,
          },
          body: JSON.stringify([payload]),
        })
        if (!res.ok) throw new Error('HTTP error')
      } catch {
        await saveLocationToDB(payload)
        setBufferCount((prev) => prev + 1)
      }
    } else {
      await saveLocationToDB(payload)
      setBufferCount((prev) => prev + 1)
    }
  }, [])

  // Sync IndexedDB Buffer to Server
  const syncBufferedLocations = useCallback(async () => {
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
          body: JSON.stringify(pending),
        })
        if (res.ok) {
          await clearStoredLocations()
          setBufferCount(0)
        }
      }
    } catch {
      // Retry on next online event
    }
  }, [])

  // Wake Lock API management (keeps PWA alive while driving/standby)
  const requestWakeLock = useCallback(async () => {
    try {
      if ('wakeLock' in navigator && !wakeLockRef.current) {
        const lock = await navigator.wakeLock.request('screen')
        wakeLockRef.current = lock
        setWakeLockActive(true)
        lock.addEventListener('release', () => {
          wakeLockRef.current = null
          setWakeLockActive(false)
        })
      }
    } catch {
      setWakeLockActive(false)
    }
  }, [])

  const releaseWakeLock = useCallback(async () => {
    if (wakeLockRef.current) {
      try {
        await wakeLockRef.current.release()
      } catch {
        // Ignore
      }
      wakeLockRef.current = null
      setWakeLockActive(false)
    }
  }, [])

  // Re-acquire Wake Lock when PWA returns to foreground during active shift
  useEffect(() => {
    const handleVisibility = () => {
      if (document.visibilityState === 'visible' && stateRef.current !== BEACON_STATES.IDLE) {
        requestWakeLock()
      }
    }
    document.addEventListener('visibilitychange', handleVisibility)
    return () => document.removeEventListener('visibilitychange', handleVisibility)
  }, [requestWakeLock])

  // Initial QR param & vehicle list load
  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const plateParam = params.get('plate')
    const beaconParam = params.get('beacon')
    if (plateParam) setSelectedPlate(plateParam)
    if (beaconParam && !pairedBeacon) {
      setPairedBeacon({
        id: beaconParam,
        name: beaconParam,
        platform: usingCapacitor ? 'capacitor' : 'qr-paired',
      })
    }

    const userAgent = window.navigator.userAgent.toLowerCase()
    setIsIOS(/iphone|ipad|ipod/.test(userAgent))
    setIsStandalone(
      Boolean(
        window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone
      )
    )

    fetch(`${API_URL}/api/device/vehicles`, {
      headers: { 'X-API-Key': DEVICE_API_KEY },
    })
      .then((res) => (res.ok ? res.json() : []))
      .then((data) => {
        const list = Array.isArray(data) ? data : []
        setVehicles(list)
        if (plateParam) {
          const found = list.find((v) => v?.plate === plateParam)
          if (found) {
            setVehicleId(found.id)
            setSelectedPlate(found.plate)
          }
        } else if (!savedSession?.vehicleId && list.length > 0) {
          setVehicleId(list[0].id)
          setSelectedPlate(list[0].plate || '')
        }
      })
      .catch(() => {})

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
  }, [syncBufferedLocations, usingCapacitor])

  // Stop GPS watcher helper
  const stopActiveGps = useCallback(async () => {
    if (stopGpsRef.current) {
      await stopGpsRef.current()
      stopGpsRef.current = null
    }
  }, [])

  // Stop BLE scanner helper
  const stopActiveBle = useCallback(async () => {
    if (stopBleRef.current) {
      await stopBleRef.current()
      stopBleRef.current = null
    }
  }, [])

  // Transition into DURUM B: STANDBY_PARKED (Lock park position & STOP GPS transmission completely)
  const enterStandbyParked = useCallback(async () => {
    if (stateRef.current === BEACON_STATES.STANDBY_PARKED || stateRef.current === BEACON_STATES.IDLE) {
      return
    }
    clearTimeout(autoResumeTimerRef.current)

    // 1. Immediately halt all GPS watching/transmission
    await stopActiveGps()

    // 2. Lock last known coordinates as parked location and notify server (Kontak: Kapalı / Park)
    const coords = lastCoordsRef.current
    if (coords && coords.latitude != null && coords.longitude != null) {
      setLockedParkCoords({
        latitude: coords.latitude,
        longitude: coords.longitude,
        lockedAt: new Date().toISOString(),
      })
      await sendLocationPacket({
        vehicle_id: vehicleIdRef.current,
        latitude: coords.latitude,
        longitude: coords.longitude,
        speed: 0,
        heading: 0,
        ignition: false,
        accuracy: coords.accuracy || 5.0,
        is_mock: false,
        timestamp: new Date().toISOString(),
      })
    }

    setSpeed(0)
    setMachineState(BEACON_STATES.STANDBY_PARKED)
    appendLog('DURUM B (STANDBY_PARKED): Beacon 45sn kesildi — Park konumu kilitlendi, GPS durduruldu.')
  }, [stopActiveGps, sendLocationPacket, appendLog])

  // Handle BLE Beacon signal sighting -> keeps ACTIVE_DRIVING alive or triggers DURUM C: AUTO_RESUME
  const onBeaconDetected = useCallback(
    (signal = {}) => {
      const now = Date.now()
      setLastBeaconSeenAt(now)
      lastBeaconSeenRef.current = now
      setBeaconCountdownSec(Math.round(BEACON_LOST_TIMEOUT_MS / 1000))
      if (signal.rssi != null) setLastRssi(signal.rssi)

      const { nextState, resumed } = transitionOnBeaconDetected(stateRef.current)
      if (resumed) {
        setLockedParkCoords(null)
        setMachineState(BEACON_STATES.AUTO_RESUME)
        appendLog('DURUM C (AUTO_RESUME): Araç Beacon sinyali tekrar yakalandı — GPS otomatik yeniden başlatıldı!')
        clearTimeout(autoResumeTimerRef.current)
        autoResumeTimerRef.current = setTimeout(() => {
          if (stateRef.current === BEACON_STATES.AUTO_RESUME) {
            setMachineState(BEACON_STATES.ACTIVE_DRIVING)
            appendLog('DURUM A (ACTIVE_DRIVING): Canlı sürüş takibi aktif (Kontak: Açık).')
          }
        }, AUTO_RESUME_DISPLAY_MS)
      } else if (nextState !== stateRef.current) {
        setMachineState(nextState)
      }
    },
    [appendLog]
  )

  // Full Shift Termination (Manual "Mesaiyi Bitir" OR Automatic 22:00 cutoff)
  const endShiftCompletely = useCallback(
    async (reason = 'Mesai şoför tarafından sonlandırıldı.') => {
      clearTimeout(autoResumeTimerRef.current)
      await stopActiveGps()
      await stopActiveBle()
      await releaseWakeLock()

      // Send final ignition-off lock if we were actively driving
      if (
        shouldTransmitLocation(stateRef.current) &&
        lastCoordsRef.current &&
        lastCoordsRef.current.latitude != null
      ) {
        await sendLocationPacket({
          vehicle_id: vehicleIdRef.current,
          latitude: lastCoordsRef.current.latitude,
          longitude: lastCoordsRef.current.longitude,
          speed: 0,
          heading: 0,
          ignition: false,
          accuracy: lastCoordsRef.current.accuracy || 5.0,
          is_mock: false,
          timestamp: new Date().toISOString(),
        })
      }

      clearShiftSession()
      setSpeed(0)
      setLockedParkCoords(null)
      setShiftStartedAt(0)
      setMachineState(BEACON_STATES.IDLE)
      appendLog(reason)
    },
    [stopActiveGps, stopActiveBle, releaseWakeLock, sendLocationPacket, appendLog]
  )

  // Manage GPS Watcher lifecycle strictly according to State Machine (ACTIVE_DRIVING / AUTO_RESUME ONLY)
  useEffect(() => {
    let cancelled = false

    const syncGps = async () => {
      if (!shouldTransmitLocation(machineState)) {
        await stopActiveGps()
        return
      }
      if (stopGpsRef.current) return

      const stopFn = await startGpsWatcher({
        onLocation: (loc) => {
          // Hard guard: never transmit GPS if state transitioned to STANDBY_PARKED or IDLE
          if (!shouldTransmitLocation(stateRef.current)) return

          const currentSpeed = Number(loc.speed || 0)
          setSpeed(currentSpeed)
          setLastCoords({
            latitude: loc.latitude,
            longitude: loc.longitude,
            accuracy: loc.accuracy || 5.0,
          })
          setMockAlert(Boolean(loc.isMock))

          sendLocationPacket({
            vehicle_id: vehicleIdRef.current,
            latitude: loc.latitude,
            longitude: loc.longitude,
            speed: currentSpeed,
            heading: loc.heading || 0,
            ignition: true,
            accuracy: loc.accuracy || 5.0,
            is_mock: Boolean(loc.isMock),
            timestamp: new Date().toISOString(),
          })
        },
        onError: (msg) => {
          setBeaconNotice(msg)
        },
      })

      if (cancelled) {
        await stopFn()
      } else {
        stopGpsRef.current = stopFn
      }
    }

    syncGps()
    return () => {
      cancelled = true
    }
  }, [machineState, stopActiveGps, sendLocationPacket])

  // Manage background BLE Scanner across ACTIVE_DRIVING, STANDBY_PARKED, and AUTO_RESUME
  useEffect(() => {
    if (machineState === BEACON_STATES.IDLE) {
      stopActiveBle()
      return
    }

    let cancelled = false
    let heartbeatSimInterval = null

    const initBle = async () => {
      await requestWakeLock()
      if (pairedBeacon && (pairedBeacon.platform === 'capacitor' || pairedBeacon.rawDevice)) {
        const stopFn = await startBeaconScanner({
          beacon: pairedBeacon,
          onBeaconSignal: onBeaconDetected,
          onError: (msg) => setBeaconNotice(msg),
        })
        if (cancelled) {
          await stopFn()
        } else {
          stopBleRef.current = stopFn
        }
      } else {
        // Virtual/QR-paired fallback heartbeat (keeps ACTIVE_DRIVING alive while virtualBeaconPresent is true)
        heartbeatSimInterval = setInterval(() => {
          if (virtualBeaconPresent && stateRef.current !== BEACON_STATES.IDLE) {
            onBeaconDetected({ rssi: -58 })
          }
        }, 5000)
      }
    }

    initBle()

    return () => {
      cancelled = true
      if (heartbeatSimInterval) clearInterval(heartbeatSimInterval)
      stopActiveBle()
    }
  }, [machineState !== BEACON_STATES.IDLE, pairedBeacon, virtualBeaconPresent, requestWakeLock, stopActiveBle, onBeaconDetected])

  // 1-second watchdog: 45s Beacon absence -> STANDBY_PARKED + 22:00 auto shift close
  useEffect(() => {
    if (machineState === BEACON_STATES.IDLE) return

    const timer = setInterval(() => {
      const nowDate = new Date()

      // Check automatic shift end time (default 22:00)
      if (shouldAutoEndShift(shiftEndTime, shiftStartedAt, nowDate)) {
        endShiftCompletely(`Mesai bitiş saati (${shiftEndTime}) doldu — bekleme modu otomatik sonlandırıldı.`)
        return
      }

      // Check 45-second Beacon signal loss timeout
      const evaluation = evaluateBeaconTimeout(
        stateRef.current,
        lastBeaconSeenRef.current,
        nowDate.getTime()
      )
      setBeaconCountdownSec(evaluation.remainingSeconds)
      if (evaluation.timedOut) {
        enterStandbyParked()
      }
    }, 1000)

    return () => clearInterval(timer)
  }, [machineState, shiftEndTime, shiftStartedAt, enterStandbyParked, endShiftCompletely])

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      clearTimeout(autoResumeTimerRef.current)
      stopActiveGps()
      stopActiveBle()
      releaseWakeLock()
    }
  }, [stopActiveGps, stopActiveBle, releaseWakeLock])

  // Pair physical BLE Beacon button handler
  const handlePairBeacon = async () => {
    setBeaconNotice('')
    try {
      const device = await pairVehicleBeacon('')
      setPairedBeacon(device)
      setBeaconNotice(`BLE Beacon eşleştirildi: ${device.name}`)
      appendLog(`BLE Beacon eşleştirildi: ${device.name} (${device.platform})`)
    } catch (err) {
      setBeaconNotice(err?.message || 'BLE cihaz seçimi iptal edildi.')
    }
  }

  // Start morning shift & enter DURUM A: ACTIVE_DRIVING
  const handleStartShift = async () => {
    const now = Date.now()
    setBeaconNotice('')
    setVirtualBeaconPresent(true)
    setLastBeaconSeenAt(now)
    lastBeaconSeenRef.current = now
    setBeaconCountdownSec(Math.round(BEACON_LOST_TIMEOUT_MS / 1000))
    setShiftStartedAt(now)
    setLockedParkCoords(null)

    if (!pairedBeacon) {
      setPairedBeacon({
        id: `VEHICLE-BEACON-${vehicleId}`,
        name: `${selectedPlate || `ARAÇ-${vehicleId}`} Beacon`,
        platform: usingCapacitor ? 'capacitor' : 'web-pwa',
      })
    }

    await requestWakeLock()
    setMachineState(BEACON_STATES.ACTIVE_DRIVING)
    appendLog(`DURUM A (ACTIVE_DRIVING): ${selectedPlate || `Araç #${vehicleId}`} vardiyası başlatıldı (Kontak: Açık).`)
  }

  const isShiftRunning = machineState !== BEACON_STATES.IDLE
  const meta = STATE_METADATA[machineState] || STATE_METADATA[BEACON_STATES.IDLE]

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-between p-4 font-sans gap-4">
      {/* Header */}
      <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl p-4 shadow-xl flex items-center justify-between">
        <div>
          <h1 className="text-base font-extrabold text-emerald-400 tracking-wide">
            FİLO SÜRÜCÜ TERMİNALİ
          </h1>
          <p className="text-[11px] text-slate-400">
            Akıllı BLE Beacon · 3 Durumlu Otomatik Takip
          </p>
        </div>
        <div className="flex items-center space-x-2">
          <span
            className={`w-2.5 h-2.5 rounded-full ${
              isOnline ? 'bg-emerald-500 animate-pulse' : 'bg-rose-500'
            }`}
          />
          <span className="text-[11px] font-mono font-bold text-slate-300">
            {isOnline ? 'ONLINE' : 'OFFLINE'}
          </span>
        </div>
      </div>

      {/* iOS PWA Warning */}
      {isIOS && !isStandalone && (
        <div className="w-full max-w-md bg-amber-500/10 border border-amber-500/30 rounded-xl p-3 text-xs text-amber-300">
          <p className="font-bold mb-0.5">iPhone / PWA Kullanıcıları:</p>
          <p>
            Kesintisiz takip için <b>Paylaş &gt; Ana Ekrana Ekle</b> ile yükleyin.
          </p>
        </div>
      )}

      {/* Mock GPS Alert */}
      {mockAlert && (
        <div className="w-full max-w-md bg-red-500/20 border border-red-500/50 rounded-xl p-3 text-xs text-red-400 font-bold animate-pulse text-center">
          SAHTE KONUM (FAKE GPS) TESPİT EDİLDİ! SUNUCUYA ALARM GÖNDERİLDİ.
        </div>
      )}

      {/* Main 3-State Console */}
      <div className="w-full max-w-md bg-slate-900/90 border border-slate-800 rounded-2xl p-5 shadow-2xl flex flex-col items-center space-y-5 my-auto">
        {/* State Machine Banner */}
        <div className={`w-full rounded-xl p-3.5 border ${meta.badgeCls}`}>
          <div className="flex items-center justify-between gap-2 mb-1">
            <span className="text-[10px] font-mono font-extrabold uppercase tracking-wider flex items-center gap-1.5">
              <span className={`w-2 h-2 rounded-full ${meta.dotCls}`} />
              {meta.code}
            </span>
            <span className="text-[11px] font-bold">Kontak: {meta.ignitionLabel}</span>
          </div>
          <div className="text-sm font-extrabold text-white">{meta.title}</div>
          <div className="text-[11px] opacity-90 mt-0.5">{meta.subtitle}</div>
        </div>

        {/* Vehicle & Shift End Selector */}
        <div className="w-full space-y-3">
          <div>
            <label className="block text-[11px] font-semibold text-slate-400 mb-1">
              ATANAN ARAÇ / PLAKA (QR EŞLEŞTİRME)
            </label>
            <select
              value={vehicleId}
              onChange={(e) => {
                const id = Number(e.target.value)
                setVehicleId(id)
                const v = vehicles.find((item) => item.id === id)
                if (v) setSelectedPlate(v.plate)
              }}
              disabled={isShiftRunning}
              className="w-full bg-slate-950 border border-slate-700 rounded-xl p-2.5 text-emerald-400 font-mono text-base font-bold focus:outline-none focus:border-emerald-500 disabled:opacity-60"
            >
              {(Array.isArray(vehicles) ? vehicles : []).map((v) => (
                <option key={v.id} value={v.id}>
                  {v.plate || '-'} - {v.brand || ''} {v.model || ''}
                </option>
              ))}
            </select>
          </div>

          <div className="grid grid-cols-2 gap-2.5">
            <div>
              <label className="block text-[10px] font-semibold text-slate-400 mb-1">
                OTOMATİK MESAİ BİTİŞİ
              </label>
              <input
                type="time"
                value={shiftEndTime}
                onChange={(e) => setShiftEndTime(e.target.value)}
                disabled={isShiftRunning}
                className="w-full bg-slate-950 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white font-mono focus:outline-none focus:border-emerald-500 disabled:opacity-60"
              />
            </div>

            <div className="flex flex-col justify-end">
              <button
                type="button"
                onClick={handlePairBeacon}
                disabled={isShiftRunning}
                className="w-full py-2 px-3 rounded-xl bg-slate-800 hover:bg-slate-700 disabled:opacity-50 border border-slate-700 text-sky-300 text-xs font-bold transition-colors"
              >
                {pairedBeacon ? 'Beacon Değiştir' : 'BLE Beacon Eşleştir'}
              </button>
            </div>
          </div>

          {pairedBeacon && (
            <div className="flex items-center justify-between text-[11px] px-3 py-2 rounded-xl bg-slate-950 border border-slate-800">
              <span className="text-slate-400 truncate">
                Beacon: <b className="text-slate-200">{pairedBeacon.name}</b>
              </span>
              <span className="font-mono text-emerald-400 shrink-0 ml-2">
                {lastRssi != null ? `${lastRssi} dBm` : pairedBeacon.platform}
              </span>
            </div>
          )}

          {beaconNotice && (
            <div className="text-[11px] text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded-lg px-3 py-1.5">
              {beaconNotice}
            </div>
          )}
        </div>

        {/* Speedometer / Parked Lock Circle */}
        <div
          className={`flex flex-col items-center justify-center bg-slate-950 rounded-full w-44 h-44 border-4 shadow-inner relative transition-all ${meta.ringCls}`}
        >
          {machineState === BEACON_STATES.STANDBY_PARKED ? (
            <>
              <span className="text-2xl font-black text-amber-400 tracking-wider">PARK</span>
              <span className="text-[11px] text-slate-400 font-semibold mt-1">
                GPS GÖNDERİMİ KAPALI
              </span>
              <span className="text-[10px] text-amber-300/80 font-mono mt-1">
                Beacon bekleniyor...
              </span>
            </>
          ) : (
            <>
              <span className="text-4xl font-extrabold text-slate-100 font-mono">
                {Number(speed || 0).toFixed(0)}
              </span>
              <span className="text-xs text-slate-400 font-bold mt-0.5">KM / S</span>
              {isShiftRunning && (
                <span className="mt-2 text-[10px] text-emerald-400 font-mono px-2 py-0.5 rounded-full bg-emerald-500/10 border border-emerald-500/30">
                  Sinyal Zaman Aşımı: {beaconCountdownSec}s
                </span>
              )}
            </>
          )}
        </div>

        {/* Locked Park Location Info in STANDBY_PARKED */}
        {machineState === BEACON_STATES.STANDBY_PARKED && (
          <div className="w-full text-xs bg-amber-500/10 border border-amber-500/30 rounded-xl p-3 space-y-1">
            <div className="font-bold text-amber-300">
              Araç Park Konumu Kilitlendi (Fabrika Bekleme Modu)
            </div>
            <div className="text-[11px] text-slate-300">
              Fabrika içinde yürüseniz veya kendi aracınıza binseniz bile GPS gönderilmez.
              Aracınıza geri bindiğinizde BLE Beacon yakalanır ve takip otomatik devam eder.
            </div>
            {lockedParkCoords && (
              <div className="text-[10px] font-mono text-amber-200/80 pt-1">
                Kilitli Konum: {Number(lockedParkCoords.latitude || 0).toFixed(5)},{' '}
                {Number(lockedParkCoords.longitude || 0).toFixed(5)}
              </div>
            )}
          </div>
        )}

        {/* Offline Buffer Indicator */}
        {bufferCount > 0 && (
          <div className="text-xs text-amber-400 bg-amber-500/10 border border-amber-500/30 px-3 py-1.5 rounded-lg">
            Kör nokta tamponunda <b>{bufferCount}</b> konum bekliyor...
          </div>
        )}

        {/* Primary Action Button */}
        {!isShiftRunning ? (
          <button
            type="button"
            onClick={handleStartShift}
            className="w-full py-4 bg-emerald-600 hover:bg-emerald-500 active:scale-95 text-white font-extrabold rounded-xl shadow-lg transition-all text-base tracking-wider"
          >
            VARDİYAYI BAŞLAT (BLE + GPS)
          </button>
        ) : (
          <button
            type="button"
            onClick={() => endShiftCompletely('Mesai şoför tarafından sonlandırıldı.')}
            className="w-full py-3.5 bg-rose-600 hover:bg-rose-500 active:scale-95 text-white font-extrabold rounded-xl shadow-lg transition-all text-base tracking-wider"
          >
            MESAİYİ BİTİR (EŞLEŞMEYİ KAPAT)
          </button>
        )}

        {/* Collapsible Field / Browser Beacon State Test Controls */}
        {isShiftRunning && (
          <div className="w-full border-t border-slate-800 pt-3">
            <button
              type="button"
              onClick={() => setShowTestControls((prev) => !prev)}
              className="w-full text-[11px] text-slate-400 hover:text-slate-200 flex items-center justify-between"
            >
              <span>BLE Beacon Durum Testi (Simülasyon)</span>
              <span>{showTestControls ? '▲' : '▼'}</span>
            </button>

            {showTestControls && (
              <div className="mt-2.5 grid grid-cols-1 gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setVirtualBeaconPresent(false)
                    appendLog('Test: Beacon sinyali kesildi (45 sn geri sayım başladı)...')
                  }}
                  className="py-2 px-3 rounded-lg bg-slate-800 hover:bg-slate-700 text-amber-300 text-xs font-semibold border border-slate-700"
                >
                  Beacon Sinyalini Kes (45sn Geri Say)
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setVirtualBeaconPresent(false)
                    enterStandbyParked()
                  }}
                  className="py-2 px-3 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 text-xs font-semibold border border-amber-500/30"
                >
                  45sn Atla → DURUM B (Fabrikada Park Modu)
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setVirtualBeaconPresent(true)
                    onBeaconDetected({ rssi: -52 })
                  }}
                  className="py-2 px-3 rounded-lg bg-sky-500/15 hover:bg-sky-500/25 text-sky-300 text-xs font-semibold border border-sky-500/30"
                >
                  Beacon Yakala → DURUM C (Araca Bin / AUTO_RESUME)
                </button>
              </div>
            )}
          </div>
        )}

        {/* State Transition Log */}
        {eventLog.length > 0 && (
          <div className="w-full bg-slate-950 border border-slate-800 rounded-xl p-2.5 max-h-28 overflow-y-auto space-y-1">
            {eventLog.map((item) => (
              <div key={item.id} className="text-[10px] text-slate-400 leading-snug">
                <span className="font-mono text-slate-500 mr-1.5">{item.time}</span>
                <span>{item.message}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Footer Info */}
      <div className="text-center text-[11px] text-slate-500">
        Wake Lock: {wakeLockActive ? 'Aktif 🔒' : 'Devre Dışı 🔓'} | Mod:{' '}
        {usingCapacitor
          ? 'Capacitor Native (BLE + BG GPS)'
          : isWebBluetoothSupported()
            ? 'PWA Web Bluetooth'
            : 'HTML5 Web'}{' '}
        | Bitiş: {shiftEndTime} | Hız: {Number(speed || 0).toFixed(0)} km/s
      </div>
    </div>
  )
}

export default DriverApp
