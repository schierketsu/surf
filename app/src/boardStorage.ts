import type { Arrow } from './ArrowLayer'
import type { TableItem } from './components/BoardTable/BoardTable'
import type { DrawingItem } from './components/Drawing/Drawing'
import type { StickerItem } from './components/Sticker/Sticker'
import type { TextItem } from './components/TextBox/TextBox'
import type { BoardImageItem } from './components/BoardImage/BoardImage'
import { ensureGuestIdentity } from './demoProfile'

export type SavedBoard = {
  id: string; version: 1; texts: TextItem[]; stickers: StickerItem[]; tables: TableItem[]
  drawings: DrawingItem[]; images: BoardImageItem[]; arrows: Arrow[]; layerOrder: string[]; preview: string
  objectMeta?: Record<string, ObjectMeta>
}
export type ObjectMeta = { createdBy: string; createdAt: string; updatedBy: string; updatedAt: string }
export type BoardSummary = { id: string; name: string; createdAt: string; updatedAt: string; preview: string;
  scope: 'mine' | 'public'; ownerName: string | null; owned: boolean; favorite: boolean; lastOpenedAt: string | null }
export type Participant = { id: string; publicId?: string; name: string; color: string; role: 'guest' | 'admin';
  online: boolean; owner: boolean; canEdit: boolean; editOverride?: boolean | null }
export type ObjectKind = 'texts' | 'stickers' | 'tables' | 'drawings' | 'images' | 'arrows'
export const OBJECT_KINDS: ObjectKind[] = ['texts', 'stickers', 'tables', 'drawings', 'images', 'arrows']
export type BoardPatch = {
  changes: Partial<{ [K in ObjectKind]: SavedBoard[K] }>
  removed: Partial<Record<ObjectKind, string[]>>
  layerOrder?: string[]; preview?: string; objectMeta?: Record<string, ObjectMeta | null>
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  await ensureGuestIdentity()
  const response = await fetch(path, { cache: init?.method && init.method !== 'GET' ? 'default' : 'no-store',
    ...init, headers: { 'Content-Type': 'application/json', ...init?.headers } })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null
    throw new ApiError(response.status, typeof body?.detail === 'string' ? body.detail : undefined)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}
export class ApiError extends Error {
  constructor(readonly status: number, detail?: string) {
    super(detail ?? `Сервер вернул ${status}`)
  }
}
export const listBoards = () => request<BoardSummary[]>('/api/boards')
export const createBoard = (name: string, scope: 'mine' | 'public', folderId?: string) =>
  request<BoardSummary>('/api/boards', { method: 'POST', body: JSON.stringify({ name, scope, folderId }) })
export const renameBoard = (id: string, name: string) => request<BoardSummary>(`/api/boards/${encodeURIComponent(id)}`, {
  method: 'PATCH', body: JSON.stringify({ name }),
})
export const deleteBoard = (id: string) => request<void>(`/api/boards/${encodeURIComponent(id)}`, { method: 'DELETE' })
export const setBoardFavorite = (id: string, favorite: boolean) =>
  request<{ favorite: boolean }>(`/api/boards/${encodeURIComponent(id)}/favorite`, {
    method: 'PUT', body: JSON.stringify({ favorite }),
  })
export const removeBoardFromRecent = (id: string) =>
  request<void>(`/api/boards/${encodeURIComponent(id)}/recent`, { method: 'DELETE' })
export const loadBoard = (id: string) => request<{ content: SavedBoard; revision: number;
  allowEditing: boolean; canEdit: boolean; canManage: boolean }>(`/api/boards/${encodeURIComponent(id)}`)
export const setBoardEditing = (id: string, allowEditing: boolean) =>
  request<{ allowEditing: boolean }>(`/api/boards/${encodeURIComponent(id)}/editing`, {
    method: 'PUT', body: JSON.stringify({ allowEditing }),
  })
export const setParticipantEditing = (id: string, publicId: string, editOverride: boolean | null) =>
  request<{ editOverride: boolean | null }>(`/api/boards/${encodeURIComponent(id)}/participants/${encodeURIComponent(publicId)}/editing`, {
    method: 'PUT', body: JSON.stringify({ editOverride }),
  })
