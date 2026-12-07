import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api } from '../api/client'
import Pager from '../components/Pager'
import { statusColor, statusRu } from '../constants'


export default function ErrorsPage() {
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(true)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [total, setTotal] = useState(0)

  useEffect(() => {
    setLoading(true)
    api.getActs({ status: 'ERROR', page, limit: pageSize })
      .then((d) => {
        setItems(d.items || [])
        setTotal(d.total || 0)
      })
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [page, pageSize])

  const totalPages = Math.max(1, Math.ceil(total / pageSize))
  const currentPage = Math.min(page, totalPages)

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <h1 className="text-xl font-bold">Ошибки обработки</h1>
        <label className="text-sm text-gray-400">
          На странице:
          <select
            value={pageSize}
            onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1) }}
            className="ml-2 bg-gray-900 border border-gray-800 rounded-lg px-2 py-1.5 text-sm text-gray-200"
          >
            {[10, 20, 50].map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </label>
      </div>

      <div className="bg-yellow-950/30 border border-yellow-900/50 rounded-xl p-4 text-sm text-yellow-200">
        Здесь акты, которые не удалось обработать: нейросеть недоступна, фото некорректное или распознавание упало с ошибкой.
        Откройте акт при необходимости — после исправления причины попросите инженера отправить фото заново.
      </div>

      <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm min-w-[680px]">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="p-3 font-medium">#</th>
                <th className="p-3 font-medium">Запрос</th>
                <th className="p-3 font-medium">Статус</th>
                <th className="p-3 font-medium">Причины</th>
                <th className="p-3 font-medium">Дата</th>
              </tr>
            </thead>
            <tbody>
              {loading && (
                <tr><td colSpan={5} className="p-6 text-center text-gray-500">Загрузка...</td></tr>
              )}
              {!loading && items.map((act) => (
                <tr key={act.id} className="border-b border-gray-800/50 hover:bg-gray-800/50">
                  <td className="p-3 text-gray-500">{act.id}</td>
                  <td className="p-3">
                    <Link to={`/acts/${act.id}`} className="text-sky-400 hover:underline">{act.request_id || act.act_number || '-'}</Link>
                  </td>
                  <td className="p-3">
                    <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${statusColor(act.status)}`}>{statusRu(act.status)}</span>
                  </td>
                  <td className="p-3 text-xs text-gray-400 max-w-xs">
                    {(act.rejection_reasons || []).join('; ') || '—'}
                  </td>
                  <td className="p-3 text-gray-500 text-xs">{act.created_at?.slice(0, 16).replace('T', ' ')}</td>
                </tr>
              ))}
              {!loading && !items.length && (
                <tr><td colSpan={5} className="p-6 text-center text-gray-500">Ошибок нет — это хорошо</td></tr>
              )}
            </tbody>
          </table>
        </div>
        <Pager page={currentPage} totalPages={totalPages} onChange={setPage} />
      </div>
    </div>
  )
}