import { useParams } from 'react-router'

/** 不是正整數，或超出可精確表示的範圍時為 `null`。 */
export function parseId(value: string): number | null {
  const id = /^[1-9]\d*$/.test(value) ? Number(value) : Number.NaN
  return Number.isSafeInteger(id) ? id : null
}

/** 網址中的編號。不合法時為 `null`，視為找不到頁面。 */
export function useIdParam(name: string): number | null {
  return parseId(useParams()[name] ?? '')
}
