import React, { useState, useRef, useEffect } from 'react'

const ALERT_TYPE_LABELS = {
  GEOFENCE_ENTER: 'Bölge Giriş',
  GEOFENCE_EXIT: 'Bölge Çıkış',
  MOCK_GPS: 'Sahte GPS',
  SIGNAL_LOST: 'Sinyal Kaybı',
  SPEED_VIOLATION: 'Hız İhlali',
}

const SEVERITY_STYLES = {
  CRITICAL: 'bg-red-500/20 text-red-400 border-red-500/40',
  WARNING: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  INFO: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
}

const formatAlertTime = (isoStr) => {
  if (!isoStr) return '-'
  const parsed = new Date(isoStr.endsWith('Z') ? isoStr : `${isoStr}Z`)
  if (Number.isNaN(parsed.getTime())) return isoStr
  return parsed.toLocaleString('tr-TR', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

const AlertBell = ({ alerts = [], unreadCount = 0, onMarkRead, onMarkAllRead }) => {
  const [open, setOpen] = useState(false)
  const panelRef = useRef(null)

  useEffect(() => {
    const handleClickOutside = (e) => {
      if (panelRef.current && !panelRef.current.contains(e.target)) {
        setOpen(false)
      }
    }
    if (open) {
      document.addEventListener('mousedown', handleClickOutside)
    }
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [open])

  const safeAlerts = Array.isArray(alerts) ? alerts : []

  return (
    <div className="relative" ref={panelRef}>
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-label="Alarm Bildirimleri"
        className="relative p-2 rounded-xl bg-slate-800/90 hover:bg-slate-700 border border-slate-700 text-slate-200 transition-colors flex items-center justify-center"
      >
        <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth="2"
            d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9"
          />
        </svg>
        {unreadCount > 0 && (
          <span className="absolute -top-1.5 -right-1.5 min-w-[20px] h-5 px-1 rounded-full bg-rose-600 text-white text-[10px] font-extrabold flex items-center justify-center shadow-lg ring-2 ring-slate-900">
            {unreadCount > 99 ? '99+' : unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div className="absolute right-0 mt-2 w-80 sm:w-96 bg-slate-950 border border-slate-800 rounded-2xl shadow-2xl z-50 overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-800 bg-slate-900/90 flex items-center justify-between">
            <div className="flex items-center space-x-2">
              <span className="font-bold text-sm text-white">Alarm Bildirimleri</span>
              {unreadCount > 0 && (
                <span className="text-[11px] font-bold px-2 py-0.5 rounded-full bg-rose-500/20 text-rose-400 border border-rose-500/30">
                  {unreadCount} okunmamış
                </span>
              )}
            </div>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={onMarkAllRead}
                className="text-xs font-semibold text-emerald-400 hover:text-emerald-300 transition-colors"
              >
                Tümünü Okundu İşaretle
              </button>
            )}
          </div>

          <div className="max-h-96 overflow-y-auto divide-y divide-slate-800/80">
            {safeAlerts.length === 0 ? (
              <div className="p-6 text-center text-slate-500 text-sm">
                Henüz kayıtlı alarm bildirimi yok.
              </div>
            ) : (
              safeAlerts.map((alert) => {
                const severityClass =
                  SEVERITY_STYLES[alert.severity] || SEVERITY_STYLES.WARNING
                const typeLabel = ALERT_TYPE_LABELS[alert.alert_type] || alert.alert_type
                return (
                  <div
                    key={alert.id}
                    className={`p-3.5 transition-colors ${
                      alert.is_read ? 'bg-slate-950/60 opacity-75' : 'bg-slate-900/70'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 mb-1.5">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span
                          className={`text-[10px] font-bold px-2 py-0.5 rounded border ${severityClass}`}
                        >
                          {typeLabel}
                        </span>
                        <span className="text-xs font-mono font-bold text-slate-200">
                          {alert.plate || '-'}
                        </span>
                      </div>
                      <span className="text-[10px] text-slate-500 shrink-0">
                        {formatAlertTime(alert.created_at)}
                      </span>
                    </div>
                    <p className="text-xs text-slate-300 leading-relaxed mb-2">
                      {alert.message}
                    </p>
                    <div className="flex justify-end">
                      {!alert.is_read ? (
                        <button
                          type="button"
                          onClick={() => onMarkRead?.(alert.id)}
                          className="text-[11px] font-semibold px-2.5 py-1 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-400 border border-emerald-500/30 transition-colors"
                        >
                          Okundu İşaretle
                        </button>
                      ) : (
                        <span className="text-[11px] text-slate-500">Okundu</span>
                      )}
                    </div>
                  </div>
                )
              })
            )}
          </div>
        </div>
      )}
    </div>
  )
}

export default AlertBell
