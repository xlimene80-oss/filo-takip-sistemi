import React, { useEffect, useState } from 'react'
import { API_URL } from '../config'

const FEATURES = [
  {
    title: '7/24 Canlı GPS Takip',
    desc: 'Tüm filonuzu saniyelik WebSocket telemetrisiyle tek haritada izleyin; hız, kontak ve anlık konumları gecikmesiz takip edin.',
    badge: 'Gerçek Zamanlı',
    icon: 'M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z M15 11a3 3 0 11-6 0 3 3 0 016 0z',
  },
  {
    title: 'Akıllı Bölge (Geofence) Güvenliği',
    desc: 'Harita üzerinde tıklayarak depo, şantiye ve müşteri bölgeleri çizin; giriş/çıkış anlarında anlık bildirim ve kayıt alın.',
    badge: 'Poligon Koruma',
    icon: 'M9 20l-5.447-2.724A1 1 0 013 16.382V5.618a1 1 0 011.447-.894L9 7m0 13l6-3m-6 3V7m6 10l4.553 2.276A1 1 0 0021 18.382V7.618a1 1 0 00-.553-.894L15 4m0 13V4m0 0L9 7',
  },
  {
    title: 'Hız ve Sürücü Analizi',
    desc: 'Araç bazlı hız limitleri tanımlayın, 5 dakikalık akıllı soğuma korumasıyla hız ihlallerini ve sahte GPS girişimlerini yakalayın.',
    badge: 'İhlal Kontrolü',
    icon: 'M13 10V3L4 14h7v7l9-11h-7z',
  },
  {
    title: 'Planlı Bakım & Evrak Takibi',
    desc: 'Muayene, sigorta/kasko bitiş tarihlerini ve bakım kilometrelerini otomatik izleyin; 30 günden az kalan evraklarda erken uyarı alın.',
    badge: 'Proaktif Uyarı',
    icon: 'M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z',
  },
]

