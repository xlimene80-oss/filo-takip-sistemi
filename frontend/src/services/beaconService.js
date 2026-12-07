import { Capacitor, registerPlugin } from '@capacitor/core'
import { BleClient, ScanMode } from '@capacitor-community/bluetooth-le'

const BackgroundGeolocation = registerPlugin('BackgroundGeolocation')
const DriverSystem = registerPlugin('DriverSystem')

export const DEFAULT_IBEACON_UUID = 'E2C56DB5-DFFB-48D2-B060-D0F5A71096E0'

export const isNativeCapacitor = () => {
  try {
    return Capacitor.isNativePlatform()
  } catch {
    return false
  }
}

export const getNativePlatform = () => {
  try {
    return Capacitor.getPlatform() // 'ios' | 'android' | 'web'
  } catch {
    return 'web'
  }
}

export const isWebBluetoothSupported = () => {
  return typeof navigator !== 'undefined' && Boolean(navigator.bluetooth)
}

export const getPlatformLabel = () => {
  const plat = getNativePlatform()
  if (plat === 'ios') return 'Capacitor iOS (CoreLocation iBeacon)'
  if (plat === 'android') return 'Capacitor Android (Foreground GPS + BLE)'
  if (isWebBluetoothSupported()) return 'PWA (Web Bluetooth + Wake Lock)'
  return 'HTML5 Web'
}

// --- Native Android Permissions & Battery Optimization Bridge ---

export const checkAndroidSystemStatus = async () => {
  if (getNativePlatform() !== 'android') {
    return null
  }
  try {
    return await DriverSystem.checkSystemStatus()
  } catch {
    return null
  }
}

export const requestAndroidPermissions = async () => {
  if (getNativePlatform() !== 'android') return false
  try {
    await DriverSystem.requestRequiredPermissions()
    return true
  } catch {
    return false
  }
}

export const openAndroidAppSettings = async () => {
  if (getNativePlatform() !== 'android') return
  try {
    await DriverSystem.openAppSettings()
  } catch {
    try {
      await BackgroundGeolocation.openSettings()
    } catch {
      // Ignore
    }
  }
}

export const openAndroidBatterySettings = async () => {
  if (getNativePlatform() !== 'android') return
  try {
    await DriverSystem.openBatteryOptimizationSettings()
  } catch {
    await openAndroidAppSettings()
  }
}

export const openAndroidLocationSettings = async () => {
  if (getNativePlatform() !== 'android') return
  try {
    await DriverSystem.openLocationSettings()
  } catch {
    await openAndroidAppSettings()
  }
}

export const openAndroidBluetoothSettings = async () => {
  if (getNativePlatform() !== 'android') return
  try {
    await DriverSystem.openBluetoothSettings()
  } catch {
    await openAndroidAppSettings()
  }
}

// --- iBeacon Manufacturer Data Parser & Multi-Criteria Matcher ---

const toByteArray = (value) => {
  if (!value) return null
  if (value instanceof Uint8Array) return value
  if (ArrayBuffer.isView(value)) {
    return new Uint8Array(value.buffer, value.byteOffset, value.byteLength)
  }
  if (value instanceof ArrayBuffer) {
    return new Uint8Array(value)
  }
  if (typeof value === 'string') {
    const cleaned = value.replace(/[^0-9a-fA-F]/g, '')
    if (cleaned.length < 2 || cleaned.length % 2 !== 0) return null
    const bytes = new Uint8Array(cleaned.length / 2)
    for (let i = 0; i < cleaned.length; i += 2) {
      bytes[i / 2] = parseInt(cleaned.slice(i, i + 2), 16)
    }
    return bytes
  }
  if (Array.isArray(value)) {
    return Uint8Array.from(value)
  }
  return null
}

