import { useEffect, useState } from 'react'
import { useParams, useNavigate, Link } from 'react-router'
import { api } from '../api/client'
import { statusColor, statusRu } from '../constants'
import ZoomModal from '../components/ZoomModal'
import { numOrNull } from '../utils/numbers'

const FIELD_LABELS = {
  act_type: 'Тип акта',
  form_kind: 'Форма',
  form_number: 'Номер формы',
  act_number: 'Заказ-наряд №',
  contract_number: 'Договор №',
  contract_date: 'Дата договора',
  city: 'Город',
  date: 'Дата',
  client: 'Заказчик',
  object_number: 'Номер объекта',
  contact_phone: 'Контактный телефон',
  address: 'Адрес объекта',
  customer_person_name: 'Заказчик — в лице',
  executor_org: 'Исполнитель (Подрядчик)',
  executor_person_name: 'Исполнитель — в лице',
  // поля Формы-13 — для актов, распознанных до перехода на Форму-15
  customer_person_position: 'Должность заказчика',
  system_details: 'Детализация системы',
  system_details_other: 'Другое (система)',
  work_category: 'Категория работ',
  work_category_other: 'Другое (категория)',
  items: 'Таблица работ',
  grand_total: 'Итого',
  completed_works: 'Выполненные работы',
  executor_name: 'Исполнитель (ФИО)',
  executor_signature_present: 'Подпись исполнителя',
  customer_name: 'Заказчик (ФИО)',
  customer_signature_present: 'Подпись заказчика',
  stamp_present: 'Печать',
  stamp_absent_note_present: 'Отметка «печать отсутствует»',
  work_description: 'Описание работ',
  work_volume: 'Объём работ',
  field_issues: 'Поля, требующие проверки',
  image_quality_issues: 'Качество фото (подсказка, на статус не влияет)',
  image: 'Качество фото',
}

const SCALAR_FIELDS = [
  'act_type', 'form_kind', 'form_number', 'act_number', 'date',
  'contract_number', 'contract_date', 'city', 'object_number',
  'client', 'customer_person_name', 'contact_phone', 'address',
  'executor_org', 'executor_person_name',
  'grand_total',
  'executor_name', 'customer_name',
]

const BOOL_FIELDS = [
  'executor_signature_present', 'customer_signature_present', 'stamp_present',
]

const EMPTY_ITEM = { code: '', name: '', unit: '', price: '', quantity: '', total: '' }

const EDITABLE_STATUSES = ['PENDING_REVIEW', 'REJECTED', 'RECOGNIZED']