const LandingPage = ({ onOpenLogin, onOpenDemo }) => {
  const [summary, setSummary] = useState({
    total_vehicles: 10,
    active_vehicles: 5,
    geofence_count: 2,
    uptime_pct: 99.9,
  })

  useEffect(() => {
    fetch(`${API_URL}/api/public/summary`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data && typeof data === 'object') {
          setSummary((prev) => ({ ...prev, ...data }))
        }
      })
      .catch(() => {})
  }, [])

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      {/* Top Navbar */}
      <header className="border-b border-slate-800/80 bg-slate-950/90 backdrop-blur-md sticky top-0 z-30">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
          <div className="flex items-center space-x-2.5">
            <div className="w-3.5 h-3.5 rounded-full bg-emerald-500 shadow-[0_0_12px_#10b981]" />
            <div>
              <span className="text-base font-extrabold tracking-wider text-white">
                NIMBALYST FLEET
              </span>
              <span className="hidden sm:inline-block ml-2 text-[10px] font-mono px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-400 border border-emerald-500/30">
                ENTERPRISE SaaS
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={onOpenDemo}
              className="px-3.5 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 text-xs sm:text-sm font-semibold transition-colors"
            >
              Canlı Demo İncele
            </button>
            <button
              type="button"
              onClick={onOpenLogin}
              className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs sm:text-sm font-bold shadow-lg shadow-emerald-950/60 transition-colors"
            >
              Giriş Yap
            </button>
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <main className="flex-1">
        <section className="relative overflow-hidden">
          <div className="absolute inset-0 bg-[radial-gradient(circle_at_top_right,rgba(16,185,129,0.16),transparent_45%),radial-gradient(circle_at_bottom_left,rgba(14,165,233,0.12),transparent_45%)] pointer-events-none" />

          <div className="max-w-7xl mx-auto px-4 sm:px-6 py-16 sm:py-24 relative">
            <div className="max-w-3xl">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 text-xs font-semibold mb-6">
                <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
                JWT Korumalı Kurumsal Filo & Telemetri Platformu
              </div>

              <h1 className="text-3xl sm:text-5xl font-black text-white leading-tight tracking-tight">
                Filonuzu Tek Ekrandan{' '}
                <span className="text-transparent bg-clip-text bg-gradient-to-r from-emerald-400 to-sky-400">
                  Güvenle ve Gerçek Zamanlı
                </span>{' '}
                Yönetin
              </h1>

              <p className="mt-5 text-base sm:text-lg text-slate-400 leading-relaxed max-w-2xl">
                Canlı GPS takibi, akıllı Geofence bölge koruması, anlık hız ihlali alarmları,
                muayene/sigorta hatırlatmaları ve tek tıkla Excel/CSV raporlama — hepsi tek bir
                modern SaaS panelinde.
              </p>

              <div className="mt-8 flex flex-wrap gap-3">
                <button
                  type="button"
                  onClick={onOpenLogin}
                  className="px-6 py-3.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-sm shadow-xl shadow-emerald-950/60 transition-all"
                >
                  Yönetim Paneline Giriş Yap →
                </button>
                <button
                  type="button"
                  onClick={onOpenDemo}
                  className="px-6 py-3.5 rounded-xl bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-100 font-bold text-sm transition-all"
                >
                  Canlı Demo İncele
                </button>
              </div>
            </div>

            {/* Live System Summary Stats */}
            <div className="mt-14 grid grid-cols-2 lg:grid-cols-4 gap-4">
              <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-5 shadow-lg">
                <div className="text-xs uppercase tracking-wider text-slate-500 font-bold">
                  Kayıtlı Filo Aracı
                </div>
                <div className="text-3xl font-black text-white font-mono mt-1">
                  {summary.total_vehicles ?? 0}
                </div>
                <div className="text-xs text-emerald-400 mt-1">Canlı sistem verisi</div>
              </div>

              <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-5 shadow-lg">
                <div className="text-xs uppercase tracking-wider text-slate-500 font-bold">
                  Aktif Sahadaki Araç
                </div>
                <div className="text-3xl font-black text-emerald-400 font-mono mt-1">
                  {summary.active_vehicles ?? 0}
                </div>
                <div className="text-xs text-slate-400 mt-1">Anlık hareket halinde</div>
              </div>

              <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-5 shadow-lg">
                <div className="text-xs uppercase tracking-wider text-slate-500 font-bold">
                  Aktif Güvenli Bölge
                </div>
                <div className="text-3xl font-black text-sky-400 font-mono mt-1">
                  {summary.geofence_count ?? 0}
                </div>
                <div className="text-xs text-slate-400 mt-1">Geofence izleme aktif</div>
              </div>

              <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-5 shadow-lg">
                <div className="text-xs uppercase tracking-wider text-slate-500 font-bold">
                  Sistem Sürekliliği
                </div>
                <div className="text-3xl font-black text-amber-400 font-mono mt-1">
                  %{Number(summary.uptime_pct || 99.9).toFixed(1)}
                </div>
                <div className="text-xs text-slate-400 mt-1">JWT + TLS korumalı</div>
              </div>
            </div>
          </div>
        </section>

        {/* Feature Grid */}
        <section className="max-w-7xl mx-auto px-4 sm:px-6 pb-20">
          <div className="mb-8">
            <h2 className="text-2xl font-extrabold text-white">Kurumsal Filo Modülleri</h2>
            <p className="text-sm text-slate-400 mt-1">
              Operasyonel verimlilik ve tam güvenlik için uçtan uca tasarlandı.
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
            {FEATURES.map((feat) => (
              <div
                key={feat.title}
                className="bg-slate-900/70 border border-slate-800 hover:border-emerald-500/40 rounded-2xl p-6 transition-all shadow-lg"
              >
                <div className="flex items-center justify-between mb-4">
                  <div className="w-11 h-11 rounded-xl bg-emerald-500/15 border border-emerald-500/30 flex items-center justify-center text-emerald-400">
                    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth="2"
                        d={feat.icon}
                      />
                    </svg>
                  </div>
                  <span className="text-[11px] font-bold px-2.5 py-1 rounded-full bg-slate-800 text-slate-300 border border-slate-700">
                    {feat.badge}
                  </span>
                </div>
                <h3 className="text-lg font-bold text-white mb-2">{feat.title}</h3>
                <p className="text-sm text-slate-400 leading-relaxed">{feat.desc}</p>
              </div>
            ))}
          </div>

          {/* Security & Export Banner */}
          <div className="mt-10 bg-gradient-to-r from-slate-900 to-slate-900/60 border border-slate-800 rounded-2xl p-6 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
            <div>
              <h3 className="text-base font-bold text-white">
                Uçtan Uca Güvenlik & Tek Tıkla Raporlama
              </h3>
              <p className="text-xs sm:text-sm text-slate-400 mt-1">
                Tüm yönetim API'leri ve canlı WebSocket akışı JWT token ile, sahadaki GPS
                cihazları X-API-Key ile korunur. Geçmiş rota ve ihlal raporlarını saniyeler içinde
                Excel / CSV olarak indirin.
              </p>
            </div>
            <button
              type="button"
              onClick={onOpenDemo}
              className="px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-bold shrink-0"
            >
              Demo Paneli Aç
            </button>
          </div>
        </section>
      </main>

      <footer className="border-t border-slate-800/80 py-5 text-center text-xs text-slate-500">
        © {new Date().getFullYear()} Nimbalyst Fleet · Kurumsal Filo Takip & Telemetri SaaS
      </footer>
    </div>
  )
}

export default LandingPage
