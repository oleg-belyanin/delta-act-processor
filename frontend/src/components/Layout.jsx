import { NavLink, useNavigate } from 'react-router'
import { useAuth } from '../contexts/AuthContext'
import { useTheme } from '../contexts/ThemeContext'

const nav = [
  { to: '/', label: 'Дашборд', roles: null },
  { to: '/acts', label: 'Акты', roles: ['admin', 'operator'] },
  { to: '/errors', label: 'Ошибки', roles: ['admin', 'operator'] },
  { to: '/finetuning', label: 'Обучение', roles: ['admin'] },
  { to: '/labeling', label: 'Разметка актов', roles: ['admin'] },
  { to: '/audit', label: 'Журнал действий', roles: ['admin'] },
  { to: '/settings', label: 'Настройки', roles: ['admin'] },
]

export default function Layout({ children }) {
  const { user, logout } = useAuth()
  const { theme, setTheme } = useTheme()
  const navigate = useNavigate()

  const handleLogout = () => {
    logout()
    navigate('/')
  }

  const visible = nav.filter((n) => !n.roles || n.roles.includes(user.role))

  return (
    <div className="flex min-h-screen">
      <aside className="w-56 bg-gray-900 border-r border-gray-800 flex flex-col shrink-0">
        <div className="p-4 border-b border-gray-800">
          <h2 className="text-lg font-bold text-sky-400">Анализ актов</h2>
          <p className="text-xs text-gray-500 mt-1">{user.role}</p>
        </div>
        <nav className="flex-1 p-3 space-y-1">
          {visible.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.to === '/'}
              className={({ isActive }) =>
                `block px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                  isActive ? 'bg-sky-900/40 text-sky-300' : 'text-gray-400 hover:bg-gray-800 hover:text-gray-200'
                }`
              }
            >
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="p-3 border-t border-gray-800 space-y-2">
          <select
            value={theme}
            onChange={(e) => setTheme(e.target.value)}
            className="w-full bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-xs text-gray-300"
            title="Тема оформления"
          >
            <option value="dark">Тёмная тема</option>
            <option value="delta">Тема DELTA</option>
          </select>
          <button
            onClick={handleLogout}
            className="w-full text-left px-3 py-2 rounded-lg text-sm text-red-400 hover:bg-red-900/30 transition-colors"
          >
            Выйти
          </button>
        </div>
      </aside>
      <main className="flex-1 overflow-auto p-6">{children}</main>
      {user.must_change_password && (
        <div className="fixed bottom-4 right-4 max-w-sm rounded-xl border border-yellow-700 bg-yellow-950/95 p-4 shadow-xl text-sm text-yellow-100">
          <div className="font-semibold mb-1">Смените стандартный пароль</div>
          <div className="text-yellow-200/80 mb-3">Вы вошли под admin/admin. Для безопасной работы задайте новый пароль администратора.</div>
          <button
            onClick={() => navigate('/settings')}
            className="px-3 py-1.5 rounded-lg bg-yellow-600 hover:bg-yellow-500 text-gray-950 font-semibold"
          >
            Открыть настройки
          </button>
        </div>
      )}
    </div>
  )
}