const bytesToUuid = (bytes, offset = 0) => {
  const hex = []
  for (let i = offset; i < offset + 16; i += 1) {
    hex.push(bytes[i].toString(16).padStart(2, '0').toUpperCase())
  }
  return [
    hex.slice(0, 4).join(''),
    hex.slice(4, 6).join(''),
    hex.slice(6, 8).join(''),
    hex.slice(8, 10).join(''),
    hex.slice(10, 16).join(''),
  ].join('-')
}

export const normalizeUuid = (val) =>
  String(val || '')
    .trim()
    .toUpperCase()
    .replace(/[^0-9A-F]/g, '')

export const normalizeMac = (val) =>
  String(val || '')
    .trim()
    .toUpperCase()
    .replace(/[^0-9A-F]/g, '')

/**
 * Parses standard Apple iBeacon advertisement payload (Company ID 0x004C / 76):
 * [0x02, 0x15, <16-byte UUID>, <2-byte Major BE>, <2-byte Minor BE>, <1-byte TX Power>]
 */
export const parseIBeaconAdvertisement = (scanResult) => {
  const mfg = scanResult?.manufacturerData
  if (!mfg || typeof mfg !== 'object') return null

  const candidateKeys = ['76', '004c', '004C', '0x004c', '0x004C']
  let rawPayload = null
  for (const k of candidateKeys) {
    if (mfg[k] != null) {
      rawPayload = mfg[k]
      break
    }
  }
  if (!rawPayload) {
    // Some BLE beacons broadcast iBeacon frame under another manufacturer key
    for (const val of Object.values(mfg)) {
      const b = toByteArray(val)
      if (b && b.length >= 23 && b[0] === 0x02 && b[1] === 0x15) {
        rawPayload = b
        break
      }
    }
  }

  const bytes = toByteArray(rawPayload)
  if (!bytes || bytes.length < 23) return null

  let startIdx = 0
  if (bytes[0] === 0x4c && bytes[1] === 0x00 && bytes.length >= 25 && bytes[2] === 0x02 && bytes[3] === 0x15) {
    startIdx = 2
  } else if (bytes[0] !== 0x02 || bytes[1] !== 0x15) {
    return null
  }

  const uuid = bytesToUuid(bytes, startIdx + 2)
  const major = (bytes[startIdx + 18] << 8) | bytes[startIdx + 19]
  const minor = (bytes[startIdx + 20] << 8) | bytes[startIdx + 21]
  const rawTx = bytes[startIdx + 22]
  const txPower = rawTx > 127 ? rawTx - 256 : rawTx

  return { uuid, major, minor, txPower }
}

/**
 * Matches a BLE scan advertisement against a vehicle's paired beacon configuration:
 * 1) Exact MAC / Device ID match
 * 2) Standard iBeacon UUID (+ optional Major & Minor) match
 * 3) Device Name match fallback (when neither MAC nor explicit Major/Minor filter is set)
 */
export const matchesBeaconTarget = (scanResult, target) => {
  if (!target) return { matched: false, parsed: null }

  const rssi = typeof scanResult?.rssi === 'number' ? scanResult.rssi : null
  const minRssi = typeof target.minRssi === 'number' ? target.minRssi : -95
  if (rssi != null && rssi < minRssi) {
    return { matched: false, parsed: null }
  }

  const parsed = parseIBeaconAdvertisement(scanResult)
  const foundId = scanResult?.device?.deviceId || ''
  const foundName = scanResult?.device?.name || scanResult?.localName || ''

  // 1. Exact MAC / Device ID match
  const targetMac = normalizeMac(target.mac || target.id)
  const foundMac = normalizeMac(foundId)
  if (targetMac && foundMac && targetMac.length >= 12 && targetMac === foundMac) {
    return { matched: true, parsed }
  }
  if (target.id && foundId && String(target.id).toUpperCase() === String(foundId).toUpperCase()) {
    return { matched: true, parsed }
  }

  // 2. iBeacon UUID + Major + Minor match
  const targetUuid = normalizeUuid(target.uuid)
  if (parsed && targetUuid && normalizeUuid(parsed.uuid) === targetUuid) {
    const hasMajor = target.major !== undefined && target.major !== null && target.major !== ''
    const hasMinor = target.minor !== undefined && target.minor !== null && target.minor !== ''
    const majorOk = !hasMajor || Number(parsed.major) === Number(target.major)
    const minorOk = !hasMinor || Number(parsed.minor) === Number(target.minor)
    if (majorOk && minorOk) {
      return { matched: true, parsed }
    }
  }

  // 3. Name match fallback (only when target has a real device name & no strict major/minor/mac constraint)
  const hasStrictFilter =
    Boolean(targetMac && targetMac.length >= 12) ||
    (target.major !== undefined && target.major !== null && target.major !== '') ||
    (target.minor !== undefined && target.minor !== null && target.minor !== '')

  if (!hasStrictFilter && target.name && foundName) {
    if (foundName.toLowerCase().includes(String(target.name).trim().toLowerCase())) {
      return { matched: true, parsed }
    }
  }

  return { matched: false, parsed }
}