export default function ActDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [act, setAct] = useState(null)
  const [imageUrl, setImageUrl] = useState('')
  const [loading, setLoading] = useState(true)
  const [corrections, setCorrections] = useState({})
  const [items, setItems] = useState([{ ...EMPTY_ITEM }])
  const [saving, setSaving] = useState(false)
  const [zoomOpen, setZoomOpen] = useState(false)
  const [error, setError] = useState('')
  const [toast, setToast] = useState(null)

  useEffect(() => {
    // сбрасываем состояние при смене акта, чтобы не сохранить правки не в тот акт
    setLoading(true)
    setError('')
    setAct(null)
    setCorrections({})
    setItems([{ ...EMPTY_ITEM }])
    const ctrl = new AbortController()
    api.getActDetail(id, { signal: ctrl.signal })
      .then((d) => {
        if (ctrl.signal.aborted) return
        setAct(d)
        const base = { ...(d.recognized_data || {}), ...(d.operator_corrections || {}) }
        setCorrections(base)
        const it = base.items
        setItems(Array.isArray(it) && it.length ? it.map((x) => ({ ...EMPTY_ITEM, ...x })) : [{ ...EMPTY_ITEM }])
      })
      .catch((e) => { if (!ctrl.signal.aborted) setError(e.message || 'Ошибка загрузки') })
      .finally(() => { if (!ctrl.signal.aborted) setLoading(false) })
    return () => ctrl.abort()
  }, [id])

  useEffect(() => {
    if (!act?.image_path) return
    let objectUrl = ''
    api.getProtectedBlob(act.image_path)
      .then((blob) => { objectUrl = URL.createObjectURL(blob); setImageUrl(objectUrl) })
      .catch(() => setImageUrl(''))
    return () => { if (objectUrl) URL.revokeObjectURL(objectUrl) }
  }, [act?.image_path])

  const buildPayload = () => {
    const out = {}
    for (const f of SCALAR_FIELDS) {
      const v = corrections[f]
      if (v === undefined) continue
      out[f] = (f === 'grand_total' || f === 'work_volume') ? numOrNull(v) : (v === '' ? null : v)
    }
    for (const f of BOOL_FIELDS) {
      const v = corrections[f]
      out[f] = v === true || v === 'true' ? true : v === false || v === 'false' ? false : null
    }
    out.items = items
      .map((it) => ({
        code: it.code || null,
        name: it.name || null,
        unit: it.unit || null,
        price: numOrNull(it.price),
        quantity: numOrNull(it.quantity),
        total: numOrNull(it.total),
      }))
      .filter((it) => Object.values(it).some((v) => v !== null))
    return out
  }

  const handleCorrect = async (action) => {
    setSaving(true)
    try {
      const result = await api.correctAct(id, buildPayload(), action)
      setToast({ type: 'ok', message: result.message || 'Готово' })
      setTimeout(() => navigate('/acts'), 1500)
    } catch (err) {
      setToast({ type: 'error', message: err.message || 'Ошибка сохранения' })
    } finally {
      setSaving(false)
    }
  }

  if (loading) return <div className="text-gray-400 p-8 text-center">Загрузка...</div>
  if (error) {
    return (
      <div className="p-8 text-center space-y-3">
        <div className="text-red-400">{error}</div>
        <Link to="/acts" className="text-sm text-sky-400 hover:underline">← Назад к списку</Link>
      </div>
    )
  }
  if (!act) return null

  const vr = act.validation_result || {}
  const issues = Array.isArray(vr.issues) ? vr.issues : []
  const comparisonIssues = Array.isArray(vr.comparison_issues) ? vr.comparison_issues : []
  const rejectionReasons = Array.isArray(act.rejection_reasons) ? act.rejection_reasons : []
  const editable = EDITABLE_STATUSES.includes(act.status)

  return (
    <div className="space-y-6 max-w-4xl">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <Link to="/acts" className="text-sm text-sky-400 hover:underline">← Назад к списку</Link>
        <div className="flex items-center gap-2">
          {act.prev_id && (
            <Link to={`/acts/${act.prev_id}`} className="px-3 py-1.5 bg-gray-800 border border-gray-700 hover:bg-gray-700 rounded-lg text-xs text-gray-300 transition-colors">← Новее</Link>
          )}
          {act.next_id && (
            <Link to={`/acts/${act.next_id}`} className="px-3 py-1.5 bg-gray-800 border border-gray-700 hover:bg-gray-700 rounded-lg text-xs text-gray-300 transition-colors">Старее →</Link>
          )}
          <span className={`text-xs font-semibold px-3 py-1 rounded-full ${statusColor(act.status)}`}>{statusRu(act.status)}</span>
        </div>
      </div>

      <h1 className="text-xl font-bold">Акт #{act.id}{act.act_number ? ` · ${act.act_number}` : ''}</h1>

      {act.image_path && imageUrl && (
        <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden cursor-zoom-in" onClick={() => setZoomOpen(true)}>
          <img src={imageUrl} alt="Фото акта" className="max-h-96 w-full object-contain bg-black" />
          <div className="px-3 py-2 text-xs text-gray-500 text-center">Кликните по фото для увеличения</div>
        </div>
      )}

      {(issues.length > 0 || comparisonIssues.length > 0 || rejectionReasons.length > 0) && (
        <div className="bg-yellow-950/30 border border-yellow-900/60 rounded-xl p-5">
          <h3 className="font-semibold text-yellow-400 mb-2">Что нужно проверить или исправить</h3>
          <ul className="list-disc list-inside space-y-1 text-sm text-yellow-200">
            {/* issues уже включает причины и сверку; отдельные списки — только для старых актов без issues */}
            {issues.length === 0 && rejectionReasons.map((r, i) => <li key={`r-${i}`}>{typeof r === 'object' ? (r.message || JSON.stringify(r)) : String(r)}</li>)}
            {issues.map((it, i) => (
              <li key={`i-${i}`}>
                {it.field && FIELD_LABELS[it.field] ? `${FIELD_LABELS[it.field]}: ` : ''}{it.message || String(it)}
              </li>
            ))}
            {issues.length === 0 && comparisonIssues.map((it, i) => (
              <li key={`c-${i}`}>
                {it.field && FIELD_LABELS[it.field] ? `${FIELD_LABELS[it.field]}: ` : ''}{it.message}
                {it.recognized_value !== undefined && it.expected_value !== undefined ? ` (фото: ${it.recognized_value ?? '—'}, заявка: ${it.expected_value ?? '—'})` : ''}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4">
        <FieldTable title="Распознано (нейросеть)" data={act.recognized_data || {}} />
        <FieldTable title="Данные Стройбата (сохранено, строгая сверка будет добавлена позже)" data={act.stroybat_data || {}} />
      </div>

      {editable && (
        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5 space-y-4">
          <h2 className="font-semibold">Корректировка</h2>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            {SCALAR_FIELDS.map((f) => (
              <div key={f} className={f === 'address' || f === 'completed_works' || f === 'work_description' ? 'sm:col-span-2' : ''}>
                <label className="block text-xs text-gray-500 mb-1">{FIELD_LABELS[f] || f}</label>
                {f === 'completed_works' || f === 'work_description' ? (
                  <textarea
                    value={corrections[f] ?? ''}
                    onChange={(e) => setCorrections({ ...corrections, [f]: e.target.value })}
                    className="w-full px-3 py-2 bg-gray-800 border border-gray-700 rounded-lg text-gray-100 outline-none focus:border-sky-500 text-sm min-h-[60px]"
                  />
                ) : (
                  <input
                    type="text"
                    value={corrections[f] ?? ''}
                    onChange={(e) => setCorrections({ ...corrections, [f]: e.target.value })}
                    className="w-full px-3 py-2 bg-gray-800 border border-gray-700 rounded-lg text-gray-100 outline-none focus:border-sky-500 text-sm"
                  />
                )}
              </div>
            ))}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {BOOL_FIELDS.map((f) => (
              <div key={f}>
                <label className="block text-xs text-gray-500 mb-1">{FIELD_LABELS[f] || f}</label>
                <select
                  value={corrections[f] === true ? 'true' : corrections[f] === false ? 'false' : corrections[f] ?? ''}
                  onChange={(e) => setCorrections({ ...corrections, [f]: e.target.value })}
                  className="w-full px-3 py-2 bg-gray-800 border border-gray-700 rounded-lg text-gray-100 outline-none focus:border-sky-500 text-sm"
                >
                  <option value="">—</option>
                  <option value="true">есть</option>
                  <option value="false">нет</option>
                </select>
              </div>
            ))}
          </div>

          <div>
            <label className="block text-xs text-gray-500 mb-2">{FIELD_LABELS.items}</label>
            <div className="overflow-x-auto">
              <div className="space-y-2 min-w-[640px]">
                {items.map((it, idx) => (
                  <div key={idx} className="grid grid-cols-[0.9fr_1.6fr_0.5fr_0.6fr_0.5fr_0.6fr_auto] gap-2 items-center">
                    {['code', 'name', 'unit', 'price', 'quantity', 'total'].map((k) => (
                      <input
                        key={k}
                        placeholder={{ code: 'Код', name: 'Наименование', unit: 'Ед.', price: 'Цена', quantity: 'Кол-во', total: 'Сумма' }[k]}
                        value={it[k] ?? ''}
                        onChange={(e) => setItems(items.map((x, i) => (i === idx ? { ...x, [k]: e.target.value } : x)))}
                        className="px-3 py-2 bg-gray-800 border border-gray-700 rounded-lg text-gray-100 outline-none focus:border-sky-500 text-sm"
                      />
                    ))}
                    <button onClick={() => setItems(items.filter((_, i) => i !== idx))} className="text-red-400 hover:text-red-300 font-bold">✕</button>
                  </div>
                ))}
              </div>
            </div>
            <button onClick={() => setItems([...items, { ...EMPTY_ITEM }])} className="mt-2 text-sm text-sky-400 hover:underline">+ Добавить строку</button>
          </div>

          <div className="flex gap-3 pt-2">
            <button onClick={() => handleCorrect('approve')} disabled={saving} className="px-4 py-2 bg-green-700 hover:bg-green-600 disabled:opacity-50 rounded-lg text-sm font-semibold transition-colors">
              {saving ? 'Сохранение...' : 'Принять'}
            </button>
            <button onClick={() => handleCorrect('reject')} disabled={saving} className="px-4 py-2 bg-red-700 hover:bg-red-600 disabled:opacity-50 rounded-lg text-sm font-semibold transition-colors">
              {saving ? 'Сохранение...' : 'Отклонить'}
            </button>
          </div>
        </div>
      )}

      {zoomOpen && <ZoomModal url={imageUrl} title={act.act_number || `Акт #${act.id}`} onClose={() => setZoomOpen(false)} />}

      {toast && (
        <div className={`fixed bottom-4 right-4 rounded-xl border px-4 py-3 shadow-xl text-sm ${toast.type === 'error' ? 'bg-red-950 border-red-800 text-red-200' : 'bg-green-950 border-green-800 text-green-200'}`}>
          {toast.message}
        </div>
      )}
    </div>
  )
}

function formatVal(k, v) {
  if (typeof v === 'boolean') return v ? 'Да' : 'Нет'
  if (Array.isArray(v)) return v.join(', ')
  return String(v)
}

function FieldTable({ title, data }) {
  if (!data) return null
  const entries = Object.entries(data).filter(([k, v]) => v !== null && v !== undefined && k !== 'items' && k !== 'field_issues' && k !== 'image_quality_issues')
  const items = Array.isArray(data.items) ? data.items : []
  const fieldIssues = Array.isArray(data.field_issues) ? data.field_issues : []
  const qualityIssues = Array.isArray(data.image_quality_issues) ? data.image_quality_issues : []
  if (!entries.length && !items.length && !fieldIssues.length && !qualityIssues.length) return null
  return (
    <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
      <div className="px-4 py-3 border-b border-gray-800 text-sm font-semibold text-gray-400">{title}</div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm min-w-[320px]">
          <tbody>
            {entries.map(([k, v]) => (
              <tr key={k} className="border-b border-gray-800/50">
                <td className="px-4 py-2 text-gray-500 w-1/2">{FIELD_LABELS[k] || k}</td>
                <td className="px-4 py-2">{formatVal(k, v)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {items.length > 0 && (
        <div className="px-4 py-3 border-t border-gray-800 overflow-x-auto">
          <div className="text-xs text-gray-500 mb-2">{FIELD_LABELS.items}</div>
          <table className="w-full text-xs min-w-[480px]">
            <thead>
              <tr className="text-left text-gray-600 border-b border-gray-800">
                <th className="py-1 pr-2 font-medium">Код</th>
                <th className="py-1 pr-2 font-medium">Наименование</th>
                <th className="py-1 pr-2 font-medium">Ед.</th>
                <th className="py-1 pr-2 font-medium">Цена</th>
                <th className="py-1 pr-2 font-medium">Кол-во</th>
                <th className="py-1 font-medium">Сумма</th>
              </tr>
            </thead>
            <tbody>
              {items.map((it, i) => (
                <tr key={i} className="border-b border-gray-800/40">
                  <td className="py-1 pr-2">{it.code ?? '—'}</td>
                  <td className="py-1 pr-2">{it.name ?? '—'}</td>
                  <td className="py-1 pr-2">{it.unit ?? '—'}</td>
                  <td className="py-1 pr-2">{it.price ?? '—'}</td>
                  <td className="py-1 pr-2">{it.quantity ?? '—'}</td>
                  <td className="py-1">{it.total ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {fieldIssues.length > 0 && (
        <div className="px-4 py-3 border-t border-gray-800">
          <div className="text-xs text-gray-500 mb-1">{FIELD_LABELS.field_issues}</div>
          <ul className="list-disc list-inside text-xs text-yellow-300 space-y-1">
            {fieldIssues.map((issue, i) => <li key={i}>{issue.field ? `${FIELD_LABELS[issue.field] || issue.field}: ` : ''}{issue.message || issue.reason}</li>)}
          </ul>
        </div>
      )}
      {qualityIssues.length > 0 && (
        <div className="px-4 py-3 border-t border-gray-800">
          <div className="text-xs text-gray-500 mb-1">{FIELD_LABELS.image_quality_issues}</div>
          <ul className="list-disc list-inside text-xs text-gray-400 space-y-1">
            {qualityIssues.map((issue, i) => <li key={i}>{issue.message || issue.reason}</li>)}
          </ul>
        </div>
      )}
    </div>
  )
}
