export function reloadAt(path: string): void {
  window.location.assign(path)
}

/** 登入後要回到的路徑。只接受站內路徑，避免被導向其他網站。 */
export function safeReturnTo(value: string | null): string {
  if (value === null) return '/events'
  const url = URL.parse(value, window.location.origin)
  if (url === null || url.origin !== window.location.origin || !value.startsWith('/')) {
    return '/events'
  }
  return url.pathname + url.search + url.hash
}

export function loginPath(returnTo: string): string {
  return returnTo === '/' ? '/login' : `/login?${new URLSearchParams({ returnTo })}`
}
