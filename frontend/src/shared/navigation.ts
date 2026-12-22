export function reloadAt(path: string): void {
  window.location.assign(path)
}

/** 登入後要回到的路徑。只接受站內路徑，避免被導向其他網站。 */
export function safeReturnTo(value: string | null): string {
  if (value === null) return '/events'
  if (!value.startsWith('/')) return '/events'
  let url: URL
  try {
    url = new URL(value, window.location.origin)
  } catch {
    return '/events'
  }
  // 解析後的路徑仍可能以 // 開頭，會被視為其他網站
  if (url.origin !== window.location.origin || url.pathname.startsWith('//')) return '/events'
  return url.pathname + url.search + url.hash
}

export function loginPath(returnTo: string): string {
  return returnTo === '/' ? '/login' : `/login?${new URLSearchParams({ returnTo })}`
}