/**
 * Sends a 24/7 iBeacon tracking ping or park-lock event to POST /api/tracking/ping.
 */
export const sendTrackingPing = async ({ apiUrl, apiKey, payload }) => {
  const res = await fetch(`${apiUrl}/api/tracking/ping`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-API-Key': apiKey,
    },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    throw new Error(`Tracking ping failed (${res.status})`)
  }
  return res.json().catch(() => ({ status: 'ok' }))
}

/**
 * Pairs a vehicle's BLE / iBeacon on iOS, Android, or PWA Web Bluetooth.
 */
export const pairVehicleBeacon = async (preferredNamePrefix = '') => {
  if (isNativeCapacitor()) {
    await BleClient.initialize({ androidNeverForLocation: false })
    const options = preferredNamePrefix ? { namePrefix: preferredNamePrefix } : {}
    const device = await BleClient.requestDevice(options)
    return {
      id: device.deviceId,
      mac: device.deviceId,
      uuid: DEFAULT_IBEACON_UUID,
      major: null,
      minor: null,
      name: device.name || `iBeacon (${device.deviceId.slice(-5)})`,
      platform: getNativePlatform(),
      rawDevice: device,
    }
  }

  if (isWebBluetoothSupported()) {
    const requestOptions = preferredNamePrefix
      ? { filters: [{ namePrefix: preferredNamePrefix }] }
      : { acceptAllDevices: true }

    const device = await navigator.bluetooth.requestDevice(requestOptions)
    return {
      id: device.id,
      mac: device.id,
      uuid: DEFAULT_IBEACON_UUID,
      major: null,
      minor: null,
      name: device.name || `BLE-${device.id.slice(0, 6)}`,
      platform: 'web-bluetooth',
      rawDevice: device,
    }
  }

  throw new Error(
    'Bu tarayıcı Web Bluetooth desteklemiyor (Android APK veya Chrome PWA önerilir).'
  )
}

/**
 * Cross-platform 24/7 iBeacon Region & BLE Advertisement Monitor:
 * - Native Android/iOS: Low-power continuous BLE scan via @capacitor-community/bluetooth-le
 *   matching MAC address, iBeacon UUID/Major/Minor, or beacon name.
 * - Also hooks native CoreLocation / iBeacon plugin when available on iOS.
 * - PWA Web: Uses Web Bluetooth watchAdvertisements + GATT presence fallback.
 */
