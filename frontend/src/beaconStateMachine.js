export const BEACON_STATES = {
  IDLE: 'IDLE',
  ACTIVE_DRIVING: 'ACTIVE_DRIVING',
  STANDBY_PARKED: 'STANDBY_PARKED',
  AUTO_RESUME: 'AUTO_RESUME',
}

export const BEACON_LOST_TIMEOUT_MS = 60_000 // 60s signal loss -> STANDBY_PARKED (fixed park lock, zero GPS)
export const AUTO_RESUME_DISPLAY_MS = 4_000 // Brief AUTO_RESUME banner before ACTIVE_DRIVING
export const SHIFT_STORAGE_KEY = 'filo_ibeacon_247_session_v2'
export const BEACON_PROFILE_STORAGE_KEY = 'filo_ibeacon_profile_v1'

export const STATE_METADATA = {
  [BEACON_STATES.IDLE]: {
    code: 'IDLE · BEKLEMEDE',
    title: 'Araç BLE Beacon Bekleniyor',
    subtitle: 'Araca bindiğinizde BLE Beacon otomatik algılanır veya manuel başlatabilirsiniz',
    ignitionLabel: 'Kapalı',
    badgeCls: 'bg-slate-800 text-slate-300 border-slate-700',
    ringCls: 'border-slate-800',
    dotCls: 'bg-slate-500',
  },
  [BEACON_STATES.ACTIVE_DRIVING]: {
    code: 'DURUM A · ACTIVE_DRIVING',
    title: 'Araç İçinde / Hareketli (7/24)',
    subtitle: 'BLE Beacon bağlı · Yüksek hassasiyetli arka plan GPS aktif',
    ignitionLabel: 'Açık',
    badgeCls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    ringCls: 'border-emerald-500/70 shadow-[0_0_25px_rgba(16,185,129,0.2)]',
    dotCls: 'bg-emerald-400 animate-pulse',
  },
  [BEACON_STATES.STANDBY_PARKED]: {
    code: 'DURUM B · STANDBY_PARKED',
    title: 'Araçtan Uzaklaşıldı / Kontak Kapalı',
    subtitle: 'BLE Beacon 60sn kesildi · Park noktası bildirildi, GPS pil koruması için durduruldu',
    ignitionLabel: 'Kapalı / Park',
    badgeCls: 'bg-amber-500/20 text-amber-300 border-amber-500/50',
    ringCls: 'border-amber-500/70 shadow-[0_0_25px_rgba(245,158,11,0.2)]',
    dotCls: 'bg-amber-400',
  },
  [BEACON_STATES.AUTO_RESUME]: {
    code: 'DURUM C · AUTO_RESUME',
    title: 'Araç BLE Beacon Algılandı',
    subtitle: 'Araç yakınında · Vardiya ve GPS takibi otomatik başlatılıyor',
    ignitionLabel: 'Açık (Otomatik)',
    badgeCls: 'bg-sky-500/20 text-sky-300 border-sky-500/50',
    ringCls: 'border-sky-400 shadow-[0_0_30px_rgba(56,189,248,0.3)]',
    dotCls: 'bg-sky-400 animate-ping',
  },
}

/**
 * GPS transmission is strictly allowed ONLY when inside vehicle beacon range
 * (ACTIVE_DRIVING or AUTO_RESUME). Zero GPS is transmitted in STANDBY_PARKED or IDLE.
 * Operates 24/7 with no time-of-day cutoff.
 */
export const shouldTransmitLocation = (state) => {
  return state === BEACON_STATES.ACTIVE_DRIVING || state === BEACON_STATES.AUTO_RESUME
}

/**
 * Evaluates whether BLE Beacon absence has crossed the 60-second threshold to enter STANDBY_PARKED.
 */
export const evaluateBeaconTimeout = (state, lastBeaconSeenAt, nowMs = Date.now()) => {
  if (state !== BEACON_STATES.ACTIVE_DRIVING && state !== BEACON_STATES.AUTO_RESUME) {
    return { nextState: state, remainingSeconds: 0, timedOut: false }
  }
  const elapsed = Math.max(0, nowMs - Number(lastBeaconSeenAt || nowMs))
  const remainingMs = Math.max(0, BEACON_LOST_TIMEOUT_MS - elapsed)
  if (elapsed >= BEACON_LOST_TIMEOUT_MS) {
    return {
      nextState: BEACON_STATES.STANDBY_PARKED,
      remainingSeconds: 0,
      timedOut: true,
    }
  }
  return {
    nextState: state,
    remainingSeconds: Math.ceil(remainingMs / 1000),
    timedOut: false,
  }
}

/**
 * Handles BLE Beacon signal detection (hands-free auto-start & auto-resume).
 * Both IDLE and STANDBY_PARKED immediately transition into AUTO_RESUME -> ACTIVE_DRIVING
 * without requiring the driver to touch the screen.
 */
export const transitionOnBeaconDetected = (state) => {
  if (state === BEACON_STATES.STANDBY_PARKED || state === BEACON_STATES.IDLE) {
    return { nextState: BEACON_STATES.AUTO_RESUME, resumed: true }
  }
  return { nextState: state, resumed: false }
}

/**
 * Detects if a newly scanned QR code targets a DIFFERENT vehicle than the active stored session.
 */
export const resolveQrVehicleHandoff = (savedSession, qrPlate, qrVehicleId, vehiclesList = []) => {
  const list = Array.isArray(vehiclesList) ? vehiclesList : []
  let targetVehicle = null

  if (qrVehicleId != null && qrVehicleId !== '') {
    targetVehicle = list.find((v) => Number(v?.id) === Number(qrVehicleId)) || null
  }
  if (!targetVehicle && qrPlate) {
    const normalized = String(qrPlate).trim().toUpperCase()
    targetVehicle =
      list.find((v) => String(v?.plate || '').trim().toUpperCase() === normalized) || null
  }

  if (!targetVehicle) {
    return { switched: false, previousSession: null, nextVehicle: null }
  }

  const hasActivePrevious =
    savedSession &&
    savedSession.state &&
    savedSession.state !== BEACON_STATES.IDLE &&
    savedSession.vehicleId != null

  if (hasActivePrevious && Number(savedSession.vehicleId) !== Number(targetVehicle.id)) {
    return {
      switched: true,
      previousSession: savedSession,
      nextVehicle: targetVehicle,
    }
  }

  return {
    switched: false,
    previousSession: null,
    nextVehicle: targetVehicle,
  }
}

export const saveShiftSession = (session) => {
  try {
    if (session) {
      localStorage.setItem(SHIFT_STORAGE_KEY, JSON.stringify(session))
    } else {
      localStorage.removeItem(SHIFT_STORAGE_KEY)
    }
  } catch {
    // Ignore storage errors
  }
}

export const loadShiftSession = () => {
  try {
    const raw = localStorage.getItem(SHIFT_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return null
    return parsed
  } catch {
    return null
  }
}

export const clearShiftSession = () => saveShiftSession(null)

export const saveBeaconProfile = (profile) => {
  try {
    if (profile) {
      localStorage.setItem(BEACON_PROFILE_STORAGE_KEY, JSON.stringify(profile))
    } else {
      localStorage.removeItem(BEACON_PROFILE_STORAGE_KEY)
    }
  } catch {
    // Ignore storage errors
  }
}

export const loadBeaconProfile = () => {
  try {
    const raw = localStorage.getItem(BEACON_PROFILE_STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return null
    return parsed
  } catch {
    return null
  }
}