export async function migrateLegacyBoards() {
  const open = indexedDB.open('doska-boards', 1)
  const database = await new Promise<IDBDatabase | null>((resolve) => {
    open.onsuccess = () => resolve(open.result)
    open.onerror = () => resolve(null)
    open.onupgradeneeded = () => { open.transaction?.abort(); resolve(null) }
  })
  if (!database) return
  try {
    const available = new Set((await listBoards()).map((board) => board.id))
    for (const id of ['id1', 'id2']) {
      if (!available.has(id)) continue
      const content = await new Promise<SavedBoard | null>((resolve) => {
        const request = database.transaction('boards', 'readonly').objectStore('boards').get(id)
        request.onsuccess = () => resolve(request.result ?? null)
        request.onerror = () => resolve(null)
      })
      if (!content || !OBJECT_KINDS.some((kind) => content[kind]?.length)) continue
      try {
        await request(`/api/boards/${id}/import-legacy`, { method: 'POST', body: JSON.stringify({ content }) })
      } catch (error) {
        // Older installations may no longer have the original template boards.
        if (!(error instanceof ApiError && error.status === 404)) throw error
      }
    }
  } finally { database.close() }
}
export const sendBoardPatch = (id: string, patch: BoardPatch, sessionToken: string) => request<{ revision: number }>(
  `/api/boards/${encodeURIComponent(id)}/patch`, { method: 'POST', body: JSON.stringify(patch),
    headers: { 'X-Board-Session': sessionToken } })
export const updateBoardProfile = (id: string, sessionToken: string) => request<{ role: Participant['role'] }>(
  `/api/boards/${encodeURIComponent(id)}/profile`, { method: 'POST',
    headers: { 'X-Board-Session': sessionToken } })
export function boardSocket(id: string): WebSocket {
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return new WebSocket(`${protocol}//${location.host}/api/boards/${encodeURIComponent(id)}/ws`)
}
export function diffBoard(previous: SavedBoard, next: SavedBoard): BoardPatch | null {
  const patch: BoardPatch = { changes: {}, removed: {} }
  for (const kind of OBJECT_KINDS) {
    const oldItems = new Map((previous[kind] as { id: string }[]).map((item) => [item.id, JSON.stringify(item)]))
    const newItems = next[kind] as { id: string }[]
    const changed = newItems.filter((item) => oldItems.get(item.id) !== JSON.stringify(item))
    const newIds = new Set(newItems.map((item) => item.id))
    const removed = (previous[kind] as { id: string }[]).filter((item) => !newIds.has(item.id)).map((item) => item.id)
    if (changed.length) (patch.changes as Record<string, unknown>)[kind] = changed
    if (removed.length) patch.removed[kind] = removed
  }
  if (JSON.stringify(previous.layerOrder) !== JSON.stringify(next.layerOrder)) patch.layerOrder = next.layerOrder
  if (previous.preview !== next.preview) patch.preview = next.preview
  return Object.keys(patch.changes).length || Object.keys(patch.removed).length || patch.layerOrder || patch.preview !== undefined ? patch : null
}
export function applyBoardPatch(board: SavedBoard, patch: BoardPatch): SavedBoard {
  const next = { ...board }
  for (const kind of OBJECT_KINDS) {
    const removed = new Set(patch.removed[kind] ?? [])
    const updates = new Map(((patch.changes[kind] ?? []) as { id: string }[]).map((item) => [item.id, item]))
    const current = (board[kind] as { id: string }[]).filter((item) => !removed.has(item.id)).map((item) => {
      const update = updates.get(item.id)
      if (update) updates.delete(item.id)
      return update ?? item
    })
    ;(next as unknown as Record<string, unknown>)[kind] = [...current, ...updates.values()]
  }
  if (patch.layerOrder) next.layerOrder = patch.layerOrder
  if (patch.preview !== undefined) next.preview = patch.preview
  if (patch.objectMeta) {
    next.objectMeta = { ...board.objectMeta }
    for (const [id, meta] of Object.entries(patch.objectMeta)) {
      if (meta) next.objectMeta[id] = meta
      else delete next.objectMeta[id]
    }
  }
  return next
}