export const startIBeaconRegionMonitor = async ({
  beacon,
  onDidEnterRegion,
  onDidExitRegion,
  onBeaconSignal,
  onError,
}) => {
  if (!beacon) {
    return async () => {}
  }

  const cleanups = []

  // 1. Native CoreLocation / iBeacon Plugin Region Monitoring (optional iOS delegate)
  const nativeIBeacon =
    (typeof window !== 'undefined' &&
      (window.Capacitor?.Plugins?.IBeacon || window.cordova?.plugins?.locationManager)) ||
    null

  if (isNativeCapacitor() && nativeIBeacon) {
    try {
      const regionIdentifier = `filotakip-vehicle-${beacon.id || beacon.name || 'default'}`
      const uuid = beacon.uuid || DEFAULT_IBEACON_UUID

      if (typeof nativeIBeacon.addListener === 'function') {
        const enterSub = await nativeIBeacon.addListener('didEnterRegion', (event) => {
          onDidEnterRegion?.({
            regionId: event?.identifier || regionIdentifier,
            uuid: event?.uuid || uuid,
            major: event?.major ?? beacon.major ?? null,
            minor: event?.minor ?? beacon.minor ?? null,
            rssi: event?.rssi ?? -55,
          })
        })
        const exitSub = await nativeIBeacon.addListener('didExitRegion', (event) => {
          onDidExitRegion?.({
            regionId: event?.identifier || regionIdentifier,
            uuid: event?.uuid || uuid,
          })
        })
        if (typeof nativeIBeacon.startMonitoringForRegion === 'function') {
          await nativeIBeacon.startMonitoringForRegion({
            identifier: regionIdentifier,
            uuid,
            major: beacon.major ?? undefined,
            minor: beacon.minor ?? undefined,
          })
        }
        cleanups.push(async () => {
          try {
            await enterSub?.remove?.()
            await exitSub?.remove?.()
            await nativeIBeacon.stopMonitoringForRegion?.({ identifier: regionIdentifier, uuid })
          } catch {
            // Ignore cleanup errors
          }
        })
      }
    } catch (err) {
      onError?.(err?.message || 'Native iBeacon bölge izleme başlatılamadı.')
    }
  }

  // 2. Native Capacitor BLE low-power background scan (Android & iOS)
  if (isNativeCapacitor()) {
    try {
      await BleClient.initialize({ androidNeverForLocation: false })
      const btEnabled = await BleClient.isEnabled().catch(() => true)
      if (!btEnabled) {
        onError?.('Bluetooth kapalı. Araç iBeacon algılaması için Bluetooth’u açın.')
      } else {
        await BleClient.requestLEScan(
          {
            allowDuplicates: true,
            scanMode: ScanMode.SCAN_MODE_LOW_POWER,
          },
          (result) => {
            const { matched, parsed } = matchesBeaconTarget(result, beacon)
            if (matched) {
              onBeaconSignal?.({
                deviceId: result?.device?.deviceId || beacon.id,
                name: result?.device?.name || result?.localName || beacon.name,
                uuid: parsed?.uuid || beacon.uuid || DEFAULT_IBEACON_UUID,
                major: parsed?.major ?? beacon.major ?? null,
                minor: parsed?.minor ?? beacon.minor ?? null,
                rssi: result?.rssi ?? -60,
              })
            }
          }
        )

        cleanups.push(async () => {
          try {
            await BleClient.stopLEScan()
          } catch {
            // Ignore
          }
        })
      }
    } catch (err) {
      onError?.(err?.message || 'Native BLE taraması başlatılamadı. Yakındaki Cihazlar iznini kontrol edin.')
    }
  } else if (isWebBluetoothSupported() && beacon.rawDevice) {
    // 3. Browser / PWA Web Bluetooth path
    const rawDevice = beacon.rawDevice
    const handleAdvertisement = (event) => {
      onBeaconSignal?.({
        deviceId: rawDevice.id,
        name: event?.device?.name || rawDevice.name || beacon.name,
        rssi: event?.rssi ?? -65,
      })
    }

    if (typeof rawDevice.watchAdvertisements === 'function') {
      try {
        rawDevice.addEventListener('advertisementreceived', handleAdvertisement)
        await rawDevice.watchAdvertisements()
        cleanups.push(() => {
          rawDevice.removeEventListener('advertisementreceived', handleAdvertisement)
        })
      } catch {
        // Fallback to GATT polling below
      }
    }

    let stopped = false
    const pollInterval = setInterval(async () => {
      if (stopped || !rawDevice.gatt) return
      try {
        if (rawDevice.gatt.connected) {
          onBeaconSignal?.({ deviceId: rawDevice.id, name: beacon.name, rssi: -62 })
        } else {
          await rawDevice.gatt.connect()
          if (!stopped && rawDevice.gatt.connected) {
            onBeaconSignal?.({ deviceId: rawDevice.id, name: beacon.name, rssi: -62 })
          }
        }
      } catch {
        // Out of range -> 60s timeout handles STANDBY_PARKED
      }
    }, 6000)

    cleanups.push(() => {
      stopped = true
      clearInterval(pollInterval)
      try {
        if (rawDevice.gatt?.connected) rawDevice.gatt.disconnect()
      } catch {
        // Ignore
      }
    })
  }

  return async () => {
    for (const fn of cleanups) {
      await fn?.()
    }
  }
}

