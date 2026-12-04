import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

export type DateRange = { start: string; end: string }
export type BoardSort = 'newest' | 'oldest'

const WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
const MONTHS = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь']

export function localDateKey(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

function displayDate(key: string) {
  const [year, month, day] = key.split('-')
  return `${day}.${month}.${year}`
}

export default function DashboardFilters({ range, onRangeChange, sort, onSortChange }: {
  range: DateRange; onRangeChange: (range: DateRange) => void
  sort: BoardSort; onSortChange: (sort: BoardSort) => void
}) {
  const [open, setOpen] = useState<'period' | 'sort' | null>(null)
  const [month, setMonth] = useState(() => {
    const now = new Date()
    return new Date(now.getFullYear(), now.getMonth(), 1)
  })
  const controlsRef = useRef<HTMLDivElement>(null)
  const periodButtonRef = useRef<HTMLButtonElement>(null)
  const calendarRef = useRef<HTMLDivElement>(null)
  const [calendarPosition, setCalendarPosition] = useState({ top: 0, left: 0 })

  useLayoutEffect(() => {
    if (open !== 'period') return
    const positionCalendar = () => {
      const button = periodButtonRef.current
      const calendar = calendarRef.current
      if (!button || !calendar) return
      const anchor = button.getBoundingClientRect()
      const width = calendar.offsetWidth
      const height = calendar.offsetHeight
      const left = Math.max(8, Math.min(anchor.left, window.innerWidth - width - 8))
      const top = window.innerHeight - anchor.bottom >= height + 8
        ? anchor.bottom + 8
        : anchor.top >= height + 8
          ? anchor.top - height - 8
          : Math.max(8, Math.min(anchor.bottom + 8, window.innerHeight - height - 8))
      setCalendarPosition({ top, left })
    }
    positionCalendar()
    window.addEventListener('resize', positionCalendar)
    window.addEventListener('scroll', positionCalendar, true)
    return () => {
      window.removeEventListener('resize', positionCalendar)
      window.removeEventListener('scroll', positionCalendar, true)
    }
  }, [open, month, range.start, range.end])

  useEffect(() => {
    if (!open) return
    const closeOutside = (event: PointerEvent) => {
      if (!controlsRef.current?.contains(event.target as Node)
        && !calendarRef.current?.contains(event.target as Node)) setOpen(null)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(null)
    }
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [open])

  const firstDay = new Date(month.getFullYear(), month.getMonth(), 1)
  const leadingDays = (firstDay.getDay() + 6) % 7
  const daysInMonth = new Date(month.getFullYear(), month.getMonth() + 1, 0).getDate()
  const today = localDateKey(new Date())
  const selectDate = (date: string) => {
    if (range.end && (date === range.start || date === range.end)) {
      onRangeChange({ start: '', end: '' })
      return
    }
    if (!range.start || range.end) onRangeChange({ start: date, end: '' })
    else {
      onRangeChange(date < range.start ? { start: date, end: range.start } : { start: range.start, end: date })
      setOpen(null)
    }
  }

  return <div className="home-screen__sort-controls" ref={controlsRef} aria-label="Фильтры досок">
    <div className="home-screen__filter-wrap">
      <div className="home-screen__period-control" data-active={Boolean(range.start && range.end)}>
        <button className="home-screen__filter" ref={periodButtonRef} type="button" aria-expanded={open === 'period'}
          aria-controls="dashboard-period-calendar"
          onClick={() => {
            if (open !== 'period' && range.start) {
              const [year, monthNumber] = range.start.split('-').map(Number)
              setMonth(new Date(year, monthNumber - 1, 1))
            }
            setOpen(open === 'period' ? null : 'period')
          }}>
          {range.start && range.end ? `${displayDate(range.start)} — ${displayDate(range.end)}` : 'Период'}
        </button>
        {range.start && range.end && <button className="home-screen__period-clear" type="button"
          aria-label="Сбросить период" title="Сбросить период"
          onClick={() => { onRangeChange({ start: '', end: '' }); setOpen(null) }}>
          <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path d="M3 3l10 10M13 3L3 13" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
          </svg>
        </button>}
      </div>
      {open === 'period' && createPortal(<div className="home-screen__calendar" ref={calendarRef}
        style={calendarPosition} id="dashboard-period-calendar">
        <div className="home-screen__calendar-header">
          <button type="button" aria-label="Предыдущий месяц" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}>‹</button>
          <span>{MONTHS[month.getMonth()]} {month.getFullYear()}</span>
          <button type="button" aria-label="Следующий месяц" onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}>›</button>
        </div>
        <div className="home-screen__calendar-grid" role="group" aria-label="Даты создания">
          {WEEKDAYS.map((day) => <span className="home-screen__calendar-weekday" key={day}>{day}</span>)}
          {Array.from({ length: leadingDays }, (_, index) => <span key={`empty-${index}`} />)}
          {Array.from({ length: daysInMonth }, (_, index) => {
            const date = localDateKey(new Date(month.getFullYear(), month.getMonth(), index + 1))
            return <button type="button" key={date} aria-label={displayDate(date)}
              aria-pressed={date === range.start || date === range.end}
              data-in-range={Boolean(range.end && date > range.start && date < range.end)}
              data-today={date === today}
              onClick={() => selectDate(date)}>{index + 1}</button>
          })}
        </div>
      </div>, document.body)}
    </div>
    <div className="home-screen__filter-wrap">
      <button className="home-screen__filter" type="button" aria-expanded={open === 'sort'}
        aria-controls="dashboard-sort-menu" onClick={() => setOpen(open === 'sort' ? null : 'sort')}>
        {sort === 'newest' ? 'Сначала новые' : 'Сначала старые'}<span className="home-screen__filter-arrow" aria-hidden="true" />
      </button>
      {open === 'sort' && <div className="home-screen__sort-menu" id="dashboard-sort-menu" role="group" aria-label="Сортировка">
        {([['newest', 'Сначала новые'], ['oldest', 'Сначала старые']] as const).map(([value, label]) =>
          <button type="button" key={value} aria-pressed={sort === value} onClick={() => { onSortChange(value); setOpen(null) }}>{label}</button>)}
      </div>}
    </div>
  </div>
}
