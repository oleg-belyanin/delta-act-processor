import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { useAuth } from '../contexts/AuthContext'
import { useTheme } from '../contexts/ThemeContext'

const TABS = [
  { id: 'neural', label: 'Нейросеть' },
  { id: 'processing', label: 'Обработка' },
  { id: 'training', label: 'Обучение' },
  { id: 'system', label: 'Система' },
  { id: 'appearance', label: 'Внешний вид' },
]

const inputCls =
  'w-full bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-sky-500'

function Field({ label, value, onChange, type = 'text', placeholder = '', hint }) {
  return (
    <div>
      <label className="block text-sm text-gray-400 mb-1">{label}</label>
      <input
        type={type}
        className={inputCls}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
      {hint && <p className="text-xs text-gray-500 mt-1">{hint}</p>}
    </div>
  )
}

function SaveButton({ onSave, dirty }) {
  return (
    <button
      onClick={onSave}
      disabled={!dirty}
      className={`px-4 py-2 rounded-lg text-sm font-semibold transition-colors ${
        dirty ? 'bg-sky-600 hover:bg-sky-500 text-white' : 'bg-gray-800 text-gray-500 cursor-not-allowed'
      }`}
    >
      Сохранить
    </button>
  )
}

function TestResult({ result }) {
  if (!result) return null
  const ok = result.ok
  return (
    <div
      className={`text-sm px-3 py-2 rounded-lg border ${
        ok ? 'bg-green-900/30 border-green-700/50 text-green-300' : 'bg-red-900/30 border-red-700/50 text-red-300'
      }`}
    >
      {ok ? '✓ ' : '✗ '}
      {result.message}
    </div>
  )
}

function NeuralTab({ onDirty }) {
  const [form, setForm] = useState({ model: '', lora_adapter: '', max_tokens: 0, max_image_side: 0, region_passes: true })
  const [initial, setInitial] = useState(null)
  const [serverUrl, setServerUrl] = useState('')
  const [test, setTest] = useState(null)

  useEffect(() => {
    api.getSettings().then((s) => {
      const nn = s.neural_network || {}
      setServerUrl(nn.vllm_url || '')
      const f = {
        model: nn.model || '',
        lora_adapter: nn.lora_adapter || '',
        max_tokens: nn.max_tokens || 0,
        max_image_side: nn.max_image_side || 0,
        region_passes: nn.region_passes ?? true,
      }
      setForm(f)
      setInitial(f)
    }).catch(() => {})
  }, [])

  const dirty = initial !== null && JSON.stringify(form) !== JSON.stringify(initial)
  useEffect(() => { onDirty?.(dirty) }, [dirty])

  const save = () => {
    api.updateNeuralSettings(form)
      .then(() => { setInitial(form); setTest({ ok: true, message: 'Настройки нейросети сохранены' }) })
      .catch((e) => setTest({ ok: false, message: e.message }))
  }

  const testConn = () => {
    setTest(null)
    api.testNeural().then(setTest).catch((e) => setTest({ ok: false, message: e.message }))
  }

  return (
    <div className="max-w-lg space-y-4">
      <div>
        <label className="block text-sm text-gray-400 mb-1">URL нейросети</label>
        <input type="text" className={`${inputCls} opacity-60 cursor-not-allowed`} value={serverUrl} readOnly disabled />
        <p className="text-xs text-gray-500 mt-1">Задаётся администратором сервера (config.yaml или VLLM_URL) и из интерфейса не меняется</p>
      </div>
      <Field label="Модель" value={form.model} onChange={(v) => setForm({ ...form, model: v })} placeholder="qwen3-vl:8b" />
      <Field label="LoRA-адаптер" value={form.lora_adapter} onChange={(v) => setForm({ ...form, lora_adapter: v })} placeholder="acts_form13_xxxxx" hint="Имя папки адаптера внутри models. Пусто = запускать только базовую/merged-модель. После изменения перезапустите vLLM." />
      <div className="border-t border-gray-800 pt-4 space-y-4">
        <p className="text-sm text-gray-400 font-medium">Параметры распознавания (0 = по умолчанию)</p>
        <Field label="Максимум токенов ответа" value={String(form.max_tokens)} onChange={(v) => setForm({ ...form, max_tokens: Number(v) || 0 })} placeholder="1500" hint="Ограничение длины JSON-ответа. 0 — значение окружения (1500)" />
        <Field label="Макс. сторона изображения (px)" value={String(form.max_image_side)} onChange={(v) => setForm({ ...form, max_image_side: Number(v) || 0 })} placeholder="1280" hint="Большие фото уменьшаются до этой стороны. 0 — значение окружения (1280)" />
        <label className="flex items-start gap-3 rounded-lg border border-gray-700 bg-gray-800/40 p-3 text-sm">
          <input
            type="checkbox"
            className="mt-1 h-4 w-4 accent-sky-500"
            checked={form.region_passes}
            onChange={(e) => setForm({ ...form, region_passes: e.target.checked })}
          />
          <span>
            <span className="block text-gray-200 font-medium">Увеличенные зоны (region OCR)</span>
            <span className="block text-gray-500 mt-1">Дополнительно распознавать шапку, таблицу и подписи отдельными крупными фрагментами. Точнее для рукописи, но медленнее.</span>
          </span>
        </label>
      </div>
      <div className="flex gap-3 pt-2">
        <SaveButton onSave={save} dirty={dirty} />
        <button onClick={testConn} className="px-4 py-2 rounded-lg text-sm font-semibold bg-gray-800 hover:bg-gray-700 text-gray-200 transition-colors">
          Проверить подключение
        </button>
      </div>
      <TestResult result={test} />
    </div>
  )
}

