import {
  queryOptions,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query'
import { createContext, useContext } from 'react'

import { getMe, logIn, logOut } from '@/api/auth'
import { hasCode } from '@/api/errors'
import type { EventContent, User } from '@/api/types'
import { reloadAt } from '@/shared/navigation'

const SESSION_KEY = ['session'] as const

/** 登入憑證是 HttpOnly cookie，JavaScript 讀不到，因此由後端判斷是否已登入。未登入時為 `null`。 */
export const sessionQuery = queryOptions({
  queryKey: SESSION_KEY,
  // 不使用 signal：使用後，切換頁面時會隨著元件卸載而取消，並還原成較舊的登入狀態
  queryFn: async ({ client }): Promise<User | null> => {
    const user = await getUser()
    // 使用者可能在另一個分頁登出或切換帳號，前一位使用者的資料不可留給下一位
    if (user?.id !== client.getQueryData<User | null>(SESSION_KEY)?.id) {
      client.removeQueries({ predicate: ({ queryKey }) => queryKey[0] !== SESSION_KEY[0] })
    }
    return user
  },
  staleTime: 60_000,
  // 在另一個分頁切換帳號後，切回此分頁時立即得知
  refetchOnWindowFocus: 'always',
})

async function getUser(): Promise<User | null> {
  try {
    return await getMe()
  } catch (error) {
    if (hasCode(error, 'unauthenticated')) return null
    throw error
  }
}

export const useSession = () => useQuery(sessionQuery)

/**
 * 收到 `unauthenticated`，或即時連線以 4401 關閉時呼叫。
 *
 * 重新向後端確認，而不是直接視為登出：這個回應可能屬於重新登入之前送出的請求。
 */
export function revalidateSession(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: sessionQuery.queryKey })
}

export function useLogIn() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: logIn,
    onSuccess: (user) => {
      // 前一位使用者的資料不可留給下一位
      queryClient.clear()
      queryClient.setQueryData(sessionQuery.queryKey, user)
    },
  })
}

export function useLogOut() {
  return useMutation({
    mutationFn: async () => {
      try {
        await logOut()
      } catch (error) {
        // 憑證已經失效，結果與登出相同
        if (!hasCode(error, 'unauthenticated')) throw error
      }
    },
    // 重新載入頁面，一併清除快取與即時連線
    onSuccess: () => reloadAt('/login'),
  })
}

const UserContext = createContext<User | null>(null)
export const UserProvider = UserContext.Provider

/** 只能在需要登入的頁面內使用。 */
export function useUser(): User {
  const user = useContext(UserContext)
  if (user === null) throw new Error('useUser 必須在 RequireLogin 之內使用')
  return user
}

/** Viewer 只能瀏覽，查詢自己的訂單會得到 `forbidden`。 */
export const canBuy = (user: User) => user.role !== 'viewer'

/** 監控、使用者管理、日誌查詢與所有人的訂單只開放 Admin。 */
export const isAdmin = (user: User) => user.role === 'admin'

/** Viewer 只能瀏覽，不可建立活動。 */
export const canCreateEvent = (user: User) => user.role !== 'viewer'

/** 修改、發布、刪除活動與匯入座位。建立者被改為 Viewer 後即不可使用，因此不可只比對編號。 */
export const canManageEvent = (user: User, event: Pick<EventContent, 'created_by'>) =>
  isAdmin(user) || (user.role === 'user' && user.id === event.created_by)

/** 匯出報表。Viewer 只限已發布的活動；看不到草稿，因此通常不會遇到。 */
export const canExportReports = (
  user: User,
  event: Pick<EventContent, 'created_by' | 'status'>,
) => canManageEvent(user, event) || (user.role === 'viewer' && event.status === 'published')
