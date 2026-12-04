export const AUTH_CHANGED_EVENT = 'surf-auth-changed'
let authenticated = false

export function setProfileAuthenticated(value: boolean) {
  if (authenticated === value) return
  authenticated = value
  window.dispatchEvent(new Event(AUTH_CHANGED_EVENT))
}

export async function authMe(): Promise<{ authenticated: boolean; name: string; demoAdminPasswordRequired: boolean }> {
  const response = await fetch('/api/auth/me')
  if (!response.ok) throw new Error('Не удалось проверить вход')
  const status = await response.json() as { authenticated: boolean; name: string; demoAdminPasswordRequired?: boolean }
  return { authenticated: status.authenticated, name: status.name,
    demoAdminPasswordRequired: Boolean(status.demoAdminPasswordRequired) }
}

export async function authLogin(password = ''): Promise<{ name: string }> {
  const response = await fetch('/api/auth/login', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password }) })
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null
    throw new Error(typeof body?.detail === 'string' ? body.detail : 'Не удалось войти')
  }
  return response.json() as Promise<{ name: string }>
}

export async function authLogout(): Promise<{ name: string }> {
  const response = await fetch('/api/auth/logout', { method: 'POST' })
  if (!response.ok) throw new Error('Не удалось выйти')
  return response.json() as Promise<{ name: string }>
}
