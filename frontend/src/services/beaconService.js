import { Capacitor, registerPlugin } from '@capacitor/core'
import { BleClient, ScanMode } from '@capacitor-community/bluetooth-le'

const BackgroundGeolocation = registerPlugin('BackgroundGeolocation')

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
  if (plat === 'android') return 'Capacitor Android (BLE Foreground)'
  if (isWebBluetoothSupported()) return 'PWA (Web Bluetooth + Wake Lock)'
  return 'HTML5 Web'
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
      uuid: DEFAULT_IBEACON_UUID,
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
      uuid: DEFAULT_IBEACON_UUID,
      name: device.name || `BLE-${device.id.slice(0, 6)}`,
      platform: 'web-bluetooth',
      rawDevice: device,
    }
  }

  throw new Error(
    'Bu tarayıcı Web Bluetooth desteklemiyor (Chrome/Android PWA veya iOS/Android Mobil Uygulama önerilir).'
  )
}

/**
 * Cross-platform 24/7 iBeacon Region Monitor (didEnterRegion / didExitRegion):
 * - Native iOS / Android: Hooks native CoreLocation / iBeacon region delegate (didEnterRegion / didExitRegion)
 *   when present, plus runs @capacitor-community/bluetooth-le low-power background scan.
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

  // 1. Native CoreLocation / iBeacon Plugin Region Monitoring (didEnterRegion / didExitRegion)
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
            major: beacon.major,
            minor: beacon.minor,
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

  // 2. Native Capacitor BLE low-power background scan (Android & iOS fallback/complement)
  if (isNativeCapacitor()) {
    try {
      await BleClient.initialize({ androidNeverForLocation: false })
      await BleClient.requestLEScan(
        {
          allowDuplicates: true,
          scanMode: ScanMode.SCAN_MODE_LOW_POWER,
        },
        (result) => {
          const foundId = result?.device?.deviceId
          const foundName = result?.device?.name || result?.localName || ''
          const matchesId = beacon.id && foundId && foundId === beacon.id
          const matchesName =
            beacon.name &&
            foundName &&
            foundName.toLowerCase().includes(beacon.name.toLowerCase())

          if (matchesId || matchesName) {
            onBeaconSignal?.({
              deviceId: foundId,
              name: foundName || beacon.name,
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
    } catch (err) {
      onError?.(err?.message || 'Native BLE taraması başlatılamadı.')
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
        // Out of range -> 45s timeout handles didExitRegion / STANDBY_PARKED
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
 * Completely stopped when entering STANDBY_PARKED.
 */
export const startGpsWatcher = async ({ onLocation, onError }) => {
  if (isNativeCapacitor()) {
    try {
      const watcherId = await BackgroundGeolocation.addWatcher(
        {
          backgroundTitle: 'Filo Takip (7/24 Aktif)',
          backgroundMessage: 'Araç iBeacon doğrulandı · Canlı GPS gönderiliyor.',
          requestPermissions: true,
          stale: false,
          distanceFilter: 10,
        },
        (location, error) => {
          if (error) {
            onError?.(error.message || 'Arka plan GPS hatası')
            return
          }
          if (!location) return
          onLocation?.({
            latitude: location.latitude,
            longitude: location.longitude,
            speed: (location.speed || 0) * 3.6,
            heading: location.bearing || 0,
            accuracy: location.accuracy || 5.0,
            isMock: Boolean(location.simulated),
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
      onError?.(err?.message || 'Native GPS servisi başlatılamadı, Web GPS deneniyor.')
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
          speed: (speed || 0) * 3.6,
          heading: heading || 0,
          accuracy: accuracy || 5.0,
          isMock: Boolean(isMock || isFromMockProvider),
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
