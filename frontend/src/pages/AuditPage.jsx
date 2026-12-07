import { useEffect, useState } from 'react'
import { api } from '../api/client'
import Pager from '../components/Pager'

const ACTION_HINT = {
  'POST /auth/login': 'вход',
  'GET /acts/{act_id}': 'просмотр акта',
  'GET /acts/images/{filename}': 'просмотр фото',
  'GET /analytics/export': 'выгрузка',
  'POST /acts/{act_id}/correct': 'исправление акта',
  'POST /users': 'создание пользователя',
  'DELETE /users/{username}': 'удаление пользователя',
}

export default function AuditPage() {
  const [items, setItems] = useState([])
  const [loading, setLoading] = useState(true)
  const [page, setPage] = useState(1)
  const [total, setTotal] = useState(0)
  const [filters, setFilters] = useState({ username: '', action: '', date_from: '', date_to: '' })
  const pageSize = 50

  useEffect(() => {
    setLoading(true)
    api.getAudit({ page, limit: pageSize, ...filters })
      .then((d) => { setItems(d.items || []); setTotal(d.total || 0) })
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [page, filters])

  const totalPages = Math.max(1, Math.ceil(total / pageSize))
  const set = (key) => (e) => { setFilters({ ...filters, [key]: e.target.value }); setPage(1) }
  const inputCls = 'bg-gray-900 border border-gray-800 rounded-lg px-2 py-1.5 text-sm text-gray-200'

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-bold">Журнал действий</h1>
      <div className="bg-gray-900 border border-gray-800 rounded-xl p-4 text-sm text-gray-400">
        Входы, изменения данных и просмотр персональных данных (акты, фото, выгрузки). Тела запросов и пароли не записываются.
      </div>
      <div className="flex flex-wrap gap-3 items-end">
        <label className="text-sm text-gray-400">Пользователь
          <input value={filters.username} onChange={set('username')} className={`${inputCls} block mt-1`} />
        </label>
        <label className="text-sm text-gray-400">Действие
          <input value={filters.action} onChange={set('action')} placeholder="например /acts" className={`${inputCls} block mt-1`} />
        </label>
        <label className="text-sm text-gray-400">С
          <input type="date" value={filters.date_from} onChange={set('date_from')} className={`${inputCls} block mt-1`} />
        </label>
        <label className="text-sm text-gray-400">По
          <input type="date" value={filters.date_to} onChange={set('date_to')} className={`${inputCls} block mt-1`} />
        </label>
      </div>
      <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm min-w-[760px]">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="p-3 font-medium">Время</th>
                <th className="p-3 font-medium">Пользователь</th>
                <th className="p-3 font-medium">Действие</th>
                <th className="p-3 font-medium">Объект</th>
                <th className="p-3 font-medium">Результат</th>
                <th className="p-3 font-medium">IP</th>
              </tr>
            </thead>
            <tbody>
              {loading && <tr><td colSpan={6} className="p-6 text-center text-gray-500">Загрузка...</td></tr>}
              {!loading && items.map((r) => {
                const key = `${r.method} ${r.action}`
                return (
                  <tr key={r.id} className="border-b border-gray-800/50 hover:bg-gray-800/50">
                    <td className="p-3 text-gray-500 text-xs whitespace-nowrap">{r.ts?.slice(0, 19).replace('T', ' ')}</td>
                    <td className="p-3">{r.username || '—'} <span className="text-xs text-gray-500">{r.role}</span></td>
                    <td className="p-3">
                      <span className="text-xs text-gray-300">{key}</span>
                      {ACTION_HINT[key] && <span className="ml-2 text-xs text-sky-400">{ACTION_HINT[key]}</span>}
                    </td>
                    <td className="p-3 text-gray-400 text-xs">{r.object_id || '—'}</td>
                    <td className={`p-3 text-xs ${r.success ? 'text-emerald-400' : 'text-red-400'}`}>{r.status_code}</td>
                    <td className="p-3 text-gray-500 text-xs">{r.ip || '—'}</td>
                  </tr>
                )
              })}
              {!loading && !items.length && <tr><td colSpan={6} className="p-6 text-center text-gray-500">Записей нет</td></tr>}
            </tbody>
          </table>
        </div>
        <Pager page={Math.min(page, totalPages)} totalPages={totalPages} onChange={setPage} />
      </div>
    </div>
  )
}
