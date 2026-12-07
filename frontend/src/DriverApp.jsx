import React, { useState, useEffect, useRef, useCallback } from 'react'
import { API_URL, DEVICE_API_KEY } from './config'
import {
  AUTO_RESUME_DISPLAY_MS,
  BEACON_LOST_TIMEOUT_MS,
  BEACON_STATES,
  STATE_METADATA,
  clearShiftSession,
  evaluateBeaconTimeout,
  loadBeaconProfile,
  loadShiftSession,
  resolveQrVehicleHandoff,
  saveBeaconProfile,
  saveShiftSession,
  shouldTransmitLocation,
  transitionOnBeaconDetected,
} from './beaconStateMachine'
import {
  DEFAULT_IBEACON_UUID,
  checkAndroidSystemStatus,
  getNativePlatform,
  getPlatformLabel,
  isNativeCapacitor,
  openAndroidAppSettings,
  openAndroidBatterySettings,
  openAndroidBluetoothSettings,
  openAndroidLocationSettings,
  pairVehicleBeacon,
  requestAndroidPermissions,
  sendTrackingPing,
  startGpsWatcher,
  startIBeaconRegionMonitor,
} from './services/beaconService'

// IndexedDB Helper for Offline Black Box Buffer (chronological, delete-by-ID)
const DB_NAME = 'FleetOfflineBuffer'
const STORE_NAME = 'pending_locations'
const DEVICE_KEY_STORAGE = 'filo_driver_device_api_key'
const MAX_BATCH_CHUNK = 500

const loadInitialDeviceKey = () => {
  try {
    const params = new URLSearchParams(window.location.search)
    const urlKey = (params.get('key') || params.get('api_key') || '').trim()
    if (urlKey) {
      localStorage.setItem(DEVICE_KEY_STORAGE, urlKey)
      params.delete('key')
      params.delete('api_key')
      const cleanedQuery = params.toString()
      const cleanedUrl = `${window.location.pathname}${cleanedQuery ? `?${cleanedQuery}` : ''}`
      window.history.replaceState({}, '', cleanedUrl)
      return urlKey
    }
    const stored = (localStorage.getItem(DEVICE_KEY_STORAGE) || '').trim()
    if (stored) return stored
  } catch {
    // Ignore storage/URL errors
  }
  return (DEVICE_API_KEY || '').trim()
}

const persistDeviceKey = (key) => {
  try {
    const cleaned = (key || '').trim()
    if (cleaned) {
      localStorage.setItem(DEVICE_KEY_STORAGE, cleaned)
    } else {
      localStorage.removeItem(DEVICE_KEY_STORAGE)
    }
  } catch {
    // Ignore storage errors
  }
}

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
    await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite')
      tx.objectStore(STORE_NAME).add(locationData)
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
    })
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

const deleteStoredLocationIds = async (ids) => {
  if (!Array.isArray(ids) || ids.length === 0) return
  try {
    const db = await initIndexedDB()
    await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readwrite')
      const store = tx.objectStore(STORE_NAME)
      ids.forEach((id) => store.delete(id))
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
    })
  } catch {
    // Ignore
  }
}

