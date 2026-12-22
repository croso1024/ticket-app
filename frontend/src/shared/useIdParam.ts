import { useParams } from 'react-router'

/** 網址中的編號。不是正整數時為 `null`，視為找不到頁面。 */
export function useIdParam(name: string): number | null {
  const value = useParams()[name] ?? ''
  const id = /^[1-9]\d*$/.test(value) ? Number(value) : Number.NaN
  return Number.isSafeInteger(id) ? id : null
}
