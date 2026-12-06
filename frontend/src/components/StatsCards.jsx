import React, { useEffect, useState } from 'react'
import { API_URL } from '../config'
import { authFetch } from '../auth'

const StatsCards = () => {
  const [stats, setStats] = useState({
    total_vehicles: 0,
    active_count: 0,
    idle_count: 0,
    alarm_count: 0,
    offline_count: 0,
    average_speed: 0,
    maintenance_warning_count: 0,
    expired_documents_count: 0,
  })

  useEffect(() => {
    const fetchStats = () => {
      authFetch(`${API_URL}/api/stats`)
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (data && typeof data === 'object') {
            setStats((prev) => ({ ...prev, ...data }))
          }
        })
        .catch(() => {})
    }
    fetchStats()
    const interval = setInterval(fetchStats, 5000)
    return () => clearInterval(interval)
  }, [])

  const cards = [
    { label: 'Toplam', value: stats.total_vehicles ?? 0, color: 'text-white' },
    { label: 'Aktif', value: stats.active_count ?? 0, color: 'text-emerald-400' },
    { label: 'Rölanti', value: stats.idle_count ?? 0, color: 'text-amber-400' },
    { label: 'Alarm', value: stats.alarm_count ?? 0, color: 'text-red-400' },
    { label: 'Duran', value: stats.offline_count ?? 0, color: 'text-slate-400' },
    {
      label: 'Avg. Hız',
      value: `${Number(stats.average_speed || 0).toFixed(1)} km/s`,
      color: 'text-blue-400',
    },
    {
      label: 'Evrak / Bakım',
      value: stats.maintenance_warning_count ?? 0,
      color:
        (stats.expired_documents_count ?? 0) > 0
          ? 'text-rose-400'
          : (stats.maintenance_warning_count ?? 0) > 0
            ? 'text-amber-400'
            : 'text-emerald-400',
    },
  ]

  return (
    <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2.5">
      {cards.map((card, i) => (
        <div
          key={i}
          className="bg-slate-950 border border-slate-800 rounded-lg p-2 flex flex-col items-center justify-center"
        >
          <span className="text-[10px] uppercase tracking-wider text-slate-500 font-bold mb-0.5 text-center">
            {card.label}
          </span>
          <span className={`text-lg font-black ${card.color}`}>{card.value}</span>
        </div>
      ))}
    </div>
  )
}

export default StatsCards
