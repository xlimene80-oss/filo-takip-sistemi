import React, { useState, useEffect } from 'react'
import { API_URL } from '../config'

const LoginPage = ({ prefillDemo = false, onLoginSuccess, onBackToLanding }) => {
  const [email, setEmail] = useState(prefillDemo ? 'admin@filotakip.com' : '')
  const [password, setPassword] = useState(prefillDemo ? 'Admin123!' : '')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (prefillDemo) {
      setEmail('admin@filotakip.com')
      setPassword('Admin123!')
    }
  }, [prefillDemo])

  const handleFillDemo = () => {
    setEmail('admin@filotakip.com')
    setPassword('Admin123!')
    setError('')
  }

  const handleSubmit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const res = await fetch(`${API_URL}/api/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          email: email.trim(),
          password,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(data.detail || 'Giriş başarısız. Bilgilerinizi kontrol edin.')
        return
      }
      if (!data.access_token) {
        setError('Sunucudan geçerli erişim anahtarı alınamadı.')
        return
      }
      onLoginSuccess?.(data.access_token, data.user, data.refresh_token || '')
    } catch {
      setError('Sunucuya bağlanılamadı. Backend servisi uyanıyor olabilir, lütfen tekrar deneyin.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-center p-4 relative overflow-hidden">
      <div className="absolute inset-0 bg-[radial-gradient(circle_at_top,rgba(16,185,129,0.14),transparent_50%)] pointer-events-none" />

      <div className="w-full max-w-md relative z-10 space-y-5">
        {/* Brand Header */}
        <div className="text-center">
          <div className="inline-flex items-center space-x-2.5 mb-2">
            <div className="w-3.5 h-3.5 rounded-full bg-emerald-500 animate-pulse shadow-[0_0_12px_#10b981]" />
            <span className="text-xl font-black tracking-wider text-white">NIMBALYST FLEET</span>
          </div>
          <p className="text-xs text-slate-400">
            Kurumsal Filo Yönetim ve Canlı Takip Paneli
          </p>
        </div>

        {/* Login Card */}
        <div className="bg-slate-900/90 border border-slate-800 rounded-2xl p-6 sm:p-7 shadow-2xl">
          <div className="mb-5">
            <h2 className="text-lg font-bold text-white">Hesabınıza Giriş Yapın</h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Yetkili e-posta adresiniz ve şifrenizle oturum açın.
            </p>
          </div>

          {error && (
            <div className="mb-4 p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5">
                E-posta Adresi
              </label>
              <input
                type="email"
                required
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="admin@filotakip.com"
                className="w-full bg-slate-950 border border-slate-700 rounded-xl px-4 py-2.5 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5">
                Şifre
              </label>
              <input
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                className="w-full bg-slate-950 border border-slate-700 rounded-xl px-4 py-2.5 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-emerald-500"
              />
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full py-3 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-bold text-sm shadow-lg shadow-emerald-950/50 transition-colors"
            >
              {loading ? 'Doğrulanıyor...' : 'Giriş Yap'}
            </button>
          </form>

          {/* Demo Admin Auto-Fill Button */}
          <div className="mt-5 pt-4 border-t border-slate-800 space-y-2.5">
            <button
              type="button"
              onClick={handleFillDemo}
              className="w-full py-2.5 rounded-xl bg-slate-800/90 hover:bg-slate-700 border border-slate-700 text-emerald-400 text-xs font-bold transition-colors"
            >
              Demo Admin Bilgilerini Doldur (admin@filotakip.com)
            </button>

            {onBackToLanding && (
              <button
                type="button"
                onClick={onBackToLanding}
                className="w-full py-2 text-xs text-slate-400 hover:text-slate-200 transition-colors"
              >
                ← Tanıtım Sayfasına Dön
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

export default LoginPage