function TrainingTab({ onDirty }) {
  const [form, setForm] = useState({ auto_retrain_enabled: false, min_new_labels: 5 })
  const [initial, setInitial] = useState(null)
  const [test, setTest] = useState(null)

  useEffect(() => {
    api.getSettings().then((s) => {
      const f = {
        auto_retrain_enabled: Boolean(s.training?.auto_retrain_enabled),
        min_new_labels: Number(s.training?.min_new_labels) || 5,
      }
      setForm(f)
      setInitial(f)
    }).catch(() => {})
  }, [])

  const dirty = initial !== null && JSON.stringify(form) !== JSON.stringify(initial)
  useEffect(() => { onDirty?.(dirty) }, [dirty])

  const save = () => {
    api.updateTrainingSettings(form)
      .then(() => { setInitial(form); setTest({ ok: true, message: 'Настройки обучения сохранены' }) })
      .catch((e) => setTest({ ok: false, message: e.message }))
  }

  return (
    <div className="max-w-lg space-y-4">
      <label className="flex items-start gap-3 rounded-lg border border-gray-700 bg-gray-800/40 p-3 text-sm">
        <input
          type="checkbox"
          className="mt-1 h-4 w-4 accent-sky-500"
          checked={form.auto_retrain_enabled}
          onChange={(e) => setForm({ ...form, auto_retrain_enabled: e.target.checked })}
        />
        <span>
          <span className="block text-gray-200 font-medium">Автоматическое переобучение</span>
          <span className="block text-gray-500 mt-1">
            Когда накапливается достаточно новых финализированных разметок, обучение запускается автоматически.
          </span>
        </span>
      </label>
      <Field
        label="Новых разметок для запуска"
        value={String(form.min_new_labels)}
        onChange={(v) => setForm({ ...form, min_new_labels: Number(v) || 1 })}
        placeholder="5"
        hint="Обучение стартует, когда с прошлого успешного обучения появилось столько новых финализированных актов"
      />
      <div className="bg-gray-800/50 border border-gray-700 rounded-lg p-4 text-sm text-gray-400 space-y-1">
        <p className="text-gray-300 font-medium">Как это работает</p>
        <p>1. Вы финализируете разметку в «Разметке актов» — датасет пересобирается сам.</p>
        <p>2. Если накопилось ≥N новых актов и авто-обучение включено — запускается тренировка.</p>
        <p>3. Прогресс виден на вкладке «Обучение», после завершения модель можно подключить одной кнопкой.</p>
      </div>
      <div className="flex pt-2">
        <SaveButton onSave={save} dirty={dirty} />
      </div>
      <TestResult result={test} />
    </div>
  )
}

