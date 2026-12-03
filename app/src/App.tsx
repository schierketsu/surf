import { useEffect, useRef, useState, type MouseEvent } from 'react'
import BoardCanvas from './BoardCanvas'
import { createBoard, deleteBoard, listBoards, migrateLegacyBoards, removeBoardFromRecent,
  renameBoard, setBoardFavorite,
  type BoardSummary } from './boardStorage'
import { createPublicFolder, deletePublicFolder, editPublicFolder, importLegacyPublicFolders,
  listPublicFolders, loadFolderState, publicFoldersSocket, saveFolderState, togglePublicBoardFolder,
  type BoardScope } from './folderStorage'
import { authLogin, authLogout, authMe, setProfileAuthenticated } from './demoProfile'
import TemplateControl from './components/TemplateControl/TemplateControl'
import { TEXT_COLORS } from './components/TextToolbar/TextToolbar'
import menuIcon from '../../assets/free-icon-setting-2040504.png'
import emptyStarIcon from '../../assets/free-icon-star-1828970.png'
import filledStarIcon from '../../assets/free-icon-star-1828884 (1).png'
import './HomeScreen.css'

type BoardId = string
type DashboardSection = 'mine' | 'all' | 'recent' | 'favorites'
const boardPath = (id: BoardId) => `/doska/${id}`
const CARDS_PER_PAGE = 15
const MAX_FOLDER_NAME_LENGTH = 12
const MAX_BOARD_NAME_LENGTH = 10
const MAX_FOLDERS_PER_SCOPE = 5
const FOLDER_COLORS = TEXT_COLORS.filter(({ name }) => name !== 'Белый' && name !== 'Жёлтый')
const AVATAR_COLORS = TEXT_COLORS.slice(0, 10).map(({ value }) => value)

function profileAvatarColor(name: string) {
  const hash = Array.from(name).reduce((value, character) => (value * 31 + character.codePointAt(0)!) >>> 0, 0)
  return AVATAR_COLORS[hash % AVATAR_COLORS.length]
}

function paginationItems(current: number, total: number): Array<number | 'ellipsis'> {
  const visible = new Set([1, total, current - 1, current, current + 1])
  if (current <= 2) visible.add(3)
  if (current >= total - 1) visible.add(total - 2)
  const pages = [...visible].filter((page) => page >= 1 && page <= total).sort((a, b) => a - b)
  const items: Array<number | 'ellipsis'> = []
  pages.forEach((page, index) => {
    if (index > 0) {
      const gap = page - pages[index - 1]
      if (gap === 2) items.push(page - 1)
      else if (gap > 2) items.push('ellipsis')
    }
    items.push(page)
  })
  return items
}

function currentPage() {
  return window.location.pathname.startsWith('/doska/')
    ? decodeURIComponent(window.location.pathname.slice('/doska/'.length)) : 'home'
}

