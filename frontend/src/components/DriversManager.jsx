import React, { useState } from 'react'
import { API_URL } from '../config'
import { authFetch } from '../auth'

const emptyForm = {
  full_name: '',
  phone: '',
  license_no: '',
  vehicle_id: '',
}

const DriversManager = ({ drivers = [], vehicles = [], userRole = 'viewer', onRefresh }) => {
  const canManage = userRole === 'admin' || userRole === 'fleet_manager'
  const isViewer = userRole === 'viewer'
  const [search, setSearch] = useState('')
  const [modalOpen, setModalOpen] = useState(false)
  const [editingDriver, setEditingDriver] = useState(null)
  const [form, setForm] = useState(emptyForm)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  const safeDrivers = Array.isArray(drivers) ? drivers : []
  const safeVehicles = Array.isArray(vehicles) ? vehicles : []

  const filtered = safeDrivers.filter((d) => {
    if (!d) return false
    const q = search.trim().toLowerCase()
    if (!q) return true
    return (
      (d.full_name || '').toLowerCase().includes(q) ||
      (d.phone || '').toLowerCase().includes(q) ||
      (d.license_no || '').toLowerCase().includes(q) ||
      (d.vehicle_plate || '').toLowerCase().includes(q)
    )
  })

  const openCreateModal = () => {
    if (!canManage) return
    setEditingDriver(null)
    setForm(emptyForm)
    setError('')
    setModalOpen(true)
  }

  const openEditModal = (d) => {
    if (!canManage) return
    setEditingDriver(d)
    setForm({
      full_name: d.full_name || '',
      phone: d.phone || '',
      license_no: d.license_no || '',
      vehicle_id: d.vehicle_id != null ? String(d.vehicle_id) : '',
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
        full_name: form.full_name.trim(),
        phone: form.phone.trim(),
        license_no: form.license_no.trim(),
        vehicle_id: form.vehicle_id === '' ? null : Number(form.vehicle_id),
      }
      const url = editingDriver
        ? `${API_URL}/api/drivers/${editingDriver.id}`
        : `${API_URL}/api/drivers`
      const res = await authFetch(url, {
        method: editingDriver ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        const msg = Array.isArray(data.detail)
          ? data.detail.map((d) => d.msg).join(', ')
          : data.detail || 'Sürücü kaydedilemedi.'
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

  const handleDelete = async (driver) => {
    const ok = window.confirm(
      `${driver.full_name} adlı sürücüyü silmek istediğinize emin misiniz?`
    )
    if (!ok) return
    try {
      const res = await authFetch(`${API_URL}/api/drivers/${driver.id}`, {
        method: 'DELETE',
      })
      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        alert(data.detail || 'Sürücü silinemedi.')
        return
      }
      await onRefresh?.()
    } catch {
      alert('Sunucuya bağlanılamadı.')
    }
  }

  // Sort vehicles so unassigned ones appear first in dropdown
  const sortedVehicles = [...safeVehicles].sort((a, b) => {
    const aFree = !a.driver_id || (editingDriver && a.driver_id === editingDriver.id)
    const bFree = !b.driver_id || (editingDriver && b.driver_id === editingDriver.id)
    if (aFree && !bFree) return -1
    if (!aFree && bFree) return 1
    return (a.plate || '').localeCompare(b.plate || '')
  })

  return (
    <div className="p-4 sm:p-6 h-full overflow-y-auto space-y-5">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-white">Sürücü Yönetimi</h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Toplam {safeDrivers.length} sürücü kayıtlı. Sürücü bilgilerini yönetebilir ve araç atayabilirsiniz.
          </p>
        </div>
        {canManage && (
          <button
            type="button"
            onClick={openCreateModal}
            className="px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-sm shadow-lg shadow-emerald-950/50 transition-colors self-start md:self-auto"
          >
            + Yeni Sürücü Ekle
          </button>
        )}
      </div>

      <div>
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Ad soyad, telefon, ehliyet no veya plaka ara..."
          className="w-full max-w-md bg-slate-950 border border-slate-800 rounded-xl px-4 py-2.5 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-emerald-500"
        />
      </div>

      <div className="bg-slate-950 border border-slate-800 rounded-2xl overflow-hidden shadow-xl">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-900/90 text-xs uppercase tracking-wider text-slate-400 border-b border-slate-800">
              <tr>
                <th className="px-4 py-3.5">Ad Soyad</th>
                <th className="px-4 py-3.5">Telefon</th>
                <th className="px-4 py-3.5">Ehliyet No</th>
                <th className="px-4 py-3.5">Kullandığı Araç</th>
                {canManage && <th className="px-4 py-3.5 text-right">İşlemler</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={canManage ? 5 : 4} className="px-4 py-10 text-center text-slate-500">
                    Kriterlere uyan sürücü bulunamadı.
                  </td>
                </tr>
              ) : (
                filtered.map((d) => (
                  <tr key={d.id} className="hover:bg-slate-900/60 transition-colors">
                    <td className="px-4 py-3.5 font-semibold text-white">{d.full_name}</td>
                    <td className="px-4 py-3.5 text-slate-300 font-mono text-xs">
                      {d.phone ? (
                        d.phone
                      ) : (
                        <span className="text-slate-500" title="Kişisel veri gizlendi">
                          {isViewer ? '***' : '-'}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3.5 text-slate-400 font-mono text-xs">
                      {d.license_no ? (
                        d.license_no
                      ) : (
                        <span className="text-slate-500" title="Kişisel veri gizlendi">
                          {isViewer ? '***' : '-'}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      {d.vehicle_plate ? (
                        <div className="inline-flex items-center gap-2">
                          <span className="px-2.5 py-0.5 rounded-lg bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 font-mono font-bold text-xs">
                            {d.vehicle_plate}
                          </span>
                          {d.vehicle_label && (
                            <span className="text-xs text-slate-400">{d.vehicle_label}</span>
                          )}
                        </div>
                      ) : (
                        <span className="text-xs text-slate-500 italic">Boşta (Araç atanmadı)</span>
                      )}
                    </td>
                    {canManage && (
                      <td className="px-4 py-3.5 text-right whitespace-nowrap space-x-2">
                        <button
                          type="button"
                          onClick={() => openEditModal(d)}
                          className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition-colors"
                        >
                          Düzenle
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDelete(d)}
                          className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-rose-500/15 hover:bg-rose-500/25 text-rose-400 border border-rose-500/30 transition-colors"
                        >
                          Sil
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

      {/* Add / Edit Modal */}
      {modalOpen && (
        <div className="fixed inset-0 bg-black/70 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="w-full max-w-md bg-slate-950 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between bg-slate-900/90">
              <h3 className="font-bold text-white">
                {editingDriver ? 'Sürücüyü Düzenle' : 'Yeni Sürücü Ekle'}
              </h3>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="text-slate-400 hover:text-white text-lg leading-none"
              >
                ×
              </button>
            </div>

            <form onSubmit={handleSubmit} className="p-5 space-y-4">
              {error && (
                <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
                  {error}
                </div>
              )}

              <div>
                <label className="block text-xs font-semibold text-slate-400 mb-1">Ad Soyad *</label>
                <input
                  type="text"
                  required
                  value={form.full_name}
                  onChange={(e) => setForm({ ...form, full_name: e.target.value })}
                  placeholder="Ahmet Yılmaz"
                  className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-400 mb-1">Telefon *</label>
                <input
                  type="text"
                  required
                  value={form.phone}
                  onChange={(e) => setForm({ ...form, phone: e.target.value })}
                  placeholder="0532 555 00 00"
                  className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-white font-mono focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-400 mb-1">Ehliyet No *</label>
                <input
                  type="text"
                  required
                  value={form.license_no}
                  onChange={(e) => setForm({ ...form, license_no: e.target.value })}
                  placeholder="TR-27001"
                  className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-white font-mono focus:outline-none focus:border-emerald-500"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-slate-400 mb-1">
                  Atanan Araç
                </label>
                <select
                  value={form.vehicle_id}
                  onChange={(e) => setForm({ ...form, vehicle_id: e.target.value })}
                  className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-emerald-500"
                >
                  <option value="">Araç Atama Yok (Boşta)</option>
                  {sortedVehicles.map((v) => {
                    const isCurrent = editingDriver && v.driver_id === editingDriver.id
                    const statusText = isCurrent
                      ? 'Mevcut Araç'
                      : v.driver
                        ? `Şu an: ${v.driver}`
                        : 'Boşta'
                    return (
                      <option key={v.id} value={v.id}>
                        {v.plate} - {v.brand} {v.model} ({statusText})
                      </option>
                    )
                  })}
                </select>
                <p className="text-[11px] text-slate-500 mt-1">
                  Başka bir sürücüde görünen aracı seçerseniz araç bu sürücüye devredilir.
                </p>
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
                  {saving ? 'Kaydediliyor...' : editingDriver ? 'Güncelle' : 'Ekle'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}

export default DriversManager