const DriverApp = () => {
  const initialSessionRef = useRef(loadShiftSession())
  const savedSession = initialSessionRef.current
  const savedProfile = loadBeaconProfile()

  const [deviceApiKey, setDeviceApiKey] = useState(() => loadInitialDeviceKey())
  const [keyInput, setKeyInput] = useState(() => loadInitialDeviceKey())
  const [showKeyEditor, setShowKeyEditor] = useState(false)
  const [keyAuthStatus, setKeyAuthStatus] = useState(() =>
    loadInitialDeviceKey() ? 'checking' : 'missing'
  ) // 'missing' | 'checking' | 'connected' | 'unauthorized' | 'error'
  const [keyAuthError, setKeyAuthError] = useState('')

  const [selectedPlate, setSelectedPlate] = useState(savedSession?.selectedPlate || '')
  const [vehicleId, setVehicleId] = useState(savedSession?.vehicleId || null)
  const [vehicles, setVehicles] = useState([])

  // 24/7 BLE Beacon State Machine (60s tolerance)
  const [machineState, setMachineState] = useState(
    savedSession?.state && savedSession.state !== BEACON_STATES.IDLE
      ? savedSession.state
      : BEACON_STATES.IDLE
  )
  const [pairedBeacon, setPairedBeacon] = useState(savedSession?.beacon || savedProfile || null)
  const [showBeaconConfig, setShowBeaconConfig] = useState(false)
  const [beaconForm, setBeaconForm] = useState(() => ({
    name: savedProfile?.name || savedSession?.beacon?.name || '',
    mac: savedProfile?.mac || savedSession?.beacon?.mac || '',
    uuid: savedProfile?.uuid || savedSession?.beacon?.uuid || DEFAULT_IBEACON_UUID,
    major:
      savedProfile?.major != null
        ? String(savedProfile.major)
        : savedSession?.beacon?.major != null
          ? String(savedSession.beacon.major)
          : '',
    minor:
      savedProfile?.minor != null
        ? String(savedProfile.minor)
        : savedSession?.beacon?.minor != null
          ? String(savedSession.beacon.minor)
          : '',
  }))

  const [lockedParkCoords, setLockedParkCoords] = useState(
    savedSession?.lockedParkCoords || null
  )
  const [lastBeaconSeenAt, setLastBeaconSeenAt] = useState(() => Date.now())
  const [beaconCountdownSec, setBeaconCountdownSec] = useState(
    Math.round(BEACON_LOST_TIMEOUT_MS / 1000)
  )
  const [lastRssi, setLastRssi] = useState(null)
  const [beaconNotice, setBeaconNotice] = useState('')
  const [handoffNotice, setHandoffNotice] = useState('')
  const [eventLog, setEventLog] = useState([])

  // Telemetry & Device State
  const [isOnline, setIsOnline] = useState(navigator.onLine)
  const [wakeLockActive, setWakeLockActive] = useState(false)
  const [isIOS, setIsIOS] = useState(false)
  const [isStandalone, setIsStandalone] = useState(false)
  const [bufferCount, setBufferCount] = useState(0)
  const [syncingBuffer, setSyncingBuffer] = useState(false)
  const [lastCoords, setLastCoords] = useState(savedSession?.lastCoords || null)
  const [speed, setSpeed] = useState(0)
  const [mockAlert, setMockAlert] = useState(false)
  const [usingCapacitor] = useState(() => isNativeCapacitor())
  const [isAndroidNative] = useState(() => getNativePlatform() === 'android')
  const [androidStatus, setAndroidStatus] = useState(null)
  const [showTestControls, setShowTestControls] = useState(false)
  const [virtualBeaconPresent, setVirtualBeaconPresent] = useState(true)

  // Refs for background callbacks
  const deviceApiKeyRef = useRef(deviceApiKey)
  const stateRef = useRef(machineState)
  const vehicleIdRef = useRef(vehicleId)
  const selectedPlateRef = useRef(selectedPlate)
  const pairedBeaconRef = useRef(pairedBeacon)
  const lastCoordsRef = useRef(lastCoords)
  const lastBeaconSeenRef = useRef(lastBeaconSeenAt)
  const syncInFlightRef = useRef(false)
  const wakeLockRef = useRef(null)
  const stopGpsRef = useRef(null)
  const stopBleRef = useRef(null)
  const autoResumeTimerRef = useRef(null)

  useEffect(() => {
    deviceApiKeyRef.current = deviceApiKey
  }, [deviceApiKey])

  useEffect(() => {
    stateRef.current = machineState
  }, [machineState])

  useEffect(() => {
    vehicleIdRef.current = vehicleId
  }, [vehicleId])

  useEffect(() => {
    selectedPlateRef.current = selectedPlate
  }, [selectedPlate])

  useEffect(() => {
    pairedBeaconRef.current = pairedBeacon
  }, [pairedBeacon])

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
    setEventLog((prev) =>
      [{ id: Date.now() + Math.random(), time: timeStr, message }, ...prev].slice(0, 14)
    )
  }, [])

  // Refresh Android native permission & battery optimization status
  const refreshAndroidStatus = useCallback(async () => {
    if (!isAndroidNative) return
    const st = await checkAndroidSystemStatus()
    if (st) setAndroidStatus(st)
  }, [isAndroidNative])

  useEffect(() => {
    if (!isAndroidNative) return
    refreshAndroidStatus()
    const onFocusOrVisible = () => {
      if (document.visibilityState === 'visible') {
        refreshAndroidStatus()
      }
    }
    window.addEventListener('focus', refreshAndroidStatus)
    document.addEventListener('visibilitychange', onFocusOrVisible)
    return () => {
      window.removeEventListener('focus', refreshAndroidStatus)
      document.removeEventListener('visibilitychange', onFocusOrVisible)
    }
  }, [isAndroidNative, refreshAndroidStatus])

  // Load initial offline buffer count from IndexedDB
  useEffect(() => {
    getStoredLocations().then((rows) => {
      setBufferCount(rows.length)
    })
  }, [])

  // Persist 24/7 paired vehicle session (never expires by clock time)
  useEffect(() => {
    if (machineState === BEACON_STATES.IDLE) {
      clearShiftSession()
      return
    }
    saveShiftSession({
      vehicleId,
      selectedPlate,
      beacon: pairedBeacon
        ? {
            id: pairedBeacon.id,
            mac: pairedBeacon.mac || pairedBeacon.id || '',
            uuid: pairedBeacon.uuid || DEFAULT_IBEACON_UUID,
            major: pairedBeacon.major ?? null,
            minor: pairedBeacon.minor ?? null,
            name: pairedBeacon.name,
            platform: pairedBeacon.platform,
          }
        : null,
      lockedParkCoords,
      lastCoords,
      state: machineState,
    })
  }, [machineState, vehicleId, selectedPlate, pairedBeacon, lockedParkCoords, lastCoords])

  // Send iBeacon ping or park-lock event to POST /api/tracking/ping (with offline buffer fallback)
  const dispatchTrackingPing = useCallback(async (pingPayload) => {
    const activeKey = (deviceApiKeyRef.current || '').trim()
    if (!activeKey || pingPayload.vehicle_id == null) return

    if (navigator.onLine) {
      try {
        await sendTrackingPing({
          apiUrl: API_URL,
          apiKey: activeKey,
          payload: pingPayload,
        })
        return
      } catch (err) {
        if (String(err?.message || '').includes('401') || String(err?.message || '').includes('403')) {
          setKeyAuthStatus('unauthorized')
          setKeyAuthError('Cihaz API anahtarı geçersiz veya iptal edildi. Lütfen yeni anahtar girin.')
          return
        }
        // Fall through to offline buffer below if valid non-mock coordinates exist
      }
    }

    // Never persist mock GPS readings into the offline black-box queue
    if (pingPayload.is_mock) return

    if (pingPayload.latitude != null && pingPayload.longitude != null) {
      await saveLocationToDB({
        vehicle_id: pingPayload.vehicle_id,
        latitude: pingPayload.latitude,
        longitude: pingPayload.longitude,
        speed: pingPayload.speed || 0,
        heading: pingPayload.heading || 0,
        ignition: pingPayload.ignition !== false,
        accuracy: pingPayload.accuracy || 5.0,
        is_mock: false,
        timestamp: pingPayload.timestamp || new Date().toISOString(),
      })
      const rows = await getStoredLocations()
      setBufferCount(rows.length)
    }
  }, [])

  // Chronological, chunked (<= 500), race-safe IndexedDB -> POST /api/locations/batch sync
  const syncBufferedLocations = useCallback(async () => {
    const activeKey = (deviceApiKeyRef.current || '').trim()
    if (!activeKey || !navigator.onLine || syncInFlightRef.current) return
    syncInFlightRef.current = true
    setSyncingBuffer(true)
    try {
      let pending = await getStoredLocations()
      if (!pending || pending.length === 0) {
        setBufferCount(0)
        return
      }

      // Sort strictly chronologically (timestamp ASC, then local insertion id ASC)
      pending.sort((a, b) => {
        const ta = new Date(a.timestamp || 0).getTime()
        const tb = new Date(b.timestamp || 0).getTime()
        if (ta !== tb) return ta - tb
        return (a.id || 0) - (b.id || 0)
      })

      let totalSynced = 0
      for (let i = 0; i < pending.length; i += MAX_BATCH_CHUNK) {
        const chunk = pending.slice(i, i + MAX_BATCH_CHUNK)
        const chunkIds = chunk.map((item) => item.id).filter((id) => id != null)
        const payload = chunk.map(({ id: _omitId, ...rest }) => rest)

        const res = await fetch(`${API_URL}/api/locations/batch`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-API-Key': activeKey,
          },
          body: JSON.stringify(payload),
        })
        if (res.status === 401 || res.status === 403) {
          setKeyAuthStatus('unauthorized')
          setKeyAuthError('Cihaz API anahtarı geçersiz veya iptal edildi.')
          break
        }
        if (!res.ok) {
          break
        }
        await deleteStoredLocationIds(chunkIds)
        totalSynced += chunk.length
      }

      const remaining = await getStoredLocations()
      setBufferCount(remaining.length)
      if (totalSynced > 0) {
        appendLog(`Çevrimdışı kuyruk aktarıldı: ${totalSynced} konum paketi sunucuya gönderildi.`)
      }
    } catch {
      // Retry on next online event or interval
    } finally {
      syncInFlightRef.current = false
      setSyncingBuffer(false)
    }
  }, [appendLog])

  // Periodic background retry of offline buffer while online
  useEffect(() => {
    if (!isOnline || keyAuthStatus !== 'connected') return
    if (bufferCount > 0) {
      syncBufferedLocations()
    }
    const timer = setInterval(() => {
      syncBufferedLocations()
    }, 30_000)
    return () => clearInterval(timer)
  }, [isOnline, keyAuthStatus, bufferCount, syncBufferedLocations])

  // Wake Lock API management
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

  useEffect(() => {
    const handleVisibility = () => {
      if (document.visibilityState === 'visible' && stateRef.current !== BEACON_STATES.IDLE) {
        requestWakeLock()
      }
    }
    document.addEventListener('visibilitychange', handleVisibility)
    return () => document.removeEventListener('visibilitychange', handleVisibility)
  }, [requestWakeLock])

  const stopActiveGps = useCallback(async () => {
    if (stopGpsRef.current) {
      await stopGpsRef.current()
      stopGpsRef.current = null
    }
  }, [])

  const stopActiveBle = useCallback(async () => {
    if (stopBleRef.current) {
      await stopBleRef.current()
      stopBleRef.current = null
    }
  }, [])

  // Close a specific vehicle's session cleanly (sends PARK_LOCK / ignition: false to backend)
  const closeVehicleSessionRemote = useCallback(
    async (targetVehicleId, coords) => {
      if (targetVehicleId == null) return
      await dispatchTrackingPing({
        vehicle_id: targetVehicleId,
        event_type: 'PARK_LOCK',
        latitude: coords?.latitude ?? null,
        longitude: coords?.longitude ?? null,
        speed: 0,
        heading: 0,
        ignition: false,
        accuracy: coords?.accuracy || 5.0,
        timestamp: new Date().toISOString(),
      })
    },
    [dispatchTrackingPing]
  )

  // Verify per-vehicle X-API-Key and load bound vehicle(s)
  const connectWithDeviceKey = useCallback(
    async (rawKey, { plateParam = null, vehicleIdParam = null, beaconParam = null } = {}) => {
      const cleaned = (rawKey || '').trim()
      if (!cleaned) {
        setKeyAuthStatus('missing')
        setKeyAuthError('')
        setVehicles([])
        setVehicleId(null)
        setSelectedPlate('')
        return false
      }

      setKeyAuthStatus('checking')
      setKeyAuthError('')
      try {
        const res = await fetch(`${API_URL}/api/device/vehicles`, {
          headers: { 'X-API-Key': cleaned },
        })
        if (res.status === 401 || res.status === 403) {
          setKeyAuthStatus('unauthorized')
          setKeyAuthError(
            'Geçersiz veya iptal edilmiş cihaz API anahtarı. Filo yöneticinizden bu araca özel anahtar alın.'
          )
          setVehicles([])
          setVehicleId(null)
          setSelectedPlate('')
          return false
        }
        if (!res.ok) {
          setKeyAuthStatus('error')
          setKeyAuthError('Sunucu araç bilgisini doğrulayamadı. Lütfen tekrar deneyin.')
          return false
        }

        const data = await res.json().catch(() => [])
        const list = Array.isArray(data) ? data : []

        persistDeviceKey(cleaned)
        setDeviceApiKey(cleaned)
        deviceApiKeyRef.current = cleaned
        setKeyInput(cleaned)
        setShowKeyEditor(false)
        setVehicles(list)
        setKeyAuthStatus('connected')

        if (list.length === 1) {
          const bound = list[0]
          setVehicleId(bound.id)
          setSelectedPlate(bound.plate || '')
          if (beaconParam) {
            const prof = {
              id: beaconParam,
              mac: beaconParam,
              uuid: DEFAULT_IBEACON_UUID,
              major: null,
              minor: null,
              name: beaconParam,
              platform: usingCapacitor ? getNativePlatform() : 'qr-paired',
            }
            setPairedBeacon(prof)
            saveBeaconProfile(prof)
          }
          appendLog(`Cihaz anahtarı doğrulandı → ${bound.plate} aracına bağlandı.`)
          return true
        }

        if (list.length > 1) {
          const handoff = resolveQrVehicleHandoff(
            initialSessionRef.current,
            plateParam,
            vehicleIdParam,
            list
          )

          if (handoff.switched && handoff.previousSession && handoff.nextVehicle) {
            await closeVehicleSessionRemote(
              handoff.previousSession.vehicleId,
              handoff.previousSession.lastCoords || handoff.previousSession.lockedParkCoords
            )
            clearShiftSession()

            const nextV = handoff.nextVehicle
            const now = Date.now()
            setVehicleId(nextV.id)
            setSelectedPlate(nextV.plate || '')
            setLockedParkCoords(null)
            setLastCoords(null)
            setSpeed(0)
            setVirtualBeaconPresent(true)
            setLastBeaconSeenAt(now)
            lastBeaconSeenRef.current = now
            setPairedBeacon({
              id: beaconParam || `IBEACON-${nextV.id}`,
              mac: beaconParam || '',
              uuid: DEFAULT_IBEACON_UUID,
              major: null,
              minor: null,
              name: beaconParam || `${nextV.plate} iBeacon`,
              platform: usingCapacitor ? getNativePlatform() : 'qr-paired',
            })
            setMachineState(BEACON_STATES.ACTIVE_DRIVING)

            const msg = `QR Geçişi: Önceki araç (${handoff.previousSession.selectedPlate || `#${handoff.previousSession.vehicleId}`}) oturumu otomatik kapatıldı → ${nextV.plate} aracına geçildi.`
            setHandoffNotice(msg)
            appendLog(msg)
            return true
          }

          if (handoff.nextVehicle) {
            setVehicleId(handoff.nextVehicle.id)
            setSelectedPlate(handoff.nextVehicle.plate || '')
          } else if (!initialSessionRef.current?.vehicleId) {
            setVehicleId(list[0].id)
            setSelectedPlate(list[0].plate || '')
          }
        }
        return true
      } catch {
        setKeyAuthStatus('error')
        setKeyAuthError('Sunucuya bağlanılamadı. İnternet bağlantınızı kontrol edin.')
        return false
      }
    },
    [closeVehicleSessionRemote, usingCapacitor, appendLog]
  )

  // Initial device key verification + online/offline listeners
  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const plateParam = params.get('plate')
    const vehicleIdParam = params.get('vehicle_id')
    const beaconParam = params.get('beacon')

    const userAgent = window.navigator.userAgent.toLowerCase()
    setIsIOS(/iphone|ipad|ipod/.test(userAgent))
    setIsStandalone(
      Boolean(
        window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone
      )
    )

    if (deviceApiKeyRef.current) {
      connectWithDeviceKey(deviceApiKeyRef.current, {
        plateParam,
        vehicleIdParam,
        beaconParam,
      })
    }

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
  }, [connectWithDeviceKey, syncBufferedLocations])

  // DURUM B — STANDBY_PARKED (60s BLE beacon absence -> Send ignition:false & STOP GPS to save battery)
  const enterStandbyParked = useCallback(
    async (sourceLabel = 'BLE Beacon 60sn kesildi') => {
      if (
        stateRef.current === BEACON_STATES.STANDBY_PARKED ||
        stateRef.current === BEACON_STATES.IDLE
      ) {
        return
      }
      clearTimeout(autoResumeTimerRef.current)
      await stopActiveGps()

      const coords = lastCoordsRef.current
      if (coords && coords.latitude != null && coords.longitude != null) {
        setLockedParkCoords({
          latitude: coords.latitude,
          longitude: coords.longitude,
          lockedAt: new Date().toISOString(),
        })
      }

      await dispatchTrackingPing({
        vehicle_id: vehicleIdRef.current,
        event_type: 'REGION_EXIT',
        latitude: coords?.latitude ?? null,
        longitude: coords?.longitude ?? null,
        speed: 0,
        heading: 0,
        ignition: false,
        accuracy: coords?.accuracy || 5.0,
        beacon_uuid: pairedBeaconRef.current?.uuid || DEFAULT_IBEACON_UUID,
        beacon_major: pairedBeaconRef.current?.major ?? null,
        beacon_minor: pairedBeaconRef.current?.minor ?? null,
        timestamp: new Date().toISOString(),
      })

      setSpeed(0)
      setMachineState(BEACON_STATES.STANDBY_PARKED)
      appendLog(
        `DURUM B (Kontak Kapalı / Duran): ${sourceLabel} — Son park konumu bildirildi, GPS pil koruması için durduruldu.`
      )
    },
    [stopActiveGps, dispatchTrackingPing, appendLog]
  )

  // DURUM C — AUTO_RESUME / DURUM A — ACTIVE_DRIVING (Hands-free auto-start & auto-resume on BLE Beacon)
  const onBeaconDetected = useCallback(
    (signal = {}, fromRegionEvent = false) => {
      if (vehicleIdRef.current == null || !deviceApiKeyRef.current) return
      const now = Date.now()
      setLastBeaconSeenAt(now)
      lastBeaconSeenRef.current = now
      setBeaconCountdownSec(Math.round(BEACON_LOST_TIMEOUT_MS / 1000))
      if (signal.rssi != null) setLastRssi(signal.rssi)

      const { nextState, resumed } = transitionOnBeaconDetected(stateRef.current)
      if (resumed) {
        setLockedParkCoords(null)
        setMachineState(BEACON_STATES.AUTO_RESUME)
        appendLog(
          fromRegionEvent
            ? 'DURUM C (didEnterRegion → AUTO_RESUME): Araç iBeacon algılandı — vardiya & GPS otomatik başladı!'
            : 'DURUM C (Otomatik Eşleşme): Araç BLE Beacon sinyali algılandı — kontak açık, GPS otomatik başladı!'
        )

        // Immediately notify backend (ignition: true)
        dispatchTrackingPing({
          vehicle_id: vehicleIdRef.current,
          event_type: 'REGION_ENTER',
          latitude: lastCoordsRef.current?.latitude ?? null,
          longitude: lastCoordsRef.current?.longitude ?? null,
          speed: 0,
          heading: 0,
          ignition: true,
          accuracy: lastCoordsRef.current?.accuracy || 5.0,
          beacon_uuid: signal.uuid || pairedBeaconRef.current?.uuid || DEFAULT_IBEACON_UUID,
          beacon_major: signal.major ?? pairedBeaconRef.current?.major ?? null,
          beacon_minor: signal.minor ?? pairedBeaconRef.current?.minor ?? null,
          rssi: signal.rssi ?? null,
          timestamp: new Date().toISOString(),
        })

        clearTimeout(autoResumeTimerRef.current)
        autoResumeTimerRef.current = setTimeout(() => {
          if (stateRef.current === BEACON_STATES.AUTO_RESUME) {
            setMachineState(BEACON_STATES.ACTIVE_DRIVING)
            appendLog('DURUM A (ACTIVE_DRIVING): 7/24 arka plan GPS aktif (Kontak: Açık).')
          }
        }, AUTO_RESUME_DISPLAY_MS)
      } else if (nextState !== stateRef.current) {
        setMachineState(nextState)
      }
    },
    [appendLog, dispatchTrackingPing]
  )

  // Manual full unpair ("Vardiyayı / Eşleşmeyi Kapat")
  const endPairingCompletely = useCallback(
    async (reason = 'Araç vardiyası sürücü tarafından kapatıldı.') => {
      clearTimeout(autoResumeTimerRef.current)
      await stopActiveGps()
      await stopActiveBle()
      await releaseWakeLock()

      if (shouldTransmitLocation(stateRef.current)) {
        await closeVehicleSessionRemote(vehicleIdRef.current, lastCoordsRef.current)
      }

      clearShiftSession()
      setSpeed(0)
      setLockedParkCoords(null)
      setHandoffNotice('')
      setMachineState(BEACON_STATES.IDLE)
      appendLog(reason)
    },
    [stopActiveGps, stopActiveBle, releaseWakeLock, closeVehicleSessionRemote, appendLog]
  )

  // Manual quick switch (legacy multi-vehicle mode only)
  const handleSwitchVehicle = async (newVehicleId) => {
    const nextV = vehicles.find((v) => Number(v.id) === Number(newVehicleId))
    if (!nextV || Number(nextV.id) === Number(vehicleId)) return

    const prevPlate = selectedPlate || `Araç #${vehicleId}`
    if (machineState !== BEACON_STATES.IDLE) {
      await stopActiveGps()
      await stopActiveBle()
      await closeVehicleSessionRemote(vehicleId, lastCoordsRef.current || lockedParkCoords)
    }

    const now = Date.now()
    setVehicleId(nextV.id)
    setSelectedPlate(nextV.plate || '')
    setLockedParkCoords(null)
    setLastCoords(null)
    setSpeed(0)
    setVirtualBeaconPresent(true)
    setLastBeaconSeenAt(now)
    lastBeaconSeenRef.current = now
    setPairedBeacon({
      id: `IBEACON-${nextV.id}`,
      mac: '',
      uuid: DEFAULT_IBEACON_UUID,
      major: null,
      minor: null,
      name: `${nextV.plate} iBeacon`,
      platform: usingCapacitor ? getNativePlatform() : 'web-pwa',
    })

    if (machineState !== BEACON_STATES.IDLE) {
      setMachineState(BEACON_STATES.ACTIVE_DRIVING)
      const msg = `Araç Değişimi: ${prevPlate} oturumu otomatik kapatıldı → ${nextV.plate} aktif edildi.`
      setHandoffNotice(msg)
      appendLog(msg)
    }
  }

  // GPS Watcher Lifecycle — strictly active ONLY in ACTIVE_DRIVING / AUTO_RESUME
  useEffect(() => {
    let cancelled = false

    const syncGps = async () => {
      if (!shouldTransmitLocation(machineState)) {
        await stopActiveGps()
        return
      }
      if (stopGpsRef.current) return

      const stopFn = await startGpsWatcher({
        plate: selectedPlateRef.current,
        onLocation: (loc) => {
          if (!shouldTransmitLocation(stateRef.current)) return

          const currentSpeed = Number(loc.speed || 0)
          const isMockFix = Boolean(loc.isMock)
          setMockAlert(isMockFix)

          if (isMockFix) {
            appendLog('GÜVENLİK UYARISI: Sahte Konum (Mock GPS) algılandı ve sunucuya raporlandı!')
          } else {
            setSpeed(currentSpeed)
            setLastCoords({
              latitude: loc.latitude,
              longitude: loc.longitude,
              accuracy: loc.accuracy || 5.0,
            })
          }

          dispatchTrackingPing({
            vehicle_id: vehicleIdRef.current,
            event_type: 'PING',
            latitude: loc.latitude,
            longitude: loc.longitude,
            speed: currentSpeed,
            heading: loc.heading || 0,
            ignition: true,
            accuracy: loc.accuracy || 5.0,
            beacon_uuid: pairedBeaconRef.current?.uuid || DEFAULT_IBEACON_UUID,
            beacon_major: pairedBeaconRef.current?.major ?? null,
            beacon_minor: pairedBeaconRef.current?.minor ?? null,
            is_mock: isMockFix,
            timestamp: loc.timestamp || new Date().toISOString(),
          })
        },
        onError: (msg) => setBeaconNotice(msg),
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
  }, [machineState, stopActiveGps, dispatchTrackingPing, appendLog])

  // Determine whether passive hands-free BLE scan should run even in IDLE
  const hasRealHardwareBeaconProfile = Boolean(
    pairedBeacon &&
      (pairedBeacon.rawDevice ||
        (usingCapacitor &&
          (Boolean(pairedBeacon.mac) ||
            Boolean(pairedBeacon.uuid) ||
            pairedBeacon.major != null ||
            pairedBeacon.minor != null)))
  )
  const shouldMonitorBle =
    keyAuthStatus === 'connected' &&
    vehicleId != null &&
    (machineState !== BEACON_STATES.IDLE || hasRealHardwareBeaconProfile)

  // 24/7 BLE iBeacon Monitor (passive auto-start on native hardware OR active shift monitor)
  useEffect(() => {
    if (!shouldMonitorBle) {
      stopActiveBle()
      return
    }

    let cancelled = false
    let virtualHeartbeat = null

    const initMonitor = async () => {
      if (stateRef.current !== BEACON_STATES.IDLE) {
        await requestWakeLock()
      }
      if (pairedBeacon && (usingCapacitor || pairedBeacon.rawDevice)) {
        const stopFn = await startIBeaconRegionMonitor({
          beacon: pairedBeacon,
          onDidEnterRegion: (ev) => onBeaconDetected(ev, true),
          onDidExitRegion: () => enterStandbyParked('iBeacon didExitRegion algılandı'),
          onBeaconSignal: (sig) => onBeaconDetected(sig, false),
          onError: (msg) => setBeaconNotice(msg),
        })
        if (cancelled) {
          await stopFn()
        } else {
          stopBleRef.current = stopFn
        }
      } else if (stateRef.current !== BEACON_STATES.IDLE) {
        // Browser simulation fallback when no native BLE hardware is attached
        virtualHeartbeat = setInterval(() => {
          if (virtualBeaconPresent && stateRef.current !== BEACON_STATES.IDLE) {
            onBeaconDetected({ rssi: -56 }, false)
          }
        }, 5000)
      }
    }

    initMonitor()

    return () => {
      cancelled = true
      if (virtualHeartbeat) clearInterval(virtualHeartbeat)
      stopActiveBle()
    }
  }, [
    shouldMonitorBle,
    machineState !== BEACON_STATES.IDLE,
    pairedBeacon,
    virtualBeaconPresent,
    usingCapacitor,
    requestWakeLock,
    stopActiveBle,
    onBeaconDetected,
    enterStandbyParked,
  ])

  // 1-second 60s Beacon absence watchdog ONLY (NO clock/nighttime cutoff — 7/24 operation)
  useEffect(() => {
    if (machineState === BEACON_STATES.IDLE) return

    const timer = setInterval(() => {
      const evaluation = evaluateBeaconTimeout(
        stateRef.current,
        lastBeaconSeenRef.current,
        Date.now()
      )
      setBeaconCountdownSec(evaluation.remainingSeconds)
      if (evaluation.timedOut) {
        enterStandbyParked('BLE Beacon 60 saniye boyunca algılanmadı')
      }
    }, 1000)

    return () => clearInterval(timer)
  }, [machineState, enterStandbyParked])

  useEffect(() => {
    return () => {
      clearTimeout(autoResumeTimerRef.current)
      stopActiveGps()
      stopActiveBle()
      releaseWakeLock()
    }
  }, [stopActiveGps, stopActiveBle, releaseWakeLock])

  const handlePairBeacon = async () => {
    setBeaconNotice('')
    try {
      const device = await pairVehicleBeacon('')
      setPairedBeacon(device)
      saveBeaconProfile(device)
      setBeaconForm({
        name: device.name || '',
        mac: device.mac || device.id || '',
        uuid: device.uuid || DEFAULT_IBEACON_UUID,
        major: device.major != null ? String(device.major) : '',
        minor: device.minor != null ? String(device.minor) : '',
      })
      setBeaconNotice(`BLE Beacon eşleştirildi: ${device.name}`)
      appendLog(`BLE Beacon eşleştirildi: ${device.name} (${device.mac || device.id})`)
    } catch (err) {
      setBeaconNotice(err?.message || 'BLE cihaz seçimi iptal edildi.')
    }
  }

  const handleSaveManualBeacon = (e) => {
    e.preventDefault()
    const uuid = (beaconForm.uuid || '').trim() || DEFAULT_IBEACON_UUID
    const mac = (beaconForm.mac || '').trim().toUpperCase()
    const major = beaconForm.major.trim() !== '' ? Number(beaconForm.major) : null
    const minor = beaconForm.minor.trim() !== '' ? Number(beaconForm.minor) : null
    const name =
      (beaconForm.name || '').trim() ||
      (mac ? `BLE (${mac.slice(-5)})` : `${selectedPlate || 'Araç'} iBeacon`)

    const profile = {
      id: mac || `${uuid}:${major ?? '*'}:${minor ?? '*'}`,
      mac,
      uuid,
      major: Number.isFinite(major) ? major : null,
      minor: Number.isFinite(minor) ? minor : null,
      name,
      platform: usingCapacitor ? getNativePlatform() : 'manual-ibeacon',
    }
    setPairedBeacon(profile)
    saveBeaconProfile(profile)
    setShowBeaconConfig(false)
    setBeaconNotice(`BLE Beacon profili kaydedildi: ${profile.name}`)
    appendLog(
      `BLE Beacon tanımlandı (UUID/Major/Minor/MAC): ${profile.name}`
    )
  }

  const handleSaveDeviceKey = async (e) => {
    e.preventDefault()
    if (machineState !== BEACON_STATES.IDLE) {
      await endPairingCompletely('Cihaz API anahtarı değiştirildiği için önceki oturum kapatıldı.')
    }
    await connectWithDeviceKey(keyInput)
  }

  const handleClearDeviceKey = async () => {
    if (machineState !== BEACON_STATES.IDLE) {
      await endPairingCompletely('Cihaz API anahtarı kaldırıldı.')
    }
    persistDeviceKey('')
    setDeviceApiKey('')
    deviceApiKeyRef.current = ''
    setKeyInput('')
    setVehicles([])
    setVehicleId(null)
    setSelectedPlate('')
    setKeyAuthStatus('missing')
    setKeyAuthError('')
    setShowKeyEditor(false)
  }

  const handleStartTracking = async () => {
    if (keyAuthStatus !== 'connected' || vehicleId == null) {
      setKeyAuthError('Takibi başlatmak için geçerli bir araç cihaz API anahtarı bağlayın.')
      setShowKeyEditor(true)
      return
    }
    const now = Date.now()
    setBeaconNotice('')
    setHandoffNotice('')
    setVirtualBeaconPresent(true)
    setLastBeaconSeenAt(now)
    lastBeaconSeenRef.current = now
    setBeaconCountdownSec(Math.round(BEACON_LOST_TIMEOUT_MS / 1000))
    setLockedParkCoords(null)

    if (!pairedBeacon) {
      const fallbackBeacon = {
        id: `IBEACON-${vehicleId}`,
        mac: '',
        uuid: DEFAULT_IBEACON_UUID,
        major: null,
        minor: null,
        name: `${selectedPlate || `ARAÇ-${vehicleId}`} iBeacon`,
        platform: usingCapacitor ? getNativePlatform() : 'web-pwa',
      }
      setPairedBeacon(fallbackBeacon)
    }

    await requestWakeLock()
    setMachineState(BEACON_STATES.ACTIVE_DRIVING)
    appendLog(
      `DURUM A (ACTIVE_DRIVING): ${selectedPlate || `Araç #${vehicleId}`} 7/24 takip başlatıldı.`
    )
  }

  const isPairedActive = machineState !== BEACON_STATES.IDLE
  const meta = STATE_METADATA[machineState] || STATE_METADATA[BEACON_STATES.IDLE]

  // Compute missing Android permissions for the 1-tap driver guide card
  const missingAndroidChecks = []
  if (isAndroidNative && androidStatus) {
    if (!androidStatus.fineLocation || !androidStatus.backgroundLocation) {
      missingAndroidChecks.push({
        id: 'location',
        title: 'Konuma "Her Zaman İzin Ver"',
        desc: 'Ekran kilitliyken arka plan GPS gönderimi için gereklidir.',
        actionLabel: 'Konum İznini Aç',
        onAction: openAndroidAppSettings,
      })
    }
    if (!androidStatus.locationEnabled) {
      missingAndroidChecks.push({
        id: 'gps_off',
        title: 'Telefon Konum (GPS) Servisi Kapalı',
        desc: 'Yüksek hassasiyetli GPS için telefon konumunu açın.',
        actionLabel: 'GPS Ayarını Aç',
        onAction: openAndroidLocationSettings,
      })
    }
    if (!androidStatus.bluetooth || !androidStatus.bluetoothEnabled) {
      missingAndroidChecks.push({
        id: 'bluetooth',
        title: !androidStatus.bluetooth
          ? 'Yakındaki Cihazlar (Bluetooth) İzni'
          : 'Bluetooth Kapalı',
        desc: 'Araç içi BLE Beacon otomatik algılaması için gereklidir.',
        actionLabel: !androidStatus.bluetooth ? 'İzin Ayarını Aç' : 'Bluetooth Aç',
        onAction: !androidStatus.bluetooth ? openAndroidAppSettings : openAndroidBluetoothSettings,
      })
    }
    if (!androidStatus.notifications) {
      missingAndroidChecks.push({
        id: 'notifications',
        title: 'Arka Plan Bildirim İzni',
        desc: 'Android 13+ Foreground Service bildiriminin görünmesi için gereklidir.',
        actionLabel: 'Bildirim İznini Aç',
        onAction: openAndroidAppSettings,
      })
    }
    if (!androidStatus.batteryOptimizationIgnored) {
      missingAndroidChecks.push({
        id: 'battery',
        title: 'Pil Kısıtlamasını Kaldır (Önerilen)',
        desc: 'Android sisteminin uygulamayı arka planda kapatmasını önler.',
        actionLabel: 'Pil Kısıtlamasını Kaldır',
        onAction: openAndroidBatterySettings,
      })
    }
  }

  const beaconConnectedNow =
    machineState === BEACON_STATES.ACTIVE_DRIVING || machineState === BEACON_STATES.AUTO_RESUME
  const beaconStatusText = beaconConnectedNow
    ? `Bağlı${lastRssi != null ? ` (${lastRssi} dBm)` : ''}`
    : shouldMonitorBle
      ? 'Aranıyor...'
      : pairedBeacon
        ? 'Hazır'
        : 'Tanımsız'

  const gpsActiveNow = shouldTransmitLocation(machineState)

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-between p-4 font-sans gap-3.5">
      {/* Header */}
      <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-2xl p-4 shadow-xl flex items-center justify-between">
        <div>
          <h1 className="text-base font-extrabold text-emerald-400 tracking-wide">
            FİLO SÜRÜCÜ TERMİNALİ
          </h1>
          <p className="text-[11px] text-slate-400">
            7/24 Arka Plan GPS · BLE iBeacon Otomatik Kontak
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

      {/* At-a-Glance 4-Tile Status Grid */}
      <div className="w-full max-w-md grid grid-cols-2 gap-2.5">
        <div className="bg-slate-900/90 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] font-bold uppercase text-slate-500">Bağlı Araç</div>
          <div className="text-sm font-mono font-black text-emerald-400 truncate mt-0.5">
            {selectedPlate || 'Bağlı Değil'}
          </div>
          <div className="text-[10px] text-slate-400 truncate">
            {keyAuthStatus === 'connected' ? 'Cihaz Anahtarı Aktif' : 'Anahtar Gerekli'}
          </div>
        </div>

        <div className="bg-slate-900/90 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] font-bold uppercase text-slate-500">BLE Beacon</div>
          <div
            className={`text-sm font-bold truncate mt-0.5 ${
              beaconConnectedNow
                ? 'text-emerald-400'
                : shouldMonitorBle
                  ? 'text-sky-300'
                  : 'text-slate-400'
            }`}
          >
            {beaconStatusText}
          </div>
          <div className="text-[10px] text-slate-400 truncate">
            {pairedBeacon?.name || 'Eşleştirilmedi'}
          </div>
        </div>

        <div className="bg-slate-900/90 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] font-bold uppercase text-slate-500">GPS &amp; İnternet</div>
          <div className="flex items-center gap-1.5 mt-0.5">
            <span
              className={`w-2 h-2 rounded-full ${
                gpsActiveNow ? 'bg-emerald-400 animate-pulse' : 'bg-amber-400'
              }`}
            />
            <span className="text-xs font-bold text-white">
              {gpsActiveNow ? 'GPS Aktif' : 'GPS Kapalı'}
            </span>
          </div>
          <div className="text-[10px] text-slate-400">
            Ağ: <b className={isOnline ? 'text-emerald-400' : 'text-rose-400'}>{isOnline ? 'Çevrimiçi' : 'Çevrimdışı'}</b>
          </div>
        </div>

        <div className="bg-slate-900/90 border border-slate-800 rounded-xl p-3">
          <div className="flex items-center justify-between gap-1">
            <span className="text-[10px] font-bold uppercase text-slate-500">Çevrimdışı Kuyruk</span>
            {bufferCount > 0 && isOnline && (
              <button
                type="button"
                disabled={syncingBuffer}
                onClick={syncBufferedLocations}
                className="text-[9px] font-bold text-sky-400 hover:text-sky-300 underline"
              >
                {syncingBuffer ? '...' : 'Aktar'}
              </button>
            )}
          </div>
          <div
            className={`text-sm font-mono font-black mt-0.5 ${
              bufferCount > 0 ? 'text-amber-400' : 'text-emerald-400'
            }`}
          >
            {bufferCount > 0 ? `${bufferCount} Paket` : 'Senkron ✓'}
          </div>
          <div className="text-[10px] text-slate-400">
            {bufferCount > 0 ? 'İnternette otomatik gider' : 'Bekleyen paket yok'}
          </div>
        </div>
      </div>

      {/* Android Permission & Battery Optimization 1-Tap Guide Card */}
      {isAndroidNative && missingAndroidChecks.length > 0 && (
        <div className="w-full max-w-md bg-amber-500/10 border border-amber-500/40 rounded-2xl p-3.5 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <div className="text-xs font-extrabold text-amber-300">
                Android Arka Plan İzin Rehberi ({missingAndroidChecks.length} Eksik)
              </div>
              <div className="text-[10px] text-slate-300">
                Kesintisiz 7/24 GPS ve BLE takibi için aşağıdaki izinleri tamamlayın.
              </div>
            </div>
            <button
              type="button"
              onClick={async () => {
                await requestAndroidPermissions()
                setTimeout(refreshAndroidStatus, 800)
              }}
              className="px-2.5 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-slate-950 text-[10px] font-extrabold shrink-0"
            >
              İzin İste
            </button>
          </div>

          <div className="space-y-1.5">
            {missingAndroidChecks.map((item) => (
              <div
                key={item.id}
                className="flex items-center justify-between gap-2 bg-slate-950/80 border border-slate-800 rounded-xl px-2.5 py-2"
              >
                <div className="min-w-0">
                  <div className="text-[11px] font-bold text-white truncate">{item.title}</div>
                  <div className="text-[10px] text-slate-400 leading-tight">{item.desc}</div>
                </div>
                <button
                  type="button"
                  onClick={item.onAction}
                  className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-amber-300 text-[10px] font-bold shrink-0"
                >
                  {item.actionLabel}
                </button>
              </div>
            ))}
          </div>

          <button
            type="button"
            onClick={refreshAndroidStatus}
            className="w-full py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-[10px] text-slate-300 font-semibold border border-slate-800"
          >
            İzin Durumunu Yeniden Kontrol Et
          </button>
        </div>
      )}

      {/* Automatic QR Handoff Notice */}
      {handoffNotice && (
        <div className="w-full max-w-md bg-sky-500/15 border border-sky-500/40 rounded-xl p-3 text-xs text-sky-300 font-semibold">
          {handoffNotice}
        </div>
      )}

      {/* iOS PWA Warning */}
      {isIOS && !isStandalone && !usingCapacitor && (
        <div className="w-full max-w-md bg-amber-500/10 border border-amber-500/30 rounded-xl p-3 text-xs text-amber-300">
          <p className="font-bold mb-0.5">iPhone Kullanıcıları için:</p>
          <p>
            Ekran kilitliyken 7/24 iBeacon uyandırması için mobil uygulama veya{' '}
            <b>Ana Ekrana Ekle</b> modu önerilir.
          </p>
        </div>
      )}

      {/* Mock GPS Alert */}
      {mockAlert && (
        <div className="w-full max-w-md bg-red-500/20 border border-red-500/50 rounded-xl p-3 text-xs text-red-400 font-bold animate-pulse text-center">
          SAHTE KONUM (FAKE GPS) TESPİT EDİLDİ! KONUM ENGELLENDİ VE SUNUCUYA ALARM GÖNDERİLDİ.
        </div>
      )}

      {/* Main 24/7 iBeacon Console */}
      <div className="w-full max-w-md bg-slate-900/90 border border-slate-800 rounded-2xl p-5 shadow-2xl flex flex-col items-center space-y-5 my-auto">
        {/* State Banner */}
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

        {/* Per-Vehicle Device API Key Setup / Bound Vehicle Card */}
        <div className="w-full space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <label className="block text-[11px] font-semibold text-slate-400">
              ARAÇ &amp; CİHAZ KİMLİĞİ (X-API-Key)
            </label>
            <div className="flex items-center gap-1.5">
              {keyAuthStatus === 'connected' && (
                <button
                  type="button"
                  onClick={() => setShowKeyEditor((prev) => !prev)}
                  className="text-[10px] font-bold text-sky-400 hover:text-sky-300 px-2 py-0.5 rounded-full bg-sky-500/10 border border-sky-500/30"
                >
                  {showKeyEditor ? 'Kapat' : 'Anahtarı Değiştir'}
                </button>
              )}
              <span className="text-[10px] font-mono text-emerald-400 bg-emerald-500/10 border border-emerald-500/30 px-2 py-0.5 rounded-full">
                60sn TOLERANS
              </span>
            </div>
          </div>

          {(keyAuthStatus !== 'connected' || showKeyEditor) && (
            <form
              onSubmit={handleSaveDeviceKey}
              className="bg-slate-950 border border-slate-800 rounded-xl p-3 space-y-2.5"
            >
              <div className="text-[11px] font-bold text-slate-200">
                Araca Özel Cihaz API Anahtarı (X-API-Key)
              </div>
              <input
                type="password"
                value={keyInput}
                onChange={(e) => setKeyInput(e.target.value)}
                placeholder="flk_..."
                autoComplete="off"
                className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-xs text-white font-mono placeholder-slate-500 focus:outline-none focus:border-emerald-500"
              />
              {keyAuthError && (
                <div className="text-[11px] text-rose-300 bg-rose-500/10 border border-rose-500/35 rounded-lg px-2.5 py-1.5">
                  {keyAuthError}
                </div>
              )}
              <div className="flex gap-2">
                <button
                  type="submit"
                  disabled={keyAuthStatus === 'checking' || !keyInput.trim()}
                  className="flex-1 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-bold"
                >
                  {keyAuthStatus === 'checking' ? 'Doğrulanıyor...' : 'Anahtar ile Bağlan'}
                </button>
                {deviceApiKey && (
                  <button
                    type="button"
                    onClick={handleClearDeviceKey}
                    className="px-3 py-2 rounded-lg bg-slate-800 hover:bg-rose-500/20 text-slate-300 hover:text-rose-300 border border-slate-700 text-xs font-semibold"
                  >
                    Temizle
                  </button>
                )}
              </div>
              <p className="text-[10px] text-slate-500">
                Anahtarınızı Filo Paneli → Araçlar → Cihaz Anahtarı bölümünden alabilirsiniz.
              </p>
            </form>
          )}

          {keyAuthStatus === 'connected' && vehicles.length === 1 && (
            <div className="w-full bg-slate-950 border border-emerald-500/40 rounded-xl p-3 flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-lg font-mono font-black text-emerald-400 truncate">
                  {vehicles[0].plate || '-'}
                </div>
                <div className="text-xs text-slate-300 truncate">
                  {vehicles[0].brand || ''} {vehicles[0].model || ''}{' '}
                  {vehicles[0].year ? `(${vehicles[0].year})` : ''}
                </div>
              </div>
              <div className="text-right shrink-0">
                <span className="inline-block px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/35">
                  DOĞRULANDI
                </span>
                <div className="text-[10px] font-mono text-slate-500 mt-1">
                  {deviceApiKey.slice(0, 10)}…
                </div>
              </div>
            </div>
          )}

          {keyAuthStatus === 'connected' && vehicles.length > 1 && (
            <select
              value={vehicleId || ''}
              onChange={(e) => {
                const id = Number(e.target.value)
                if (isPairedActive) {
                  handleSwitchVehicle(id)
                } else {
                  setVehicleId(id)
                  const v = vehicles.find((item) => item.id === id)
                  if (v) setSelectedPlate(v.plate)
                }
              }}
              className="w-full bg-slate-950 border border-slate-700 rounded-xl p-2.5 text-emerald-400 font-mono text-base font-bold focus:outline-none focus:border-emerald-500"
            >
              {vehicles.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.plate || '-'} - {v.brand || ''} {v.model || ''}
                </option>
              ))}
            </select>
          )}

          {/* BLE Beacon Pairing & UUID/Major/Minor/MAC Config */}
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={handlePairBeacon}
              className="py-2 px-3 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-sky-300 text-xs font-bold transition-colors"
            >
              {pairedBeacon ? 'BLE Tarayıp Değiştir' : 'BLE Beacon Tara'}
            </button>
            <button
              type="button"
              onClick={() => setShowBeaconConfig((prev) => !prev)}
              className="py-2 px-3 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-xs font-bold transition-colors"
            >
              {showBeaconConfig ? 'Ayarları Kapat' : 'UUID / MAC Ayarla'}
            </button>
          </div>

          {showBeaconConfig && (
            <form
              onSubmit={handleSaveManualBeacon}
              className="bg-slate-950 border border-slate-800 rounded-xl p-3 space-y-2 text-xs"
            >
              <div className="text-[11px] font-bold text-sky-300">
                iBeacon UUID / Major / Minor / MAC Tanımla
              </div>
              <input
                type="text"
                value={beaconForm.mac}
                onChange={(e) => setBeaconForm({ ...beaconForm, mac: e.target.value })}
                placeholder="MAC Adresi (örn. AA:BB:CC:11:22:33 - opsiyonel)"
                className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white font-mono"
              />
              <input
                type="text"
                value={beaconForm.uuid}
                onChange={(e) => setBeaconForm({ ...beaconForm, uuid: e.target.value })}
                placeholder="iBeacon UUID"
                className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-[11px] text-white font-mono"
              />
              <div className="grid grid-cols-2 gap-2">
                <input
                  type="number"
                  min="0"
                  max="65535"
                  value={beaconForm.major}
                  onChange={(e) => setBeaconForm({ ...beaconForm, major: e.target.value })}
                  placeholder="Major (ops.)"
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white font-mono"
                />
                <input
                  type="number"
                  min="0"
                  max="65535"
                  value={beaconForm.minor}
                  onChange={(e) => setBeaconForm({ ...beaconForm, minor: e.target.value })}
                  placeholder="Minor (ops.)"
                  className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white font-mono"
                />
              </div>
              <button
                type="submit"
                className="w-full py-2 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-xs font-bold"
              >
                Beacon Profilini Kaydet (Otomatik Başlatma Aktif)
              </button>
            </form>
          )}

          {pairedBeacon && (
            <div className="flex items-center justify-between text-[11px] px-3 py-2 rounded-xl bg-slate-950 border border-slate-800">
              <div className="truncate text-slate-400">
                BLE: <b className="text-slate-200">{pairedBeacon.name}</b>
                {pairedBeacon.major != null || pairedBeacon.minor != null ? (
                  <span className="ml-1.5 font-mono text-[10px] text-sky-400">
                    ({pairedBeacon.major ?? '*'}/{pairedBeacon.minor ?? '*'})
                  </span>
                ) : null}
              </div>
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

        {/* Speedometer / Parked Lock Indicator */}
        <div
          className={`flex flex-col items-center justify-center bg-slate-950 rounded-full w-44 h-44 border-4 shadow-inner relative transition-all ${meta.ringCls}`}
        >
          {machineState === BEACON_STATES.STANDBY_PARKED ? (
            <>
              <span className="text-2xl font-black text-amber-400 tracking-wider">PARK</span>
              <span className="text-[11px] text-slate-400 font-semibold mt-1">
                GPS KAPALI (PİL KORUMA)
              </span>
              <span className="text-[10px] text-amber-300/80 font-mono mt-1">
                BLE Beacon bekleniyor...
              </span>
            </>
          ) : (
            <>
              <span className="text-4xl font-extrabold text-slate-100 font-mono">
                {Number(speed || 0).toFixed(0)}
              </span>
              <span className="text-xs text-slate-400 font-bold mt-0.5">KM / S</span>
              {isPairedActive && (
                <span className="mt-2 text-[10px] text-emerald-400 font-mono px-2 py-0.5 rounded-full bg-emerald-500/10 border border-emerald-500/30">
                  Sinyal Toleransı: {beaconCountdownSec}s
                </span>
              )}
            </>
          )}
        </div>

        {/* Locked Park Location Info */}
        {machineState === BEACON_STATES.STANDBY_PARKED && (
          <div className="w-full text-xs bg-amber-500/10 border border-amber-500/30 rounded-xl p-3 space-y-1">
            <div className="font-bold text-amber-300">
              Kontak Kapalı / Sabit Park Modu
            </div>
            <div className="text-[11px] text-slate-300">
              Araç BLE Beacon sinyali 60sn kesildiği için yüksek frekanslı GPS durduruldu. Araca
              tekrar yaklaştığınızda vardiya otomatik başlar.
            </div>
            {lockedParkCoords && (
              <div className="text-[10px] font-mono text-amber-200/80 pt-1">
                Son Park Konumu: {Number(lockedParkCoords.latitude || 0).toFixed(5)},{' '}
                {Number(lockedParkCoords.longitude || 0).toFixed(5)}
              </div>
            )}
          </div>
        )}

        {/* Primary Action Button */}
        {!isPairedActive ? (
          <button
            type="button"
            disabled={keyAuthStatus !== 'connected' || vehicleId == null}
            onClick={handleStartTracking}
            className="w-full py-4 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 disabled:cursor-not-allowed active:scale-95 text-white font-extrabold rounded-xl shadow-lg transition-all text-base tracking-wider"
          >
            7/24 iBEACON TAKİBİNİ BAŞLAT
          </button>
        ) : (
          <button
            type="button"
            onClick={() => endPairingCompletely('Araç vardiyası sürücü tarafından kapatıldı.')}
            className="w-full py-3.5 bg-rose-600 hover:bg-rose-500 active:scale-95 text-white font-extrabold rounded-xl shadow-lg transition-all text-sm tracking-wider"
          >
            VARDİYAYI / EŞLEŞMEYİ KAPAT
          </button>
        )}

        {/* Field / Browser iBeacon Region Test Controls */}
        {isPairedActive && (
          <div className="w-full border-t border-slate-800 pt-3">
            <button
              type="button"
              onClick={() => setShowTestControls((prev) => !prev)}
              className="w-full text-[11px] text-slate-400 hover:text-slate-200 flex items-center justify-between"
            >
              <span>BLE iBeacon Test Kontrolleri</span>
              <span>{showTestControls ? '▲' : '▼'}</span>
            </button>

            {showTestControls && (
              <div className="mt-2.5 grid grid-cols-1 gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setVirtualBeaconPresent(false)
                    appendLog('Test: BLE Beacon sinyali kesildi (60 sn geri sayım başladı)...')
                  }}
                  className="py-2 px-3 rounded-lg bg-slate-800 hover:bg-slate-700 text-amber-300 text-xs font-semibold border border-slate-700"
                >
                  Sinyali Kes (60sn Geri Say)
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setVirtualBeaconPresent(false)
                    enterStandbyParked('didExitRegion (Test)')
                  }}
                  className="py-2 px-3 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 text-amber-300 text-xs font-semibold border border-amber-500/30"
                >
                  Uzaklaşma → DURUM B (Kontak Kapalı / Park)
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setVirtualBeaconPresent(true)
                    onBeaconDetected({ rssi: -50 }, true)
                  }}
                  className="py-2 px-3 rounded-lg bg-sky-500/15 hover:bg-sky-500/25 text-sky-300 text-xs font-semibold border border-sky-500/30"
                >
                  Yaklaşma → DURUM C (Otomatik Başlat)
                </button>
              </div>
            )}
          </div>
        )}

        {/* Transition Log */}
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
        Wake Lock: {wakeLockActive ? 'Aktif' : 'Kapalı'} | {getPlatformLabel()} | Hız:{' '}
        {Number(speed || 0).toFixed(0)} km/s
      </div>
    </div>
  )
}

export default DriverApp
