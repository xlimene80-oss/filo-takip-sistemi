import React, { useState, useMemo } from 'react'
import { API_URL } from '../config'
import { authFetch } from '../auth'

const escapeCsv = (val) => {
  const str = val == null ? '' : String(val)
  if (/[",;\n\r]/.test(str)) return `"${str.replace(/"/g, '""')}"`
  return str
}

const renderPolicyBadge = (label, status, daysLeft, dateStr) => {
  if (status === 'expired') {
    return (
      <div className="space-y-0.5">
        <span className="inline-flex px-2.5 py-0.5 text-[11px] font-bold rounded-full bg-rose-500/20 text-rose-300 border border-rose-500/50">
          {label} Süresi Doldu ({Math.abs(daysLeft || 0)}g geçti)
        </span>
        {dateStr && <div className="text-[10px] text-slate-500 font-mono">{dateStr}</div>}
      </div>
    )
  }
  if (status === 'critical') {
    return (
      <div className="space-y-0.5">
        <span className="inline-flex px-2.5 py-0.5 text-[11px] font-bold rounded-full bg-rose-500/20 text-rose-300 border border-rose-500/50 animate-pulse">
          Kritik: {daysLeft} gün kaldı!
        </span>
        {dateStr && <div className="text-[10px] text-slate-500 font-mono">{dateStr}</div>}
      </div>
    )
  }
  if (status === 'expiring') {
    return (
      <div className="space-y-0.5">
        <span className="inline-flex px-2.5 py-0.5 text-[11px] font-bold rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/50">
          Yaklaşıyor: {daysLeft} gün
        </span>
        {dateStr && <div className="text-[10px] text-slate-500 font-mono">{dateStr}</div>}
      </div>
    )
  }
  if (dateStr) {
    return (
      <div className="space-y-0.5">
        <span className="inline-flex px-2 py-0.5 text-[10px] font-bold rounded-full bg-emerald-500/15 text-emerald-400 border border-emerald-500/30">
          Güncel ({daysLeft}g)
        </span>
        <div className="text-[10px] text-slate-400 font-mono">{dateStr}</div>
      </div>
    )
  }
  return <span className="text-xs text-slate-500 italic">Girilmedi</span>
}

const MaintenanceManager = ({ vehicles = [], userRole = 'viewer', onRefresh }) => {
  const canManage = userRole === 'admin' || userRole === 'fleet_manager'
  const safeVehicles = Array.isArray(vehicles) ? vehicles : []
  const [search, setSearch] = useState('')
  const [filterMode, setFilterMode] = useState('all') // 'all' | 'critical' | 'expiring' | 'maintenance'
  const [editing, setEditing] = useState(null)
  const [form, setForm] = useState({
    total_odometer_km: 0,
    next_maintenance_km: 15000,
    fuel_consumption_per_100km: 8.5,
    insurance_expiry_date: '',
    inspection_expiry_date: '',
  })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const kpis = useMemo(() => {
    let critical = 0
    let expiring = 0
    let healthy = 0
    let totalKm = 0
    safeVehicles.forEach((v) => {
      totalKm += Number(v.total_odometer_km || 0)
      const statuses = [v.insurance_status, v.inspection_status, v.maintenance_status]
      if (statuses.some((s) => s === 'expired' || s === 'critical')) {
        critical += 1
      } else if (statuses.some((s) => s === 'expiring')) {
        expiring += 1
      } else {
        healthy += 1
      }
    })
    return { critical, expiring, healthy, totalKm }
  }, [safeVehicles])

  const filtered = safeVehicles.filter((v) => {
    const q = search.trim().toLowerCase()
    const matchesSearch =
      !q ||
      (v.plate || '').toLowerCase().includes(q) ||
      (v.brand || '').toLowerCase().includes(q) ||
      (v.model || '').toLowerCase().includes(q) ||
      (v.driver || '').toLowerCase().includes(q)
    if (!matchesSearch) return false

    const statuses = [v.insurance_status, v.inspection_status, v.maintenance_status]
    if (filterMode === 'critical') {
      return statuses.some((s) => s === 'expired' || s === 'critical')
    }
    if (filterMode === 'expiring') {
      return statuses.some((s) => s === 'expiring')
    }
    if (filterMode === 'maintenance') {
      return ['expired', 'critical', 'expiring'].includes(v.maintenance_status)
    }
    return true
  })

  const openEdit = (v) => {
    setEditing(v)
    setForm({
      total_odometer_km: v.total_odometer_km != null ? v.total_odometer_km : 0,
      next_maintenance_km: v.next_maintenance_km != null ? v.next_maintenance_km : '',
      fuel_consumption_per_100km: v.fuel_consumption_per_100km != null ? v.fuel_consumption_per_100km : 8.5,
      insurance_expiry_date: v.insurance_expiry_date || v.insurance_date || '',
      inspection_expiry_date: v.inspection_expiry_date || v.inspection_date || '',
    })
    setError('')
  }

  const handleSave = async (e) => {
    e.preventDefault()
    if (!editing) return
    setSaving(true)
    setError('')
    try {
      const res = await authFetch(`${API_URL}/api/vehicles/${editing.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          total_odometer_km: Number(form.total_odometer_km || 0),
          next_maintenance_km:
            form.next_maintenance_km === '' ? null : Number(form.next_maintenance_km),
          fuel_consumption_per_100km: Number(form.fuel_consumption_per_100km || 8.5),
          insurance_expiry_date: form.insurance_expiry_date || null,
          inspection_expiry_date: form.inspection_expiry_date || null,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(data.detail || 'Bakım / poliçe bilgileri güncellenemedi.')
        return
      }
      setEditing(null)
      await onRefresh?.()
    } catch {
      setError('Sunucuya bağlanılamadı.')
    } finally {
      setSaving(false)
    }
  }

  const handleExportCsv = () => {
    const headers = [
      'Plaka',
      'Marka / Model',
      'Sürücü',
      'Toplam KM (Odometer)',
      'Sonraki Bakım KM',
      'Kalan Bakım KM',
      'Yakıt (L/100km)',
      'Sigorta Bitiş',
      'Sigorta Kalan Gün',
      'Muayene Bitiş',
      'Muayene Kalan Gün',
    ]
    const rows = filtered.map((v) => [
      v.plate,
      `${v.brand || ''} ${v.model || ''}`.trim(),
      v.driver || '-',
      Number(v.total_odometer_km || 0).toFixed(1),
      v.next_maintenance_km != null ? Number(v.next_maintenance_km).toFixed(0) : '-',
      v.maintenance_remaining_km != null ? Number(v.maintenance_remaining_km).toFixed(0) : '-',
      Number(v.fuel_consumption_per_100km || 8.5).toFixed(1),
      v.insurance_expiry_date || '-',
      v.insurance_days_left != null ? v.insurance_days_left : '-',
      v.inspection_expiry_date || '-',
      v.inspection_days_left != null ? v.inspection_days_left : '-',
    ])
    const lines = [
      headers.map(escapeCsv).join(';'),
      ...rows.map((r) => r.map(escapeCsv).join(';')),
    ]
    const blob = new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `bakim-police-takibi-${new Date().toISOString().slice(0, 10)}.csv`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }

  return (
    <div className="p-4 sm:p-6 h-full overflow-y-auto space-y-5">
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white">Bakım, Sigorta &amp; Muayene Takibi</h2>
          <p className="text-xs text-slate-400 mt-0.5">
            30 günden az kalan poliçe/muayeneler sarı, 7 günden az veya süresi dolanlar kırmızı
            rozetle otomatik vurgulanır.
          </p>
        </div>
        <button
          type="button"
          onClick={handleExportCsv}
          className="px-4 py-2.5 rounded-xl bg-sky-600 hover:bg-sky-500 text-white text-xs font-bold shadow self-start md:self-auto"
        >
          Excel (CSV) İndir
        </button>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="bg-slate-950 border border-rose-500/30 rounded-2xl p-4">
          <div className="text-[11px] uppercase font-bold text-rose-400">
            Kritik (&lt;7g / Aşıldı)
          </div>
          <div className="text-2xl font-black text-rose-400 font-mono mt-1">{kpis.critical}</div>
        </div>
        <div className="bg-slate-950 border border-amber-500/30 rounded-2xl p-4">
          <div className="text-[11px] uppercase font-bold text-amber-300">
            Yaklaşan (&lt;30g / Bakım)
          </div>
          <div className="text-2xl font-black text-amber-400 font-mono mt-1">{kpis.expiring}</div>
        </div>
        <div className="bg-slate-950 border border-emerald-500/30 rounded-2xl p-4">
          <div className="text-[11px] uppercase font-bold text-emerald-400">Sorunsuz Araç</div>
          <div className="text-2xl font-black text-emerald-400 font-mono mt-1">{kpis.healthy}</div>
        </div>
        <div className="bg-slate-950 border border-slate-800 rounded-2xl p-4">
          <div className="text-[11px] uppercase font-bold text-slate-400">Filo Toplam KM</div>
          <div className="text-2xl font-black text-white font-mono mt-1">
            {Number(kpis.totalKm || 0).toLocaleString('tr-TR', { maximumFractionDigits: 0 })} km
          </div>
        </div>
      </div>

      {/* Filter & Search Bar */}
      <div className="flex flex-col sm:flex-row gap-3">
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Plaka, marka veya sürücü ara..."
          className="flex-1 bg-slate-950 border border-slate-800 rounded-xl px-4 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
        />
        <div className="flex flex-wrap gap-1.5 bg-slate-950 border border-slate-800 p-1 rounded-xl text-xs">
          {[
            { id: 'all', label: 'Tümü' },
            { id: 'critical', label: 'Kritik (<7g)' },
            { id: 'expiring', label: 'Yaklaşan (<30g)' },
            { id: 'maintenance', label: 'Bakım KM' },
          ].map((f) => (
            <button
              key={f.id}
              type="button"
              onClick={() => setFilterMode(f.id)}
              className={`px-3 py-1.5 rounded-lg font-bold transition-colors ${
                filterMode === f.id
                  ? 'bg-emerald-600 text-white'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      {/* Table */}
      <div className="bg-slate-950 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs sm:text-sm">
            <thead className="bg-slate-900/90 text-[11px] uppercase tracking-wider text-slate-400 border-b border-slate-800">
              <tr>
                <th className="px-4 py-3.5">Araç / Sürücü</th>
                <th className="px-4 py-3.5">Toplam KM &amp; Yakıt</th>
                <th className="px-4 py-3.5">Bakım Kalan KM</th>
                <th className="px-4 py-3.5">Sigorta / Kasko</th>
                <th className="px-4 py-3.5">Muayene</th>
                {canManage && <th className="px-4 py-3.5 text-right">İşlem</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={canManage ? 6 : 5} className="px-4 py-10 text-center text-slate-500">
                    Bu filtreye uyan araç bulunamadı.
                  </td>
                </tr>
              ) : (
                filtered.map((v) => (
                  <tr key={v.id} className="hover:bg-slate-900/60">
                    <td className="px-4 py-3.5 whitespace-nowrap">
                      <div className="font-mono font-bold text-white">{v.plate}</div>
                      <div className="text-xs text-slate-400">
                        {v.brand} {v.model} {v.driver ? `· ${v.driver}` : ''}
                      </div>
                    </td>
                    <td className="px-4 py-3.5 font-mono">
                      <div className="text-white font-bold">
                        {Number(v.total_odometer_km || 0).toLocaleString('tr-TR', {
                          maximumFractionDigits: 1,
                        })}{' '}
                        km
                      </div>
                      <div className="text-[11px] text-slate-400">
                        {Number(v.fuel_consumption_per_100km || 8.5).toFixed(1)} L / 100 km
                      </div>
                    </td>
                    <td className="px-4 py-3.5">
                      {v.maintenance_remaining_km != null ? (
                        <div className="space-y-1">
                          <span
                            className={`inline-flex px-2.5 py-0.5 text-[11px] font-bold rounded-full border font-mono ${
                              v.maintenance_status === 'expired'
                                ? 'bg-rose-500/20 text-rose-300 border-rose-500/50'
                                : v.maintenance_status === 'critical'
                                  ? 'bg-rose-500/20 text-rose-300 border-rose-500/50 animate-pulse'
                                  : v.maintenance_status === 'expiring'
                                    ? 'bg-amber-500/20 text-amber-300 border-amber-500/50'
                                    : 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
                            }`}
                          >
                            {v.maintenance_remaining_km < 0
                              ? `Aşıldı (${Math.abs(Number(v.maintenance_remaining_km)).toFixed(0)} km)`
                              : `${Number(v.maintenance_remaining_km).toFixed(0)} km kaldı`}
                          </span>
                          <div className="text-[10px] text-slate-500 font-mono">
                            Hedef: {Number(v.next_maintenance_km || 0).toLocaleString('tr-TR')} km
                          </div>
                        </div>
                      ) : (
                        <span className="text-xs text-slate-500 italic">Tanımlanmadı</span>
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      {renderPolicyBadge(
                        'Sigorta',
                        v.insurance_status,
                        v.insurance_days_left,
                        v.insurance_expiry_date
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      {renderPolicyBadge(
                        'Muayene',
                        v.inspection_status,
                        v.inspection_days_left,
                        v.inspection_expiry_date
                      )}
                    </td>
                    {canManage && (
                      <td className="px-4 py-3.5 text-right whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() => openEdit(v)}
                          className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-xs font-semibold"
                        >
                          Güncelle
                        </button>
                      </td>
                    )}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Inline Maintenance & Policy Edit Modal */}
      {editing && (
        <div className="fixed inset-0 bg-black/75 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="w-full max-w-md bg-slate-950 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-800 bg-slate-900/90 flex items-center justify-between">
              <div>
                <h3 className="font-bold text-white">Bakım &amp; Poliçe Güncelle</h3>
                <div className="text-xs font-mono text-emerald-400">{editing.plate}</div>
              </div>
              <button
                type="button"
                onClick={() => setEditing(null)}
                className="text-slate-400 hover:text-white text-xl leading-none"
              >
                ×
              </button>
            </div>

            <form onSubmit={handleSave} className="p-5 space-y-4">
              {error && (
                <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
                  {error}
                </div>
              )}

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">
                    Toplam KM (Odometer)
                  </label>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    value={form.total_odometer_km}
                    onChange={(e) => setForm({ ...form, total_odometer_km: e.target.value })}
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white font-mono"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">
                    Sonraki Bakım KM
                  </label>
                  <input
                    type="number"
                    step="1"
                    min="0"
                    value={form.next_maintenance_km}
                    onChange={(e) => setForm({ ...form, next_maintenance_km: e.target.value })}
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white font-mono"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-400 mb-1">
                  Ortalama Yakıt Tüketimi (Litre / 100 km)
                </label>
                <input
                  type="number"
                  step="0.1"
                  min="1"
                  max="100"
                  value={form.fuel_consumption_per_100km}
                  onChange={(e) => setForm({ ...form, fuel_consumption_per_100km: e.target.value })}
                  className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white font-mono"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">
                    Sigorta Bitiş Tarihi
                  </label>
                  <input
                    type="date"
                    value={form.insurance_expiry_date}
                    onChange={(e) => setForm({ ...form, insurance_expiry_date: e.target.value })}
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">
                    Muayene Bitiş Tarihi
                  </label>
                  <input
                    type="date"
                    value={form.inspection_expiry_date}
                    onChange={(e) => setForm({ ...form, inspection_expiry_date: e.target.value })}
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white"
                  />
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setEditing(null)}
                  className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm font-medium"
                >
                  İptal
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-sm font-bold"
                >
                  {saving ? 'Kaydediliyor...' : 'Kaydet'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}

export default MaintenanceManager
