import React, { useState } from 'react'

const TYPE_META = {
  GEOFENCE_ENTER: {
    label: 'BÖLGE GİRİŞ',
    badge: 'bg-emerald-500/20 text-emerald-400 border-emerald-500/40',
  },
  GEOFENCE_EXIT: {
    label: 'BÖLGE ÇIKIŞ',
    badge: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  },
  MOCK_GPS: {
    label: 'SAHTE GPS',
    badge: 'bg-rose-500/20 text-rose-400 border-rose-500/40',
  },
  SIGNAL_LOST: {
    label: 'SİNYAL KAYBI',
    badge: 'bg-red-500/20 text-red-400 border-red-500/40',
  },
  SPEED_VIOLATION: {
    label: 'HIZ İHLALİ',
    badge: 'bg-rose-600/25 text-rose-300 border-rose-500/50',
  },
}

const formatTime = (isoStr) => {
  if (!isoStr) return '--:--'
  const d = new Date(isoStr.endsWith('Z') ? isoStr : `${isoStr}Z`)
  if (Number.isNaN(d.getTime())) return isoStr
  return d.toLocaleString('tr-TR', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

const ActivityLog = ({ alerts = [], onMarkRead }) => {
  const [tab, setTab] = useState('all')
  const [collapsed, setCollapsed] = useState(false)

  const safeAlerts = Array.isArray(alerts) ? alerts : []
  const filtered = safeAlerts.filter((item) => {
    if (tab === 'geofence') {
      return item.alert_type === 'GEOFENCE_ENTER' || item.alert_type === 'GEOFENCE_EXIT'
    }
    if (tab === 'critical') {
      return item.severity === 'CRITICAL'
    }
    return true
  })

  return (
    <div className="border-t border-slate-800 bg-slate-950/95">
      <div className="px-4 py-2 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80">
        <div className="flex items-center gap-2">
          <span className="w-2 h-2 rounded-full bg-emerald-400"></span>
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200">
            Son Hareketler ve Giriş/Çıkış Kayıtları
          </h3>
          <span className="text-[11px] px-2 py-0.5 rounded bg-slate-800 text-slate-400 font-mono">
            {filtered.length}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex bg-slate-900 border border-slate-800 rounded-lg p-0.5 text-[11px]">
            {[
              { id: 'all', label: 'Tümü' },
              { id: 'geofence', label: 'Giriş / Çıkış' },
              { id: 'critical', label: 'Kritik' },
            ].map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                className={`px-2.5 py-1 rounded-md font-medium transition-colors ${
                  tab === item.id
                    ? 'bg-emerald-600 text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {item.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setCollapsed((prev) => !prev)}
            className="text-xs text-slate-400 hover:text-slate-200 px-2 py-1 rounded bg-slate-900 border border-slate-800"
          >
            {collapsed ? 'Genişlet ▲' : 'Gizle ▼'}
          </button>
        </div>
      </div>

      {!collapsed && (
        <div className="max-h-40 overflow-y-auto divide-y divide-slate-800/60">
          {filtered.length === 0 ? (
            <div className="px-4 py-5 text-center text-xs text-slate-500">
              Bu filtrede henüz giriş/çıkış veya alarm kaydı bulunmuyor.
            </div>
          ) : (
            filtered.slice(0, 25).map((item) => {
              const meta = TYPE_META[item.alert_type] || {
                label: item.alert_type || 'KAYIT',
                badge: 'bg-slate-700 text-slate-200 border-slate-600',
              }
              return (
                <div
                  key={item.id}
                  className={`px-4 py-2 flex items-center justify-between gap-3 text-xs ${
                    item.is_read ? 'opacity-70' : 'bg-slate-900/40'
                  }`}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="font-mono text-[11px] text-slate-400 shrink-0">
                      {formatTime(item.created_at)}
                    </span>
                    <span className="font-mono font-bold text-white bg-slate-800 px-2 py-0.5 rounded shrink-0">
                      {item.plate || '-'}
                    </span>
                    <span
                      className={`text-[10px] font-bold px-2 py-0.5 rounded border shrink-0 ${meta.badge}`}
                    >
                      {meta.label}
                    </span>
                    <span className="text-slate-300 truncate">{item.message}</span>
                  </div>
                  {!item.is_read && onMarkRead && (
                    <button
                      type="button"
                      onClick={() => onMarkRead(item.id)}
                      className="text-[11px] text-emerald-400 hover:text-emerald-300 shrink-0 font-medium"
                    >
                      Okundu
                    </button>
                  )}
                </div>
              )
            })
          )}
        </div>
      )}
    </div>
  )
}

export default ActivityLog