export default function App() {
  const [boards, setBoards] = useState<BoardSummary[]>([])
  const [boardError, setBoardError] = useState('')
  const [page, setPage] = useState(currentPage)
  const [authenticated, setAuthenticated] = useState(false)
  const [profileName, setProfileName] = useState('—')
  const [adminPasswordRequired, setAdminPasswordRequired] = useState(false)
  const [authReady, setAuthReady] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [dashboardPage, setDashboardPage] = useState(1)
  const [activeScope, setActiveScope] = useState<DashboardSection>('mine')
  const [loginOpen, setLoginOpen] = useState(false)
  const [loginPassword, setLoginPassword] = useState('')
  const [loginError, setLoginError] = useState('')
  const [loginSaving, setLoginSaving] = useState(false)
  const [previews, setPreviews] = useState<Record<string, string>>({})
  const [openBoardMenuId, setOpenBoardMenuId] = useState<BoardId | null>(null)
  const [favoriteSavingIds, setFavoriteSavingIds] = useState<string[]>([])
  const favoriteRequestsRef = useRef(new Set<string>())
  const [recentRemovingId, setRecentRemovingId] = useState<string | null>(null)
  const recentRequestsRef = useRef(new Set<string>())
  const [openFolderMenuId, setOpenFolderMenuId] = useState<string | null>(null)
  const [folderMenuColorsOpen, setFolderMenuColorsOpen] = useState(false)
  const [folderState, setFolderState] = useState(loadFolderState)
  const legacyFolderStateRef = useRef(folderState)
  const legacyImportAttemptedRef = useRef(false)
  const folderRefreshSeqRef = useRef(0)
  const [folderDraft, setFolderDraft] = useState<{ id?: string; name: string; color: string; scope: BoardScope } | null>(null)
  const [boardDraft, setBoardDraft] = useState<{ id: BoardId; name: string } | null>(null)
  const [boardRenameSaving, setBoardRenameSaving] = useState(false)
  const [boardRenameError, setBoardRenameError] = useState('')
  const [newBoardName, setNewBoardName] = useState<string | null>(null)
  const [newBoardScope, setNewBoardScope] = useState<BoardScope>('mine')
  const [boardCreateSaving, setBoardCreateSaving] = useState(false)
  const [boardCreateError, setBoardCreateError] = useState('')
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(null)
  const [folderMenuOpensLeft, setFolderMenuOpensLeft] = useState(false)
  const saveBoardRef = useRef<(() => Promise<string>) | null>(null)
  const boardMenuRef = useRef<HTMLDivElement>(null)
  const folderMenuRef = useRef<HTMLDivElement>(null)
  const folderNameRef = useRef<HTMLInputElement>(null)
  const boardNameRef = useRef<HTMLInputElement>(null)
  const boardRenameDialogRef = useRef<HTMLDialogElement>(null)
  const newBoardNameRef = useRef<HTMLInputElement>(null)
  const boardCreateDialogRef = useRef<HTMLDialogElement>(null)
  const loginDialogRef = useRef<HTMLDialogElement>(null)
  const loginPasswordRef = useRef<HTMLInputElement>(null)
  const folderEditorRef = useRef<HTMLDivElement>(null)
  const addFolderRef = useRef<HTMLButtonElement>(null)
  const isEditingFolder = folderDraft !== null
  const isCreatingFolder = folderDraft !== null && !folderDraft.id
  const publicFolders = folderState.folders.filter((folder) => folder.scope === 'public')
  const folderScope: BoardScope = activeScope === 'all' ? 'public' : 'mine'
  const activeFolderCount = folderState.folders.filter((folder) => folder.scope === folderScope).length
  const assignedFolders = Object.fromEntries(boards.map((board) => [board.id,
    folderState.folders.filter((folder) => folder.scope === board.scope
      && folderState.boardFolders[board.id]?.includes(folder.id))])) as Record<BoardId, typeof publicFolders>
  const visibleBoards = boards.filter((board) => (activeScope === 'mine' ? board.owned && board.scope === 'mine'
    : activeScope === 'all' ? authenticated : activeScope === 'recent' ? Boolean(board.lastOpenedAt) : board.favorite)
    && (!selectedFolderId || assignedFolders[board.id].some((folder) => folder.id === selectedFolderId))
    && board.name.toLocaleLowerCase('ru-RU').includes(searchQuery.trim().toLocaleLowerCase('ru-RU')))
    .sort((first, second) => new Date(activeScope === 'recent' ? second.lastOpenedAt ?? second.createdAt : second.createdAt).getTime()
      - new Date(activeScope === 'recent' ? first.lastOpenedAt ?? first.createdAt : first.createdAt).getTime())
  const dashboardPageCount = Math.max(1, Math.ceil(visibleBoards.length / CARDS_PER_PAGE))

  useEffect(() => setDashboardPage((current) => Math.min(current, dashboardPageCount)), [dashboardPageCount])
  useEffect(() => {
    if (selectedFolderId && !folderState.folders.some((folder) => folder.id === selectedFolderId)) {
      setSelectedFolderId(null)
      setOpenFolderMenuId(null)
    }
  }, [folderState, selectedFolderId])

  useEffect(() => {
    let active = true
    const refresh = () => { void authMe().then((status) => {
      if (!active) return
      const value = status.authenticated
      setAuthReady(true)
      setAdminPasswordRequired(status.demoAdminPasswordRequired)
      setAuthenticated(value)
      setProfileName(status.name)
      setProfileAuthenticated(value)
      setActiveScope((current) => (value && (current === 'recent' || current === 'favorites'))
        || (!value && current === 'all') ? 'mine' : current)
      void (value ? migrateLegacyBoards() : Promise.resolve()).catch((error) =>
        console.error('Не удалось перенести локальные доски', error)).finally(() => void listBoards().then(setBoards))
      if (value) void refreshPublicFolders(true).catch(() => setBoardError('Не удалось перенести общие папки'))
    }).catch(() => { if (active) setBoardError('Не удалось проверить вход') }) }
    refresh()
    window.addEventListener('focus', refresh)
    return () => { active = false; window.removeEventListener('focus', refresh) }
  }, [])

  const submitLogin = async () => {
    if (loginSaving) return
    setLoginSaving(true)
    try {
      const profile = await authLogin(loginPassword)
      setAuthenticated(true)
      setProfileName(profile.name)
      setProfileAuthenticated(true)
      setActiveScope('mine')
      setLoginOpen(false)
      setLoginPassword('')
      setLoginError('')
      setBoardError('')
      await migrateLegacyBoards().catch((error) => console.error('Не удалось перенести локальные доски', error))
      setBoards(await listBoards())
      await refreshPublicFolders(true)
    } catch (error) { setLoginError(error instanceof Error ? error.message : 'Не удалось войти') }
    finally { setLoginSaving(false) }
  }

  const leaveProfile = async () => {
    try {
      const profile = await authLogout()
      setAuthenticated(false)
      setProfileName(profile.name)
      setProfileAuthenticated(false)
      setActiveScope('mine')
      setSelectedFolderId(null)
      setBoards(await listBoards())
    } catch { setBoardError('Не удалось выйти') }
  }

  useEffect(() => saveFolderState(folderState), [folderState])
  const refreshPublicFolders = async (allowLegacyImport = false) => {
    const sequence = ++folderRefreshSeqRef.current
    let shared = await listPublicFolders()
    if (allowLegacyImport && !legacyImportAttemptedRef.current) {
      legacyImportAttemptedRef.current = true
      if (!shared.folders.length && legacyFolderStateRef.current.folders.some((folder) => folder.scope === 'public')) {
        await importLegacyPublicFolders(legacyFolderStateRef.current)
        shared = await listPublicFolders()
      }
    }
    if (sequence !== folderRefreshSeqRef.current) return
    setFolderState((current) => {
      const personal = current.folders.filter((folder) => folder.scope === 'mine')
      const personalIds = new Set(personal.map((folder) => folder.id))
      const personalAssignments = Object.fromEntries(Object.entries(current.boardFolders).map(([boardId, ids]) =>
        [boardId, ids.filter((id) => personalIds.has(id))]))
      return { folders: [...personal, ...shared.folders],
        boardFolders: { ...personalAssignments, ...shared.boardFolders } }
    })
  }
  useEffect(() => {
    if (!authenticated) return
    let stopped = false
    let socket: WebSocket | null = null
    let retry: number | undefined
    const refresh = () => { void refreshPublicFolders().catch(() => {
      if (!stopped) setBoardError('Не удалось загрузить общие папки. Проверьте соединение с сервером.')
    }) }
    const connect = () => {
      if (stopped) return
      socket = publicFoldersSocket()
      socket.onmessage = refresh
      socket.onclose = () => { if (!stopped) retry = window.setTimeout(connect, 2000) }
    }
    refresh()
    connect()
    const interval = window.setInterval(refresh, 5000)
    return () => { stopped = true; window.clearInterval(interval); window.clearTimeout(retry); socket?.close() }
  }, [authenticated])
  useEffect(() => {
    const dialog = loginDialogRef.current
    if (!dialog) return
    if (loginOpen && !dialog.open) dialog.showModal()
    if (!loginOpen && dialog.open) dialog.close()
    if (loginOpen) loginPasswordRef.current?.focus()
  }, [loginOpen])
  useEffect(() => {
    if (!isEditingFolder) return
    const input = folderNameRef.current
    if (!input) return
    if (isCreatingFolder) input.select()
    else {
      input.focus()
      input.setSelectionRange(input.value.length, input.value.length)
    }
  }, [isEditingFolder, isCreatingFolder, folderDraft?.id])

  useEffect(() => {
    const dialog = boardRenameDialogRef.current
    if (!dialog) return
    if (!boardDraft) {
      if (dialog.open) dialog.close()
      return
    }
    if (!dialog.open) dialog.showModal()
    boardNameRef.current?.focus()
    boardNameRef.current?.select()
  }, [boardDraft?.id])

  useEffect(() => {
    const dialog = boardCreateDialogRef.current
    if (!dialog) return
    if (newBoardName === null) {
      if (dialog.open) dialog.close()
      return
    }
    if (!dialog.open) dialog.showModal()
    newBoardNameRef.current?.focus()
  }, [newBoardName === null])

  useEffect(() => {
    if (!isCreatingFolder) return
    const cancelOutside = (event: PointerEvent) => {
      if (!(event.target instanceof Node)) return
      if (folderEditorRef.current?.contains(event.target) || addFolderRef.current?.contains(event.target)) return
      setFolderDraft(null)
    }
    document.addEventListener('pointerdown', cancelOutside)
    return () => document.removeEventListener('pointerdown', cancelOutside)
  }, [isCreatingFolder])

  useEffect(() => {
    if (!openBoardMenuId) return
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !boardMenuRef.current?.contains(event.target)) {
        setOpenBoardMenuId(null)
      }
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpenBoardMenuId(null)
    }
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [openBoardMenuId])

  useEffect(() => {
    if (!openFolderMenuId) return
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !folderMenuRef.current?.contains(event.target)) {
        setOpenFolderMenuId(null)
        setFolderMenuColorsOpen(false)
      }
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      setOpenFolderMenuId(null)
      setFolderMenuColorsOpen(false)
    }
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [openFolderMenuId])

  useEffect(() => {
    let cancelled = false
    const refresh = () => { void listBoards().then((items) => {
      if (!cancelled) {
        setBoards(items)
        setPreviews(Object.fromEntries(items.map((item) => [item.id, item.preview])))
        setBoardError('')
      }
    }).catch(() => { if (!cancelled) setBoardError('Не удалось загрузить доски. Проверьте соединение с сервером.') }) }
    refresh()
    window.addEventListener('focus', refresh)
    const interval = window.setInterval(refresh, 5000)
    return () => { cancelled = true; window.removeEventListener('focus', refresh); window.clearInterval(interval) }
  }, [])

  useEffect(() => {
    const onPopState = () => setPage(currentPage())
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  const openBoard = (event: MouseEvent<HTMLAnchorElement>, id: BoardId) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    setOpenBoardMenuId(null)
    setBoardDraft(null)
    window.history.pushState(null, '', boardPath(id))
    setPage(id)
  }

  const returnToDashboard = async () => {
    try {
      const preview = await saveBoardRef.current?.()
      if (preview !== undefined) setPreviews((current) => ({ ...current, [page]: preview }))
    } catch (error) { console.error('Не удалось сохранить доску', error); return }
    window.history.pushState(null, '', '/')
    setPage('home')
    void listBoards().then(setBoards).catch(() => setBoardError('Не удалось обновить список досок'))
  }

  const addBoard = async () => {
    if (newBoardName === null || boardCreateSaving) return
    const name = newBoardName.trim()
    if (!name) {
      setBoardCreateError('Введите название доски')
      newBoardNameRef.current?.focus()
      return
    }
    if ([...name].length > MAX_BOARD_NAME_LENGTH) {
      setBoardCreateError('Название доски — не больше 10 символов')
      return
    }
    setBoardCreateSaving(true)
    try {
      const targetFolderId = authenticated && newBoardScope === folderScope ? selectedFolderId : null
      const created = await createBoard(name, newBoardScope,
        newBoardScope === 'public' ? targetFolderId ?? undefined : undefined)
      setBoards((current) => [...current, created])
      setNewBoardName(null)
      setActiveScope(newBoardScope === 'public' ? 'all' : 'mine')
      setSelectedFolderId(targetFolderId)
      setBoardCreateError('')
      setSearchQuery('')
      setDashboardPage(1)
      setBoardError('')
      if (targetFolderId) {
        if (newBoardScope === 'mine') setFolderState((current) => ({ ...current,
          boardFolders: { ...current.boardFolders, [created.id]: [targetFolderId] } }))
        else void refreshPublicFolders().catch(() => setBoardError('Доска создана, но не удалось обновить папки'))
      }
    } catch (error) { setBoardCreateError(error instanceof Error ? error.message : 'Не удалось создать доску') }
    finally { setBoardCreateSaving(false) }
  }
  const cancelBoardCreate = () => {
    if (boardCreateSaving) return
    setNewBoardName(null)
    setBoardCreateError('')
  }
  const saveBoardName = async () => {
    if (!boardDraft || boardRenameSaving) return
    const { id } = boardDraft
    const name = boardDraft.name.trim()
    if (!name) {
      setBoardRenameError('Введите название доски')
      boardNameRef.current?.focus()
      return
    }
    if ([...name].length > MAX_BOARD_NAME_LENGTH) {
      setBoardRenameError('Название доски — не больше 10 символов')
      return
    }
    if (boards.find((board) => board.id === id)?.name === name) {
      setBoardDraft(null)
      setBoardRenameError('')
      return
    }
    setBoardRenameSaving(true)
    try {
      const changed = await renameBoard(id, name)
      setBoards((current) => current.map((item) => item.id === id ? { ...item, ...changed,
        favorite: item.favorite, lastOpenedAt: item.lastOpenedAt } : item))
      setBoardDraft((current) => current?.id === id ? null : current)
      setBoardRenameError('')
    } catch { setBoardRenameError('Не удалось переименовать доску') }
    finally { setBoardRenameSaving(false) }
  }
  const cancelBoardRename = () => {
    if (boardRenameSaving) return
    setBoardDraft(null)
    setBoardRenameError('')
  }
  const removeBoard = async (board: BoardSummary) => {
    if (!authenticated && !board.owned) return
    try {
      await deleteBoard(board.id)
      setBoards((current) => current.filter((item) => item.id !== board.id))
      setBoardDraft((current) => current?.id === board.id ? null : current)
      setFolderState((current) => ({ ...current, boardFolders: Object.fromEntries(Object.entries(current.boardFolders).filter(([id]) => id !== board.id)) }))
      setOpenBoardMenuId(null)
    } catch { setBoardError('Не удалось удалить доску') }
  }

  const toggleFavorite = async (board: BoardSummary) => {
    if (favoriteRequestsRef.current.has(board.id)) return
    favoriteRequestsRef.current.add(board.id)
    setFavoriteSavingIds((current) => [...current, board.id])
    try {
      const { favorite } = await setBoardFavorite(board.id, !board.favorite)
      setBoards((current) => current.map((item) => item.id === board.id ? { ...item, favorite } : item))
      setOpenBoardMenuId(null)
    } catch { setBoardError('Не удалось изменить избранное') }
    finally {
      favoriteRequestsRef.current.delete(board.id)
      setFavoriteSavingIds((current) => current.filter((id) => id !== board.id))
    }
  }

  const removeFromRecent = async (board: BoardSummary) => {
    if (!board.lastOpenedAt || recentRequestsRef.current.has(board.id)) return
    recentRequestsRef.current.add(board.id)
    setRecentRemovingId(board.id)
    try {
      await removeBoardFromRecent(board.id)
      setBoards((current) => current.map((item) => item.id === board.id ? { ...item, lastOpenedAt: null } : item))
      setOpenBoardMenuId(null)
      setBoardError('')
    } catch { setBoardError('Не удалось убрать доску из недавних') }
    finally {
      recentRequestsRef.current.delete(board.id)
      setRecentRemovingId(null)
    }
  }

  const changeDashboardPage = (nextPage: number) => {
    if (nextPage < 1 || nextPage > dashboardPageCount) return
    setOpenBoardMenuId(null)
    setBoardDraft(null)
    setDashboardPage(nextPage)
    window.requestAnimationFrame(() => window.scrollTo(0, 0))
  }

  const selectScope = (scope: DashboardSection) => {
    setActiveScope(scope)
    setSelectedFolderId(null)
    setFolderDraft(null)
    setBoardDraft(null)
    setOpenBoardMenuId(null)
    setOpenFolderMenuId(null)
    setDashboardPage(1)
  }

  const startFolder = (scope: BoardScope) => {
    if (!authenticated) return
    if (folderState.folders.filter((folder) => folder.scope === scope).length >= MAX_FOLDERS_PER_SCOPE) {
      setBoardError('В разделе может быть не больше 5 папок.')
      return
    }
    setActiveScope(scope === 'public' ? 'all' : 'mine')
    setSelectedFolderId(null)
    setOpenFolderMenuId(null)
    if (folderDraft?.scope === scope) { folderNameRef.current?.focus(); return }
    const used = new Set(folderState.folders.filter((folder) => folder.scope === scope)
      .map((folder) => folder.color.toUpperCase()))
    const color = FOLDER_COLORS.find(({ value }) => !used.has(value.toUpperCase()))?.value ?? '#272727'
    setFolderDraft({ name: 'Без названия', color, scope })
  }

  const saveFolder = async () => {
    if (!folderDraft) return
    const name = folderDraft.name.trim().slice(0, MAX_FOLDER_NAME_LENGTH).trim() || 'Без названия'
    if (folderDraft.scope === 'public') {
      try {
        if (folderDraft.id) await editPublicFolder(folderDraft.id, name, folderDraft.color)
        else await createPublicFolder(name, folderDraft.color)
        await refreshPublicFolders()
        setFolderDraft(null)
        setBoardError('')
      } catch {
        setBoardError('Не удалось сохранить общую папку. Возможно, цвет уже занят.')
      }
      return
    }
    if (folderDraft.id) {
      setFolderState((current) => ({ ...current, folders: current.folders.map((folder) =>
        folder.id === folderDraft.id ? { ...folder, name, color: folderDraft.color } : folder) }))
    } else {
      if (folderState.folders.filter((folder) => folder.scope === folderDraft.scope).length >= MAX_FOLDERS_PER_SCOPE) {
        setBoardError('В разделе может быть не больше 5 папок.')
        setFolderDraft(null)
        return
      }
      const id = crypto.randomUUID()
      const scope = folderDraft.scope
      const preferredColor = folderDraft.color
      setFolderState((current) => {
        const inScope = current.folders.filter((folder) => folder.scope === scope)
        if (inScope.length >= MAX_FOLDERS_PER_SCOPE) return current
        const used = new Set(inScope.map((folder) => folder.color.toUpperCase()))
        const color = !used.has(preferredColor.toUpperCase()) ? preferredColor
          : FOLDER_COLORS.find(({ value }) => !used.has(value.toUpperCase()))?.value
        if (!color) return current
        return { ...current, folders: [{ id, name, color, scope }, ...current.folders] }
      })
    }
    setFolderDraft(null)
  }

  const deleteFolder = async (id: string) => {
    if (folderState.folders.some((folder) => folder.id === id && folder.scope === 'public')) {
      try { await deletePublicFolder(id); await refreshPublicFolders() }
      catch { setBoardError('Не удалось удалить общую папку'); return }
    } else {
    setFolderState((current) => ({
      folders: current.folders.filter((folder) => folder.id !== id),
      boardFolders: Object.fromEntries(Object.entries(current.boardFolders).map(([boardId, folderIds]) =>
        [boardId, folderIds.filter((folderId) => folderId !== id)])),
    }))
    }
    if (selectedFolderId === id) { setSelectedFolderId(null); setDashboardPage(1) }
    setOpenFolderMenuId(null)
    setFolderMenuColorsOpen(false)
  }

  const changeFolderColor = async (id: string, color: string) => {
    const folder = folderState.folders.find((item) => item.id === id)
    if (folder?.scope === 'public') {
      try { await editPublicFolder(id, folder.name, color); await refreshPublicFolders() }
      catch { setBoardError('Не удалось изменить цвет общей папки'); return }
    } else {
    setFolderState((current) => {
      const target = current.folders.find((folder) => folder.id === id)
      if (!target || current.folders.some((folder) => folder.id !== id && folder.scope === target.scope
        && folder.color.toUpperCase() === color.toUpperCase())) return current
      return { ...current, folders: current.folders.map((folder) => folder.id === id ? { ...folder, color } : folder) }
    })
    }
    setOpenFolderMenuId(null)
    setFolderMenuColorsOpen(false)
  }

  const toggleBoardFolder = async (boardId: BoardId, folderId: string) => {
    if (folderState.folders.some((folder) => folder.id === folderId && folder.scope === 'mine')) {
      setFolderState((current) => {
        const assigned = current.boardFolders[boardId] ?? []
        const next = assigned.includes(folderId) ? assigned.filter((id) => id !== folderId) : [...assigned, folderId]
        return { ...current, boardFolders: { ...current.boardFolders, [boardId]: next } }
      })
      return
    }
    try { await togglePublicBoardFolder(boardId, folderId); await refreshPublicFolders() }
    catch { setBoardError('Не удалось изменить папку доски') }
  }

  const folderEditor = folderDraft && <div className="home-screen__folder-draft" ref={folderEditorRef}>
    <input ref={folderNameRef} value={folderDraft.name}
      aria-label={folderDraft.id ? 'Название папки' : 'Название новой папки'}
      maxLength={MAX_FOLDER_NAME_LENGTH}
      onChange={(event) => setFolderDraft((current) => current && { ...current, name: event.target.value })}
      onKeyDown={(event) => {
        if (event.key === 'Enter') saveFolder()
        if (event.key === 'Escape') setFolderDraft(null)
      }} />
    <button className="home-screen__save-folder" type="button" aria-label="Сохранить папку"
      onClick={saveFolder}>
      <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="m5 12 5 5 9-10" stroke="currentColor" strokeWidth="2.5"
          strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>
  </div>

  const scope = folderScope

  if (page === 'home') return <main className="home-screen">
    <aside className="home-screen__sidebar" aria-label="Боковая панель">
      <nav className="home-screen__sidebar-nav" aria-label="Разделы досок">
        {(authenticated ? ['mine', 'all'] : ['mine', 'recent', 'favorites']).map((section) => <button className="home-screen__all-boards"
          key={section} type="button"
          data-active={activeScope === section}
          aria-current={activeScope === section && selectedFolderId === null ? 'page' : undefined}
          onClick={() => selectScope(section as DashboardSection)}>{section === 'mine' ? 'Личные доски'
            : section === 'all' ? 'Все доски' : section === 'recent' ? 'Недавние' : 'Избранное'}</button>)}
        {authenticated && <div className="home-screen__board-section">
        <div className="home-screen__folders-row">
          <div className="home-screen__folders" aria-label="Папки">
            <svg className="home-screen__folders-icon" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" strokeWidth="2"
                d="M3 19V6a1 1 0 0 1 1-1h4.032a1 1 0 0 1 .768.36l1.9 2.28a1 1 0 0 0 .768.36H16a1 1 0 0 1 1 1v1M3 19l3-8h15l-3 8H3Z" />
            </svg>
          </div>
          <button className="home-screen__add-folder" type="button" aria-label={`Добавить папку в ${scope === 'mine' ? 'Личные доски' : 'Публичные доски'}`}
            title={activeFolderCount >= MAX_FOLDERS_PER_SCOPE ? 'Максимум 5 папок в разделе' : undefined}
            disabled={activeFolderCount >= MAX_FOLDERS_PER_SCOPE}
            ref={addFolderRef} onClick={() => startFolder(scope)}>
            <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>
        <div className="home-screen__folder-list" id={`home-screen-folder-list-${scope}`}>
          {folderDraft?.scope === scope && !folderDraft.id && folderEditor}
          {folderState.folders.filter((folder) => folder.scope === scope).map((folder) => folderDraft?.id === folder.id ? <div key={folder.id}>{folderEditor}</div>
            : <div className={`home-screen__folder-row${openFolderMenuId === folder.id ? ' home-screen__folder-row--menu-open' : ''}`}
              key={folder.id} ref={openFolderMenuId === folder.id ? folderMenuRef : undefined}>
              <button className="home-screen__folder-item" type="button"
                aria-current={selectedFolderId === folder.id ? 'page' : undefined}
                aria-expanded={openFolderMenuId === folder.id}
                aria-controls={openFolderMenuId === folder.id ? `folder-menu-${folder.id}` : undefined}
                onClick={() => {
                  setOpenBoardMenuId(null)
                  setBoardDraft(null)
                  setFolderMenuColorsOpen(false)
                   if (folderScope === scope && selectedFolderId === folder.id) {
                    setOpenFolderMenuId((current) => current === folder.id ? null : folder.id)
                  } else {
                     setActiveScope(scope === 'public' ? 'all' : 'mine')
                    setSelectedFolderId(folder.id)
                    setOpenFolderMenuId(null)
                    setDashboardPage(1)
                  }
                }}>
                <span className="home-screen__folder-bookmark" style={{ backgroundColor: folder.color }} aria-hidden="true" />
                <span className="home-screen__folder-name">{folder.name}</span>
              </button>
              {openFolderMenuId === folder.id && <div className="home-screen__folder-action-menu" id={`folder-menu-${folder.id}`}
                role="menu" aria-label={`Действия с папкой ${folder.name}`}>
                <button type="button" role="menuitem" onClick={() => deleteFolder(folder.id)}>Удалить</button>
                <button type="button" role="menuitem" onClick={() => {
                  setFolderDraft({ ...folder })
                  setOpenFolderMenuId(null)
                }}>Изменить название</button>
                <button type="button" role="menuitem" aria-expanded={folderMenuColorsOpen}
                  aria-controls={folderMenuColorsOpen ? `folder-menu-colors-${folder.id}` : undefined}
                  onClick={() => setFolderMenuColorsOpen((current) => !current)}>Изменить цвет</button>
                {folderMenuColorsOpen && <div className="home-screen__folder-action-colors"
                  id={`folder-menu-colors-${folder.id}`} role="group" aria-label="Цвет папки">
                  {FOLDER_COLORS.map(({ name, value }) => <button key={value} type="button"
                    className="home-screen__folder-color"
                    aria-label={folderState.folders.some((item) => item.id !== folder.id && item.scope === folder.scope
                      && item.color.toUpperCase() === value.toUpperCase()) ? `${name} — уже используется` : name}
                    title={folderState.folders.some((item) => item.id !== folder.id && item.scope === folder.scope
                      && item.color.toUpperCase() === value.toUpperCase()) ? `${name} — уже используется` : name}
                    disabled={folderState.folders.some((item) => item.id !== folder.id && item.scope === folder.scope
                      && item.color.toUpperCase() === value.toUpperCase())}
                    aria-pressed={folder.color === value} style={{ backgroundColor: value }}
                    onClick={() => changeFolderColor(folder.id, value)} />)}
                </div>}
              </div>}
            </div>)}
        </div>
        </div>}
      </nav>
      <div className="home-screen__profile" data-ready={authReady} aria-busy={!authReady}>
        <span className="home-screen__avatar" aria-hidden="true" style={{
          backgroundColor: profileAvatarColor(profileName), color: '#fff',
        }}>{Array.from(profileName.trim())[0]?.toLocaleUpperCase('ru-RU') ?? 'А'}</span>
        <span className="home-screen__profile-details">
          <span>{profileName}</span>
          <span className="home-screen__profile-role">{authenticated ? 'Администратор' : 'Гость'}</span>
        </span>
        <button className="home-screen__auth-button" type="button"
          disabled={!authReady}
          onClick={() => { if (authenticated) void leaveProfile()
            else if (adminPasswordRequired) { setLoginError(''); setLoginOpen(true) }
            else void submitLogin() }}
          title={authenticated ? 'Выйти из режима администратора' : 'Войти как администратор'}
          aria-label={authenticated ? 'Выйти из режима администратора' : 'Войти как администратор'}>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            {authenticated ? <>
              <path d="M10 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h5" />
              <path d="M9 12h12m-5-5 5 5-5 5" />
            </> : <>
              <path d="M14 4h5a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-5" />
              <path d="M15 12H3m5-5-5 5 5 5" />
            </>}
          </svg>
        </button>
      </div>
    </aside>
    <section className="home-screen__content" aria-label="Список досок">
      <div className="home-screen__header">
        <input className="home-screen__search" type="search" aria-label="Поиск досок" placeholder="Поиск досок"
          value={searchQuery} onChange={(event) => { setSearchQuery(event.target.value); setBoardDraft(null); setDashboardPage(1) }} />
      </div>
      <div className="home-screen__actions">
        {(authenticated || activeScope === 'mine') && <button className="home-screen__create" type="button"
          disabled={!authenticated && boards.filter((board) => board.owned && board.scope === 'mine').length >= 5}
          title={!authenticated && boards.filter((board) => board.owned && board.scope === 'mine').length >= 5
            ? 'Можно создать не больше 5 личных досок' : undefined}
          onClick={() => { setBoardCreateError(''); setNewBoardScope(authenticated && activeScope === 'all' ? 'public' : 'mine'); setNewBoardName('') }}>Новая доска</button>}
        <div className="home-screen__sort-controls" aria-label="Фильтры досок">
          <button className="home-screen__filter" type="button" disabled>Дата создания</button>
          <button className="home-screen__filter" type="button" disabled>
            Сначала новые<span className="home-screen__filter-arrow" aria-hidden="true" />
          </button>
        </div>
      </div>
      {boardError && <p role="alert" className="home-screen__error">{boardError}</p>}
      <div className="home-screen__grid">
        {!selectedFolderId && visibleBoards.length === 0 && !searchQuery &&
          <p className="home-screen__empty-folder home-screen__empty-folder--centered">{activeScope === 'mine' ? 'Личных досок пока нет'
            : activeScope === 'recent' ? 'Вы пока не открывали доски' : activeScope === 'favorites'
              ? 'В избранном пока нет досок' : 'Досок пока нет'}</p>}
        {selectedFolderId && visibleBoards.length === 0 && !searchQuery &&
          <p className="home-screen__empty-folder">В папке пока нет досок</p>}
        {searchQuery && visibleBoards.length === 0 && <p className="home-screen__empty-folder">Доски не найдены</p>}
        {(selectedFolderId ? visibleBoards : visibleBoards.slice((dashboardPage - 1) * CARDS_PER_PAGE, dashboardPage * CARDS_PER_PAGE)).map((board) => <div className="home-screen__item" key={board.id}>
          <div className={`home-screen__thumbnail-wrap${openBoardMenuId === board.id ? ' home-screen__thumbnail-wrap--menu-open' : ''}`}
            ref={openBoardMenuId === board.id ? boardMenuRef : undefined}>
            <a className="home-screen__thumbnail home-screen__thumbnail--active"
              href={boardPath(board.id)} onClick={(event) => openBoard(event, board.id)}
              aria-label={`Открыть доску ${board.name}`}>
              {previews[board.id] && <img className="home-screen__preview" src={previews[board.id]} alt="" />}
            </a>
            {authenticated && assignedFolders[board.id].length > 0 && <span className="home-screen__folder-tags" role="img"
              aria-label={`Папки: ${assignedFolders[board.id].map((folder) => folder.name).join(', ')}`}>
              {assignedFolders[board.id].map((folder) => <span className="home-screen__folder-tag"
                key={folder.id} style={{ backgroundColor: folder.color }} />)}
            </span>}
            {!authenticated && <button className="home-screen__card-favorite-button" type="button"
              aria-label={board.favorite ? `Убрать доску ${board.name} из избранного` : `Добавить доску ${board.name} в избранное`}
              aria-pressed={board.favorite} title={board.favorite ? 'Убрать из избранного' : 'В избранное'}
              disabled={favoriteSavingIds.includes(board.id)} onClick={() => { void toggleFavorite(board) }}>
              <img src={board.favorite ? filledStarIcon : emptyStarIcon} alt="" aria-hidden="true" />
            </button>}
            <button className="home-screen__card-menu-button" type="button"
              aria-label={`Меню доски ${board.name}`} aria-expanded={openBoardMenuId === board.id}
              aria-controls={openBoardMenuId === board.id ? `board-card-menu-${board.id}` : undefined}
              onClick={() => { setOpenFolderMenuId(null); setFolderMenuColorsOpen(false)
                setOpenBoardMenuId((current) => current === board.id ? null : board.id) }}>
              <img src={menuIcon} alt="" aria-hidden="true" />
            </button>
            {openBoardMenuId === board.id && <div id={`board-card-menu-${board.id}`} className="home-screen__card-menu">
              {authenticated && <div className={`home-screen__folder-submenu${folderMenuOpensLeft ? ' home-screen__folder-submenu--left' : ''}`}
                onMouseEnter={(event) => setFolderMenuOpensLeft(window.innerWidth - event.currentTarget.getBoundingClientRect().right < 238)}
                onFocus={(event) => setFolderMenuOpensLeft(window.innerWidth - event.currentTarget.getBoundingClientRect().right < 238)}>
                <button className="home-screen__card-menu-item home-screen__card-menu-item--active" type="button"
                  aria-controls={`board-folder-options-${board.id}`}>Отнести к папке</button>
                <div className="home-screen__board-folder-options" id={`board-folder-options-${board.id}`}
                  role="group" aria-label="Папки доски">
                  {folderState.folders.filter((folder) => folder.scope === board.scope).length === 0 &&
                    <span className="home-screen__no-folders">Папок пока нет</span>}
                  {folderState.folders.filter((folder) => folder.scope === board.scope).map((folder) =>
                    <label className="home-screen__board-folder-option" key={folder.id}>
                    <input type="checkbox" checked={folderState.boardFolders[board.id]?.includes(folder.id) ?? false}
                      onChange={() => toggleBoardFolder(board.id, folder.id)} />
                    <span style={{ color: folder.color }}>{folder.name}</span>
                  </label>)}
                </div>
              </div>}
              {!authenticated && <>
                {activeScope === 'recent' && <button className="home-screen__card-menu-item home-screen__card-menu-item--active"
                  type="button" title="Убрать из Недавних" disabled={recentRemovingId === board.id}
                  onClick={() => { void removeFromRecent(board) }}>Убрать</button>}
                <button className="home-screen__card-menu-item" type="button" disabled>Сведения</button>
              </>}
              {(authenticated || board.owned) && <button className="home-screen__card-menu-item home-screen__card-menu-item--active" type="button"
                onClick={() => {
                  setOpenBoardMenuId(null)
                  setBoardRenameError('')
                  setBoardDraft({ id: board.id, name: board.name })
                }}>Переименовать</button>}
              {(authenticated || board.owned) && <button className="home-screen__card-menu-item home-screen__card-menu-item--active" type="button"
                onClick={() => { void removeBoard(board) }}>Удалить</button>}
            </div>}
          </div>
          <span className="home-screen__name">{board.name}</span>
          {authenticated && activeScope === 'all' && <span className="home-screen__created">
            {board.scope === 'public' ? 'Общая доска' : board.owned ? 'Личная доска администратора' : 'Личная доска гостя'}
          </span>}
          <span className="home-screen__created">Дата создания: {new Date(board.createdAt).toLocaleDateString('ru-RU')}</span>
        </div>)}
      </div>
      <dialog ref={boardCreateDialogRef} className="home-screen__board-dialog"
        aria-label="Создание доски"
        onCancel={(event) => { event.preventDefault(); cancelBoardCreate() }}>
        <form onSubmit={(event) => { event.preventDefault(); void addBoard() }}>
          <input ref={newBoardNameRef} value={newBoardName ?? ''}
            aria-label={boardCreateError ? `Название новой доски. ${boardCreateError}` : 'Название новой доски'}
            title={boardCreateError || undefined} placeholder="Введите название доски"
            maxLength={MAX_BOARD_NAME_LENGTH} disabled={boardCreateSaving}
            aria-invalid={Boolean(boardCreateError)}
            onChange={(event) => { setBoardCreateError(''); setNewBoardName(event.target.value) }} />
          {authenticated && <div className="home-screen__publicity-row">
            <span id="board-publicity-label">Публичность</span>
            <button className="home-screen__publicity-switch" type="button" role="switch"
              aria-labelledby="board-publicity-label" aria-checked={newBoardScope === 'public'}
              data-checked={newBoardScope === 'public'} disabled={boardCreateSaving}
              onClick={() => setNewBoardScope((current) => current === 'public' ? 'mine' : 'public')}>
              <span className="home-screen__publicity-thumb" />
            </button>
          </div>}
          {!authenticated && <p className="home-screen__dialog-note">Личная доска видна вам и администраторам.
            Доступ к ней хранится в этом браузере.</p>}
          <div className="home-screen__dialog-actions">
            <button type="button" disabled={boardCreateSaving} onClick={cancelBoardCreate}>Отмена</button>
            <button type="submit" className="home-screen__dialog-submit" disabled={boardCreateSaving}>
              {boardCreateSaving ? 'Создаю…' : 'Создать'}
            </button>
          </div>
        </form>
      </dialog>
      <dialog ref={loginDialogRef} className="home-screen__board-dialog" aria-label="Вход администратора"
        onCancel={(event) => { event.preventDefault(); if (!loginSaving) setLoginOpen(false) }}>
        <form onSubmit={(event) => { event.preventDefault(); void submitLogin() }}>
          <input ref={loginPasswordRef} type="password" autoComplete="current-password"
            value={loginPassword} placeholder="Пароль администратора" aria-label="Пароль администратора"
            disabled={loginSaving} onChange={(event) => { setLoginPassword(event.target.value); setLoginError('') }} />
          {loginError && <p role="alert" className="home-screen__error">{loginError}</p>}
          <div className="home-screen__dialog-actions">
            <button type="button" disabled={loginSaving} onClick={() => setLoginOpen(false)}>Отмена</button>
            <button type="submit" className="home-screen__dialog-submit" disabled={loginSaving || !loginPassword}>
              {loginSaving ? 'Вхожу…' : 'Войти'}
            </button>
          </div>
        </form>
      </dialog>
      <dialog ref={boardRenameDialogRef} className="home-screen__board-dialog"
        aria-label="Переименование доски"
        onCancel={(event) => { event.preventDefault(); cancelBoardRename() }}>
        <form onSubmit={(event) => { event.preventDefault(); void saveBoardName() }}>
          <input id="board-rename-input" ref={boardNameRef} value={boardDraft?.name ?? ''}
            aria-label={boardRenameError ? `Название доски. ${boardRenameError}` : 'Название доски'}
            title={boardRenameError || undefined} placeholder="Введите название доски"
            maxLength={MAX_BOARD_NAME_LENGTH} disabled={boardRenameSaving}
            aria-invalid={Boolean(boardRenameError)}
            onChange={(event) => {
              setBoardRenameError('')
              setBoardDraft((current) => current && { ...current, name: event.target.value })
            }} />
          <div className="home-screen__dialog-actions">
            <button type="button" disabled={boardRenameSaving} onClick={cancelBoardRename}>Отмена</button>
            <button type="submit" className="home-screen__dialog-submit" disabled={boardRenameSaving}>
              {boardRenameSaving ? 'Сохраняю…' : 'Сохранить'}
            </button>
          </div>
        </form>
      </dialog>
      {!selectedFolderId && dashboardPageCount > 1 && <nav className="home-screen__pagination" aria-label="Страницы досок">
        <button type="button" className="home-screen__pagination-arrow" aria-label="Предыдущая страница"
          disabled={dashboardPage === 1} onClick={() => changeDashboardPage(dashboardPage - 1)}>
          <svg className="home-screen__chevron" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M15.5 5 L8.5 12 L15.5 19" stroke="currentColor" strokeWidth="2.5"
              strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
        {paginationItems(dashboardPage, dashboardPageCount).map((item, index) => item === 'ellipsis'
          ? <span className="home-screen__pagination-ellipsis" aria-hidden="true" key={`ellipsis-${index}`}>…</span>
          : <button type="button" key={item} aria-label={`Страница ${item}`}
              aria-current={item === dashboardPage ? 'page' : undefined}
              onClick={() => changeDashboardPage(item)}>{item}</button>)}
        <button type="button" className="home-screen__pagination-arrow" aria-label="Следующая страница"
          disabled={dashboardPage === dashboardPageCount} onClick={() => changeDashboardPage(dashboardPage + 1)}>
          <svg className="home-screen__chevron" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M8.5 5 L15.5 12 L8.5 19" stroke="currentColor" strokeWidth="2.5"
              strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      </nav>}
    </section>
  </main>

  return (
    <div className="app-shell">
      <BoardCanvas key={page} boardId={page} saveRef={saveBoardRef} />
      <TemplateControl name={boards.find((board) => board.id === page)?.name ?? ''} boardId={page}
        onReturn={returnToDashboard} />
    </div>
  )
}
