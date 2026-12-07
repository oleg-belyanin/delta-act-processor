import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import StatCard from '../components/StatCard'
import Pager from '../components/Pager'

export default function FinetuningPanel() {
  const [data, setData] = useState({ total: 0, items: [] })
  const [loading, setLoading] = useState(true)
  const [triggering, setTriggering] = useState(false)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const [trainStatus, setTrainStatus] = useState(null)
  const [history, setHistory] = useState([])
  const [currentModel, setCurrentModel] = useState('')
  const [starting, setStarting] = useState(false)
  const [applying, setApplying] = useState(false)
  const [toast, setToast] = useState('')
  const [error, setError] = useState('')

  const loadData = () => {
    setLoading(true)
    setError('')
    api.getDataset()
      .then(setData)
      .catch((e) => setError(e.message || 'Не удалось загрузить датасет'))
      .finally(() => setLoading(false))
  }

  const loadStatus = useCallback(() => {
    api.getTrainStatus()
      .then(setTrainStatus)
      .catch((e) => setToast(e.message || 'Не удалось загрузить статус обучения'))
  }, [])

  const loadHistory = useCallback(() => {
    api.getTrainingHistory()
      .then((h) => setHistory(h.items || []))
      .catch((e) => setToast(e.message || 'Не удалось загрузить историю обучения'))
  }, [])

  const loadModel = useCallback(() => {
    api.getCurrentModel()
      .then((m) => setCurrentModel(m.model || ''))
      .catch((e) => setToast(e.message || 'Не удалось загрузить активную модель'))
  }, [])

  useEffect(() => { loadData(); loadStatus(); loadHistory(); loadModel() }, [loadStatus, loadHistory, loadModel])

  const running = trainStatus?.current?.status === 'running'

  // auto-poll status while training runs
  useEffect(() => {
    if (!running) return
    const t = setInterval(() => {
      loadStatus()
    }, 3000)
    return () => clearInterval(t)
  }, [running, loadStatus])

  // when training just finished → refresh history + status + model
  // зависим от СКАЛЯРА (job_id), а не от объекта — иначе эффект срабатывает на каждый полл
  const justFinishedId = trainStatus?.just_finished?.job_id
  useEffect(() => {
    if (justFinishedId) {
      loadHistory()
      loadModel()
      const ok = trainStatus.just_finished.ok
      setToast(ok ? 'Обучение завершено — модель готова к подключению' : 'Обучение завершилось с ошибкой')
    }
  }, [justFinishedId, loadHistory, loadModel])

  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(''), 4000)
    return () => clearTimeout(t)
  }, [toast])

  const handleTrigger = async () => {
    setTriggering(true)
    try {
      const result = await api.triggerTraining()
      setToast(result.message)
      loadData()
    } catch (err) {
      setToast('Ошибка: ' + err.message)
    } finally {
      setTriggering(false)
    }
  }

  const handleStart = async () => {
    setStarting(true)
    try {
      const result = await api.startTraining()
      if (result.status === 'ERROR') {
        setToast(result.message)
      } else {
        setToast('Обучение запущено')
        loadStatus()
      }
    } catch (err) {
      setToast('Ошибка: ' + err.message)
    } finally {
      setStarting(false)
    }
  }

  const handleApply = async () => {
    const modelName = trainStatus?.last?.model_name
    if (!modelName) return
    setApplying(true)
    try {
      const result = await api.applyModel(modelName)
      if (result.status === 'ERROR') {
        setToast(result.message)
      } else {
        setToast(result.message)
        loadModel()
      }
    } catch (err) {
      setToast('Ошибка: ' + err.message)
    } finally {
      setApplying(false)
    }
  }

  const ready = data.total || 0
  const items = data.items || []
  const totalPages = Math.max(1, Math.ceil(items.length / pageSize))
  const currentPage = Math.min(page, totalPages)
  const pageItems = items.slice((currentPage - 1) * pageSize, currentPage * pageSize)

  const job = trainStatus?.current
  const last = trainStatus?.last

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-bold">Обучение модели</h1>

      <div className="bg-gray-900 border border-gray-800 rounded-xl p-5 max-w-3xl text-sm text-gray-300 space-y-2">
        <p className="font-semibold text-gray-100">Как это работает</p>
        <ol className="list-decimal list-inside space-y-1 text-gray-400">
          <li>На вкладке <b className="text-gray-200">«Разметка актов»</b> вы проверяете и правите разметку, сделанную нейросетью, и финализируете её.</li>
          <li>Кнопка <b className="text-gray-200">«Подготовить датасет»</b> собирает все финализированные разметки в файлы для обучения (train/val) — они появятся в <code className="bg-gray-800 px-1 rounded">stage1_demo/dataset</code>.</li>
          <li>Датасет загружается на GPU-сервер, где запускается обучение <b className="text-gray-200">LoRA-адаптера</b> поверх базовой модели Qwen3-VL.</li>
          <li>Обученный адаптер объединяется с базовой моделью и подключается обратно — после этого распознавание становится точнее именно для вашей формы акта.</li>
        </ol>
        <p className="text-gray-500 text-xs pt-1">Базовая модель не изменяется — обучается только небольшой «надстроечный» адаптер. Это быстро и не требует много данных.</p>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <StatCard label="Финализировано разметок" value={ready} color={ready >= 10 ? 'text-green-400' : 'text-yellow-400'} />
        <StatCard label="Минимум для обучения" value="10" />
        <StatCard label="Готово к датасету" value={ready >= 10 ? 'да' : 'нет'} color={ready >= 10 ? 'text-sky-400' : 'text-red-400'} />
      </div>

      <div className="flex gap-3 flex-wrap items-center">
        <button
          onClick={handleTrigger}
          disabled={triggering || ready < 10}
          className="px-4 py-2 bg-purple-700 hover:bg-purple-600 disabled:opacity-40 rounded-lg text-sm font-semibold transition-colors"
        >
          {triggering ? 'Подготовка...' : 'Подготовить датасет'}
        </button>
        <p className="text-xs text-gray-500">
          Минимум 10 финализированных разметок. После подготовки залейте папку <code className="bg-gray-800 px-1 rounded">stage1_demo/dataset</code> на GPU-сервер и запустите <code className="bg-gray-800 px-1 rounded">finetune_stage1_form13.sh</code>.
        </p>
      </div>

      {/* обучение: текущее состояние и запуск */}
      <div className="bg-gray-900 border border-gray-800 rounded-xl p-5 space-y-4 max-w-3xl">
        <div className="flex items-center justify-between flex-wrap gap-3">
          <h2 className="font-semibold">Обучение модели</h2>
          <span className="text-xs text-gray-500">Активная модель: <b className="text-sky-400">{currentModel || '—'}</b></span>
        </div>

        {job?.status === 'running' ? (
          <div className="space-y-3">
            <div className="flex items-center justify-between flex-wrap gap-2 text-sm">
              <span className="text-purple-300 font-semibold">Идёт обучение…</span>
              <span className="text-gray-400 text-xs">
                {job.epoch != null && <>эпоха {job.epoch} · </>}
                {job.train_loss != null && <>loss {job.train_loss} · </>}
                {job.eval_loss != null && <>eval {job.eval_loss}</>}
              </span>
            </div>
            <div className="bg-black/60 rounded-lg p-3 font-mono text-[11px] text-gray-400 max-h-40 overflow-y-auto">
              {(job.log_tail || []).map((l, i) => <div key={i}>{l}</div>)}
            </div>
            <p className="text-xs text-gray-500">Модель: <code className="bg-gray-800 px-1 rounded">{job.model_name}</code> · разметок: {job.labels_count}</p>
          </div>
        ) : last ? (
          <div className="space-y-3">
            <div className="flex items-center justify-between flex-wrap gap-2 text-sm">
              <span className={`font-semibold ${last.ok ? 'text-green-400' : 'text-red-400'}`}>
                {last.ok ? 'Последнее обучение завершено успешно' : 'Последнее обучение завершилось с ошибкой'}
              </span>
              <span className="text-gray-500 text-xs">
                {last.finished_at?.slice(0, 16).replace('T', ' ')}
                {last.eval_loss != null && ` · eval_loss ${last.eval_loss}`}
              </span>
            </div>
            <p className="text-xs text-gray-500">
              Модель: <code className="bg-gray-800 px-1 rounded">{last.model_name}</code>
              {currentModel !== last.model_name && last.ok && <span className="text-yellow-400"> · не подключена</span>}
            </p>
          </div>
        ) : (
          <p className="text-sm text-gray-500">Обучение ещё не запускалось из приложения.</p>
        )}

        <div className="flex gap-3 flex-wrap">
          <button
            onClick={handleStart}
            disabled={starting || running || ready < 10}
            className="px-4 py-2 bg-green-700 hover:bg-green-600 disabled:opacity-40 rounded-lg text-sm font-semibold transition-colors"
          >
            {starting ? 'Запуск...' : running ? 'Идёт обучение…' : '🚀 Обучить модель'}
          </button>
          {last?.ok && currentModel !== last.model_name && (
            <button
              onClick={handleApply}
              disabled={applying || running}
              className="px-4 py-2 bg-sky-700 hover:bg-sky-600 disabled:opacity-40 rounded-lg text-sm font-semibold transition-colors"
            >
              {applying ? 'Подключение...' : `Подключить ${last.model_name}`}
            </button>
          )}
        </div>
        {ready < 10 && <p className="text-xs text-yellow-500">Для запуска нужно минимум 10 финализированных разметок (сейчас {ready}).</p>}
      </div>

      {/* история обучений */}
      {history.length > 0 && (
        <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
          <div className="p-4 border-b border-gray-800 font-semibold text-sm text-gray-400">История обучений</div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm min-w-[560px]">
              <thead>
                <tr className="text-left text-gray-500 border-b border-gray-800">
                  <th className="p-3 font-medium">Модель</th>
                  <th className="p-3 font-medium">Разметок</th>
                  <th className="p-3 font-medium">eval_loss</th>
                  <th className="p-3 font-medium">Завершено</th>
                  <th className="p-3 font-medium">Статус</th>
                </tr>
              </thead>
              <tbody>
                {history.map((h) => (
                  <tr key={h.job_id} className="border-b border-gray-800/50">
                    <td className="p-3 font-mono text-xs">{h.model_name}</td>
                    <td className="p-3 text-gray-400">{h.labels_count ?? '—'}</td>
                    <td className="p-3 text-gray-400">{h.eval_loss ?? '—'}</td>
                    <td className="p-3 text-gray-500 text-xs">{h.finished_at?.slice(0, 16).replace('T', ' ') || '—'}</td>
                    <td className="p-3">
                      <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${h.ok ? 'bg-green-900/40 text-green-400' : 'bg-red-900/40 text-red-400'}`}>
                        {h.ok ? 'ok' : 'ошибка'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {loading && <div className="text-gray-400 p-4 text-center">Загрузка...</div>}
      {error && <div className="text-red-300 bg-red-950/40 border border-red-900 rounded-xl p-4 text-sm">{error}</div>}

      {!loading && !error && (
        <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
          <div className="p-4 border-b border-gray-800 flex justify-between items-center flex-wrap gap-3">
            <span className="font-semibold text-sm text-gray-400">Финализированные разметки</span>
            <label className="text-xs text-gray-500">
              На странице:
              <select
                value={pageSize}
                onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1) }}
                className="ml-2 bg-gray-800 border border-gray-700 rounded-lg px-2 py-1 text-xs text-gray-200"
              >
                {[10, 20, 50].map((n) => <option key={n} value={n}>{n}</option>)}
              </select>
            </label>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm min-w-[520px]">
              <thead>
                <tr className="text-left text-gray-500 border-b border-gray-800">
                  <th className="p-3 font-medium">#</th>
                  <th className="p-3 font-medium">Файл</th>
                  <th className="p-3 font-medium">Номер акта</th>
                  <th className="p-3 font-medium">Статус</th>
                </tr>
              </thead>
              <tbody>
                {pageItems.map((item) => (
                  <tr key={item.id} className="border-b border-gray-800/50">
                    <td className="p-3 text-gray-500">{item.id}</td>
                    <td className="p-3">{item.image || '-'}</td>
                    <td className="p-3 text-gray-400">{item.act_number || '-'}</td>
                    <td className="p-3">
                      <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-green-900/40 text-green-400">
                        финализирована
                      </span>
                    </td>
                  </tr>
                ))}
                {!pageItems.length && (
                  <tr><td colSpan={4} className="p-6 text-center text-gray-500">Нет финализированных разметок</td></tr>
                )}
              </tbody>
            </table>
          </div>
          <Pager page={currentPage} totalPages={totalPages} onChange={setPage} />
        </div>
      )}

      <div className="bg-gray-900 border border-gray-800 rounded-xl p-5 max-w-2xl">
        <h3 className="font-semibold mb-3">Параметры обучения</h3>
        <dl className="space-y-3 text-sm">
          {[
            ['Метод', 'LoRA', 'Обучается не вся модель, а небольшой адаптер поверх неё. Быстро и дёшево, базовая модель не портится.'],
            ['Rank', '32', 'Размер адаптера. Больше — гибче, но легче переобучиться на маленьком датасете.'],
            ['Alpha', '64', 'Сила влияния адаптера на ответы модели. Обычно в 2 раза больше rank.'],
            ['Learning rate', '5e-5', 'Скорость обучения. Меньше — аккуратнее и стабильнее на малых данных.'],
            ['Эпохи', '5', 'Сколько раз модель проходит весь датасет. После каждой эпохи считается качество на проверочных актах, сохраняется лучший вариант.'],
            ['Batch / накопление', '1 / 4', 'По одному акту за шаг, обновление весов каждые 4 шага — чтобы влезть в память GPU.'],
          ].map(([k, v, hint]) => (
            <div key={k} className="flex justify-between gap-4 border-b border-gray-800/50 pb-2 last:border-0">
              <dt className="text-gray-500 shrink-0">{k}</dt>
              <dd className="text-right">
                <span className="font-semibold text-gray-200">{v}</span>
                <span className="block text-xs text-gray-500 mt-0.5">{hint}</span>
              </dd>
            </div>
          ))}
        </dl>
        <p className="text-xs text-gray-500 mt-3">
          Точность заранее не гарантируется — она измеряется на проверочных актах после обучения (eval_loss) и на demo-актах.
        </p>
      </div>
    </div>
  )
}

