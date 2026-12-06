export const BEACON_STATES = {
  IDLE: 'IDLE',
  ACTIVE_DRIVING: 'ACTIVE_DRIVING',
  STANDBY_PARKED: 'STANDBY_PARKED',
  AUTO_RESUME: 'AUTO_RESUME',
}

export const BEACON_LOST_TIMEOUT_MS = 45_000 // 45s signal loss -> STANDBY_PARKED (fixed park lock, zero GPS)
export const AUTO_RESUME_DISPLAY_MS = 4_000 // Brief AUTO_RESUME banner before ACTIVE_DRIVING
export const SHIFT_STORAGE_KEY = 'filo_ibeacon_247_session_v2'

export const STATE_METADATA = {
  [BEACON_STATES.IDLE]: {
    code: 'IDLE · EŞLEŞME YOK',
    title: 'Araç Eşleşmesi Bekleniyor',
    subtitle: 'Aracın QR kodunu okutun veya listeden seçip 7/24 iBeacon takibini başlatın',
    ignitionLabel: 'Kapalı',
    badgeCls: 'bg-slate-800 text-slate-300 border-slate-700',
    ringCls: 'border-slate-800',
    dotCls: 'bg-slate-500',
  },
  [BEACON_STATES.ACTIVE_DRIVING]: {
    code: 'DURUM A · ACTIVE_DRIVING',
    title: 'Araç İçinde / Hareketli (7/24)',
    subtitle: 'Araç iBeacon sinyali algılanıyor · GPS canlı gönderiliyor',
    ignitionLabel: 'Açık',
    badgeCls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    ringCls: 'border-emerald-500/70 shadow-[0_0_25px_rgba(16,185,129,0.2)]',
    dotCls: 'bg-emerald-400 animate-pulse',
  },
  [BEACON_STATES.STANDBY_PARKED]: {
    code: 'DURUM B · STANDBY_PARKED',
    title: 'Araçtan Uzaklaşıldı / Sabit Park',
    subtitle: 'iBeacon 45sn kesildi · Park noktası kilitlendi, GPS gönderimi DURDURULDU',
    ignitionLabel: 'Kapalı / Park',
    badgeCls: 'bg-amber-500/20 text-amber-300 border-amber-500/50',
    ringCls: 'border-amber-500/70 shadow-[0_0_25px_rgba(245,158,11,0.2)]',
    dotCls: 'bg-amber-400',
  },
  [BEACON_STATES.AUTO_RESUME]: {
    code: 'DURUM C · AUTO_RESUME',
    title: 'Araca Yaklaşıldı (didEnterRegion)',
    subtitle: 'iBeacon tekrar yakalandı · GPS otomatik başlatılıyor',
    ignitionLabel: 'Açık (Otomatik Devam)',
    badgeCls: 'bg-sky-500/20 text-sky-300 border-sky-500/50',
    ringCls: 'border-sky-400 shadow-[0_0_30px_rgba(56,189,248,0.3)]',
    dotCls: 'bg-sky-400 animate-ping',
  },
}

/**
 * GPS transmission is strictly allowed ONLY when inside vehicle beacon range
 * (ACTIVE_DRIVING or AUTO_RESUME). Zero GPS is transmitted in STANDBY_PARKED or IDLE.
 * There are NO time-of-day or midnight restrictions — operates 24/7 for long-haul and local routes.
 */
export const shouldTransmitLocation = (state) => {
  return state === BEACON_STATES.ACTIVE_DRIVING || state === BEACON_STATES.AUTO_RESUME
}

/**
 * Evaluates whether iBeacon absence has crossed the 45-second threshold to enter STANDBY_PARKED.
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
 * Handles iBeacon didEnterRegion / signal detection.
 * If parked in STANDBY_PARKED, immediately triggers AUTO_RESUME with zero user interaction.
 */
export const transitionOnBeaconDetected = (state) => {
  if (state === BEACON_STATES.STANDBY_PARKED) {
    return { nextState: BEACON_STATES.AUTO_RESUME, resumed: true }
  }
  if (state === BEACON_STATES.IDLE) {
    return { nextState: BEACON_STATES.ACTIVE_DRIVING, resumed: false }
  }
  return { nextState: state, resumed: false }
}

/**
 * Detects if a newly scanned QR code targets a DIFFERENT vehicle than the active stored session.
 * When switched is true, the previous vehicle session must be automatically closed before binding the new vehicle.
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
