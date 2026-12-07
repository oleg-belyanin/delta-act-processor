import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import Pager from '../components/Pager'
import ZoomModal from '../components/ZoomModal'
import { numOrNull } from '../utils/numbers'

// в разметке нечисловой ввод сохраняем как есть — его проверит сервер
const numOrNullKeep = (v) => numOrNull(v, { keepInvalid: true })

const EMPTY_ITEM = { code: null, name: null, unit: null, price: null, quantity: null, total: null }

// Статусы разметки
const STATUS_ORDER = ['missing', 'ai', 'draft', 'final']
const STATUS_META = {
  missing: { label: 'Нет разметки', badge: 'bg-gray-800 text-gray-400' },
  ai: { label: 'Нейронка', badge: 'bg-purple-900/50 text-purple-300' },
  draft: { label: 'Черновик', badge: 'bg-yellow-900/40 text-yellow-400' },
  final: { label: 'Готово', badge: 'bg-green-900/40 text-green-400' },
}

function statusMeta(status) {
  return STATUS_META[status] || STATUS_META.missing
}

const boolStr = (v) => (v === true ? 'true' : v === false ? 'false' : '')
const boolVal = (s) => (s === 'true' ? true : s === 'false' ? false : null)

function fieldStr(v) {
  return v === null || v === undefined ? '' : String(v)
}

function labelToForm(label) {
  const t = label?.target || {}
  return {
    act_number: fieldStr(t.act_number),
    contract_number: fieldStr(t.contract_number),
    contract_date: fieldStr(t.contract_date),
    city: fieldStr(t.city),
    date: fieldStr(t.date),
    client: fieldStr(t.client),
    object_number: fieldStr(t.object_number),
    contact_phone: fieldStr(t.contact_phone),
    address: fieldStr(t.address),
    customer_person_name: fieldStr(t.customer_person_name),
    executor_org: fieldStr(t.executor_org),
    executor_person_name: fieldStr(t.executor_person_name),
    items: (Array.isArray(t.items) && t.items.length ? t.items : [{ ...EMPTY_ITEM }]).map((it) => ({ ...EMPTY_ITEM, ...(it && typeof it === 'object' ? it : {}) })),
    grand_total: fieldStr(t.grand_total),
    executor_name: fieldStr(t.executor_name),
    customer_name: fieldStr(t.customer_name),
    executor_signature_present: boolStr(t.executor_signature_present),
    customer_signature_present: boolStr(t.customer_signature_present),
    stamp_present: boolStr(t.stamp_present),
    field_issues: Array.isArray(t.field_issues) ? t.field_issues : [],
  }
}

function formToLabel(label, form, status) {
  const t = {
    schema_version: 'form15_order_front_v1',
    act_type: 'service_order',
    form_kind: 'order_form15',
    form_number: '15',
    act_number: form.act_number || null,
    contract_number: form.contract_number || null,
    contract_date: form.contract_date || null,
    city: form.city || null,
    date: form.date || null,
    client: form.client || null,
    object_number: form.object_number || null,
    contact_phone: form.contact_phone || null,
    address: form.address || null,
    customer_person_name: form.customer_person_name || null,
    executor_org: form.executor_org || null,
    executor_person_name: form.executor_person_name || null,
    items: form.items.map((it) => ({
      code: it.code || null,
      name: it.name || null,
      unit: it.unit || null,
      price: numOrNullKeep(it.price),
      quantity: numOrNullKeep(it.quantity),
      total: numOrNullKeep(it.total),
    })),
    grand_total: numOrNullKeep(form.grand_total),
    executor_name: form.executor_name || null,
    customer_name: form.customer_name || null,
    executor_signature_present: boolVal(form.executor_signature_present),
    customer_signature_present: boolVal(form.customer_signature_present),
    stamp_present: boolVal(form.stamp_present),
    field_issues: Array.isArray(form.field_issues) ? form.field_issues : [],
  }
  const meta = {
    ...(label?.meta || {}),
    verified_by_human: true,
    used_for_training: status === 'final',
    status,
  }
  return { ...label, target: t, meta }
}

