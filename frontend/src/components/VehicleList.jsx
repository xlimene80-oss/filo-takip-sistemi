import React, { useState, useEffect } from 'react'
import { QRCodeSVG } from 'qrcode.react'

const VehicleList = ({ vehicles, filter, setFilter, onVehicleSelect }) => {
  const [searchTerm, setSearchTerm] = useState('')
  const [generatedQR, setGeneratedQR] = useState(null) // QR verisini sakla

  const safeVehicles = Array.isArray(vehicles) ? vehicles : []

  // QR Kod Oluşturma
  useEffect(() => {
    // Seçili araç için QR verisi üret
    const findVehicle = safeVehicles.find(v => v?.status === 'active' || v?.status === 'idle') || safeVehicles[0] || { plate: 'ABC-123' }
    // Basit bir QR verisi: /driver?plate=XXXXX formatı
    const qrData = `/driver?plate=${findVehicle?.plate || 'ABC-123'}`
    setGeneratedQR(qrData)
  }, [vehicles])

  const filteredVehicles = safeVehicles.filter(v => {
    if (!v) return false
    const matchesSearch = (v.plate || '').toLowerCase().includes(searchTerm.toLowerCase()) ||
                          (v.driver && v.driver.toLowerCase().includes(searchTerm.toLowerCase()))

    if (filter === 'all') return matchesSearch
    if (filter === 'active') return matchesSearch && v.status === 'active'
    if (filter === 'idle') return matchesSearch && v.status === 'idle'
    if (filter === 'alarm') return matchesSearch && v.status === 'alarm'
    if (filter === 'offline') return matchesSearch && (v.status === 'offline' || v.status === 'stopped')
    return matchesSearch
  })

  const getStatusBadge = (status) => {
    switch (status) {
      case 'active':
        return <span className="px-2 py-0.5 text-xs font-bold rounded bg-emerald-500/20 text-emerald-400 border border-emerald-500/40">HAREKETLİ</span>
      case 'idle':
        return <span className="px-2 py-0.5 text-xs font-bold rounded bg-amber-500/20 text-amber-400 border border-amber-500/40">RÖLANTİ</span>
      case 'alarm':
        return <span className="px-2 py-0.5 text-xs font-bold rounded bg-red-500/20 text-red-400 border border-red-500/40 animate-pulse">ALARM</span>
      case 'offline':
      case 'stopped':
        return <span className="px-2 py-0.5 text-xs font-bold rounded bg-slate-700 text-slate-300 border border-slate-600">DURAN</span>
      default:
        return <span className="px-2 py-0.5 text-xs font-bold rounded bg-blue-500/20 text-blue-400">{status}</span>
    }
  }

  return (
    <div className="flex-1 flex flex-col overflow-hidden">
      {/* Search and Filters */}
      <div className="p-3 border-b border-slate-800 space-y-3">
        <div className="relative">
          <input
            type="text"
            placeholder="Plaka veya şoför ara..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-1.5 text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors"
          />
        </div>

        {/* Filter Buttons */}
        <div className="grid grid-cols-5 gap-1 bg-slate-900 p-1 rounded-lg border border-slate-800 text-xs">
          <button
            onClick={() => setFilter('all')}
            className={`py-1 rounded font-medium transition-colors ${filter === 'all' ? 'bg-slate-700 text-white shadow' : 'text-slate-400 hover:text-slate-200'}`}
          >
            Tümü
          </button>
          <button
            onClick={() => setFilter('active')}
            className={`py-1 rounded font-medium transition-colors ${filter === 'active' ? 'bg-emerald-600 text-white shadow' : 'text-slate-400 hover:text-emerald-400'}`}
          >
            Aktif
          </button>
          <button
            onClick={() => setFilter('idle')}
            className={`py-1 rounded font-medium transition-colors ${filter === 'idle' ? 'bg-amber-600 text-white shadow' : 'text-slate-400 hover:text-amber-400'}`}
          >
            Rölanti
          </button>
          <button
            onClick={() => setFilter('alarm')}
            className={`py-1 rounded font-medium transition-colors ${filter === 'alarm' ? 'bg-red-600 text-white shadow' : 'text-slate-400 hover:text-red-400'}`}
          >
            Alarm
          </button>
          <button
            onClick={() => setFilter('offline')}
            className={`py-1 rounded font-medium transition-colors ${filter === 'offline' ? 'bg-slate-600 text-white shadow' : 'text-slate-400 hover:text-slate-300'}`}
          >
            Duran
          </button>
        </div>

        {/* QR Section */}
        <div className="mt-3 p-2 bg-slate-950 rounded-xl border border-slate-800 text-xs text-slate-400">
          <label className="block text-xs font-semibold text-slate-300 mb-1">Araç Seç</label>
          <select
            onChange={(e) => {
              const plate = e.target.value
              setSearchTerm(plate) // Search filter içine de girer
            }}
            className="w-full bg-slate-950 border border-slate-700 rounded-xl p-2 text-slate-100 font-mono text-sm focus:outline-none focus:border-emerald-500"
          >
            <option value="">Araç Seçiniz...</option>
            {safeVehicles.map(v => (
              <option key={v.id} value={v.plate || ''}>{v.plate || '-'}</option>
            ))}
          </select>

          {generatedQR && (
            <div className="mt-2">
              <span className="font-semibold text-slate-100 uppercase text-xs mb-1">QR KOD</span>
              <div className="flex justify-center mb-2">
                <QRCodeSVG
                  value={generatedQR}
                  size={128}
                  bgColor="#ffffff"
                  fgColor="#000000"
                />
              </div>
              <button
                onClick={() => {
                  // QR kodunu PNG olarak indir
                  const canvas = document.querySelector('canvas.qrcode-react-canvas')
                  if (canvas) {
                    const link = document.createElement('a')
                    link.download = `qr-${generatedQR.replace(/[^a-zA-Z0-9]/g, '_')}.png`
                    link.href = canvas.toDataURL('image/png')
                    link.click()
                  } else {
                    alert('QR kodu PNG formatında indirilemiyor')
                  }
                }}
                className="text-emerald-400 hover:text-emerald-300 text-xs underline me-2"
              >
                İndir (PNG)
              </button>
              <button
                onClick={() => {
                  navigator.clipboard.writeText(generatedQR).then(() => {
                    alert('QR kodu panoya kopyalandı: ' + generatedQR)
                  })
                }}
                className="text-emerald-400 hover:text-emerald-300 text-xs underline ms-2"
              >
                Oku
              </button>
            </div>
          )}
        </div>

        {/* Vehicle Cards List */}
        <div className="flex-1 overflow-y-auto p-2 space-y-2 custom-scrollbar">
          {filteredVehicles.length === 0 ? (
            <div className="text-center py-8 text-slate-500 text-sm">Araç bulunamadı</div>
          ) : (
            filteredVehicles.map((v) => (
              <div
                key={v.id}
                className="bg-slate-900/90 border border-slate-800 hover:border-slate-700 rounded-xl p-3 transition-all cursor-pointer shadow-sm group"
                onClick={() => onVehicleSelect(v)}
              >
                <div className="flex items-center justify-between mb-1.5">
                  <span className="font-bold text-slate-100 group-hover:text-emerald-400 transition-colors">
                    {v.plate}
                  </span>
                  {getStatusBadge(v.status)}
                </div>

                <div className="text-xs text-slate-400 flex justify-between items-center mb-2">
                  <span>{v.driver || 'Sürücü Atanmadı'}</span>
                  <span className="text-slate-500">{v.brand} {v.model}</span>
                </div>

                <div className="flex items-center justify-between pt-2 border-t border-slate-800/60 text-xs">
                  <div className="flex items-center space-x-1">
                    <svg className="w-3.5 h-3.5 text-emerald-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M13 10V3L4 14h7v7l9-11h-7z" />
                    </svg>
                    <span className="font-semibold text-slate-200">{Number(v.speed || 0).toFixed(1)} km/s</span>
                  </div>
                  <div className="text-slate-500 text-[11px]">
                    Kontak: <span className={v.ignition ? 'text-emerald-400 font-medium' : 'text-rose-400 font-medium'}>{v.ignition ? 'Açık' : 'Kapalı'}</span>
                  </div>
                </div>

                {/* Shift Control Buttons + QR Integration */}
                <div className="mt-2 pt-2 border-t border-slate-800/60">
                  <div className="flex items-center space-x-2 text-xs text-slate-400">
                    <button
                      onClick={() => {
                        // QR plaka kullanarak /driver sayfasına yönlendir
                        window.location.href = `${window.location.origin}${window.location.pathname.replace('vehicle', 'driver')}?plate=${v.plate}`
                      }}
                      className="px-2 py-1 rounded bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
                    >
                      Start Shift
                    </button>
                    <button
                      onClick={() => {
                        // Alt buton: QR oku butonu
                        navigator.clipboard.writeText(`/driver?plate=${v.plate}`).then(() => {
                          alert(`QR kodu: /driver?plate=${v.plate} panoya kopyalandı`)
                        })
                      }}
                      className="px-2 py-1 rounded bg-amber-500/10 text-amber-400 border border-amber-500/20"
                    >
                      Quick QR
                    </button>
                  </div>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  )
}

export default VehicleList