function ProcessingTab({ onDirty }) {
  const [mode, setMode] = useState('webhook')
  const [manualReviewEnabled, setManualReviewEnabled] = useState(false)
  const [initial, setInitial] = useState(null)
  const [test, setTest] = useState(null)

  useEffect(() => {
    api.getSettings().then((s) => {
      const integration = s.integration || {}
      const f = {
        mode: integration.mode || 'webhook',
        manual_review_enabled: Boolean(integration.manual_review_enabled),
      }
      setMode(f.mode)
      setManualReviewEnabled(f.manual_review_enabled)
      setInitial(f)
    }).catch(() => {})
  }, [])

  const save = () => {
    api.updateIntegrationSettings({ mode, manual_review_enabled: manualReviewEnabled })
      .then(() => { setInitial({ mode, manual_review_enabled: manualReviewEnabled }); setTest({ ok: true, message: 'Настройки обработки сохранены' }) })
      .catch((e) => setTest({ ok: false, message: e.message }))
  }

  const current = { mode, manual_review_enabled: manualReviewEnabled }
  const dirty = initial !== null && JSON.stringify(current) !== JSON.stringify(initial)
  useEffect(() => { onDirty?.(dirty) }, [dirty])

  return (
    <div className="max-w-lg space-y-4">
      <div>
        <label className="block text-sm text-gray-400 mb-1">Режим интеграции</label>
        <select className={inputCls} value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="webhook">Webhook (акты приходят на /process-act)</option>
          <option value="polling">Опрос (периодическая загрузка)</option>
        </select>
      </div>
      <label className="flex items-start gap-3 rounded-lg border border-gray-700 bg-gray-800/40 p-3 text-sm">
        <input
          type="checkbox"
          className="mt-1 h-4 w-4 accent-sky-500"
          checked={manualReviewEnabled}
          onChange={(e) => setManualReviewEnabled(e.target.checked)}
        />
        <span>
          <span className="block text-gray-200 font-medium">Ручная проверка оператором</span>
          <span className="block text-gray-500 mt-1">
            Если включено, спорные акты получают статус «ожидает ручной проверки». По умолчанию выключено: инженер видит, что акт нужно исправить.
          </span>
        </span>
      </label>
      <div className="bg-gray-800/50 border border-gray-700 rounded-lg p-4 text-sm text-gray-400 space-y-1">
        <p className="text-gray-300 font-medium">Как обрабатывается акт</p>
        <p>1. Фото акта отправляется в нейросеть (OCR) — распознаются поля.</p>
        <p>2. Распознанные данные сверяются с номером заявки, переданным Стройбатом.</p>
        <p>3. Валидация: проверка обязательных полей и качества распознавания.</p>
        <p>4. Результат сохраняется, статус присваивается автоматически.</p>
      </div>
      <div className="flex pt-2">
        <SaveButton onSave={save} dirty={dirty} />
      </div>
      <TestResult result={test} />
    </div>
  )
}

