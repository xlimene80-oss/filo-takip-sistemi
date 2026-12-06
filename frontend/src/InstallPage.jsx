import React, { useEffect, useState } from 'react'
import { ANDROID_APK_URL, IOS_TESTFLIGHT_URL } from './config'

const detectDevicePlatform = () => {
  if (typeof navigator === 'undefined') return 'android'
  const ua = (navigator.userAgent || '').toLowerCase()
  if (/android/.test(ua)) return 'android'
  const isIPadOS =
    navigator.platform === 'MacIntel' && typeof navigator.maxTouchPoints === 'number' && navigator.maxTouchPoints > 1
  if (/iphone|ipad|ipod/.test(ua) || isIPadOS) return 'ios'
  return 'desktop'
}

const InstallPage = () => {
  const [detectedPlatform, setDetectedPlatform] = useState('desktop')
  const [selectedPlatform, setSelectedPlatform] = useState('android')
  const [plateParam, setPlateParam] = useState('')
  const [vehicleIdParam, setVehicleIdParam] = useState('')

  useEffect(() => {
    const detected = detectDevicePlatform()
    setDetectedPlatform(detected)
    setSelectedPlatform(detected === 'ios' ? 'ios' : 'android')

    const params = new URLSearchParams(window.location.search)
    setPlateParam(params.get('plate') || '')
    setVehicleIdParam(params.get('vehicle_id') || '')
  }, [])

  const driverParams = new URLSearchParams()
  if (plateParam) driverParams.set('plate', plateParam)
  if (vehicleIdParam) driverParams.set('vehicle_id', vehicleIdParam)
  const driverQuery = driverParams.toString()
  const driverUrl = `/driver${driverQuery ? `?${driverQuery}` : ''}`

  const detectedLabel =
    detectedPlatform === 'android'
      ? 'Android Cihaz Tespit Edildi'
      : detectedPlatform === 'ios'
        ? 'iPhone / iOS Cihaz Tespit Edildi'
        : 'Masaüstü Tarayıcı (Platform Seçebilirsiniz)'

  const androidSteps = [
    {
      num: '1',
      title: 'İndir',
      desc: 'Yukarıdaki "Android Uygulamasını İndir (APK)" butonuna dokunun ve kurulum dosyasının inmesini bekleyin.',
      icon: 'M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4',
    },
    {
      num: '2',
      title: 'Yüklemeye İzin Ver',
      desc: 'İndirilen APK dosyasını açın. Güvenlik uyarısı çıkarsa "Bilinmeyen Kaynaklardan Yüklemeye İzin Ver" seçeneğini aktif edip Yükle deyin.',
      icon: 'M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z',
    },
    {
      num: '3',
      title: "Konum ve Bluetooth'u 'Her Zaman' Yap",
      desc: "Uygulamayı açtıktan sonra Konum iznini 'Her Zaman İzin Ver' ve Bluetooth / Yakındaki Cihazlar iznini 'İzin Ver' olarak onaylayın.",
      icon: 'M17.657 16.657L13.414 20.9a1.998 1.998 0 01-2.827 0l-4.244-4.243a8 8 0 1111.314 0z M15 11a3 3 0 11-6 0 3 3 0 016 0z',
    },
  ]

  const iosPwaSteps = [
    {
      num: '1',
      title: 'Safari Paylaş Menüsünü Aç',
      desc: 'Bu sayfayı veya Sürücü Ekranını Safari tarayıcısında açın ve ekranın altındaki Paylaş (↑) simgesine dokunun.',
      icon: 'M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12',
    },
    {
      num: '2',
      title: 'Ana Ekrana Ekle',
      desc: 'Açılan menüyü aşağı kaydırıp "Ana Ekrana Ekle" seçeneğine dokunun ve sağ üstten "Ekle" butonuna basın.',
      icon: 'M12 4v16m8-8H4',
    },
    {
      num: '3',
      title: 'Uygulamayı Aç & İzinleri Onayla',
      desc: 'Ana ekranınıza gelen FiloTakip ikonuna dokunarak açın; Konum ve Bluetooth izinlerini onaylayarak aracınızla eşleşin.',
      icon: 'M5 13l4 4L19 7',
    },
  ]

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col items-center justify-between p-4 sm:p-6 font-sans relative overflow-hidden">
      <div className="absolute inset-0 bg-[radial-gradient(circle_at_top,rgba(16,185,129,0.16),transparent_50%)] pointer-events-none" />

      <div className="w-full max-w-lg relative z-10 space-y-5 my-auto py-4">
        {/* Brand Header */}
        <div className="text-center space-y-2">
          <div className="inline-flex items-center space-x-2.5">
            <div className="w-3.5 h-3.5 rounded-full bg-emerald-500 animate-pulse shadow-[0_0_12px_#10b981]" />
            <span className="text-xl font-black tracking-wider text-white">NIMBALYST FLEET</span>
          </div>
          <h1 className="text-2xl sm:text-3xl font-black text-white">
            Sürücü Uygulaması Kurulumu
          </h1>
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-slate-900 border border-slate-800 text-xs text-emerald-400 font-semibold">
            <span className="w-2 h-2 rounded-full bg-emerald-400" />
            {detectedLabel}
          </div>
        </div>

        {/* Paired Vehicle Context Banner (from QR) */}
        {plateParam && (
          <div className="bg-emerald-500/10 border border-emerald-500/35 rounded-2xl p-3.5 flex items-center justify-between">
            <div>
              <div className="text-[10px] uppercase tracking-wider font-bold text-emerald-400">
                QR İle Seçilen Araç
              </div>
              <div className="text-lg font-mono font-black text-white">{plateParam}</div>
            </div>
            <span className="text-xs px-2.5 py-1 rounded-lg bg-emerald-500/20 text-emerald-300 font-semibold">
              Eşleştirme Hazır
            </span>
          </div>
        )}

        {/* Platform Switcher (auto-selected, manually switchable for testing/desktop) */}
        <div className="grid grid-cols-2 gap-1.5 bg-slate-900 p-1.5 rounded-2xl border border-slate-800">
          <button
            type="button"
            onClick={() => setSelectedPlatform('android')}
            className={`py-2.5 rounded-xl text-xs sm:text-sm font-bold transition-all ${
              selectedPlatform === 'android'
                ? 'bg-emerald-600 text-white shadow-lg'
                : 'text-slate-400 hover:text-white'
            }`}
          >
            Android (APK)
          </button>
          <button
            type="button"
            onClick={() => setSelectedPlatform('ios')}
            className={`py-2.5 rounded-xl text-xs sm:text-sm font-bold transition-all ${
              selectedPlatform === 'ios'
                ? 'bg-sky-600 text-white shadow-lg'
                : 'text-slate-400 hover:text-white'
            }`}
          >
            iPhone / iOS
          </button>
        </div>

        {/* Main Card */}
        <div className="bg-slate-900/90 border border-slate-800 rounded-2xl p-5 sm:p-6 shadow-2xl space-y-5">
          {selectedPlatform === 'android' ? (
            <>
              {/* Big Android APK Download CTA */}
              <div className="space-y-3">
                <a
                  href={ANDROID_APK_URL}
                  download="filo-takip.apk"
                  className="w-full py-4 px-5 rounded-2xl bg-emerald-600 hover:bg-emerald-500 active:scale-[0.99] text-white font-extrabold text-base sm:text-lg shadow-xl shadow-emerald-950/60 transition-all flex items-center justify-center gap-3"
                >
                  <svg className="w-6 h-6 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeWidth="2.2"
                      d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4"
                    />
                  </svg>
                  <span>Android Uygulamasını İndir (APK)</span>
                </a>
                <p className="text-[11px] text-center text-slate-400">
                  7/24 arka plan BLE iBeacon + otomatik park kilidi destekli Android sürümü
                </p>
              </div>

              {/* 3-Step Visual Guide */}
              <div className="space-y-3 pt-2 border-t border-slate-800">
                <h2 className="text-xs font-bold uppercase tracking-wider text-slate-400">
                  3 Adımda Hızlı Kurulum
                </h2>
                {androidSteps.map((step) => (
                  <div
                    key={step.num}
                    className="flex items-start gap-3.5 p-3.5 rounded-xl bg-slate-950/90 border border-slate-800"
                  >
                    <div className="w-10 h-10 rounded-xl bg-emerald-500/15 border border-emerald-500/30 flex items-center justify-center text-emerald-400 shrink-0">
                      <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth="2"
                          d={step.icon}
                        />
                      </svg>
                    </div>
                    <div>
                      <div className="text-sm font-bold text-white">
                        {step.num}. {step.title}
                      </div>
                      <p className="text-xs text-slate-400 mt-0.5 leading-relaxed">{step.desc}</p>
                    </div>
                  </div>
                ))}
              </div>

              {/* Direct Web/Driver Fallback */}
              <div className="pt-2 border-t border-slate-800">
                <a
                  href={driverUrl}
                  className="w-full py-3 px-4 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 font-bold text-xs sm:text-sm transition-colors flex items-center justify-center gap-2"
                >
                  <span>Uygulama Kuruluysa Sürücü Ekranını Aç →</span>
                </a>
              </div>
            </>
          ) : (
            <>
              {/* iOS TestFlight CTA (if configured) + Direct Driver App CTA */}
              <div className="space-y-3">
                {IOS_TESTFLIGHT_URL ? (
                  <a
                    href={IOS_TESTFLIGHT_URL}
                    target="_blank"
                    rel="noreferrer"
                    className="w-full py-4 px-5 rounded-2xl bg-sky-600 hover:bg-sky-500 active:scale-[0.99] text-white font-extrabold text-base sm:text-lg shadow-xl shadow-sky-950/60 transition-all flex items-center justify-center gap-3"
                  >
                    <svg className="w-6 h-6 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth="2.2"
                        d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8"
                      />
                    </svg>
                    <span>TestFlight ile Yükle</span>
                  </a>
                ) : (
                  <div className="p-3.5 rounded-xl bg-sky-500/10 border border-sky-500/30 text-xs text-sky-200">
                    <div className="font-bold text-sky-300 mb-0.5">
                      Ana Ekrana Uygulama Olarak Ekle (PWA)
                    </div>
                    iPhone'unuzda ek mağaza kurulumu olmadan aşağıdaki 3 adımla uygulamayı ana
                    ekranınıza ekleyip hemen kullanabilirsiniz.
                  </div>
                )}

                <a
                  href={driverUrl}
                  className="w-full py-3.5 px-5 rounded-2xl bg-emerald-600 hover:bg-emerald-500 active:scale-[0.99] text-white font-extrabold text-base shadow-lg shadow-emerald-950/50 transition-all flex items-center justify-center gap-2"
                >
                  <span>Sürücü Ekranını Aç →</span>
                </a>
              </div>

              {/* iOS Step-by-Step PWA Guide */}
              <div className="space-y-3 pt-2 border-t border-slate-800">
                <h2 className="text-xs font-bold uppercase tracking-wider text-slate-400">
                  iPhone Ana Ekrana Ekleme Rehberi (PWA)
                </h2>
                {iosPwaSteps.map((step) => (
                  <div
                    key={step.num}
                    className="flex items-start gap-3.5 p-3.5 rounded-xl bg-slate-950/90 border border-slate-800"
                  >
                    <div className="w-10 h-10 rounded-xl bg-sky-500/15 border border-sky-500/30 flex items-center justify-center text-sky-400 shrink-0">
                      <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth="2"
                          d={step.icon}
                        />
                      </svg>
                    </div>
                    <div>
                      <div className="text-sm font-bold text-white">
                        {step.num}. {step.title}
                      </div>
                      <p className="text-xs text-slate-400 mt-0.5 leading-relaxed">{step.desc}</p>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>

        <div className="text-center text-[11px] text-slate-500">
          Nimbalyst Fleet · 7/24 Akıllı BLE iBeacon Sürücü Kurulum Merkezi
        </div>
      </div>
    </div>
  )
}

export default InstallPage
