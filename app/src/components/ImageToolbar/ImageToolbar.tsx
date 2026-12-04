import { useState } from 'react'
import moreIcon from '../TextToolbar/icons/dots.png'
import '../TextToolbar/TextToolbar.css'

export default function ImageToolbar({ centerX, top, onInfo }: {
  centerX: number; top: number; onInfo: () => void
}) {
  const [open, setOpen] = useState(false)
  return <div className="text-toolbar" style={{ left: Math.max(12, Math.min(window.innerWidth - 64, centerX - 25)), top }}
    role="toolbar" aria-label="Действия с изображением" onPointerDown={(event) => event.stopPropagation()}>
    <div className="text-toolbar__row"><div className="text-toolbar__control">
      <button className="text-toolbar__icon-button" type="button" aria-label="Дополнительные действия"
        aria-expanded={open} onClick={() => setOpen((value) => !value)}>
        <img className="text-toolbar__asset-icon text-toolbar__asset-icon--more" src={moreIcon} alt="" />
      </button>
      {open && <div className="text-toolbar__popover text-toolbar__popover--more" role="group" aria-label="Дополнительные действия">
        <button className="text-toolbar__menu-item" type="button" onClick={() => { setOpen(false); onInfo() }}>Сведения</button>
      </div>}
    </div></div>
  </div>
}
