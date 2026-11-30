export const AUTH_CHANGED_EVENT = 'surf-auth-changed'
let authenticated = false

export function setProfileAuthenticated(value: boolean) {
  authenticated = value
  window.dispatchEvent(new Event(AUTH_CHANGED_EVENT))
}

export function profileName() {
  return authenticated ? 'Саламон М.' : 'Аноним'
}

export async function authMe(): Promise<boolean> {
  const response = await fetch('/api/auth/me')
  if (!response.ok) throw new Error('Не удалось проверить вход')
  const status = await response.json() as { authenticated: boolean }
  return status.authenticated
}

export async function authLogin() {
  const response = await fetch('/api/auth/login', { method: 'POST' })
  if (!response.ok) throw new Error('Не удалось войти')
}

export async function authLogout() {
  const response = await fetch('/api/auth/logout', { method: 'POST' })
  if (!response.ok) throw new Error('Не удалось выйти')
}
