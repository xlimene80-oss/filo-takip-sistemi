import React, { useState } from 'react'
import { API_URL } from '../config'
import { authFetch } from '../auth'

const STATUS_BADGES = {
  active: { label: 'Aktif', cls: 'bg-emerald-500/20 text-emerald-400 border-emerald-500/40' },
  idle: { label: 'Beklemede', cls: 'bg-amber-500/20 text-amber-300 border-amber-500/40' },
  alarm: { label: 'Alarm', cls: 'bg-red-500/20 text-red-400 border-red-500/40' },
  stopped: { label: 'Duran', cls: 'bg-slate-700 text-slate-300 border-slate-600' },
  offline: { label: 'Çevrimdışı', cls: 'bg-slate-700 text-slate-300 border-slate-600' },
}

const emptyForm = {
  plate: '',
  brand: '',
  model: '',
  year: new Date().getFullYear(),
  status: 'offline',
  speed_limit: 110,
  inspection_date: '',
  insurance_date: '',
  next_maintenance_km: '',
}

const renderDocBadge = (label, status, daysLeft, dateStr) => {
  if (status === 'expired') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 text-[10px] font-bold rounded-full bg-rose-500/20 text-rose-300 border border-rose-500/50">
        {label} Süresi Doldu
      </span>
    )
  }
  if (status === 'expiring') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 text-[10px] font-bold rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/50">
        {label} Yaklaşıyor ({daysLeft} gün)
      </span>
    )
  }
  if (dateStr) {
    return (
      <span className="text-[11px] text-slate-400 font-mono">
        {label}: {dateStr}
      </span>
    )
  }
  return null
}

