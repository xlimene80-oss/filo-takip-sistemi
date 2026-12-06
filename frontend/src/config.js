const rawApiUrl = import.meta.env.VITE_API_URL || 'http://localhost:8000'

export const API_URL = rawApiUrl.replace(/\/+$/, '')

export const WS_URL = API_URL.startsWith('https://')
  ? API_URL.replace(/^https:\/\//, 'wss://')
  : API_URL.replace(/^http:\/\//, 'ws://')

export const DEVICE_API_KEY =
  import.meta.env.VITE_DEVICE_API_KEY || 'filo-device-key-2026'

export const ANDROID_APK_URL =
  import.meta.env.VITE_ANDROID_APK_URL || '/downloads/filo-takip.apk'

export const IOS_TESTFLIGHT_URL =
  (import.meta.env.VITE_IOS_TESTFLIGHT_URL || '').trim()
