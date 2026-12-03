import { forwardRef, useEffect, useImperativeHandle, useState } from 'react'
import type { Point } from './ArrowLayer'
import type { Participant } from './boardStorage'

type View = { scale: number; x: number; y: number }

export type RemoteCursorsHandle = {
  setCursor: (id: string, point: Point | null) => void
  clear: () => void
}

export function participantTextColor(color: string) {
  if (color.toUpperCase() === '#00C853') return '#fff'
  const channels = [1, 3, 5].map((index) => parseInt(color.slice(index, index + 2), 16) / 255)
    .map((value) => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
  const luminance = channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722
  return luminance > 0.179 ? '#272727' : '#fff'
}

const RemoteCursors = forwardRef<RemoteCursorsHandle, { participants: Participant[]; selfId: string; view: View | null }>(
  function RemoteCursors({ participants, selfId, view }, ref) {
    const [cursors, setCursors] = useState<Record<string, Point>>({})

    useImperativeHandle(ref, () => ({
      setCursor(id, point) {
        setCursors((current) => {
          if (point) return { ...current, [id]: point }
          if (!(id in current)) return current
          const next = { ...current }
          delete next[id]
          return next
        })
      },
      clear() { setCursors({}) },
    }), [])

    useEffect(() => {
      const ids = new Set(participants.filter((participant) => participant.online).map((participant) => participant.id))
      setCursors((current) => Object.fromEntries(Object.entries(current).filter(([id]) => ids.has(id))))
    }, [participants])

    if (!view) return null
    return <>{participants.filter((participant) => participant.online && participant.id !== selfId).map((participant) => {
      const point = cursors[participant.id]
      if (!point) return null
      return <div key={participant.id} className="board-remote-cursor"
        style={{ left: view.x + point.x * view.scale - 6, top: view.y + point.y * view.scale - 3 }}>
        <span className="board-remote-cursor__pointer" style={{ backgroundColor: participant.color }} aria-hidden="true" />
        <span title={participant.name} style={{ backgroundColor: participant.color,
          color: participantTextColor(participant.color) }}>{participant.name}</span>
      </div>
    })}</>
  },
)

export default RemoteCursors
