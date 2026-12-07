import React, { useState, useRef } from 'react'
import { QRCodeSVG } from 'qrcode.react'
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
  total_odometer_km: 0,
  fuel_consumption_per_100km: 8.5,
  inspection_date: '',
  insurance_date: '',
  next_maintenance_km: 15000,
}

const renderDocBadge = (label, status, daysLeft, dateStr) => {
  if (status === 'expired') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 text-[10px] font-bold rounded-full bg-rose-500/20 text-rose-300 border border-rose-500/50">
        {label} Süresi Doldu
      </span>
    )
  }
  if (status === 'critical') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 text-[10px] font-bold rounded-full bg-rose-500/20 text-rose-300 border border-rose-500/50 animate-pulse">
        {label} Kritik ({daysLeft} gün)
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

const formatKeyTime = (isoStr) => {
  if (!isoStr) return 'Henüz kullanılmadı'
  const d = new Date(isoStr.endsWith('Z') ? isoStr : `${isoStr}Z`)
  if (Number.isNaN(d.getTime())) return isoStr
  return d.toLocaleString('tr-TR', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

const VehiclesManager = ({ vehicles = [], userRole = 'viewer', onRefresh }) => {
  const canManage = userRole === 'admin' || userRole === 'fleet_manager'
  const isViewer = userRole === 'viewer'
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [modalOpen, setModalOpen] = useState(false)
  const [editingVehicle, setEditingVehicle] = useState(null)
  const [form, setForm] = useState(emptyForm)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  // Per-Vehicle Device API Key Management State (admin / fleet_manager)
  const [keyModalVehicle, setKeyModalVehicle] = useState(null)
  const [deviceKeyMeta, setDeviceKeyMeta] = useState(null)
  const [deviceKeyLoading, setDeviceKeyLoading] = useState(false)
  const [deviceKeyBusy, setDeviceKeyBusy] = useState(false)
  const [deviceKeyError, setDeviceKeyError] = useState('')
  const [generatedRawKey, setGeneratedRawKey] = useState('')
  const [keyCopied, setKeyCopied] = useState(false)

  // Dual-Mode QR Modal State (Direct Pair vs Install + Pair)
  const [qrVehicle, setQrVehicle] = useState(null)
  const [qrMode, setQrMode] = useState('direct') // 'direct' | 'install'
  const [copiedMsg, setCopiedMsg] = useState('')
  const qrContainerRef = useRef(null)

  const loadDeviceKeyMetadata = async (vehicleId) => {
    if (!canManage || !vehicleId) return
    setDeviceKeyLoading(true)
    setDeviceKeyError('')
    try {
      const res = await authFetch(`${API_URL}/api/vehicles/${vehicleId}/device-key`)
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setDeviceKeyError(data.detail || 'Cihaz anahtarı bilgisi alınamadı.')
        setDeviceKeyMeta(null)
        return
      }
      setDeviceKeyMeta(data)
    } catch {
      setDeviceKeyError('Sunucuya bağlanılamadı.')
      setDeviceKeyMeta(null)
    } finally {
      setDeviceKeyLoading(false)
    }
  }

  const openDeviceKeyModal = (v) => {
    if (!canManage) return
    setKeyModalVehicle(v)
    setDeviceKeyMeta(null)
    setGeneratedRawKey('')
    setKeyCopied(false)
    setDeviceKeyError('')
    loadDeviceKeyMetadata(v.id)
  }

  const handleGenerateOrRotateKey = async (targetVehicle) => {
    if (!canManage || !targetVehicle) return
    if (
      deviceKeyMeta?.has_active_key &&
      !window.confirm(
        `${targetVehicle.plate} için mevcut cihaz anahtarı iptal edilip yeni bir anahtar üretilecek. Eski anahtarı kullanan cihazlar veri gönderemeyecektir. Devam edilsin mi?`
      )
    ) {
      return
    }
    setDeviceKeyBusy(true)
    setDeviceKeyError('')
    setKeyCopied(false)
    try {
      const res = await authFetch(`${API_URL}/api/vehicles/${targetVehicle.id}/device-key`, {
        method: 'POST',
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setDeviceKeyError(data.detail || 'Cihaz anahtarı üretilemedi.')
        return
      }
      setGeneratedRawKey(data.api_key || '')
      setDeviceKeyMeta({
        vehicle_id: targetVehicle.id,
        has_active_key: true,
        key_prefix: data.key_prefix,
        created_at: data.created_at,
        last_used_at: null,
      })
    } catch {
      setDeviceKeyError('Sunucuya bağlanılamadı.')
    } finally {
      setDeviceKeyBusy(false)
    }
  }

  const handleRevokeDeviceKey = async (targetVehicle) => {
    if (!canManage || !targetVehicle) return
    if (
      !window.confirm(
        `${targetVehicle.plate} aracının aktif cihaz API anahtarını iptal etmek istediğinize emin misiniz? Bu araçtan artık konum kabul edilmeyecektir.`
      )
    ) {
      return
    }
    setDeviceKeyBusy(true)
    setDeviceKeyError('')
    try {
      const res = await authFetch(`${API_URL}/api/vehicles/${targetVehicle.id}/device-key`, {
        method: 'DELETE',
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setDeviceKeyError(data.detail || 'Cihaz anahtarı iptal edilemedi.')
        return
      }
      setGeneratedRawKey('')
      setKeyCopied(false)
      setDeviceKeyMeta({
        vehicle_id: targetVehicle.id,
        has_active_key: false,
        key_prefix: null,
        created_at: null,
        last_used_at: null,
      })
    } catch {
      setDeviceKeyError('Sunucuya bağlanılamadı.')
    } finally {
      setDeviceKeyBusy(false)
    }
  }

  const handleCopyRawKey = async () => {
    if (!generatedRawKey) return
    try {
      await navigator.clipboard.writeText(generatedRawKey)
      setKeyCopied(true)
      setTimeout(() => setKeyCopied(false), 2500)
    } catch {
      setKeyCopied(false)
    }
  }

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
          ? ['expired', 'critical', 'expiring'].includes(v.inspection_status) ||
            ['expired', 'critical', 'expiring'].includes(v.insurance_status) ||
            ['expired', 'critical', 'expiring'].includes(v.maintenance_status)
          : v.status === statusFilter)
    return matchesQuery && matchesStatus
  })

  const openCreateModal = () => {
    if (!canManage) return
    setEditingVehicle(null)
    setForm(emptyForm)
    setDeviceKeyMeta(null)
    setGeneratedRawKey('')
    setDeviceKeyError('')
    setError('')
    setModalOpen(true)
  }

  const openEditModal = (v) => {
    if (!canManage) return
    setEditingVehicle(v)
    setForm({
      plate: v.plate || '',
      brand: v.brand || '',
      model: v.model || '',
      year: v.year || new Date().getFullYear(),
      status: v.status || 'offline',
      speed_limit: v.speed_limit != null ? v.speed_limit : 110,
      total_odometer_km: v.total_odometer_km != null ? v.total_odometer_km : 0,
      fuel_consumption_per_100km: v.fuel_consumption_per_100km != null ? v.fuel_consumption_per_100km : 8.5,
      inspection_date: v.inspection_expiry_date || v.inspection_date || '',
      insurance_date: v.insurance_expiry_date || v.insurance_date || '',
      next_maintenance_km: v.next_maintenance_km != null ? String(v.next_maintenance_km) : '',
    })
    setGeneratedRawKey('')
    setKeyCopied(false)
    setDeviceKeyError('')
    setError('')
    setModalOpen(true)
    loadDeviceKeyMetadata(v.id)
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
        total_odometer_km: Number(form.total_odometer_km || 0),
        fuel_consumption_per_100km: Number(form.fuel_consumption_per_100km || 8.5),
        inspection_expiry_date: form.inspection_date || null,
        insurance_expiry_date: form.insurance_date || null,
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

  const getQrUrl = (vehicle, mode) => {
    if (!vehicle) return ''
    const params = new URLSearchParams()
    if (vehicle.plate) params.set('plate', vehicle.plate)
    if (vehicle.id != null) params.set('vehicle_id', String(vehicle.id))
    const path = mode === 'install' ? '/kurulum' : '/driver'
    return `${window.location.origin}${path}?${params.toString()}`
  }

  const openQrModal = (vehicle) => {
    setQrVehicle(vehicle)
    setQrMode('direct')
    setCopiedMsg('')
  }

  const handleDownloadQrPng = () => {
    if (!qrVehicle || !qrContainerRef.current) return
    const svgEl = qrContainerRef.current.querySelector('svg')
    if (!svgEl) return

    const svgData = new XMLSerializer().serializeToString(svgEl)
    const svgBlob = new Blob([svgData], { type: 'image/svg+xml;charset=utf-8' })
    const url = URL.createObjectURL(svgBlob)
    const img = new Image()
    img.onload = () => {
      const canvas = document.createElement('canvas')
      const size = 420
      canvas.width = size
      canvas.height = size + 70
      const ctx = canvas.getContext('2d')
      ctx.fillStyle = '#ffffff'
      ctx.fillRect(0, 0, canvas.width, canvas.height)
      ctx.drawImage(img, 30, 20, 360, 360)
      ctx.fillStyle = '#0f172a'
      ctx.font = 'bold 22px monospace'
      ctx.textAlign = 'center'
      ctx.fillText(qrVehicle.plate || '', size / 2, 415)
      ctx.fillStyle = '#475569'
      ctx.font = '14px sans-serif'
      ctx.fillText(
        qrMode === 'install' ? 'Uygulama Kurulum + Eşleştirme QR' : 'Doğrudan Araç Eşleştirme QR',
        size / 2,
        445
      )
      const link = document.createElement('a')
      const safePlate = (qrVehicle.plate || 'arac').replace(/[^a-zA-Z0-9]/g, '_')
      link.download = `qr-${safePlate}-${qrMode}.png`
      link.href = canvas.toDataURL('image/png')
      link.click()
      URL.revokeObjectURL(url)
    }
    img.src = url
  }

  const handlePrintQr = () => {
    if (!qrVehicle || !qrContainerRef.current) return
    const svgEl = qrContainerRef.current.querySelector('svg')
    if (!svgEl) return
    const qrUrl = getQrUrl(qrVehicle, qrMode)
    const modeTitle =
      qrMode === 'install'
        ? 'Yeni Şoför: Uygulama Kurulum + Araç Eşleştirme QR'
        : 'Doğrudan Araç Eşleştirme QR (7/24 iBeacon)'

    const printWin = window.open('', '_blank', 'width=480,height=640')
    if (!printWin) return
    printWin.document.write(`
      <!doctype html>
      <html lang="tr">
        <head>
          <meta charset="utf-8" />
          <title>QR Etiket - ${qrVehicle.plate}</title>
          <style>
            body { font-family: system-ui, sans-serif; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; background: #fff; color: #0f172a; }
            .card { border: 2px solid #0f172a; border-radius: 16px; padding: 28px; text-align: center; width: 320px; }
            .brand { font-size: 12px; font-weight: 800; letter-spacing: 2px; color: #059669; margin-bottom: 6px; }
            .plate { font-size: 28px; font-weight: 900; font-family: monospace; margin: 8px 0 4px; }
            .sub { font-size: 13px; color: #475569; margin-bottom: 18px; }
            .mode { font-size: 12px; font-weight: 700; background: #f1f5f9; padding: 6px 10px; border-radius: 8px; margin-top: 14px; }
            .url { font-size: 10px; color: #64748b; word-break: break-all; margin-top: 8px; font-family: monospace; }
          </style>
        </head>
        <body>
          <div class="card">
            <div class="brand">NIMBALYST FLEET</div>
            <div class="plate">${qrVehicle.plate || '-'}</div>
            <div class="sub">${qrVehicle.brand || ''} ${qrVehicle.model || ''}</div>
            <div>${svgEl.outerHTML}</div>
            <div class="mode">${modeTitle}</div>
            <div class="url">${qrUrl}</div>
          </div>
          <script>window.onload = function () { window.print(); };</script>
        </body>
      </html>
    `)
    printWin.document.close()
  }

  const handleCopyQrUrl = async () => {
    const qrUrl = getQrUrl(qrVehicle, qrMode)
    if (!qrUrl) return
    try {
      await navigator.clipboard.writeText(qrUrl)
      setCopiedMsg('Bağlantı kopyalandı!')
      setTimeout(() => setCopiedMsg(''), 2500)
    } catch {
      setCopiedMsg(qrUrl)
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
        {canManage && (
          <button
            type="button"
            onClick={openCreateModal}
            className="px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-sm shadow-lg shadow-emerald-950/50 transition-colors self-start md:self-auto"
          >
            + Yeni Araç Ekle
          </button>
        )}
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
                            {v.driver_phone ? (
                              <div className="text-xs text-slate-500 font-mono">{v.driver_phone}</div>
                            ) : isViewer ? (
                              <div className="text-xs text-slate-600 font-mono" title="Kişisel veri gizlendi">
                                ***
                              </div>
                            ) : null}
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
                          onClick={() => openQrModal(v)}
                          className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/35 transition-colors"
                        >
                          QR Kod
                        </button>
                        {canManage && (
                          <>
                            <button
                              type="button"
                              onClick={() => openDeviceKeyModal(v)}
                              className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-sky-500/15 hover:bg-sky-500/25 text-sky-300 border border-sky-500/35 transition-colors"
                            >
                              Cihaz Anahtarı
                            </button>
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
                          </>
                        )}
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Dual-Mode Vehicle QR Code Modal (Direct Pairing + App Install & Pairing) */}
      {qrVehicle && (
        <div className="fixed inset-0 bg-black/75 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="w-full max-w-md bg-slate-950 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between bg-slate-900/90">
              <div>
                <h3 className="font-bold text-white">Araç QR Kodu &amp; Kurulum Etiketi</h3>
                <p className="text-xs text-slate-400 font-mono">
                  {qrVehicle.plate} · {qrVehicle.brand} {qrVehicle.model}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setQrVehicle(null)}
                className="text-slate-400 hover:text-white text-xl leading-none"
              >
                ×
              </button>
            </div>

            <div className="p-5 space-y-4">
              {/* Dual QR Mode Selector */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 bg-slate-900 p-1.5 rounded-xl border border-slate-800">
                <button
                  type="button"
                  onClick={() => {
                    setQrMode('direct')
                    setCopiedMsg('')
                  }}
                  className={`py-2 px-2.5 rounded-lg text-xs font-bold transition-colors ${
                    qrMode === 'direct'
                      ? 'bg-emerald-600 text-white shadow'
                      : 'text-slate-400 hover:text-white'
                  }`}
                >
                  Doğrudan Araç Eşleştirme QR
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setQrMode('install')
                    setCopiedMsg('')
                  }}
                  className={`py-2 px-2.5 rounded-lg text-xs font-bold transition-colors ${
                    qrMode === 'install'
                      ? 'bg-sky-600 text-white shadow'
                      : 'text-slate-400 hover:text-white'
                  }`}
                >
                  Uygulama Kurulum + Eşleştirme QR
                </button>
              </div>

              <p className="text-xs text-slate-400 text-center">
                {qrMode === 'install'
                  ? 'Yeni şoförler için: Telefonu Android/iOS olarak algılar, uygulama kurulumunu yönlendirir ve aracı otomatik eşleştirir.'
                  : 'Uygulaması kurulu şoförler için: Doğrudan sürücü terminalini açıp bu araçla 7/24 iBeacon eşleştirmesi yapar.'}
              </p>

              {/* Printable QR Preview Card */}
              <div
                ref={qrContainerRef}
                className="bg-white rounded-2xl p-5 flex flex-col items-center justify-center shadow-inner"
              >
                <QRCodeSVG
                  value={getQrUrl(qrVehicle, qrMode)}
                  size={200}
                  bgColor="#ffffff"
                  fgColor="#0f172a"
                  level="M"
                />
                <div className="mt-3 text-slate-900 font-mono font-black text-lg">
                  {qrVehicle.plate}
                </div>
                <div className="text-[11px] font-semibold text-slate-500">
                  {qrMode === 'install'
                    ? 'Uygulama Kurulum + Araç Eşleştirme'
                    : 'Doğrudan Araç Eşleştirme'}
                </div>
              </div>

              {/* URL Preview */}
              <div className="bg-slate-900 border border-slate-800 rounded-xl px-3 py-2 text-[11px] font-mono text-slate-400 break-all">
                {getQrUrl(qrVehicle, qrMode)}
              </div>

              {copiedMsg && (
                <div className="text-center text-xs text-emerald-400 font-semibold">
                  {copiedMsg}
                </div>
              )}

              {/* Download / Print / Copy Actions */}
              <div className="grid grid-cols-3 gap-2">
                <button
                  type="button"
                  onClick={handleDownloadQrPng}
                  className="py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold transition-colors"
                >
                  PNG İndir
                </button>
                <button
                  type="button"
                  onClick={handlePrintQr}
                  className="py-2.5 rounded-xl bg-sky-600 hover:bg-sky-500 text-white text-xs font-bold transition-colors"
                >
                  Yazdır
                </button>
                <button
                  type="button"
                  onClick={handleCopyQrUrl}
                  className="py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-bold transition-colors"
                >
                  Linki Kopyala
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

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

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mt-3">
                  <div>
                    <label className="block text-xs font-semibold text-slate-400 mb-1">
                      Toplam KM
                    </label>
                    <input
                      type="number"
                      step="0.1"
                      min="0"
                      value={form.total_odometer_km}
                      onChange={(e) => setForm({ ...form, total_odometer_km: e.target.value })}
                      className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-400 mb-1">
                      Sonraki Bakım KM
                    </label>
                    <input
                      type="number"
                      min="0"
                      placeholder="15000"
                      value={form.next_maintenance_km}
                      onChange={(e) => setForm({ ...form, next_maintenance_km: e.target.value })}
                      className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-slate-400 mb-1">
                      Yakıt (L/100km)
                    </label>
                    <input
                      type="number"
                      step="0.1"
                      min="1"
                      max="100"
                      value={form.fuel_consumption_per_100km}
                      onChange={(e) =>
                        setForm({ ...form, fuel_consumption_per_100km: e.target.value })
                      }
                      className="w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white font-mono focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                </div>
              </div>

              {/* Per-Vehicle Device API Key Section (only in Edit mode for admin / fleet_manager) */}
              {editingVehicle && canManage && (
                <div className="pt-3 border-t border-slate-800 space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-xs font-bold text-sky-400 uppercase tracking-wider">
                      Cihaz API Anahtarı (X-API-Key)
                    </div>
                    {deviceKeyMeta?.has_active_key ? (
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/35">
                        Aktif ({deviceKeyMeta.key_prefix}...)
                      </span>
                    ) : (
                      <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-800 text-slate-400 border border-slate-700">
                        Anahtar Yok
                      </span>
                    )}
                  </div>

                  {deviceKeyLoading ? (
                    <div className="text-xs text-slate-400">Anahtar durumu yükleniyor...</div>
                  ) : (
                    <>
                      {deviceKeyError && (
                        <div className="p-2.5 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
                          {deviceKeyError}
                        </div>
                      )}

                      {deviceKeyMeta?.has_active_key && (
                        <div className="text-[11px] text-slate-400 bg-slate-900/80 border border-slate-800 rounded-xl px-3 py-2 flex flex-wrap justify-between gap-2">
                          <span>
                            Önek: <b className="font-mono text-slate-200">{deviceKeyMeta.key_prefix}…</b>
                          </span>
                          <span>Son Kullanım: {formatKeyTime(deviceKeyMeta.last_used_at)}</span>
                        </div>
                      )}

                      {generatedRawKey && (
                        <div className="p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/40 space-y-2">
                          <div className="text-[11px] font-bold text-emerald-300">
                            Yeni Cihaz Anahtarı (Tek Seferlik Gösterim)
                          </div>
                          <div className="flex items-center gap-2">
                            <code className="flex-1 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-emerald-300 font-mono break-all select-all">
                              {generatedRawKey}
                            </code>
                            <button
                              type="button"
                              onClick={handleCopyRawKey}
                              className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold shrink-0"
                            >
                              {keyCopied ? 'Kopyalandı!' : 'Kopyala'}
                            </button>
                          </div>
                          <p className="text-[10px] text-amber-300">
                            Güvenlik gereği bu pencere kapandıktan sonra anahtar tekrar görüntülenemez.
                          </p>
                        </div>
                      )}

                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          disabled={deviceKeyBusy}
                          onClick={() => handleGenerateOrRotateKey(editingVehicle)}
                          className="px-3 py-1.5 rounded-xl bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white text-xs font-bold"
                        >
                          {deviceKeyBusy
                            ? 'İşleniyor...'
                            : deviceKeyMeta?.has_active_key
                              ? 'Anahtarı Yenile'
                              : 'Cihaz Anahtarı Üret'}
                        </button>
                        {deviceKeyMeta?.has_active_key && (
                          <button
                            type="button"
                            disabled={deviceKeyBusy}
                            onClick={() => handleRevokeDeviceKey(editingVehicle)}
                            className="px-3 py-1.5 rounded-xl bg-rose-500/15 hover:bg-rose-500/25 disabled:opacity-50 text-rose-300 border border-rose-500/35 text-xs font-bold"
                          >
                            Anahtarı İptal Et
                          </button>
                        )}
                      </div>
                    </>
                  )}
                </div>
              )}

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

      {/* Dedicated Per-Vehicle Device API Key Modal */}
      {keyModalVehicle && canManage && (
        <div className="fixed inset-0 bg-black/75 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="w-full max-w-md bg-slate-950 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-800 flex items-center justify-between bg-slate-900/90">
              <div>
                <h3 className="font-bold text-white">Cihaz API Anahtarı Yönetimi</h3>
                <p className="text-xs text-slate-400 font-mono">
                  {keyModalVehicle.plate} · {keyModalVehicle.brand} {keyModalVehicle.model}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setKeyModalVehicle(null)}
                className="text-slate-400 hover:text-white text-xl leading-none"
              >
                ×
              </button>
            </div>

            <div className="p-5 space-y-4">
              {deviceKeyError && (
                <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
                  {deviceKeyError}
                </div>
              )}

              {deviceKeyLoading ? (
                <div className="text-xs text-slate-400 py-4 text-center">
                  Anahtar bilgileri yükleniyor...
                </div>
              ) : (
                <>
                  <div className="bg-slate-900 border border-slate-800 rounded-xl p-3.5 space-y-2 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="text-slate-400">Durum</span>
                      {deviceKeyMeta?.has_active_key ? (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/40">
                          AKTİF ANAHTAR VAR
                        </span>
                      ) : (
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-800 text-slate-400 border border-slate-700">
                          ANAHTAR TANIMSIZ
                        </span>
                      )}
                    </div>
                    {deviceKeyMeta?.has_active_key && (
                      <>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Anahtar Öneki</span>
                          <span className="font-mono font-bold text-white">
                            {deviceKeyMeta.key_prefix}…
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Oluşturulma</span>
                          <span className="text-slate-300 font-mono text-[11px]">
                            {formatKeyTime(deviceKeyMeta.created_at)}
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Son Kullanım</span>
                          <span className="text-slate-300 font-mono text-[11px]">
                            {formatKeyTime(deviceKeyMeta.last_used_at)}
                          </span>
                        </div>
                      </>
                    )}
                  </div>

                  {generatedRawKey && (
                    <div className="p-3.5 rounded-xl bg-emerald-500/10 border border-emerald-500/40 space-y-2.5">
                      <div className="text-xs font-bold text-emerald-300">
                        Yeni Cihaz API Anahtarı (Yalnızca 1 Kez Gösterilir)
                      </div>
                      <div className="bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-xs text-emerald-300 font-mono break-all select-all">
                        {generatedRawKey}
                      </div>
                      <button
                        type="button"
                        onClick={handleCopyRawKey}
                        className="w-full py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold transition-colors"
                      >
                        {keyCopied ? 'Anahtar Panoya Kopyalandı ✓' : 'Anahtarı Kopyala'}
                      </button>
                      <p className="text-[11px] text-amber-300">
                        Bu anahtarı yalnızca <b>{keyModalVehicle.plate}</b> aracının Sürücü
                        Terminali&apos;ne (`/driver`) girin. Pencere kapatılınca tekrar
                        gösterilmeyecektir.
                      </p>
                    </div>
                  )}

                  <div className="flex flex-wrap gap-2 pt-1">
                    <button
                      type="button"
                      disabled={deviceKeyBusy}
                      onClick={() => handleGenerateOrRotateKey(keyModalVehicle)}
                      className="flex-1 py-2.5 px-3 rounded-xl bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white text-xs font-bold transition-colors"
                    >
                      {deviceKeyBusy
                        ? 'İşleniyor...'
                        : deviceKeyMeta?.has_active_key
                          ? 'Anahtarı Yenile'
                          : 'Anahtar Üret'}
                    </button>
                    {deviceKeyMeta?.has_active_key && (
                      <button
                        type="button"
                        disabled={deviceKeyBusy}
                        onClick={() => handleRevokeDeviceKey(keyModalVehicle)}
                        className="py-2.5 px-3 rounded-xl bg-rose-500/15 hover:bg-rose-500/25 disabled:opacity-50 text-rose-300 border border-rose-500/35 text-xs font-bold transition-colors"
                      >
                        İptal Et
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setKeyModalVehicle(null)}
                      className="py-2.5 px-4 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-semibold"
                    >
                      Kapat
                    </button>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default VehiclesManager
