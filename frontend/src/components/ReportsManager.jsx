import React, { useState, useEffect, useCallback } from 'react'
import { API_URL } from '../config'
import { authFetch } from '../auth'

const formatDateTimeLocal = (date) => {
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

const formatDisplayTime = (isoStr) => {
  if (!isoStr) return '-'
  const d = new Date(isoStr.endsWith('Z') ? isoStr : `${isoStr}Z`)
  if (Number.isNaN(d.getTime())) return isoStr
  return d.toLocaleString('tr-TR', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

const ALERT_TYPE_TR = {
  GEOFENCE_ENTER: 'Bölge Giriş',
  GEOFENCE_EXIT: 'Bölge Çıkış',
  MOCK_GPS: 'Sahte GPS',
  SIGNAL_LOST: 'Sinyal Kaybı',
  SPEED_VIOLATION: 'Hız İhlali',
}

const escapeCsvCell = (val) => {
  const str = val == null ? '' : String(val)
  if (/[",;\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`
  }
  return str
}

const escapeHtml = (val) => {
  return String(val == null ? '' : val)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

const triggerDownload = (blob, filename) => {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

const ReportsManager = ({ vehicles = [] }) => {
  const safeVehicles = Array.isArray(vehicles) ? vehicles : []
  const now = new Date()
  const weekAgo = new Date(now.getTime() - 7 * 24 * 60 * 60 * 1000)

  const [reportType, setReportType] = useState('alerts') // 'route' | 'alerts'
  const [vehicleId, setVehicleId] = useState('')
  const [alertType, setAlertType] = useState('')
  const [startDate, setStartDate] = useState(formatDateTimeLocal(weekAgo))
  const [endDate, setEndDate] = useState(formatDateTimeLocal(now))
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [reportData, setReportData] = useState({ summary: {}, rows: [] })

  const loadReport = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const params = new URLSearchParams()
      if (vehicleId) params.set('vehicle_id', vehicleId)
      if (reportType === 'alerts' && alertType) params.set('alert_type', alertType)
      if (startDate) {
        const s = new Date(startDate)
        if (!Number.isNaN(s.getTime())) params.set('start_date', s.toISOString())
      }
      if (endDate) {
        const e = new Date(endDate)
        if (!Number.isNaN(e.getTime())) params.set('end_date', e.toISOString())
      }

      const endpoint =
        reportType === 'route' ? '/api/reports/route' : '/api/reports/alerts'
      const res = await authFetch(`${API_URL}${endpoint}?${params.toString()}`)
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(data.detail || 'Rapor verisi alınamadı.')
        setReportData({ summary: {}, rows: [] })
        return
      }
      setReportData({
        summary: data.summary || {},
        rows: Array.isArray(data.rows) ? data.rows : [],
      })
    } catch {
      setError('Sunucuya bağlanılamadı.')
    } finally {
      setLoading(false)
    }
  }, [reportType, vehicleId, alertType, startDate, endDate])

  useEffect(() => {
    loadReport()
  }, [reportType])

  const getExportColumnsAndRows = () => {
    if (reportType === 'route') {
      const headers = [
        'Tarih / Saat',
        'Plaka',
        'Sürücü',
        'Enlem',
        'Boylam',
        'Hız (km/s)',
        'Hız Limiti (km/s)',
        'İhlal Durumu',
      ]
      const rows = reportData.rows.map((r) => [
        formatDisplayTime(r.recorded_at),
        r.plate || '-',
        r.driver || '-',
        r.latitude != null ? Number(r.latitude).toFixed(6) : '-',
        r.longitude != null ? Number(r.longitude).toFixed(6) : '-',
        Number(r.speed || 0).toFixed(1),
        Number(r.speed_limit || 110).toFixed(0),
        r.is_violation ? 'HIZ İHLALİ' : 'Normal',
      ])
      return { headers, rows, filePrefix: 'gecmis-rota-hiz-raporu' }
    }

    const headers = [
      'Tarih / Saat',
      'Plaka',
      'Olay Türü',
      'Önem Derecesi',
      'Açıklama',
      'Okunma Durumu',
    ]
    const rows = reportData.rows.map((r) => [
      formatDisplayTime(r.created_at),
      r.plate || '-',
      ALERT_TYPE_TR[r.alert_type] || r.alert_type || '-',
      r.severity || '-',
      r.message || '-',
      r.is_read ? 'Okundu' : 'Okunmadı',
    ])
    return { headers, rows, filePrefix: 'bolge-ve-ihlal-raporu' }
  }

  const handleExportCsv = () => {
    const { headers, rows, filePrefix } = getExportColumnsAndRows()
    const lines = [
      headers.map(escapeCsvCell).join(';'),
      ...rows.map((row) => row.map(escapeCsvCell).join(';')),
    ]
    // UTF-8 BOM ensures Turkish characters render cleanly in Microsoft Excel
    const blob = new Blob(['\uFEFF' + lines.join('\r\n')], {
      type: 'text/csv;charset=utf-8;',
    })
    const stamp = new Date().toISOString().slice(0, 10)
    triggerDownload(blob, `${filePrefix}-${stamp}.csv`)
  }

  const handleExportExcel = () => {
    const { headers, rows, filePrefix } = getExportColumnsAndRows()
    const html = `
      <html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:x="urn:schemas-microsoft-com:office:excel">
        <head>
          <meta charset="UTF-8" />
          <style>
            table { border-collapse: collapse; font-family: Arial, sans-serif; font-size: 12px; }
            th { background-color: #0f172a; color: #ffffff; font-weight: bold; padding: 8px; border: 1px solid #334155; }
            td { padding: 6px 8px; border: 1px solid #cbd5e1; }
          </style>
        </head>
        <body>
          <table>
            <thead>
              <tr>${headers.map((h) => `<th>${escapeHtml(h)}</th>`).join('')}</tr>
            </thead>
            <tbody>
              ${rows
                .map(
                  (row) =>
                    `<tr>${row.map((cell) => `<td>${escapeHtml(cell)}</td>`).join('')}</tr>`
                )
                .join('')}
            </tbody>
          </table>
        </body>
      </html>
    `
    const blob = new Blob(['\uFEFF' + html], {
      type: 'application/vnd.ms-excel;charset=utf-8;',
    })
    const stamp = new Date().toISOString().slice(0, 10)
    triggerDownload(blob, `${filePrefix}-${stamp}.xls`)
  }

  const rows = reportData.rows || []
  const summary = reportData.summary || {}

  return (
    <div className="p-4 sm:p-6 h-full overflow-y-auto space-y-5">
      {/* Header & Export Buttons */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-white">Raporlar & Dışa Aktarma</h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Araç ve tarih aralığına göre geçmiş rota, hız ihlali ve bölge giriş/çıkış raporlarını
            önizleyip tek tıkla CSV veya Excel formatında indirin.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={rows.length === 0}
            onClick={handleExportCsv}
            className="px-4 py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 disabled:opacity-40 border border-slate-700 text-slate-100 text-xs sm:text-sm font-bold transition-colors"
          >
            CSV İndir (.csv)
          </button>
          <button
            type="button"
            disabled={rows.length === 0}
            onClick={handleExportExcel}
            className="px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white text-xs sm:text-sm font-bold shadow-lg shadow-emerald-950/50 transition-colors"
          >
            Excel İndir (.xls)
          </button>
        </div>
      </div>

      {/* Report Type Tabs */}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => setReportType('route')}
          className={`px-4 py-2 rounded-xl text-xs sm:text-sm font-bold border transition-colors ${
            reportType === 'route'
              ? 'bg-emerald-600 text-white border-emerald-500 shadow'
              : 'bg-slate-950 text-slate-400 border-slate-800 hover:text-white'
          }`}
        >
          Geçmiş Rota & Hız Raporu
        </button>
        <button
          type="button"
          onClick={() => setReportType('alerts')}
          className={`px-4 py-2 rounded-xl text-xs sm:text-sm font-bold border transition-colors ${
            reportType === 'alerts'
              ? 'bg-emerald-600 text-white border-emerald-500 shadow'
              : 'bg-slate-950 text-slate-400 border-slate-800 hover:text-white'
          }`}
        >
          Bölge Giriş/Çıkış ve İhlal Raporu
        </button>
      </div>

      {/* Filter Form */}
      <div className="bg-slate-950 border border-slate-800 rounded-2xl p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
        <div>
          <label className="block text-[11px] font-semibold text-slate-400 mb-1">Araç Seçimi</label>
          <select
            value={vehicleId}
            onChange={(e) => setVehicleId(e.target.value)}
            className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
          >
            <option value="">Tüm Araçlar</option>
            {safeVehicles.map((v) => (
              <option key={v.id} value={v.id}>
                {v.plate} - {v.brand} {v.model}
              </option>
            ))}
          </select>
        </div>

        {reportType === 'alerts' && (
          <div>
            <label className="block text-[11px] font-semibold text-slate-400 mb-1">Olay Türü</label>
            <select
              value={alertType}
              onChange={(e) => setAlertType(e.target.value)}
              className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
            >
              <option value="">Tüm Olaylar</option>
              <option value="GEOFENCE_ENTER">Bölge Giriş</option>
              <option value="GEOFENCE_EXIT">Bölge Çıkış</option>
              <option value="SPEED_VIOLATION">Hız İhlali</option>
              <option value="MOCK_GPS">Sahte GPS</option>
              <option value="SIGNAL_LOST">Sinyal Kaybı</option>
            </select>
          </div>
        )}

        <div>
          <label className="block text-[11px] font-semibold text-slate-400 mb-1">
            Başlangıç Tarih / Saat
          </label>
          <input
            type="datetime-local"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
          />
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-slate-400 mb-1">
            Bitiş Tarih / Saat
          </label>
          <input
            type="datetime-local"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
            className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-emerald-500"
          />
        </div>

        <button
          type="button"
          onClick={loadReport}
          disabled={loading}
          className="w-full py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-bold transition-colors"
        >
          {loading ? 'Yükleniyor...' : 'Raporu Oluştur'}
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Summary KPI Cards */}
      {reportType === 'route' ? (
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase text-slate-500 font-bold">Kayıt Sayısı</div>
            <div className="text-xl font-black text-white font-mono">
              {summary.total_points ?? 0}
            </div>
          </div>
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase text-slate-500 font-bold">Toplam Mesafe</div>
            <div className="text-xl font-black text-emerald-400 font-mono">
              {Number(summary.total_distance_km || 0).toFixed(2)} km
            </div>
          </div>
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase text-slate-500 font-bold">Ortalama Hız</div>
            <div className="text-xl font-black text-sky-400 font-mono">
              {Number(summary.avg_speed || 0).toFixed(1)} km/s
            </div>
          </div>
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase text-slate-500 font-bold">Maksimum Hız</div>
            <div className="text-xl font-black text-amber-400 font-mono">
              {Number(summary.max_speed || 0).toFixed(1)} km/s
            </div>
          </div>
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase text-slate-500 font-bold">Hız İhlali</div>
            <div className="text-xl font-black text-rose-400 font-mono">
              {summary.speed_violation_count ?? 0}
            </div>
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase text-slate-500 font-bold">Toplam Kayıt</div>
            <div className="text-xl font-black text-white font-mono">
              {summary.total_alerts ?? 0}
            </div>
          </div>
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase text-slate-500 font-bold">Kritik Alarmlar</div>
            <div className="text-xl font-black text-rose-400 font-mono">
              {summary.critical_count ?? 0}
            </div>
          </div>
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase text-slate-500 font-bold">Bölge Giriş / Çıkış</div>
            <div className="text-xl font-black text-emerald-400 font-mono">
              {summary.geofence_count ?? 0}
            </div>
          </div>
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
            <div className="text-[10px] uppercase text-slate-500 font-bold">Hız İhlali</div>
            <div className="text-xl font-black text-amber-400 font-mono">
              {summary.speed_violation_count ?? 0}
            </div>
          </div>
        </div>
      )}

      {/* Preview Table */}
      <div className="bg-slate-950 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          {reportType === 'route' ? (
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="bg-slate-900/90 text-[11px] uppercase tracking-wider text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="px-4 py-3">Tarih / Saat</th>
                  <th className="px-4 py-3">Plaka</th>
                  <th className="px-4 py-3">Sürücü</th>
                  <th className="px-4 py-3">Koordinat</th>
                  <th className="px-4 py-3">Hız / Limit</th>
                  <th className="px-4 py-3">Durum</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan="6" className="px-4 py-10 text-center text-slate-500">
                      Seçilen filtrelerde geçmiş rota kaydı bulunamadı.
                    </td>
                  </tr>
                ) : (
                  rows.slice(0, 500).map((r) => (
                    <tr key={r.id} className="hover:bg-slate-900/60">
                      <td className="px-4 py-2.5 font-mono text-xs text-slate-300 whitespace-nowrap">
                        {formatDisplayTime(r.recorded_at)}
                      </td>
                      <td className="px-4 py-2.5 font-mono font-bold text-white whitespace-nowrap">
                        {r.plate}
                      </td>
                      <td className="px-4 py-2.5 text-slate-300">{r.driver}</td>
                      <td className="px-4 py-2.5 font-mono text-xs text-slate-400">
                        {r.latitude != null ? Number(r.latitude).toFixed(5) : '-'},{' '}
                        {r.longitude != null ? Number(r.longitude).toFixed(5) : '-'}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-xs">
                        <span className={r.is_violation ? 'text-rose-400 font-bold' : 'text-slate-200'}>
                          {Number(r.speed || 0).toFixed(1)}
                        </span>{' '}
                        <span className="text-slate-500">
                          / {Number(r.speed_limit || 110).toFixed(0)} km/s
                        </span>
                      </td>
                      <td className="px-4 py-2.5">
                        {r.is_violation ? (
                          <span className="px-2 py-0.5 text-[10px] font-bold rounded bg-rose-500/20 text-rose-400 border border-rose-500/40">
                            HIZ İHLALİ
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 text-[10px] font-bold rounded bg-emerald-500/15 text-emerald-400 border border-emerald-500/30">
                            NORMAL
                          </span>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          ) : (
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="bg-slate-900/90 text-[11px] uppercase tracking-wider text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="px-4 py-3">Tarih / Saat</th>
                  <th className="px-4 py-3">Plaka</th>
                  <th className="px-4 py-3">Olay Türü</th>
                  <th className="px-4 py-3">Önem</th>
                  <th className="px-4 py-3">Açıklama</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan="5" className="px-4 py-10 text-center text-slate-500">
                      Seçilen filtrelerde bölge giriş/çıkış veya ihlal kaydı bulunamadı.
                    </td>
                  </tr>
                ) : (
                  rows.slice(0, 500).map((r) => (
                    <tr key={r.id} className="hover:bg-slate-900/60">
                      <td className="px-4 py-2.5 font-mono text-xs text-slate-300 whitespace-nowrap">
                        {formatDisplayTime(r.created_at)}
                      </td>
                      <td className="px-4 py-2.5 font-mono font-bold text-white whitespace-nowrap">
                        {r.plate || '-'}
                      </td>
                      <td className="px-4 py-2.5 text-xs font-semibold text-slate-200 whitespace-nowrap">
                        {ALERT_TYPE_TR[r.alert_type] || r.alert_type}
                      </td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`px-2 py-0.5 text-[10px] font-bold rounded border ${
                            r.severity === 'CRITICAL'
                              ? 'bg-rose-500/20 text-rose-400 border-rose-500/40'
                              : r.severity === 'WARNING'
                                ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                                : 'bg-sky-500/20 text-sky-300 border-sky-500/40'
                          }`}
                        >
                          {r.severity}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 text-slate-300">{r.message}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          )}
        </div>
        {rows.length > 500 && (
          <div className="px-4 py-2 bg-slate-900 border-t border-slate-800 text-[11px] text-slate-400">
            Önizlemede ilk 500 kayıt gösteriliyor; CSV/Excel indirdiğinizde tüm {rows.length} kayıt dışa aktarılır.
          </div>
        )}
      </div>
    </div>
  )
}

export default ReportsManager