/**
 * Starts GPS location watcher ONLY while driving (ACTIVE_DRIVING / AUTO_RESUME).
 * Uses Android Foreground Service (persistent notification) via @capacitor-community/background-geolocation
 * with native mock location detection (`location.simulated` <- `Location.isFromMockProvider()`).
 * Completely stopped when entering STANDBY_PARKED to preserve battery.
 */
export const startGpsWatcher = async ({ plate = '', onLocation, onError }) => {
  if (isNativeCapacitor()) {
    try {
      const watcherId = await BackgroundGeolocation.addWatcher(
        {
          backgroundTitle: plate ? `Filo Takip · ${plate}` : 'Filo Takip (7/24 Aktif)',
          backgroundMessage: 'BLE Beacon doğrulandı · Arka plan GPS aktif (Kontak Açık).',
          requestPermissions: true,
          stale: false,
          distanceFilter: 10,
        },
        (location, error) => {
          if (error) {
            if (error.code === 'NOT_AUTHORIZED') {
              onError?.('Konum izni eksik. "Her Zaman İzin Ver" seçeneğini etkinleştirin.')
            } else {
              onError?.(error.message || 'Arka plan GPS hatası')
            }
            return
          }
          if (!location) return
          const fixIso =
            typeof location.time === 'number' && location.time > 0
              ? new Date(location.time).toISOString()
              : new Date().toISOString()
          onLocation?.({
            latitude: location.latitude,
            longitude: location.longitude,
            speed: Math.max(0, Number(location.speed || 0) * 3.6),
            heading: Number(location.bearing || 0),
            accuracy: Number(location.accuracy || 5.0),
            isMock: Boolean(location.simulated),
            timestamp: fixIso,
          })
        }
      )

      return async () => {
        try {
          await BackgroundGeolocation.removeWatcher({ id: watcherId })
        } catch {
          // Ignore
        }
      }
    } catch (err) {
      onError?.(err?.message || 'Native Foreground GPS başlatılamadı, Web GPS deneniyor.')
    }
  }

  if (typeof navigator !== 'undefined' && 'geolocation' in navigator) {
    const watchId = navigator.geolocation.watchPosition(
      (position) => {
        const { latitude, longitude, speed, heading, accuracy, isMock, isFromMockProvider } =
          position.coords
        onLocation?.({
          latitude,
          longitude,
          speed: Math.max(0, Number(speed || 0) * 3.6),
          heading: Number(heading || 0),
          accuracy: Number(accuracy || 5.0),
          isMock: Boolean(isMock || isFromMockProvider),
          timestamp: position.timestamp
            ? new Date(position.timestamp).toISOString()
            : new Date().toISOString(),
        })
      },
      (err) => {
        onError?.(err?.message || 'GPS konum alınamadı.')
      },
      {
        enableHighAccuracy: true,
        maximumAge: 0,
        timeout: 12000,
      }
    )

    return async () => {
      navigator.geolocation.clearWatch(watchId)
    }
  }

  return async () => {}
}
