import { useEffect, useRef, useState } from 'react'
import menuIcon from './icons/3rows.svg'
import './TemplateControl.css'

export default function TemplateControl({ name, boardId, onReturn }: { name: string; boardId: string; onReturn: () => void }) {
  const [open, setOpen] = useState(false)
  const [copyFailed, setCopyFailed] = useState(false)
  const [showShortcutHint, setShowShortcutHint] = useState(true)
  const rootRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    setShowShortcutHint(true)
    const timer = window.setTimeout(() => setShowShortcutHint(false), 10_000)
    return () => window.clearTimeout(timer)
  }, [boardId])

  const copyLink = async () => {
    try {
      const url = new URL(`/doska/${encodeURIComponent(boardId)}`, window.location.origin)
      await navigator.clipboard.writeText(url.href)
      setOpen(false)
      setCopyFailed(false)
    } catch { setCopyFailed(true) }
  }

  useEffect(() => {
    if (!open) return
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !rootRef.current?.contains(event.target)) setOpen(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [open])

  return (
    <div ref={rootRef} className="template-control" role="group" aria-label="Текущий шаблон">
      <button className="template-control__more" type="button" aria-label="Меню шаблона" title="Меню шаблона"
        aria-expanded={open} aria-controls={open ? 'template-control-menu' : undefined}
        onClick={() => { setCopyFailed(false); setOpen((current) => !current) }}>
        <img src={menuIcon} alt="" aria-hidden="true" />
      </button>
      <span className="template-control__label">{name}</span>
      {showShortcutHint && <div className="template-control__shortcut-hint">
        <span>переключение режимов V</span>
        <span>временное переключение режима alt</span>
      </div>}
      {open && <div id="template-control-menu" className="template-control__menu" role="menu">
        <button className="template-control__menu-item" type="button" role="menuitem"
          onClick={() => { setOpen(false); onReturn() }}>Вернуться</button>
        <button className="template-control__menu-item" type="button" role="menuitem"
          onClick={() => { void copyLink() }}>
          {copyFailed ? 'Не удалось скопировать' : 'Скопировать ссылку'}
        </button>
      </div>}
    </div>
  )
}
