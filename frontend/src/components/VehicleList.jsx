import React, { useState, useEffect } from 'react'
import { QRCodeSVG } from 'qrcode.react'

const VehicleList = ({
  vehicles = [],
  filter,
  setFilter,
  selectedVehicle,
  onVehicleSelect,
  userRole = 'viewer',
}) => {
  const isViewer = userRole === 'viewer'
  const [searchTerm, setSearchTerm] = useState('')
  const [showQR, setShowQR] = useState(false)
  const [generatedQR, setGeneratedQR] = useState(null)

  const safeVehicles = Array.isArray(vehicles) ? vehicles : []
  const selectedId =
    selectedVehicle && typeof selectedVehicle === 'object'
      ? selectedVehicle.id
      : selectedVehicle

  useEffect(() => {
    const target =
      safeVehicles.find((v) => v?.id === selectedId) ||
      safeVehicles.find((v) => v?.status === 'active' || v?.status === 'idle') ||
      safeVehicles[0] || { plate: 'ABC-123' }
    setGeneratedQR(`/driver?plate=${target?.plate || 'ABC-123'}`)
  }, [vehicles, selectedId])

  const filteredVehicles = safeVehicles.filter((v) => {
    if (!v) return false
    const q = searchTerm.toLowerCase()
    const matchesSearch =
      (v.plate || '').toLowerCase().includes(q) ||
      (v.driver && v.driver.toLowerCase().includes(q)) ||
      (v.brand && v.brand.toLowerCase().includes(q))

    if (filter === 'all') return matchesSearch
    if (filter === 'active') return matchesSearch && v.status === 'active'
    if (filter === 'idle') return matchesSearch && v.status === 'idle'
    if (filter === 'alarm') return matchesSearch && v.status === 'alarm'
    if (filter === 'offline')
      return matchesSearch && (v.status === 'offline' || v.status === 'stopped')
    return matchesSearch
  })

  const getStatusBadge = (status) => {
    switch (status) {
      case 'active':
        return (
          <span className="px-2 py-0.5 text-[10px] font-bold rounded bg-emerald-500/20 text-emerald-400 border border-emerald-500/40">
            HAREKETLİ
          </span>
        )
      case 'idle':
        return (
          <span className="px-2 py-0.5 text-[10px] font-bold rounded bg-amber-500/20 text-amber-400 border border-amber-500/40">
            RÖLANTİ
          </span>
        )
      case 'alarm':
        return (
          <span className="px-2 py-0.5 text-[10px] font-bold rounded bg-red-500/20 text-red-400 border border-red-500/40 animate-pulse">
            ALARM
          </span>
        )
      case 'offline':
      case 'stopped':
        return (
          <span className="px-2 py-0.5 text-[10px] font-bold rounded bg-slate-700 text-slate-300 border border-slate-600">
            DURAN
          </span>
        )
      default:
        return (
          <span className="px-2 py-0.5 text-[10px] font-bold rounded bg-blue-500/20 text-blue-400">
            {status || '-'}
          </span>
        )
    }
  }

  return (
    <div className="flex-1 flex flex-col overflow-hidden h-full">
      {/* Search & Filters */}
      <div className="p-3 border-b border-slate-800 space-y-2.5 shrink-0">
        <div className="flex gap-2">
          <input
            type="text"
            placeholder="Plaka veya şoför ara..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="flex-1 bg-slate-900 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors"
          />
          <button
            type="button"
            onClick={() => setShowQR((prev) => !prev)}
            className={`px-2.5 py-1.5 rounded-lg text-xs font-bold border transition-colors ${
              showQR
                ? 'bg-emerald-600 text-white border-emerald-500'
                : 'bg-slate-900 text-slate-300 border-slate-700 hover:text-emerald-400'
            }`}
            title="Sürücü QR Kodu"
          >
            QR
          </button>
        </div>

        <div className="grid grid-cols-5 gap-1 bg-slate-900 p-1 rounded-lg border border-slate-800 text-[11px]">
          {[
            { id: 'all', label: 'Tümü', activeCls: 'bg-slate-700 text-white' },
            { id: 'active', label: 'Aktif', activeCls: 'bg-emerald-600 text-white' },
            { id: 'idle', label: 'Rölanti', activeCls: 'bg-amber-600 text-white' },
            { id: 'alarm', label: 'Alarm', activeCls: 'bg-red-600 text-white' },
            { id: 'offline', label: 'Duran', activeCls: 'bg-slate-600 text-white' },
          ].map((btn) => (
            <button
              key={btn.id}
              type="button"
              onClick={() => setFilter(btn.id)}
              className={`py-1 rounded font-medium transition-colors ${
                filter === btn.id
                  ? `${btn.activeCls} shadow`
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {btn.label}
            </button>
          ))}
        </div>

        {showQR && generatedQR && (
          <div className="p-3 bg-slate-900 rounded-xl border border-slate-800 text-center space-y-2">
            <div className="text-[11px] font-semibold text-slate-300">
              Sürücü Terminali QR ({generatedQR})
            </div>
            <div className="inline-block p-2 bg-white rounded-lg">
              <QRCodeSVG
                value={`${window.location.origin}${generatedQR}`}
                size={112}
                bgColor="#ffffff"
                fgColor="#000000"
              />
            </div>
          </div>
        )}
      </div>

      {/* Vehicle Cards List */}
      <div className="flex-1 overflow-y-auto p-2.5 space-y-2">
        {filteredVehicles.length === 0 ? (
          <div className="text-center py-8 text-slate-500 text-xs">Araç bulunamadı</div>
        ) : (
          filteredVehicles.map((v) => {
            const isSelected = selectedId != null && Number(selectedId) === Number(v.id)
            return (
              <div
                key={v.id}
                onClick={() => onVehicleSelect?.(v)}
                className={`rounded-xl p-3 transition-all cursor-pointer border shadow-sm group ${
                  isSelected
                    ? 'bg-slate-900 border-emerald-500/70 ring-1 ring-emerald-500/30'
                    : 'bg-slate-900/80 border-slate-800 hover:border-slate-700'
                }`}
              >
                <div className="flex items-center justify-between mb-1">
                  <span className="font-mono font-bold text-sm text-slate-100 group-hover:text-emerald-400 transition-colors">
                    {v.plate || '-'}
                  </span>
                  {getStatusBadge(v.status)}
                </div>

                <div className="text-xs text-slate-300 flex justify-between items-center">
                  <span className="truncate">{v.driver || 'Sürücü Atanmadı'}</span>
                  <span className="text-slate-500 text-[11px] shrink-0 ml-2">
                    {v.brand || ''} {v.model || ''}
                  </span>
                </div>
                {v.driver_phone ? (
                  <div className="text-[11px] text-slate-500 font-mono mb-1.5">
                    {v.driver_phone}
                  </div>
                ) : v.driver && isViewer ? (
                  <div
                    className="text-[11px] text-slate-600 font-mono mb-1.5"
                    title="Kişisel veri gizlendi"
                  >
                    ***
                  </div>
                ) : null}

                <div className="flex items-center justify-between pt-2 mt-1.5 border-t border-slate-800/70 text-xs">
                  <div className="flex items-center space-x-1">
                    <span className="font-semibold font-mono text-slate-200">
                      {Number(v.speed || 0).toFixed(1)} km/s
                    </span>
                  </div>
                  <div className="text-slate-500 text-[11px]">
                    Kontak:{' '}
                    <span
                      className={
                        v.ignition
                          ? 'text-emerald-400 font-semibold'
                          : 'text-rose-400 font-semibold'
                      }
                    >
                      {v.ignition ? 'Açık' : 'Kapalı'}
                    </span>
                  </div>
                </div>

                <div className="mt-2 pt-2 border-t border-slate-800/60 flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      onVehicleSelect?.(v)
                    }}
                    className="flex-1 px-2 py-1 rounded-lg bg-sky-500/15 hover:bg-sky-500/25 text-sky-400 border border-sky-500/30 text-[11px] font-semibold"
                  >
                    Geçmiş Rota
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      window.open(
                        `${window.location.origin}/driver?plate=${encodeURIComponent(v.plate || '')}`,
                        '_blank'
                      )
                    }}
                    className="px-2 py-1 rounded-lg bg-emerald-500/10 hover:bg-emerald-500/20 text-emerald-400 border border-emerald-500/25 text-[11px] font-semibold"
                  >
                    Sürücü Modu
                  </button>
                </div>
              </div>
            )
          })
        )}
      </div>
    </div>
  )
}

export default VehicleList
