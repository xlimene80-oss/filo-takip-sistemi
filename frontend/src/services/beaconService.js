import { Capacitor, registerPlugin } from '@capacitor/core'
import { BleClient, ScanMode } from '@capacitor-community/bluetooth-le'

const BackgroundGeolocation = registerPlugin('BackgroundGeolocation')

/**
 * Dual-platform BLE Beacon & Background GPS Service.
 * - Capacitor Native (Android/iOS): uses @capacitor-community/bluetooth-le + @capacitor-community/background-geolocation
 * - Browser / PWA: uses Web Bluetooth API + Screen Wake Lock + HTML5 Geolocation
 */
export const isNativeCapacitor = () => {
  try {
    return Capacitor.isNativePlatform()
  } catch {
    return false
  }
}

export const isWebBluetoothSupported = () => {
  return typeof navigator !== 'undefined' && Boolean(navigator.bluetooth)
}

/**
 * Pair a vehicle's BLE Beacon on Native (Capacitor BLE) or Browser (Web Bluetooth).
 */
export const pairVehicleBeacon = async (preferredNamePrefix = '') => {
  if (isNativeCapacitor()) {
    await BleClient.initialize({ androidNeverForLocation: false })
    const options = preferredNamePrefix ? { namePrefix: preferredNamePrefix } : {}
    const device = await BleClient.requestDevice(options)
    return {
      id: device.deviceId,
      name: device.name || `Beacon (${device.deviceId.slice(-5)})`,
      platform: 'capacitor',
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
      name: device.name || `BLE-${device.id.slice(0, 6)}`,
      platform: 'web-bluetooth',
      rawDevice: device,
    }
  }

  throw new Error('Bu tarayıcı Web Bluetooth desteklemiyor (Chrome/Android veya Mobil Uygulama önerilir).')
}

/**
 * Starts continuous background BLE Beacon listening (works in ACTIVE_DRIVING and STANDBY_PARKED).
 * Invokes `onBeaconSignal({ rssi, deviceId, name })` whenever the paired beacon is seen.
 * Returns a cleanup stop() function.
 */
export const startBeaconScanner = async ({ beacon, onBeaconSignal, onError }) => {
  if (!beacon) {
    return async () => {}
  }

  // 1. Native Capacitor BLE background-capable low-power scan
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

      return async () => {
        try {
          await BleClient.stopLEScan()
        } catch {
          // Ignore stop errors
        }
      }
    } catch (err) {
      onError?.(err?.message || 'Native BLE taraması başlatılamadı.')
      return async () => {}
    }
  }

  // 2. Web Bluetooth PWA path (watchAdvertisements + GATT connectivity fallback)
  const rawDevice = beacon.rawDevice
  if (isWebBluetoothSupported() && rawDevice) {
    const cleanups = []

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

    // Periodic GATT presence check (every 6s) for browsers without watchAdvertisements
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
        // Out of range -> timer will transition to STANDBY_PARKED after 45s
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

    return async () => {
      cleanups.forEach((fn) => fn())
    }
  }

  return async () => {}
}

/**
 * Starts GPS location watcher ONLY while driving (ACTIVE_DRIVING / AUTO_RESUME).
 * Completely stopped in STANDBY_PARKED.
 */
export const startGpsWatcher = async ({ onLocation, onError }) => {
  // 1. Native Capacitor Background Geolocation (Android Foreground Service)
  if (isNativeCapacitor()) {
    try {
      const watcherId = await BackgroundGeolocation.addWatcher(
        {
          backgroundTitle: 'Filo Takip Aktif',
          backgroundMessage: 'Araç içi BLE Beacon doğrulandı · Canlı GPS gönderiliyor.',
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

  // 2. Browser / PWA HTML5 Geolocation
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
