import React, { useState, useEffect } from 'react'
import { API_URL } from '../config'
import { authFetch } from '../auth'

const AlertSettingsModal = ({ isOpen, onClose, drivers = [], userRole = 'viewer', onSaved }) => {
  const isAdmin = userRole === 'admin'
  const canRead = userRole === 'admin' || userRole === 'fleet_manager'
  const [defaultSpeedLimit, setDefaultSpeedLimit] = useState(110)
  const [applyToAll, setApplyToAll] = useState(false)
  const [alertEmailTo, setAlertEmailTo] = useState('')
  const [whatsappManagerPhone, setWhatsappManagerPhone] = useState('')
  const [smtpConfigured, setSmtpConfigured] = useState(false)
  const [driverPhones, setDriverPhones] = useState({})
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    if (!isOpen) return
    setMessage('')
    setError('')
    setApplyToAll(false)

    const initialPhones = {}
    ;(Array.isArray(drivers) ? drivers : []).forEach((d) => {
      if (d?.id != null) initialPhones[d.id] = d.phone || ''
    })
    setDriverPhones(initialPhones)

    setLoading(true)
    authFetch(`${API_URL}/api/settings/alerts`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data) {
          setDefaultSpeedLimit(data.default_speed_limit ?? 110)
          setAlertEmailTo(data.alert_email_to || '')
          setWhatsappManagerPhone(data.whatsapp_manager_phone || '')
          setSmtpConfigured(Boolean(data.smtp_configured))
        }
      })
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [isOpen, drivers])

  if (!isOpen || !canRead) return null

  const handleSaveSettings = async (e) => {
    e.preventDefault()
    if (!isAdmin) return
    setSaving(true)
    setError('')
    setMessage('')
    try {
      const res = await authFetch(`${API_URL}/api/settings/alerts`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          default_speed_limit: Number(defaultSpeedLimit || 110),
          alert_email_to: alertEmailTo.trim() || null,
          whatsapp_manager_phone: whatsappManagerPhone.trim() || null,
          apply_speed_limit_to_all: applyToAll,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(data.detail || 'Ayarlar kaydedilemedi.')
        return
      }

      // Save any changed driver phone numbers
      const changedDrivers = (Array.isArray(drivers) ? drivers : []).filter(
        (d) => d?.id != null && (driverPhones[d.id] ?? '') !== (d.phone || '')
      )
      for (const d of changedDrivers) {
        const phoneVal = (driverPhones[d.id] || '').trim()
        if (phoneVal.length >= 5) {
          await authFetch(`${API_URL}/api/drivers/${d.id}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ phone: phoneVal }),
          })
        }
      }

      setMessage('Uyarı, hız limiti ve WhatsApp ayarları kaydedildi.')
      await onSaved?.(data)
    } catch {
      setError('Sunucuya bağlanılamadı.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="fixed inset-0 bg-black/75 backdrop-blur-sm z-50 flex items-center justify-center p-4">
      <div className="w-full max-w-xl bg-slate-950 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden max-h-[90vh] flex flex-col">
        <div className="px-5 py-4 border-b border-slate-800 bg-slate-900/90 flex items-center justify-between shrink-0">
          <div>
            <h3 className="font-bold text-white">Bildirim, Hız Limiti &amp; WhatsApp Ayarları</h3>
            <p className="text-xs text-slate-400">
              E-posta uyarıları, varsayılan hız limiti ve WhatsApp numaralarını yönetin
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-white text-xl leading-none"
          >
            ×
          </button>
        </div>

        <form onSubmit={handleSaveSettings} className="p-5 space-y-4 overflow-y-auto">
          {loading && <div className="text-xs text-slate-400">Ayarlar yükleniyor...</div>}
          {!isAdmin && (
            <div className="p-3 rounded-xl bg-sky-500/10 border border-sky-500/35 text-xs text-sky-300">
              Bu ekran yalnızca görüntüleme modundadır. Bildirim ve hız limiti ayarlarını yalnızca{' '}
              <b>Yönetici (admin)</b> rolü değiştirebilir.
            </div>
          )}
          {error && (
            <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
              {error}
            </div>
          )}
          {message && (
            <div className="p-3 rounded-xl bg-emerald-500/15 border border-emerald-500/40 text-xs text-emerald-300">
              {message}
            </div>
          )}

          <fieldset disabled={!isAdmin} className="space-y-4 disabled:opacity-75">
            {/* Speed Limit */}
          <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-4 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <label className="text-xs font-bold text-slate-200">
                Sistem Varsayılan Hız Limiti (km/s)
              </label>
              <input
                type="number"
                min="10"
                max="300"
                required
                value={defaultSpeedLimit}
                onChange={(e) => setDefaultSpeedLimit(e.target.value)}
                className="w-28 bg-slate-950 border border-slate-700 rounded-lg px-3 py-1.5 text-sm text-white font-mono text-right focus:outline-none focus:border-emerald-500"
              />
            </div>
            <label className="flex items-center gap-2 text-xs text-slate-400 cursor-pointer">
              <input
                type="checkbox"
                checked={applyToAll}
                onChange={(e) => setApplyToAll(e.target.checked)}
                className="accent-emerald-500"
              />
              Tüm kayıtlı araçların hız limitini de bu değerle güncelle
            </label>
          </div>

          {/* Email & SMTP Status */}
          <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-4 space-y-2.5">
            <div className="flex items-center justify-between">
              <label className="text-xs font-bold text-slate-200">
                Uyarı E-posta Adresi (ALERT_EMAIL_TO)
              </label>
              <span
                className={`text-[10px] font-bold px-2 py-0.5 rounded-full border ${
                  smtpConfigured
                    ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
                    : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                }`}
              >
                {smtpConfigured ? 'SMTP Aktif' : 'SMTP Env Tanımsız (Pasif)'}
              </span>
            </div>
            <input
              type="email"
              value={alertEmailTo}
              onChange={(e) => setAlertEmailTo(e.target.value)}
              placeholder="filo-yoneticisi@sirketiniz.com"
              className="w-full bg-slate-950 border border-slate-700 rounded-xl px-3.5 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
            />
            <p className="text-[11px] text-slate-500">
              Render ortamında <code>SMTP_HOST</code>, <code>SMTP_PORT</code>,{' '}
              <code>SMTP_USER</code>, <code>SMTP_PASS</code> tanımlandığında kritik hız ihlali ve
              bakım/sigorta uyarılarında otomatik e-posta gönderilir.
            </p>
          </div>

          {/* WhatsApp Manager Phone */}
          <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-4 space-y-2">
            <label className="block text-xs font-bold text-slate-200">
              WhatsApp Yönetici Telefon Numarası (Yedek / Özet Gönderimi)
            </label>
            <input
              type="text"
              value={whatsappManagerPhone}
              onChange={(e) => setWhatsappManagerPhone(e.target.value)}
              placeholder="0532 555 00 00"
              className="w-full bg-slate-950 border border-slate-700 rounded-xl px-3.5 py-2 text-sm text-white font-mono placeholder-slate-500 focus:outline-none focus:border-emerald-500"
            />
          </div>

          {/* Driver WhatsApp Phones Quick Editor */}
          {Array.isArray(drivers) && drivers.length > 0 && (
            <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-4 space-y-2.5">
              <div className="text-xs font-bold text-slate-200">
                Şoför WhatsApp Telefon Numaraları
              </div>
              <div className="max-h-44 overflow-y-auto space-y-2 pr-1">
                {drivers.map((d) => (
                  <div
                    key={d.id}
                    className="flex items-center justify-between gap-2 text-xs"
                  >
                    <div className="truncate text-slate-300 min-w-[140px]">
                      <span className="font-semibold text-white">{d.full_name}</span>
                      {d.vehicle_plate && (
                        <span className="ml-1.5 font-mono text-[10px] text-emerald-400">
                          ({d.vehicle_plate})
                        </span>
                      )}
                    </div>
                    <input
                      type="text"
                      value={driverPhones[d.id] ?? ''}
                      onChange={(e) =>
                        setDriverPhones((prev) => ({ ...prev, [d.id]: e.target.value }))
                      }
                      placeholder="05XX XXX XX XX"
                      className="w-40 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1 text-xs text-white font-mono focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                ))}
              </div>
            </div>
          )}
          </fieldset>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 text-sm font-medium"
            >
              Kapat
            </button>
            {isAdmin && (
              <button
                type="submit"
                disabled={saving}
                className="px-5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-sm font-bold"
              >
                {saving ? 'Kaydediliyor...' : 'Ayarları Kaydet'}
              </button>
            )}
          </div>
        </form>
      </div>
    </div>
  )
}

export default AlertSettingsModal