function SystemTab() {
  const { user, clearMustChangePassword } = useAuth()
  const [users, setUsers] = useState([])
  const [newUser, setNewUser] = useState({ username: '', password: '', role: 'operator' })
  const [editPw, setEditPw] = useState({}) // username -> new password
  const [test, setTest] = useState(null)

  const ROLE_RU = { admin: 'Администратор', operator: 'Оператор', manager: 'Руководитель' }

  const load = () => {
    api.getUsers().then((d) => setUsers(d.items || [])).catch(() => {})
  }

  useEffect(() => { load() }, [])

  const handleCreate = () => {
    setTest(null)
    api.createUser(newUser)
      .then((r) => {
        setTest({ ok: true, message: r.message })
        setNewUser({ username: '', password: '', role: 'operator' })
        load()
      })
      .catch((e) => setTest({ ok: false, message: e.message }))
  }

  const handleChangePw = (username) => {
    const password = (editPw[username] || '').trim()
    if (!password) return
    setTest(null)
    api.changeUserPassword(username, password)
      .then((r) => {
        setTest({ ok: true, message: r.message })
        setEditPw((p) => ({ ...p, [username]: '' }))
        if (username === user?.username) clearMustChangePassword()
      })
      .catch((e) => setTest({ ok: false, message: e.message }))
  }

  const rows = [
    ['Версия API', '1.0.0'],
    ['Модель', 'Qwen3-VL'],
    ['База данных', 'PostgreSQL 18.6'],
    ['Контейнеры', 'nginx, api, frontend, db, vllm'],
  ]

  return (
    <div className="space-y-6 max-w-3xl">
      <div className="bg-gray-900 border border-gray-800 rounded-xl p-6">
        <h3 className="font-semibold mb-4">Системная информация</h3>
        <dl className="space-y-2 text-sm">
          {rows.map(([k, v]) => (
            <div key={k} className="flex justify-between">
              <dt className="text-gray-500">{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="bg-gray-900 border border-gray-800 rounded-xl p-6 space-y-5">
        <h3 className="font-semibold">Пользователи</h3>

        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-gray-500 border-b border-gray-800">
                <th className="p-2 font-medium">Логин</th>
                <th className="p-2 font-medium">Роль</th>
                <th className="p-2 font-medium">Вход</th>
                <th className="p-2 font-medium">Новый пароль</th>
                <th className="p-2 font-medium"></th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.username} className="border-b border-gray-800/50">
                  <td className="p-2 font-medium">{u.username}</td>
                  <td className="p-2 text-gray-400">{ROLE_RU[u.role] || u.role}</td>
                  <td className="p-2 text-gray-500 text-xs">{u.last_login?.slice(0, 16).replace('T', ' ') || '—'}</td>
                  <td className="p-2">
                    <input
                      type="password"
                      placeholder="новый пароль"
                      value={editPw[u.username] || ''}
                      onChange={(e) => setEditPw((p) => ({ ...p, [u.username]: e.target.value }))}
                      className="bg-gray-800 border border-gray-700 rounded-lg px-2 py-1 text-sm w-40"
                    />
                  </td>
                  <td className="p-2">
                    <button
                      onClick={() => handleChangePw(u.username)}
                      disabled={!(editPw[u.username] || '').trim()}
                      className="px-3 py-1 bg-sky-700 hover:bg-sky-600 disabled:opacity-40 rounded-lg text-xs font-semibold transition-colors"
                    >
                      Сменить
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="border-t border-gray-800 pt-4 space-y-3">
          <h4 className="text-sm font-semibold text-gray-300">Добавить пользователя</h4>
          <div className="flex flex-wrap gap-3 items-end">
            <div>
              <label className="block text-xs text-gray-500 mb-1">Логин</label>
              <input
                value={newUser.username}
                onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                className="bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-sm w-44"
              />
            </div>
            <div>
              <label className="block text-xs text-gray-500 mb-1">Пароль</label>
              <input
                type="password"
                value={newUser.password}
                onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                className="bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-sm w-44"
              />
            </div>
            <div>
              <label className="block text-xs text-gray-500 mb-1">Роль</label>
              <select
                value={newUser.role}
                onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}
                className="bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-sm w-44"
              >
                <option value="operator">Оператор (дашборд и акты)</option>
                <option value="manager">Руководитель (аналитика)</option>
                <option value="admin">Администратор (всё)</option>
              </select>
            </div>
            <button
              onClick={handleCreate}
              disabled={!newUser.username.trim() || !newUser.password}
              className="px-4 py-2 bg-green-700 hover:bg-green-600 disabled:opacity-40 rounded-lg text-sm font-semibold transition-colors"
            >
              Создать
            </button>
          </div>
        </div>

        <TestResult result={test} />
      </div>
    </div>
  )
}

function AppearanceTab() {
  const { theme, setTheme, density, setDensity } = useTheme()

  return (
    <div className="max-w-lg space-y-4">
      <div>
        <label className="block text-sm text-gray-400 mb-2">Тема оформления</label>
        <div className="grid grid-cols-2 gap-3">
          <button
            onClick={() => setTheme('dark')}
            className={`p-4 rounded-xl border text-left transition-colors ${
              theme === 'dark' ? 'border-sky-500 bg-gray-900' : 'border-gray-700 bg-gray-900/50 hover:bg-gray-800'
            }`}
          >
            <div className="w-full h-10 rounded-lg bg-gray-950 border border-gray-800 mb-2" />
            <p className="text-sm font-semibold text-gray-200">Тёмная</p>
            <p className="text-xs text-gray-500">Текущая тема по умолчанию</p>
          </button>
          <button
            onClick={() => setTheme('delta')}
            className={`p-4 rounded-xl border text-left transition-colors ${
              theme === 'delta' ? 'border-sky-500 bg-gray-900' : 'border-gray-700 bg-gray-900/50 hover:bg-gray-800'
            }`}
          >
            <div className="w-full h-10 rounded-lg mb-2" style={{ background: 'linear-gradient(90deg, #eff2f7 60%, #00adee 60%)' }} />
            <p className="text-sm font-semibold text-gray-200">DELTA</p>
            <p className="text-xs text-gray-500">Фирменная тема с delta.ru</p>
          </button>
        </div>
        <p className="text-xs text-gray-500 mt-2">
          Тема сохраняется в браузере и действует для всех страниц. Быстро переключить её можно также внизу бокового меню.
        </p>
      </div>

      <div>
        <label className="block text-sm text-gray-400 mb-2">Плотность таблиц</label>
        <div className="flex gap-3">
          {[
            ['normal', 'Обычная'],
            ['compact', 'Компактная'],
          ].map(([value, label]) => (
            <button
              key={value}
              onClick={() => setDensity(value)}
              className={`px-4 py-2 rounded-lg text-sm font-semibold transition-colors ${
                density === value ? 'bg-sky-600 text-white' : 'bg-gray-800 text-gray-400 border border-gray-700 hover:bg-gray-700'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        <p className="text-xs text-gray-500 mt-2">Компактная плотность уменьшает отступы строк в таблицах.</p>
      </div>
    </div>
  )
}

export default function SettingsPage() {
  const [tab, setTab] = useState('neural')
  const [dirtyTabs, setDirtyTabs] = useState({})

  const reportDirty = (id, d) =>
    setDirtyTabs((prev) => (prev[id] === d ? prev : { ...prev, [id]: d }))
  const anyDirty = Object.values(dirtyTabs).some(Boolean)

  const switchTab = (id) => {
    if (id !== tab && anyDirty && !window.confirm('Есть несохранённые изменения. Перейти без сохранения?')) return
    setTab(id)
  }

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-bold">Настройки</h1>
      <div className="flex gap-1 border-b border-gray-800">
        {TABS.map((t) => (
          <button
            key={t.id}
            onClick={() => switchTab(t.id)}
            className={`px-4 py-2 text-sm font-medium rounded-t-lg transition-colors border-b-2 ${
              tab === t.id
                ? 'text-sky-300 border-sky-500 bg-gray-900'
                : 'text-gray-400 border-transparent hover:text-gray-200'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div className="pt-4">
        {tab === 'neural' && <NeuralTab onDirty={(d) => reportDirty('neural', d)} />}
        {tab === 'processing' && <ProcessingTab onDirty={(d) => reportDirty('processing', d)} />}
        {tab === 'training' && <TrainingTab onDirty={(d) => reportDirty('training', d)} />}
        {tab === 'system' && <SystemTab />}
        {tab === 'appearance' && <AppearanceTab />}
      </div>
    </div>
  )
}
