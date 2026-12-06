import React, { useState, useEffect, useMemo } from 'react'

const formatDateTimeLocal = (date) => {
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

const RoutePlayback = ({
  vehicle,
  history = [],
  loading = false,
  startDate,
  endDate,
  onStartDateChange,
  onEndDateChange,
  onFilter,
  onClose,
  onPlaybackPointChange,
}) => {
  const [speedMultiplier, setSpeedMultiplier] = useState(1)
  const [currentIndex, setCurrentIndex] = useState(0)
  const [isPlaying, setIsPlaying] = useState(false)

  const safeHistory = useMemo(
    () =>
      Array.isArray(history)
        ? history.filter(
            (h) =>
              h &&
              h.latitude != null &&
              h.longitude != null &&
              Number.isFinite(Number(h.latitude)) &&
              Number.isFinite(Number(h.longitude))
          )
        : [],
    [history]
  )

  // Reset playback whenever history changes
  useEffect(() => {
    setCurrentIndex(0)
    setIsPlaying(false)
    onPlaybackPointChange?.(safeHistory.length > 0 ? safeHistory[0] : null)
  }, [safeHistory])

  // Sync active playback point to MapView
  useEffect(() => {
    if (safeHistory.length === 0) {
      onPlaybackPointChange?.(null)
      return
    }
    const clampedIdx = Math.min(currentIndex, safeHistory.length - 1)
    onPlaybackPointChange?.(safeHistory[clampedIdx])
  }, [currentIndex, safeHistory])

  // Compute distance, average speed, max speed, and idle time safely
  const metrics = useMemo(() => {
    if (safeHistory.length === 0) {
      return { totalDistance: 0, avgSpeed: 0, maxSpeed: 0, idleTime: 0 }
    }

    let totalDist = 0
    let maxSpeedVal = 0
    let speedSum = 0
    let idleTimeMs = 0

    for (let i = 0; i < safeHistory.length; i++) {
      const curr = safeHistory[i]
      const currSpeed = Number(curr.speed || 0)
      speedSum += currSpeed
      if (currSpeed > maxSpeedVal) maxSpeedVal = currSpeed

      if (i > 0) {
        const prev = safeHistory[i - 1]
        const prevSpeed = Number(prev.speed || 0)

        const R = 6371
        const lat1 = (Number(prev.latitude) * Math.PI) / 180
        const lat2 = (Number(curr.latitude) * Math.PI) / 180
        const dLat = ((Number(curr.latitude) - Number(prev.latitude)) * Math.PI) / 180
        const dLng = ((Number(curr.longitude) - Number(prev.longitude)) * Math.PI) / 180

        const a =
          Math.sin(dLat / 2) ** 2 +
          Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLng / 2) ** 2
        const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)))
        const dist = R * c
        if (Number.isFinite(dist)) totalDist += dist

        if (currSpeed < 5 && prevSpeed < 5 && curr.recorded_at && prev.recorded_at) {
          const timeDiff =
            new Date(curr.recorded_at).getTime() - new Date(prev.recorded_at).getTime()
          if (Number.isFinite(timeDiff) && timeDiff > 0) {
            idleTimeMs += timeDiff
          }
        }
      }
    }

    return {
      totalDistance: totalDist,
      avgSpeed: speedSum / safeHistory.length,
      maxSpeed: maxSpeedVal,
      idleTime: Math.round(idleTimeMs / 60000),
    }
  }, [safeHistory])

  // Playback step loop
  useEffect(() => {
    if (!isPlaying) return
    if (currentIndex >= safeHistory.length - 1) {
      setIsPlaying(false)
      return
    }
    const interval = Math.max(80, Math.round(700 / speedMultiplier))
    const timer = setTimeout(() => {
      setCurrentIndex((prev) => Math.min(prev + 1, safeHistory.length - 1))
    }, interval)
    return () => clearTimeout(timer)
  }, [isPlaying, currentIndex, speedMultiplier, safeHistory.length])

  const applyQuickRange = (hours) => {
    const end = new Date()
    const start = new Date(end.getTime() - hours * 60 * 60 * 1000)
    const startStr = formatDateTimeLocal(start)
    const endStr = formatDateTimeLocal(end)
    onStartDateChange?.(startStr)
    onEndDateChange?.(endStr)
    onFilter?.(startStr, endStr)
  }

  const currentPoint = safeHistory[Math.min(currentIndex, Math.max(0, safeHistory.length - 1))]

  return (
    <div className="absolute bottom-3 right-3 z-[900] w-[calc(100%-1.5rem)] sm:w-[410px] bg-slate-950/95 backdrop-blur-md border border-slate-700/80 rounded-2xl p-4 shadow-2xl space-y-3">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-slate-800 pb-2.5">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold uppercase tracking-wider text-sky-400">
              Geçmiş Rota
            </span>
            <span className="font-mono text-xs font-bold px-2 py-0.5 rounded bg-slate-800 text-white">
              {vehicle?.plate || `#${vehicle?.id || ''}`}
            </span>
          </div>
          {vehicle?.driver && (
            <div className="text-[11px] text-slate-400 mt-0.5">
              Şoför: {vehicle.driver} {vehicle.driver_phone ? `(${vehicle.driver_phone})` : ''}
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={() => {
            setIsPlaying(false)
            onPlaybackPointChange?.(null)
            onClose?.()
          }}
          className="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-bold"
        >
          Kapat ×
        </button>
      </div>

      {/* Date/Time Range Filter */}
      <div className="space-y-2">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          <div>
            <label className="block text-[10px] font-semibold uppercase text-slate-400 mb-1">
              Başlangıç Tarih / Saat
            </label>
            <input
              type="datetime-local"
              value={startDate}
              onChange={(e) => onStartDateChange?.(e.target.value)}
              className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
            />
          </div>
          <div>
            <label className="block text-[10px] font-semibold uppercase text-slate-400 mb-1">
              Bitiş Tarih / Saat
            </label>
            <input
              type="datetime-local"
              value={endDate}
              onChange={(e) => onEndDateChange?.(e.target.value)}
              className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-emerald-500"
            />
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => onFilter?.(startDate, endDate)}
            disabled={loading}
            className="flex-1 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-bold transition-colors"
          >
            {loading ? 'Yükleniyor...' : 'Rotayı Getir'}
          </button>
          <button
            type="button"
            onClick={() => applyQuickRange(24)}
            className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-[11px] font-medium"
          >
            Son 24s
          </button>
          <button
            type="button"
            onClick={() => applyQuickRange(168)}
            className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-[11px] font-medium"
          >
            Son 7g
          </button>
        </div>
      </div>

      {/* Summary Stats */}
      <div className="grid grid-cols-4 gap-2 text-center bg-slate-900/90 border border-slate-800 rounded-xl p-2.5">
        <div>
          <div className="text-xs font-extrabold text-white font-mono">
            {Number(metrics.totalDistance || 0).toFixed(2)} km
          </div>
          <div className="text-[10px] text-slate-500">Mesafe</div>
        </div>
        <div>
          <div className="text-xs font-extrabold text-sky-400 font-mono">
            {Number(metrics.avgSpeed || 0).toFixed(1)}
          </div>
          <div className="text-[10px] text-slate-500">Ort. km/s</div>
        </div>
        <div>
          <div className="text-xs font-extrabold text-emerald-400 font-mono">
            {Number(metrics.maxSpeed || 0).toFixed(1)}
          </div>
          <div className="text-[10px] text-slate-500">Maks km/s</div>
        </div>
        <div>
          <div className="text-xs font-extrabold text-amber-400 font-mono">
            {Number(metrics.idleTime || 0)} dk
          </div>
          <div className="text-[10px] text-slate-500">Rölanti</div>
        </div>
      </div>

      {/* Playback Controls or Empty Notice */}
      {safeHistory.length === 0 ? (
        <div className="text-center py-3 text-xs text-slate-400 bg-slate-900/50 rounded-xl border border-slate-800/80">
          {loading
            ? 'Rota verisi yükleniyor...'
            : 'Seçilen tarih aralığında geçmiş rota kaydı bulunamadı.'}
        </div>
      ) : (
        <div className="space-y-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setIsPlaying(false)
                setCurrentIndex(0)
              }}
              className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium"
            >
              Sıfırla
            </button>
            <button
              type="button"
              onClick={() => setIsPlaying((prev) => !prev)}
              disabled={safeHistory.length < 2}
              className={`flex-1 py-1.5 rounded-lg text-white text-xs font-bold transition-colors ${
                isPlaying
                  ? 'bg-rose-600 hover:bg-rose-500'
                  : 'bg-emerald-600 hover:bg-emerald-500'
              }`}
            >
              {isPlaying ? '⏸ Duraklat' : '▶ Oynat'}
            </button>
            <select
              value={speedMultiplier}
              onChange={(e) => setSpeedMultiplier(Number(e.target.value))}
              className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-200 font-mono"
            >
              <option value={1}>1x</option>
              <option value={2}>2x</option>
              <option value={4}>4x</option>
              <option value={8}>8x</option>
            </select>
          </div>

          <input
            type="range"
            min="0"
            max={Math.max(0, safeHistory.length - 1)}
            value={Math.min(currentIndex, Math.max(0, safeHistory.length - 1))}
            onChange={(e) => setCurrentIndex(Number(e.target.value))}
            className="w-full accent-emerald-500"
          />

          <div className="flex items-center justify-between text-[11px] text-slate-400 font-mono">
            <span>
              Nokta {currentIndex + 1} / {safeHistory.length}
            </span>
            <span>
              {currentPoint?.speed != null ? `${Number(currentPoint.speed || 0).toFixed(1)} km/s` : ''}
              {currentPoint?.recorded_at
                ? ` · ${new Date(
                    currentPoint.recorded_at.endsWith('Z')
                      ? currentPoint.recorded_at
                      : `${currentPoint.recorded_at}Z`
                  ).toLocaleTimeString('tr-TR')}`
                : ''}
            </span>
          </div>
        </div>
      )}
    </div>
  )
}

export default RoutePlayback
