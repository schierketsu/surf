export type BoardScope = 'mine' | 'public'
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

export function saveFolderState(state: FolderState) {
  const folders = state.folders.filter((folder) => folder.scope === 'mine')
  const ids = new Set(folders.map((folder) => folder.id))
  const boardFolders = Object.fromEntries(Object.entries(state.boardFolders).map(([boardId, folderIds]) =>
    [boardId, folderIds.filter((id) => ids.has(id))]))
  try { window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ folders, boardFolders })) }
  catch (error) { console.error('Не удалось сохранить папки', error) }
}

async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await fetch(path, { method, cache: method === 'GET' ? 'no-store' : 'default',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body) })
  if (!response.ok) throw new Error(`Сервер вернул ${response.status}`)
  return response.status === 204 ? undefined as T : response.json() as Promise<T>
}

export const listPublicFolders = () => api<FolderState>('/api/folders')
export const createPublicFolder = (name: string, color: string) =>
  api<BoardFolder>('/api/folders', 'POST', { name, color })
export const editPublicFolder = (id: string, name: string, color: string) =>
  api<BoardFolder>(`/api/folders/${encodeURIComponent(id)}`, 'PATCH', { name, color })
export const deletePublicFolder = (id: string) => api<void>(`/api/folders/${encodeURIComponent(id)}`, 'DELETE')
export const togglePublicBoardFolder = (boardId: string, folderId: string) =>
  api<{ assigned: boolean }>(`/api/boards/${encodeURIComponent(boardId)}/folders/${encodeURIComponent(folderId)}`, 'POST')
export const importLegacyPublicFolders = (state: FolderState) =>
  api<{ imported: boolean }>('/api/folders/import-legacy', 'POST', {
    folders: state.folders.filter((folder) => folder.scope === 'public'), boardFolders: state.boardFolders,
  })
export function publicFoldersSocket() {
  return new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/api/folders/ws`)
}
