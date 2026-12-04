import { ensureGuestIdentity } from './demoProfile'

export type BoardScope = 'mine' | 'public'
// The scope field is retained for data created before administrator folders were unified.
export type BoardFolder = { id: string; name: string; color: string; scope: BoardScope }

export type FolderState = {
  folders: BoardFolder[]
  boardFolders: Record<string, string[]>
}

const STORAGE_KEY = 'doska-folders-v1'

export function loadFolderState(): FolderState {
  try {
    const value = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null') as Partial<FolderState> | null
    const folders = Array.isArray(value?.folders)
      ? value.folders.filter((folder): folder is BoardFolder =>
        typeof folder?.id === 'string' && typeof folder.name === 'string'
        && typeof folder.color === 'string' && /^#[0-9a-f]{6}$/i.test(folder.color))
        .map((folder) => ({ ...folder, scope: folder.scope === 'mine' ? 'mine' as const : 'public' as const }))
      : []
    const known = new Set(folders.map((folder) => folder.id))
    const boardFolders: Record<string, string[]> = {}
    if (value?.boardFolders && typeof value.boardFolders === 'object') {
      for (const [boardId, folderIds] of Object.entries(value.boardFolders)) {
        if (Array.isArray(folderIds)) boardFolders[boardId] = folderIds.filter((id): id is string =>
          typeof id === 'string' && known.has(id))
      }
    }
    return { folders, boardFolders }
  } catch {
    return { folders: [], boardFolders: {} }
  }
}

async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  await ensureGuestIdentity()
  const response = await fetch(path, { method, cache: method === 'GET' ? 'no-store' : 'default',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body) })
  if (!response.ok) throw new Error(`Сервер вернул ${response.status}`)
  return response.status === 204 ? undefined as T : response.json() as Promise<T>
}

export const listFolders = () => api<FolderState>('/api/folders')
export const createFolder = (name: string, color: string) =>
  api<BoardFolder>('/api/folders', 'POST', { name, color })
export const editFolder = (id: string, name: string, color: string) =>
  api<BoardFolder>(`/api/folders/${encodeURIComponent(id)}`, 'PATCH', { name, color })
export const deleteFolder = (id: string) => api<void>(`/api/folders/${encodeURIComponent(id)}`, 'DELETE')
export const toggleBoardFolder = (boardId: string, folderId: string) =>
  api<{ assigned: boolean }>(`/api/boards/${encodeURIComponent(boardId)}/folders/${encodeURIComponent(folderId)}`, 'POST')
export const importLegacyPublicFolders = (state: FolderState) =>
  api<{ imported: boolean }>('/api/folders/import-legacy', 'POST', {
    folders: state.folders.filter((folder) => folder.scope === 'public'), boardFolders: state.boardFolders,
  })
export const importLegacyPersonalFolders = (state: FolderState) =>
  api<{ imported: boolean }>('/api/folders/import-personal', 'POST', {
    folders: state.folders.filter((folder) => folder.scope === 'mine'), boardFolders: state.boardFolders,
  })
export function foldersSocket() {
  return new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/api/folders/ws`)
}