const VehiclesManager = ({ vehicles = [], onRefresh }) => {
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [modalOpen, setModalOpen] = useState(false)
  const [editingVehicle, setEditingVehicle] = useState(null)
  const [form, setForm] = useState(emptyForm)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  const safeVehicles = Array.isArray(vehicles) ? vehicles : []
  const filtered = safeVehicles.filter((v) => {
    if (!v) return false
    const q = search.trim().toLowerCase()
    const matchesQuery =
      !q ||
      (v.plate || '').toLowerCase().includes(q) ||
      (v.brand || '').toLowerCase().includes(q) ||
      (v.model || '').toLowerCase().includes(q) ||
      (v.driver || '').toLowerCase().includes(q)
    const matchesStatus =
      statusFilter === 'all' ||
      (statusFilter === 'offline'
        ? v.status === 'offline' || v.status === 'stopped'
        : statusFilter === 'doc_warning'
          ? ['expired', 'expiring'].includes(v.inspection_status) ||
            ['expired', 'expiring'].includes(v.insurance_status)
          : v.status === statusFilter)
    return matchesQuery && matchesStatus
  })

  const openCreateModal = () => {
    setEditingVehicle(null)
    setForm(emptyForm)
    setError('')
    setModalOpen(true)
  }

  const openEditModal = (v) => {
    setEditingVehicle(v)
    setForm({
      plate: v.plate || '',
      brand: v.brand || '',
      model: v.model || '',
      year: v.year || new Date().getFullYear(),
      status: v.status || 'offline',
      speed_limit: v.speed_limit != null ? v.speed_limit : 110,
      inspection_date: v.inspection_date || '',
      insurance_date: v.insurance_date || '',
      next_maintenance_km: v.next_maintenance_km != null ? String(v.next_maintenance_km) : '',
    })
    setError('')
    setModalOpen(true)
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setSaving(true)
    try {
      const payload = {
        plate: form.plate.trim(),
        brand: form.brand.trim(),
        model: form.model.trim(),
        year: Number(form.year),
        status: form.status,
        speed_limit: Number(form.speed_limit || 110),
        inspection_date: form.inspection_date || null,
        insurance_date: form.insurance_date || null,
        next_maintenance_km:
          form.next_maintenance_km === '' ? null : Number(form.next_maintenance_km),
      }
      const url = editingVehicle
        ? `${API_URL}/api/vehicles/${editingVehicle.id}`
        : `${API_URL}/api/vehicles`
      const res = await authFetch(url, {
        method: editingVehicle ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        const msg = Array.isArray(data.detail)
          ? data.detail.map((d) => d.msg).join(', ')
          : data.detail || 'Araç kaydedilemedi.'
        setError(msg)
        return
      }
      setModalOpen(false)
      await onRefresh?.()
    } catch {
      setError('Sunucuya bağlanılamadı.')
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = async (vehicle) => {
    const ok = window.confirm(
      `${vehicle.plate} plakalı aracı silmek istediğinize emin misiniz? İlişkili sürücü bağlantısı ve konum geçmişi temizlenecektir.`
    )
    if (!ok) return
    try {
      const res = await authFetch(`${API_URL}/api/vehicles/${vehicle.id}`, {
        method: 'DELETE',
      })
      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        alert(data.detail || 'Araç silinemedi.')
        return
      }
      await onRefresh?.()
    } catch {
      alert('Sunucuya bağlanılamadı.')
    }
  }

  return (
    <div className="p-4 sm:p-6 h-full overflow-y-auto space-y-5">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-white">Araç & Bakım Yönetimi</h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Filodaki toplam {safeVehicles.length} aracı, hız limitlerini ve muayene/sigorta
            sürelerini yönetin.
          </p>
        </div>
        <button
          type="button"
          onClick={openCreateModal}
          className="px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-sm shadow-lg shadow-emerald-950/50 transition-colors self-start md:self-auto"
        >
          + Yeni Araç Ekle
        </button>
      </div>

      {/* Filters */}
      <div className="flex flex-col sm:flex-row gap-3">
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Plaka, marka, model veya sürücü ara..."
          className="flex-1 bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-emerald-500"
        />
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="bg-slate-950 border border-slate-800 rounded-xl px-3.5 py-2.5 text-sm text-slate-200 focus:outline-none focus:border-emerald-500"
        >
          <option value="all">Tüm Durumlar</option>
          <option value="doc_warning">Evrak / Bakım Uyarısı Olanlar</option>
          <option value="active">Aktif</option>
          <option value="idle">Beklemede</option>
          <option value="alarm">Alarm</option>
          <option value="offline">Duran / Çevrimdışı</option>
        </select>
      </div>

      {/* Table */}
      <div className="bg-slate-950 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-900/90 text-xs uppercase tracking-wider text-slate-400 border-b border-slate-800">
              <tr>
                <th className="px-4 py-3.5">Plaka</th>
                <th className="px-4 py-3.5">Marka / Model</th>
                <th className="px-4 py-3.5">Atanan Sürücü</th>
                <th className="px-4 py-3.5">Anlık Durum & Limit</th>
                <th className="px-4 py-3.5">Muayene / Sigorta / Bakım</th>
                <th className="px-4 py-3.5 text-right">İşlemler</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan="6" className="px-4 py-10 text-center text-slate-500">
                    Kriterlere uyan araç bulunamadı.
                  </td>
                </tr>
              ) : (
                filtered.map((v) => {
                  const badge = STATUS_BADGES[v.status] || {
                    label: v.status || '-',
                    cls: 'bg-slate-700 text-slate-300 border-slate-600',
                  }
                  return (
                    <tr key={v.id} className="hover:bg-slate-900/60 transition-colors">
                      <td className="px-4 py-3.5 font-mono font-bold text-white whitespace-nowrap">
                        {v.plate || '-'}
                      </td>
                      <td className="px-4 py-3.5 text-slate-200">
                        <div>
                          {v.brand || ''} {v.model || ''}
                        </div>
                        <div className="text-xs text-slate-500 font-mono">{v.year || '-'}</div>
                      </td>
                      <td className="px-4 py-3.5">
                        {v.driver ? (
                          <div>
                            <div className="text-slate-200 font-medium">{v.driver}</div>
                            {v.driver_phone && (
                              <div className="text-xs text-slate-500">{v.driver_phone}</div>
                            )}
                          </div>
                        ) : (
                          <span className="text-xs text-slate-500 italic">Atanmadı</span>
                        )}
                      </td>
                      <td className="px-4 py-3.5">
                        <div className="flex items-center gap-2">
                          <span
                            className={`inline-flex px-2.5 py-0.5 text-xs font-bold rounded-full border ${badge.cls}`}
                          >
                            {badge.label}
                          </span>
                          <span className="text-xs text-slate-300 font-mono">
                            {Number(v.speed || 0).toFixed(1)} km/s
                          </span>
                        </div>
                        <div className="text-[11px] text-slate-500 font-mono mt-1">
                          Limit: {Number(v.speed_limit || 110).toFixed(0)} km/s
                        </div>
                      </td>
                      <td className="px-4 py-3.5">
                        <div className="flex flex-col gap-1 items-start">
                          {renderDocBadge(
                            'Muayene',
                            v.inspection_status,
                            v.inspection_days_left,
                            v.inspection_date
                          )}
                          {renderDocBadge(
                            'Sigorta',
                            v.insurance_status,
                            v.insurance_days_left,
                            v.insurance_date
                          )}
                          {v.next_maintenance_km != null && (
                            <span className="text-[11px] text-slate-500 font-mono">
                              Bakım: {Number(v.next_maintenance_km).toLocaleString('tr-TR')} km
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3.5 text-right whitespace-nowrap space-x-2">
                        <button
                          type="button"
                          onClick={() => openEditModal(v)}
                          className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition-colors"
                        >
                          Düzenle
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDelete(v)}
                          className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-rose-500/15 hover:bg-rose-500/25 text-rose-400 border border-rose-500/30 transition-colors"
                        >
                          Sil
                        </button>
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Add / Edit Modal */}
      {modalOpen && (
        <div className="fixed inset-0 bg-black/70 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="w-full max-w-lg bg-slate-950 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden max-h-[92vh] flex flex-col">
            <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between bg-slate-900/90 shrink-0">
              <h3 className="font-bold text-white">
                {editingVehicle ? 'Aracı Düzenle' : 'Yeni Araç Ekle'}
              </h3>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="text-slate-400 hover:text-white text-lg leading-none"
              >
                ×
              </button>
            </div>

            <form onSubmit={handleSubmit} className="p-5 space-y-4 overflow-y-auto">
              {error && (
                <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
                  {error}
                </div>
              )}

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">Plaka *</label>
                  <input
                    type="text"
                    required
                    value={form.plate}
                    onChange={(e) => setForm({ ...form, plate: e.target.value })}
                    placeholder="27 ABC 123"
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2 text-sm text-white font-mono uppercase focus:outline-none focus:border-emerald-500"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">
                    Hız Limiti (km/s) *
                  </label>
                  <input
                    type="number"
                    required
                    min="10"
                    max="300"
                    value={form.speed_limit}
                    onChange={(e) => setForm({ ...form, speed_limit: e.target.value })}
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2 text-sm text-white font-mono focus:outline-none focus:border-emerald-500"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">Marka *</label>
                  <input
                    type="text"
                    required
                    value={form.brand}
                    onChange={(e) => setForm({ ...form, brand: e.target.value })}
                    placeholder="Ford Transit"
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2 text-sm text-white focus:outline-none focus:border-emerald-500"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">Model *</label>
                  <input
                    type="text"
                    required
                    value={form.model}
                    onChange={(e) => setForm({ ...form, model: e.target.value })}
                    placeholder="Panelvan"
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2 text-sm text-white focus:outline-none focus:border-emerald-500"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">Yıl *</label>
                  <input
                    type="number"
                    required
                    min="1950"
                    max="2100"
                    value={form.year}
                    onChange={(e) => setForm({ ...form, year: e.target.value })}
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2 text-sm text-white font-mono focus:outline-none focus:border-emerald-500"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-400 mb-1">Durum</label>
                  <select
                    value={form.status}
                    onChange={(e) => setForm({ ...form, status: e.target.value })}
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2 text-sm text-white focus:outline-none focus:border-emerald-500"
                  >
                    <option value="active">Aktif</option>
                    <option value="idle">Beklemede</option>
                    <option value="alarm">Alarm</option>
                    <option value="stopped">Duran</option>
                    <option value="offline">Çevrimdışı</option>
                  </select>
                </div>
              </div>

              {/* Maintenance & Document Dates */}
              <div className="pt-2 border-t border-slate-800">
                <div className="text-xs font-bold text-emerald-400 uppercase tracking-wider mb-3">
                  Bakım & Evrak Takibi
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-slate-400 mb-1">
                      Muayene Bitiş Tarihi
                    </label>
                    <input
                      type="date"
                      value={form.inspection_date}
                      onChange={(e) => setForm({ ...form, inspection_date: e.target.value })}
                      className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-400 mb-1">
                      Sigorta / Kasko Bitiş Tarihi
                    </label>
                    <input
                      type="date"
                      value={form.insurance_date}
                      onChange={(e) => setForm({ ...form, insurance_date: e.target.value })}
                      className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                </div>

                <div className="mt-3">
                  <label className="block text-xs font-semibold text-slate-400 mb-1">
                    Sonraki Bakım KM
                  </label>
                  <input
                    type="number"
                    min="0"
                    placeholder="Örn. 120000"
                    value={form.next_maintenance_km}
                    onChange={(e) => setForm({ ...form, next_maintenance_km: e.target.value })}
                    className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2 text-sm text-white font-mono focus:outline-none focus:border-emerald-500"
                  />
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm font-medium"
                >
                  İptal
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-sm font-bold"
                >
                  {saving ? 'Kaydediliyor...' : editingVehicle ? 'Güncelle' : 'Ekle'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}

export default VehiclesManager
