import { useCallback, useEffect, useRef, useState } from 'react'

const ZOOM_MIN = 1
const ZOOM_MAX = 8
const ZOOM_STEP = 1.3

export default function ZoomModal({ url, title, onClose }) {
  const [scale, setScale] = useState(ZOOM_MIN)
  const [pos, setPos] = useState({ x: 0, y: 0 })
  const [drag, setDrag] = useState(null)
  const wrapRef = useRef(null)

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const clampScale = (s) => Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, s))

  // чистый обработчик: setScale/setPos вызываются на верхнем уровне,
  // без сайд-эффектов внутри updater (иначе StrictMode двоит сдвиг)
  const zoomTo = useCallback((nextScale, cx, cy) => {
    const target = clampScale(nextScale)
    const factor = target / scale
    setScale(target)
    if (factor === 1) return
    const wrap = wrapRef.current
    if (!wrap) return
    const rect = wrap.getBoundingClientRect()
    const px = cx - rect.left - rect.width / 2
    const py = cy - rect.top - rect.height / 2
    setPos((p) => ({ x: px - px * factor + p.x * factor, y: py - py * factor + p.y * factor }))
  }, [scale])

  const onWheel = useCallback((e) => {
    e.preventDefault()
    const next = e.deltaY < 0 ? scale * ZOOM_STEP : scale / ZOOM_STEP
    zoomTo(next, e.clientX, e.clientY)
  }, [scale, zoomTo])

  useEffect(() => {
    const wrap = wrapRef.current
    if (!wrap) return
    wrap.addEventListener('wheel', onWheel, { passive: false })
    return () => wrap.removeEventListener('wheel', onWheel)
  }, [onWheel])

  const onMouseDown = (e) => {
    if (scale <= ZOOM_MIN) return
    e.preventDefault()
    setDrag({ startX: e.clientX, startY: e.clientY, origX: pos.x, origY: pos.y })
  }

  const onMouseMove = (e) => {
    if (!drag) return
    setPos({ x: drag.origX + (e.clientX - drag.startX), y: drag.origY + (e.clientY - drag.startY) })
  }

  const onMouseUp = () => setDrag(null)

  const pct = Math.round(scale * 100)

  return (
    <div className="fixed inset-0 z-50 bg-black/95 flex flex-col" onMouseUp={onMouseUp} onMouseMove={onMouseMove} onMouseLeave={onMouseUp}>
      <div className="flex items-center justify-between px-4 py-2 bg-gray-900/80 border-b border-gray-800 shrink-0">
        <span className="text-sm text-gray-300 truncate">{title}</span>
        <div className="flex items-center gap-2">
          <button onClick={() => zoomTo(scale / ZOOM_STEP, window.innerWidth / 2, window.innerHeight / 2)} className="w-8 h-8 rounded-lg bg-gray-800 hover:bg-gray-700 text-white font-bold text-lg leading-none">−</button>
          <span className="text-sm text-sky-400 w-14 text-center font-semibold">{pct}%</span>
          <button onClick={() => zoomTo(scale * ZOOM_STEP, window.innerWidth / 2, window.innerHeight / 2)} className="w-8 h-8 rounded-lg bg-gray-800 hover:bg-gray-700 text-white font-bold text-lg leading-none">+</button>
          <button onClick={() => { setScale(ZOOM_MIN); setPos({ x: 0, y: 0 }) }} className="px-3 h-8 rounded-lg bg-gray-800 hover:bg-gray-700 text-white text-sm font-semibold">100%</button>
          <button onClick={onClose} className="px-3 h-8 rounded-lg bg-red-900/60 hover:bg-red-800 text-white text-sm font-semibold">✕</button>
        </div>
      </div>
      <div
        ref={wrapRef}
        className={(scale > ZOOM_MIN ? 'cursor-grab active:cursor-grabbing ' : '') + 'flex-1 flex items-center justify-center overflow-hidden'}
        onMouseDown={onMouseDown}
      >
        {url ? (
          <img
            src={url}
            alt={title || 'Фото'}
            draggable={false}
            style={{ transform: `translate(${pos.x}px, ${pos.y}px) scale(${scale})`, transformOrigin: 'center center' }}
            className="max-w-[92vw] max-h-[85vh] object-contain select-none rounded-lg transition-transform duration-75"
          />
        ) : (
          <div className="text-gray-400 animate-pulse">Загрузка...</div>
        )}
      </div>
      <div className="px-4 py-2 bg-gray-900/80 border-t border-gray-800 text-center text-xs text-gray-500 shrink-0">
        Колесо мыши — приближение/отдаление · Зажмите левую кнопку и ведите — перемещение · «100%» — сброс
      </div>
    </div>
  )
}
