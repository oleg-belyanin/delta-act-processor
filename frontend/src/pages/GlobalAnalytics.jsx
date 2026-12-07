import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api } from '../api/client'
import {
  Chart as ChartJS, CategoryScale, LinearScale, BarElement, PointElement, LineElement, ArcElement, Title, Tooltip, Legend
} from 'chart.js'
import { Bar, Pie, Line } from 'react-chartjs-2'

ChartJS.register(CategoryScale, LinearScale, BarElement, PointElement, LineElement, ArcElement, Title, Tooltip, Legend)

const chartOptions = {
  responsive: true,
  plugins: { legend: { labels: { color: '#94a3b8' } } },
  scales: {
    x: { ticks: { color: '#64748b' }, grid: { color: '#1f2937' } },
    y: { ticks: { color: '#64748b' }, grid: { color: '#1f2937' } },
  },
}

export default function GlobalAnalytics() {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const ctrl = new AbortController()
    api.getAnalytics({ signal: ctrl.signal })
      .then((d) => { if (!ctrl.signal.aborted) setData(d) })
      .catch((e) => { if (!ctrl.signal.aborted) setError(e.message || 'Ошибка загрузки') })
    return () => ctrl.abort()
  }, [])

  if (error) return <div className="text-red-400 p-8 text-center">{error}</div>
  if (!data) return <div className="text-gray-400 p-8 text-center">Загрузка...</div>

  const statusData = {
    labels: ['Принято', 'На проверке', 'Отклонено', 'Ошибка'],
    datasets: [{
      data: [data.by_status?.ACCEPTED || 0, data.by_status?.PENDING_REVIEW || 0, data.by_status?.REJECTED || 0, data.by_status?.ERROR || 0],
      backgroundColor: ['#22c55e', '#eab308', '#ef4444', '#f97316'],
    }],
  }

  const engineerData = {
    labels: (data.by_engineer || []).map((e) => e.engineer_id),
    datasets: [{
      label: 'Процент брака',
      data: (data.by_engineer || []).map((e) => e.rejected_percent || 0),
      backgroundColor: '#38bdf8',
    }],
  }

  const trendData = {
    labels: (data.trend || []).map((t) => t.date),
    datasets: [
      { label: 'Принято', data: (data.trend || []).map((t) => t.accepted), borderColor: '#22c55e', backgroundColor: '#22c55e33' },
      { label: 'Отклонено', data: (data.trend || []).map((t) => t.rejected), borderColor: '#ef4444', backgroundColor: '#ef444433' },
    ],
  }

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-bold">Аналитика</h1>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <h3 className="text-sm font-semibold text-gray-400 mb-4">Распределение по статусам</h3>
          <div className="max-w-xs mx-auto"><Pie data={statusData} /></div>
        </div>
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <h3 className="text-sm font-semibold text-gray-400 mb-4">Брак по инженерам (%)</h3>
          <Bar data={engineerData} options={chartOptions} />
        </div>
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5 lg:col-span-2">
          <h3 className="text-sm font-semibold text-gray-400 mb-4">Динамика по дням</h3>
          <Line data={trendData} options={chartOptions} />
        </div>
      </div>
      {(data.by_engineer || []).length > 0 && (
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <h3 className="text-sm font-semibold text-gray-400 mb-3">Рейтинг инженеров</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-sm min-w-[480px]">
              <thead>
                <tr className="text-left text-gray-500 border-b border-gray-800">
                  <th className="p-2">Инженер</th>
                  <th className="p-2">Всего актов</th>
                  <th className="p-2">% брака</th>
                  <th className="p-2">Ср. уверенность</th>
                </tr>
              </thead>
              <tbody>
                {(data.by_engineer || []).map((e) => (
                  <tr key={e.engineer_id} className="border-b border-gray-800/50">
                    <td className="p-2">
                      <Link to={`/engineers/${e.engineer_id}`} className="text-sky-400 hover:underline">{e.engineer_id}</Link>
                    </td>
                    <td className="p-2">{e.total}</td>
                    <td className="p-2 text-red-400">{Number(e.rejected_percent ?? 0).toFixed(1)}%</td>
                    <td className="p-2">{e.avg_confidence ? `${(Number(e.avg_confidence) * 100).toFixed(0)}%` : '-'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