function PhotoImg({ filename, className, alt, onClick }) {
  const [url, setUrl] = useState('')
  useEffect(() => {
    let objectUrl = ''
    let cancelled = false
    api.getLabelImage(filename)
      .then((blob) => {
        if (cancelled) return
        objectUrl = URL.createObjectURL(blob)
        setUrl(objectUrl)
      })
      .catch(() => {})
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [filename])
  if (!url) return <div className={`${className} bg-black animate-pulse`} />
  return <img src={url} alt={alt} className={className} onClick={onClick} />
}

// Фото разметки грузится с авторизацией (blob), сам просмотрщик — общий компонент
function LabelZoom({ filename, onClose }) {
  const [url, setUrl] = useState('')
  useEffect(() => {
    let objectUrl = ''
    let cancelled = false
    api.getLabelImage(filename)
      .then((blob) => {
        if (cancelled) return
        objectUrl = URL.createObjectURL(blob)
        setUrl(objectUrl)
      })
      .catch(() => {})
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [filename])
  return <ZoomModal url={url} title={filename} onClose={onClose} />
}

export default function LabelingPage() {
  const [items, setItems] = useState([])
  const [current, setCurrent] = useState(null)
  const [label, setLabel] = useState(null)
  const [form, setForm] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [toast, setToast] = useState('')
  const [zoom, setZoom] = useState(null)
  const [filter, setFilter] = useState('all')
  const [sortBy, setSortBy] = useState('status') // status | name | label
  const [sortDir, setSortDir] = useState('asc') // asc | desc
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [prefilling, setPrefilling] = useState(false)
  const [prefillJob, setPrefillJob] = useState(null)

  const loadList = useCallback(() => {
    return api.getLabels()
      .then((d) => setItems(d.items || []))
      .catch((e) => setError(e.message))
  }, [])

  useEffect(() => {
    loadList().finally(() => setLoading(false))
  }, [loadList])

  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(''), 1600)
    return () => clearTimeout(t)
  }, [toast])

  useEffect(() => {
    if (!prefilling || !prefillJob?.job_id) return
    let cancelled = false

    const poll = async () => {
      try {
        const job = await api.getPrefillJob(prefillJob.job_id)
        if (cancelled) return
        setPrefillJob(job)
        if (job.status === 'completed' || job.status === 'failed') {
          const failedCount = job.failed?.length || 0
          if (job.status === 'failed') {
            setError(`Предразметка остановлена: ${job.error || 'неизвестная ошибка'}`)
          }
          setToast(`Готово: ${job.done}, пропущено: ${job.skipped}${failedCount ? `, ошибок: ${failedCount}` : ''}`)
          setPrefilling(false)
          loadList()
        }
      } catch (e) {
        if (cancelled) return
        setError(`Не удалось получить статус предразметки: ${e.message}`)
        setPrefilling(false)
      }
    }

    poll()
    const t = setInterval(poll, 2000)
    return () => {
      cancelled = true
      clearInterval(t)
    }
  }, [prefilling, prefillJob?.job_id, loadList])

  const openEditor = async (it) => {
    setError('')
    setCurrent(it)
    try {
      const data = await api.getLabel(it.label)
      setLabel(data)
      setForm(labelToForm(data))
    } catch (e) {
      setError(e.message)
    }
  }

  const backToList = () => {
    setCurrent(null)
    setLabel(null)
    setForm(null)
    loadList()
  }

  const prefill = async () => {
    setPrefilling(true)
    setError('')
    setPrefillJob(null)
    try {
      const job = await api.prefillLabels()
      setPrefillJob(job)
      setToast('Предразметка запущена')
    } catch (e) {
      setError(e.message)
      setPrefilling(false)
    }
  }

  const setField = (key, value) => setForm((f) => ({ ...f, [key]: value }))

  const updateItem = (idx, key, value) => {
    setForm((f) => ({
      ...f,
      items: f.items.map((it, i) => (i === idx ? { ...it, [key]: value } : it)),
    }))
  }

  const addItem = () => setForm((f) => ({ ...f, items: [...f.items, { ...EMPTY_ITEM }] }))
  const delItem = (idx) => setForm((f) => ({ ...f, items: f.items.filter((_, i) => i !== idx) }))

  const saveLabel = async (status = 'draft') => {
    if (!current || !form) return
    setSaving(true)
    setError('')
    try {
      const name = current.image.replace(/\.\w+$/, '') + '.json'
      await api.saveLabel(name, formToLabel(label, form, status))
      setToast(status === 'final' ? 'Финализировано' : 'Сохранено')
      backToList()
    } catch (e) {
      setError(e.message)
    } finally {
      setSaving(false)
    }
  }

  const inputCls = 'w-full px-3 py-2 bg-gray-800 border border-gray-700 rounded-lg text-gray-100 text-sm outline-none focus:border-sky-500'
  const labelCls = 'block text-xs text-gray-500 mb-1 font-medium'

  if (loading) return <div className="text-gray-400 p-8 text-center">Загрузка...</div>

  if (!current || !form) {
    const counts = items.reduce((acc, it) => {
      acc[it.status] = (acc[it.status] || 0) + 1
      return acc
    }, {})
    const filtered = items
      .filter((it) => filter === 'all' || it.status === filter)
    const sorted = [...filtered].sort((a, b) => {
      const dir = sortDir === 'asc' ? 1 : -1
      let primary = 0
      if (sortBy === 'name') primary = (a.image || '').localeCompare(b.image || '')
      else if (sortBy === 'label') primary = (a.label || '').localeCompare(b.label || '')
      else primary = STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status)
      if (primary !== 0) return primary * dir
      return (a.image || '').localeCompare(b.image || '')
    })
    const totalPages = Math.max(1, Math.ceil(sorted.length / pageSize))
    const currentPage = Math.min(page, totalPages)
    const pageItems = sorted.slice((currentPage - 1) * pageSize, currentPage * pageSize)

    const filterTabs = [
      ['all', 'Все', items.length],
      ['ai', 'Нейронка', counts.ai || 0],
      ['draft', 'Черновик', counts.draft || 0],
      ['final', 'Готово', counts.final || 0],
      ['missing', 'Нет разметки', counts.missing || 0],
    ]

    const processed = prefillJob ? (prefillJob.done || 0) + (prefillJob.skipped || 0) + (prefillJob.failed?.length || 0) : 0
    const total = prefillJob?.total || 0
    const failed = prefillJob?.failed || []

    return (
      <div className="space-y-5">
        <div className="flex items-center justify-between flex-wrap gap-3">
          <h1 className="text-xl font-bold">Разметка актов</h1>
          <div className="flex items-center gap-3 flex-wrap">
            <select
              value={sortBy}
              onChange={(e) => { setSortBy(e.target.value); setPage(1) }}
              className="bg-gray-900 border border-gray-800 rounded-lg px-2 py-1.5 text-sm text-gray-200"
              title="Поле сортировки"
            >
              <option value="status">По статусу</option>
              <option value="name">По имени фото</option>
              <option value="label">По имени разметки</option>
            </select>
            <button
              onClick={() => { setSortDir((v) => (v === 'asc' ? 'desc' : 'asc')); setPage(1) }}
              className="px-3 py-2 bg-gray-900 border border-gray-800 hover:bg-gray-800 rounded-lg text-sm text-gray-300 transition-colors"
              title="Направление сортировки"
            >
              {sortDir === 'asc' ? '↑' : '↓'}
            </button>
            <select
              value={pageSize}
              onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1) }}
              className="bg-gray-900 border border-gray-800 rounded-lg px-2 py-1.5 text-sm text-gray-200"
              title="Фото на странице"
            >
              {[10, 20, 50].map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </select>
            <button
              onClick={prefill}
              disabled={prefilling}
              className="px-4 py-2 bg-purple-700 hover:bg-purple-600 disabled:opacity-50 rounded-lg text-sm font-semibold transition-colors ml-auto"
            >
              {prefilling && total ? `Разметка ${processed}/${total}` : prefilling ? 'Разметка...' : 'Предразметка нейронкой'}
            </button>
          </div>
        </div>

        <div className="flex gap-2 flex-wrap">
          {filterTabs.map(([key, label, count]) => (
            <button
              key={key}
              onClick={() => setFilter(key)}
              className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors ${
                filter === key ? 'bg-sky-900/40 text-sky-300' : 'bg-gray-900 text-gray-400 border border-gray-800 hover:bg-gray-800'
              }`}
            >
              {label} <span className="text-xs opacity-70">({count})</span>
            </button>
          ))}
        </div>

        {error && <p className="text-red-400 text-sm">{error}</p>}

        {prefillJob && (
          <div className="bg-gray-900 border border-gray-800 rounded-xl p-4 space-y-3">
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <div>
                <p className="text-sm font-semibold text-gray-200">
                  Предразметка: {processed}/{total} обработано
                </p>
                <p className="text-xs text-gray-500 mt-1">
                  Готово: {prefillJob.done || 0}, пропущено: {prefillJob.skipped || 0}, ошибок: {failed.length}
                  {prefillJob.current ? ` · сейчас: ${prefillJob.current}` : ''}
                </p>
              </div>
              <span className={`text-xs font-semibold px-2 py-1 rounded-full ${prefillJob.status === 'completed' ? 'bg-green-900/40 text-green-300' : prefillJob.status === 'failed' ? 'bg-red-900/50 text-red-300' : 'bg-purple-900/40 text-purple-300'}`}>
                {prefillJob.status === 'completed' ? 'Завершено' : prefillJob.status === 'failed' ? 'Ошибка' : 'В работе'}
              </span>
            </div>
            {prefillJob.error && <p className="text-sm text-red-300">{prefillJob.error}</p>}
            {total > 0 && (
              <div className="h-2 bg-gray-800 rounded-full overflow-hidden">
                <div
                  className="h-full bg-purple-500 transition-all"
                  style={{ width: `${Math.min(100, Math.round((processed / total) * 100))}%` }}
                />
              </div>
            )}
            {failed.length > 0 && (
              <div className="bg-red-950/40 border border-red-900/60 rounded-lg p-3">
                <p className="text-sm font-semibold text-red-300 mb-2">Ошибки предразметки</p>
                <div className="space-y-1 max-h-40 overflow-auto">
                  {failed.map((f, idx) => (
                    <p key={`${f.image}-${idx}`} className="text-xs text-red-200 font-mono break-words">
                      {f.image}: {f.error}
                    </p>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-5 gap-4">
          {pageItems.map((it) => {
            const sm = statusMeta(it.status)
            return (
              <div
                key={it.image}
                className="bg-gray-900 border border-gray-800 hover:border-sky-500 transition-colors rounded-xl overflow-hidden"
              >
                <div onClick={() => setZoom(it.image)} className="cursor-zoom-in">
                  <PhotoImg
                    filename={it.image}
                    className="w-full h-40 object-cover bg-black"
                    alt={it.image}
                  />
                </div>
                <div className="px-3 py-2 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-gray-300 truncate">{it.image}</span>
                    <span className={`text-[10px] font-semibold px-2 py-0.5 rounded-full shrink-0 ${sm.badge}`}>
                      {sm.label}
                    </span>
                  </div>
                  <button
                    onClick={() => openEditor(it)}
                    className="w-full px-3 py-1.5 bg-sky-700 hover:bg-sky-600 rounded-lg text-sm font-semibold text-white transition-colors"
                  >
                    Открыть
                  </button>
                </div>
              </div>
            )
          })}
          {!pageItems.length && <p className="text-gray-500 col-span-full text-center py-8">Нет актов в этой категории</p>}
        </div>

        <Pager page={currentPage} totalPages={totalPages} onChange={setPage} className="" buttonClass="bg-gray-900 border-gray-800 hover:bg-gray-800" />

        {zoom && <LabelZoom filename={zoom} onClose={() => setZoom(null)} />}
        {toast && (
          <div className="fixed bottom-5 right-5 bg-green-900/90 text-green-300 rounded-lg px-4 py-3 font-semibold shadow-lg">
            {toast}
          </div>
        )}
      </div>
    )
  }

  return (
    <div className="space-y-5">
      <button onClick={backToList} className="text-sm text-sky-400 hover:underline">← Назад к списку</button>
      {error && <p className="text-red-400 text-sm">{error}</p>}

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden cursor-zoom-in" onClick={() => setZoom(current.image)}>
          <PhotoImg filename={current.image} className="w-full max-h-[85vh] object-contain bg-black" alt={current.image} />
          <div className="px-3 py-2 text-xs text-gray-500 text-center">Кликните по фото для увеличения</div>
        </div>

        <div className="bg-gray-900 border border-gray-800 rounded-xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="font-semibold text-gray-200">{current.image} — разметка</h2>
            <span className={`text-[11px] font-semibold px-2 py-0.5 rounded-full ${statusMeta(current.status).badge}`}>
              {statusMeta(current.status).label}
            </span>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>Заказ-наряд №</label>
              <input className={inputCls} value={form.act_number} placeholder="83-65769" onChange={(e) => setField('act_number', e.target.value)} />
            </div>
            <div>
              <label className={labelCls}>Дата (ДД.ММ.ГГГГ)</label>
              <input className={inputCls} value={form.date} placeholder="30.10.2026" onChange={(e) => setField('date', e.target.value)} />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>Договор №</label>
              <input className={inputCls} value={form.contract_number} onChange={(e) => setField('contract_number', e.target.value)} />
            </div>
            <div>
              <label className={labelCls}>Дата договора (ДД.ММ.ГГГГ)</label>
              <input className={inputCls} value={form.contract_date} onChange={(e) => setField('contract_date', e.target.value)} />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>Город (строка «г.»)</label>
              <input className={inputCls} value={form.city} onChange={(e) => setField('city', e.target.value)} />
            </div>
            <div>
              <label className={labelCls}>Номер объекта</label>
              <input className={inputCls} value={form.object_number} placeholder="137-8104" onChange={(e) => setField('object_number', e.target.value)} />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>Заказчик (ФИО / наименование)</label>
              <input className={inputCls} value={form.client} onChange={(e) => setField('client', e.target.value)} />
            </div>
            <div>
              <label className={labelCls}>Заказчик — в лице</label>
              <input className={inputCls} value={form.customer_person_name} onChange={(e) => setField('customer_person_name', e.target.value)} />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>Контактный телефон</label>
              <input className={inputCls} value={form.contact_phone} onChange={(e) => setField('contact_phone', e.target.value)} />
            </div>
            <div>
              <label className={labelCls}>Адрес объекта</label>
              <input className={inputCls} value={form.address} onChange={(e) => setField('address', e.target.value)} />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>Исполнитель (Подрядчик)</label>
              <input className={inputCls} value={form.executor_org} onChange={(e) => setField('executor_org', e.target.value)} />
            </div>
            <div>
              <label className={labelCls}>Исполнитель — в лице</label>
              <input className={inputCls} value={form.executor_person_name} onChange={(e) => setField('executor_person_name', e.target.value)} />
            </div>
          </div>

          <div>
            <label className={labelCls}>Таблица</label>
            <div className="space-y-2">
              <div className="grid grid-cols-[0.9fr_1.6fr_0.5fr_0.6fr_0.5fr_0.6fr_auto] gap-2 items-center">
                <span className="text-[11px] text-gray-500">Код</span>
                <span className="text-[11px] text-gray-500">Наименование</span>
                <span className="text-[11px] text-gray-500">Ед.</span>
                <span className="text-[11px] text-gray-500">Цена</span>
                <span className="text-[11px] text-gray-500">Кол-во</span>
                <span className="text-[11px] text-gray-500">Сумма</span>
                <span />
              </div>
              {form.items.map((it, idx) => (
                <div key={idx} className="grid grid-cols-[0.9fr_1.6fr_0.5fr_0.6fr_0.5fr_0.6fr_auto] gap-2 items-center">
                  <input className={inputCls} placeholder="Код" value={fieldStr(it.code)} onChange={(e) => updateItem(idx, 'code', e.target.value)} />
                  <input className={inputCls} placeholder="Наименование" value={fieldStr(it.name)} onChange={(e) => updateItem(idx, 'name', e.target.value)} />
                  <input className={inputCls} placeholder="Ед." value={fieldStr(it.unit)} onChange={(e) => updateItem(idx, 'unit', e.target.value)} />
                  <input className={inputCls} placeholder="Цена" value={fieldStr(it.price)} onChange={(e) => updateItem(idx, 'price', e.target.value)} />
                  <input className={inputCls} placeholder="Кол-во" value={fieldStr(it.quantity)} onChange={(e) => updateItem(idx, 'quantity', e.target.value)} />
                  <input className={inputCls} placeholder="Сумма" value={fieldStr(it.total)} onChange={(e) => updateItem(idx, 'total', e.target.value)} />
                  <button onClick={() => delItem(idx)} className="text-red-400 hover:text-red-300 font-bold">✕</button>
                </div>
              ))}
              <button onClick={addItem} className="text-sm text-sky-400 hover:underline">+ Добавить строку</button>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>Итого</label>
              <input className={inputCls} value={form.grand_total} onChange={(e) => setField('grand_total', e.target.value)} />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>ФИО исполнителя (у подписи)</label>
              <input className={inputCls} value={form.executor_name} onChange={(e) => setField('executor_name', e.target.value)} />
            </div>
            <div>
              <label className={labelCls}>ФИО заказчика (у подписи)</label>
              <input className={inputCls} value={form.customer_name} onChange={(e) => setField('customer_name', e.target.value)} />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>Подпись исполнителя</label>
              <select className={inputCls} value={form.executor_signature_present} onChange={(e) => setField('executor_signature_present', e.target.value)}>
                <option value="">—</option><option value="true">есть</option><option value="false">нет</option>
              </select>
            </div>
            <div>
              <label className={labelCls}>Подпись заказчика</label>
              <select className={inputCls} value={form.customer_signature_present} onChange={(e) => setField('customer_signature_present', e.target.value)}>
                <option value="">—</option><option value="true">есть</option><option value="false">нет</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={labelCls}>Печать (хотя бы одна)</label>
              <select className={inputCls} value={form.stamp_present} onChange={(e) => setField('stamp_present', e.target.value)}>
                <option value="">—</option><option value="true">есть</option><option value="false">нет</option>
              </select>
            </div>
          </div>

          <div>
            <label className={labelCls}>Что нейросеть не смогла прочитать</label>
            <div className={`${inputCls} min-h-[70px] text-gray-300 bg-gray-800/60 cursor-default select-text`}>
              {(form.field_issues || []).length ? (
                <ul className="list-disc list-inside space-y-1">
                  {form.field_issues.map((issue, idx) => (
                    <li key={idx}>{issue.field ? `${issue.field}: ` : ''}{issue.message || issue.reason}</li>
                  ))}
                </ul>
              ) : '—'}
            </div>
            <p className="text-xs text-gray-500 mt-1">Исправьте соответствующие поля выше. При финализации список сохраняется для анализа качества.</p>
          </div>

          <div className="flex gap-3 pt-2 border-t border-gray-800 flex-wrap">
            <button onClick={() => saveLabel('draft')} disabled={saving} className="px-4 py-2 bg-yellow-700 hover:bg-yellow-600 disabled:opacity-50 rounded-lg text-sm font-semibold transition-colors">
              {saving ? 'Сохранение...' : 'Сохранить черновик'}
            </button>
            <button onClick={() => saveLabel('final')} disabled={saving} className="px-4 py-2 bg-green-700 hover:bg-green-600 disabled:opacity-50 rounded-lg text-sm font-semibold transition-colors">
              {saving ? 'Сохранение...' : 'Финализировать'}
            </button>
            <button onClick={backToList} className="px-4 py-2 bg-gray-800 hover:bg-gray-700 rounded-lg text-sm font-semibold transition-colors">Отмена</button>
          </div>
        </div>
      </div>

      {zoom && <LabelZoom filename={zoom} onClose={() => setZoom(null)} />}

      {toast && (
        <div className="fixed bottom-5 right-5 bg-green-900/90 text-green-300 rounded-lg px-4 py-3 font-semibold shadow-lg">
          {toast}
        </div>
      )}
    </div>
  )
}
