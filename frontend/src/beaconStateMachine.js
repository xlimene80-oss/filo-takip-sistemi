export const BEACON_STATES = {
  IDLE: 'IDLE',
  ACTIVE_DRIVING: 'ACTIVE_DRIVING',
  STANDBY_PARKED: 'STANDBY_PARKED',
  AUTO_RESUME: 'AUTO_RESUME',
}

export const BEACON_LOST_TIMEOUT_MS = 45_000 // 45 seconds without beacon -> STANDBY_PARKED
export const AUTO_RESUME_DISPLAY_MS = 4_000 // Show AUTO_RESUME state before settling into ACTIVE_DRIVING
export const DEFAULT_SHIFT_END_TIME = '22:00'
export const SHIFT_STORAGE_KEY = 'filo_beacon_shift_session_v1'

export const STATE_METADATA = {
  [BEACON_STATES.IDLE]: {
    code: 'IDLE',
    title: 'Vardiya Kapalı',
    subtitle: 'QR okutun veya aracınızı seçip beacon eşleştirin',
    ignitionLabel: 'Kapalı',
    badgeCls: 'bg-slate-800 text-slate-300 border-slate-700',
    ringCls: 'border-slate-800',
    dotCls: 'bg-slate-500',
  },
  [BEACON_STATES.ACTIVE_DRIVING]: {
    code: 'DURUM A · ACTIVE_DRIVING',
    title: 'Araç İçinde / Hareketli',
    subtitle: 'BLE Beacon algılanıyor · GPS canlı gönderiliyor',
    ignitionLabel: 'Açık',
    badgeCls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    ringCls: 'border-emerald-500/70 shadow-[0_0_25px_rgba(16,185,129,0.2)]',
    dotCls: 'bg-emerald-400 animate-pulse',
  },
  [BEACON_STATES.STANDBY_PARKED]: {
    code: 'DURUM B · STANDBY_PARKED',
    title: 'Fabrikada Durdu / Park Modu',
    subtitle: 'Beacon 45sn kesildi · Park konumu kilitlendi, GPS gönderimi DURDURULDU',
    ignitionLabel: 'Kapalı / Park',
    badgeCls: 'bg-amber-500/20 text-amber-300 border-amber-500/50',
    ringCls: 'border-amber-500/70 shadow-[0_0_25px_rgba(245,158,11,0.2)]',
    dotCls: 'bg-amber-400',
  },
  [BEACON_STATES.AUTO_RESUME]: {
    code: 'DURUM C · AUTO_RESUME',
    title: 'Şoför Araca Geri Bindi',
    subtitle: 'BLE Beacon tekrar yakalandı · GPS otomatik başlatılıyor',
    ignitionLabel: 'Açık (Otomatik Devam)',
    badgeCls: 'bg-sky-500/20 text-sky-300 border-sky-500/50',
    ringCls: 'border-sky-400 shadow-[0_0_30px_rgba(56,189,248,0.3)]',
    dotCls: 'bg-sky-400 animate-ping',
  },
}

/**
 * GPS transmission is strictly allowed ONLY in ACTIVE_DRIVING and AUTO_RESUME.
 * In STANDBY_PARKED (driver walking inside factory or driving personal car), ZERO GPS packets are sent.
 */
export const shouldTransmitLocation = (state) => {
  return state === BEACON_STATES.ACTIVE_DRIVING || state === BEACON_STATES.AUTO_RESUME
}

/**
 * Evaluates whether beacon absence has crossed the 45-second threshold to enter STANDBY_PARKED.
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
 * Handles a BLE Beacon advertisement/signal sighting.
 * If parked in STANDBY_PARKED, immediately triggers AUTO_RESUME without screen interaction.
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
 * Checks if current wall-clock time has reached or passed the configured shift end time (e.g. "22:00").
 */
export const shouldAutoEndShift = (shiftEndTime = DEFAULT_SHIFT_END_TIME, startedAtMs = 0, now = new Date()) => {
  if (!shiftEndTime || !/^\d{2}:\d{2}$/.test(shiftEndTime)) return false
  const [endHour, endMinute] = shiftEndTime.split(':').map(Number)
  const cutoff = new Date(now)
  cutoff.setHours(endHour, endMinute, 0, 0)

  // Only trigger auto-close if shift started BEFORE today's cutoff time
  if (startedAtMs && startedAtMs >= cutoff.getTime()) {
    return false
  }
  return now.getTime() >= cutoff.getTime()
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
