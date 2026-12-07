import { useEffect, useState } from 'react'
import { useParams } from 'react-router'
import { api } from '../api/client'
import StatCard from '../components/StatCard'

export default function EngineerAnalytics() {
  const { id } = useParams()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const ctrl = new AbortController()
    setError('')
    api.getEngineerAnalytics(id, { signal: ctrl.signal })
      .then((d) => { if (!ctrl.signal.aborted) setData(d) })
      .catch((e) => { if (!ctrl.signal.aborted) setError(e.message || 'Ошибка загрузки') })
    return () => ctrl.abort()
  }, [id])

  if (error) return <div className="text-red-400 p-8 text-center">{error}</div>
  if (!data) return <div className="text-gray-400 p-8 text-center">Загрузка...</div>

  const commonErrors = Array.isArray(data.common_errors) ? data.common_errors : []

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-bold">Инженер {id}</h1>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <StatCard color="text-sky-400" label="Всего актов" value={data.total} />
        <StatCard label="% брака" value={`${Number(data.rejected_percent ?? 0).toFixed(1)}%`} color="text-red-400" />
        <StatCard color="text-sky-400" label="Ср. уверенность" value={data.avg_confidence ? `${(Number(data.avg_confidence) * 100).toFixed(0)}%` : '-'} />
      </div>
      {commonErrors.length > 0 && (
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5">
          <h3 className="text-sm font-semibold text-gray-400 mb-3">Типичные ошибки</h3>
          <ul className="list-disc list-inside space-y-1 text-sm text-gray-300">
            {commonErrors.map((e, i) => <li key={i}>{typeof e === 'object' && e !== null ? (e.message || JSON.stringify(e)) : String(e)}</li>)}
          </ul>
        </div>
      )}
    </div>
  )
}

