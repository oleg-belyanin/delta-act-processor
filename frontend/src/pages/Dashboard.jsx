import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api } from '../api/client'
import { useAuth } from '../contexts/AuthContext'
import StatCard from '../components/StatCard'
import { actTypeRu, statusColor, statusRu } from '../constants'

export default function Dashboard() {
  const { user } = useAuth()
  const [data, setData] = useState(null)
  const [recent, setRecent] = useState([])
  const [error, setError] = useState('')
  const today = new Date().toISOString().slice(0, 10)
  const [selectedDate, setSelectedDate] = useState(today)

  useEffect(() => {
    const ctrl = new AbortController()
    api.getAnalytics({ signal: ctrl.signal })
      .then((d) => { if (!ctrl.signal.aborted) setData(d) })
      .catch(() => {})
    return () => ctrl.abort()
  }, [])

  useEffect(() => {
    const ctrl = new AbortController()
    setError('')
    api.getActs({ limit: 100, created_from: selectedDate, created_to: selectedDate }, { signal: ctrl.signal })
      .then((r) => { if (!ctrl.signal.aborted) setRecent(r.items || []) })
      .catch((e) => { if (!ctrl.signal.aborted) setError(e.message || 'Ошибка загрузки') })
    return () => ctrl.abort()
  }, [selectedDate])

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-bold">Дашборд</h1>

      {(() => {
        const dayCounts = recent.reduce((acc, a) => {
          acc[a.status] = (acc[a.status] || 0) + 1
          return acc
        }, {})
        return (
          <div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              <StatCard large label="Актов за день" value={recent.length} color="text-sky-400" />
              <StatCard large label="Принято" value={dayCounts.ACCEPTED ?? 0} color="text-green-400" />
              <StatCard large label="На проверке" value={dayCounts.PENDING_REVIEW ?? 0} color="text-yellow-400" />
              <StatCard large label="Нужно исправить" value={dayCounts.REJECTED ?? 0} color="text-red-400" />
            </div>
            <p className="text-xs text-gray-500 mt-2">Всего актов в системе: {data?.total_acts ?? '-'}</p>
            {(() => {
              const TYPE_LABELS = {
                service_delta: 'СЗ Дельта',
                service_rustelecom: 'СЗ Рустелеком',
                reglament_delta: 'РЗ Дельта',
                reglament_rustelecom: 'РЗ Рустелеком',
              }
              const byType = recent.reduce((acc, a) => {
                if (a.act_type) acc[a.act_type] = (acc[a.act_type] || 0) + 1
                return acc
              }, {})
              const entries = Object.entries(byType)
              if (!entries.length) return null
              return (
                <div className="flex gap-2 flex-wrap mt-3">
                  {entries.map(([type, count]) => (
                    <span key={type} className="text-xs font-semibold px-3 py-1.5 rounded-full bg-gray-800 border border-gray-700 text-gray-300">
                      {TYPE_LABELS[type] || type}: <span className="text-sky-400">{count}</span>
                    </span>
                  ))}
                </div>
              )
            })()}
          </div>
        )
      })()}

      <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
        <div className="p-4 border-b border-gray-800 flex justify-between items-center flex-wrap gap-3">
          <h2 className="font-semibold">Акты за день</h2>
          <div className="flex items-center gap-3">
            <span className="text-sm text-gray-400">{selectedDate === today ? 'Сегодня' : 'Выбран день'}: {selectedDate}</span>
            <input
              type="date"
              value={selectedDate}
              onChange={(e) => setSelectedDate(e.target.value || today)}
              className="bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-sm text-gray-200"
            />
            <Link to="/acts" className="text-sm text-sky-400 hover:underline">Все акты</Link>
          </div>
        </div>
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-gray-500 border-b border-gray-800">
              <th className="p-3 font-medium">Номер</th>
              <th className="p-3 font-medium">Тип</th>
              <th className="p-3 font-medium">Инженер</th>
              <th className="p-3 font-medium">Статус</th>
            </tr>
          </thead>
          <tbody>
            {recent.map((act) => (
              <tr key={act.id} className="border-b border-gray-800/50 hover:bg-gray-800/50">
                <td className="p-3">
                  <Link to={`/acts/${act.id}`} className="text-sky-400 hover:underline">{act.act_number}</Link>
                </td>
                <td className="p-3 text-gray-400">{actTypeRu(act.act_type)}</td>
                <td className="p-3 text-gray-400">{act.engineer_id || '-'}</td>
                <td className="p-3">
                  <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${statusColor(act.status)}`}>
                    {statusRu(act.status)}
                  </span>
                </td>
              </tr>
            ))}
            {error && (
              <tr><td colSpan={4} className="p-6 text-center text-red-400">{error}</td></tr>
            )}
            {!error && !recent.length && (
              <tr><td colSpan={4} className="p-6 text-center text-gray-500">Нет данных</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
