// Постраничная навигация «← Назад · Страница N из M · Вперёд →». Не рисуется, если страница одна.
export default function Pager({ page, totalPages, onChange, className = 'p-3 border-t border-gray-800', buttonClass = 'bg-gray-800 border-gray-700 hover:bg-gray-700' }) {
  if (totalPages <= 1) return null
  const current = Math.min(page, totalPages)
  const btn = `px-3 py-1.5 border ${buttonClass} disabled:opacity-40 rounded-lg text-sm text-gray-300 transition-colors`
  return (
    <div className={`flex items-center justify-center gap-3 flex-wrap ${className}`}>
      <button onClick={() => onChange(Math.max(1, current - 1))} disabled={current === 1} className={btn}>← Назад</button>
      <span className="text-sm text-gray-400">Страница {current} из {totalPages}</span>
      <button onClick={() => onChange(Math.min(totalPages, current + 1))} disabled={current === totalPages} className={btn}>Вперёд →</button>
    </div>
  )
}
