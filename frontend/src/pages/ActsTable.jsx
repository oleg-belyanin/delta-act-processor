import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api } from '../api/client'
import { actTypeRu, statusColor, statusRu } from '../constants'

export default function ActsTable() {
  const [searchParams, setSearchParams] = useSearchParams()
  const [data, setData] = useState({ items: [], total: 0 })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  // локальное поле ввода — дебаунсим перед тем, как писать в query (иначе запрос на каждый символ)
  const [searchInput, setSearchInput] = useState(searchParams.get('q') || '')

  const status = searchParams.get('status') || ''
  const actType = searchParams.get('act_type') || ''
  const q = searchParams.get('q') || ''
  const createdFrom = searchParams.get('created_from') || ''
  const createdTo = searchParams.get('created_to') || ''
  const page = Math.max(1, parseInt(searchParams.get('page') || '1', 10) || 1)
  const limit = Math.max(1, parseInt(searchParams.get('limit') || '20', 10) || 20)

  // дебаунс поиска
  useEffect(() => {
    const t = setTimeout(() => {
      if (searchInput !== q) setFilter('q', searchInput)
    }, 350)
    return () => clearTimeout(t)
  }, [searchInput])

  useEffect(() => {
    setLoading(true)
    setError('')
    const ctrl = new AbortController()
    api.getActs(
      { status, act_type: actType, page, limit, q, created_from: createdFrom, created_to: createdTo },
      { signal: ctrl.signal }
    )
      .then((d) => { if (!ctrl.signal.aborted) setData(d) })
      .catch((e) => { if (!ctrl.signal.aborted) setError(e.message || 'Ошибка загрузки') })
      .finally(() => { if (!ctrl.signal.aborted) setLoading(false) })
    return () => ctrl.abort()
  }, [status, actType, q, createdFrom, createdTo, page, limit])

  const setFilter = (key, val) => {
    const p = new URLSearchParams(searchParams)
    if (val) p.set(key, val); else p.delete(key)
    if (key !== 'page') p.set('page', '1')
    setSearchParams(p)
  }

  const totalPages = Math.max(1, Math.ceil(data.total / limit))

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-bold">Акты</h1>

      <div className="flex gap-3 flex-wrap items-center">
        {['', 'ACCEPTED', 'PENDING_REVIEW', 'REJECTED', 'ERROR'].map((s) => (
          <button
            key={s}
            onClick={() => setFilter('status', s)}
            className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
              status === s ? 'bg-sky-900/40 text-sky-300' : 'bg-gray-900 text-gray-400 border border-gray-800 hover:bg-gray-800'
            }`}
          >
            {s ? statusRu(s) : 'Все'}
          </button>
        ))}
        <select
          value={actType}
          onChange={(e) => setFilter('act_type', e.target.value)}
          className="bg-gray-900 border border-gray-800 rounded-lg px-2 py-1.5 text-sm text-gray-200"
          title="Тип акта"
        >
          <option value="">Все типы</option>
          <option value="service_delta">СЗ Дельта</option>
          <option value="service_rustelecom">СЗ Рустелеком</option>
          <option value="reglament_delta">РЗ Дельта</option>
          <option value="reglament_rustelecom">РЗ Рустелеком</option>
        </select>
        <input
          type="text"
          placeholder="Поиск: номер, инженер, клиент"
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          className="bg-gray-900 border border-gray-800 rounded-lg px-3 py-1.5 text-sm text-gray-200 w-56"
        />
        <label className="text-sm text-gray-400 flex items-center gap-1">
          От
          <input type="date" value={createdFrom} onChange={(e) => setFilter('created_from', e.target.value)} className="bg-gray-900 border border-gray-800 rounded-lg px-2 py-1.5 text-sm text-gray-200" />
        </label>
        <label className="text-sm text-gray-400 flex items-center gap-1">
          До
          <input type="date" value={createdTo} onChange={(e) => setFilter('created_to', e.target.value)} className="bg-gray-900 border border-gray-800 rounded-lg px-2 py-1.5 text-sm text-gray-200" />
        </label>
        <label className="ml-auto text-sm text-gray-400">
          Показывать:
          <select
            value={limit}
            onChange={(e) => setFilter('limit', e.target.value)}
            className="ml-2 bg-gray-900 border border-gray-800 rounded-lg px-2 py-1.5 text-sm text-gray-200"
          >
            {[10, 20, 50, 100].map((n) => (
              <option key={n} value={n}>{n}</option>
            ))}
          </select>
          <span className="ml-1">строк</span>
        </label>
      </div>

      <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm min-w-[720px]">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="p-3 font-medium">#</th>
                <th className="p-3 font-medium">Номер</th>
                <th className="p-3 font-medium">Тип</th>
                <th className="p-3 font-medium">Инженер</th>
                <th className="p-3 font-medium">Статус</th>
                <th className="p-3 font-medium">Дата</th>
              </tr>
            </thead>
            <tbody>
              {loading && (
                <tr><td colSpan={6} className="p-6 text-center text-gray-500">Загрузка...</td></tr>
              )}
              {!loading && error && (
                <tr><td colSpan={6} className="p-6 text-center text-red-400">{error}</td></tr>
              )}
              {!loading && !error && data.items.map((act) => (
                <tr key={act.id} className="border-b border-gray-800/50 hover:bg-gray-800/50">
                  <td className="p-3 text-gray-500">{act.id}</td>
                  <td className="p-3">
                    <Link to={`/acts/${act.id}`} className="text-sky-400 hover:underline">{act.act_number || '-'}</Link>
                  </td>
                  <td className="p-3 text-gray-400">{actTypeRu(act.act_type)}</td>
                  <td className="p-3 text-gray-400">{act.engineer_id || '-'}</td>
                  <td className="p-3">
                    <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${statusColor(act.status)}`}>{statusRu(act.status)}</span>
                  </td>
                  <td className="p-3 text-gray-500 text-xs">{act.created_at?.slice(0, 10)}</td>
                </tr>
              ))}
              {!loading && !error && !data.items.length && (
                <tr><td colSpan={6} className="p-6 text-center text-gray-500">Нет актов</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {totalPages > 1 && (
        <div className="flex gap-2 justify-center items-center">
          {(() => {
            // окно страниц: первая, последняя, текущая ±2 — не рисуем тысячи кнопок
            const pages = new Set([1, totalPages, page - 2, page - 1, page, page + 1, page + 2])
            const list = [...pages].filter((p) => p >= 1 && p <= totalPages).sort((a, b) => a - b)
            const out = []
            let prev = 0
            for (const p of list) {
              if (prev && p - prev > 1) out.push(<span key={`gap-${p}`} className="text-gray-600 px-1">…</span>)
              out.push(
                <button
                  key={p}
                  onClick={() => setFilter('page', p.toString())}
                  className={`w-8 h-8 rounded-lg text-sm font-medium ${
                    page === p ? 'bg-sky-600 text-white' : 'bg-gray-900 text-gray-400 border border-gray-800 hover:bg-gray-800'
                  }`}
                >
                  {p}
                </button>
              )
              prev = p
            }
            return out
          })()}
        </div>
      )}
    </div>
  )
}
