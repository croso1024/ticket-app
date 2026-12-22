import { MutationCache, QueryCache, QueryClient } from '@tanstack/react-query'

import { hasCode, isSystemError } from '@/api/errors'
import { revalidateSession } from '@/features/auth/session'

const MAX_RETRIES = 2

export function createQueryClient(): QueryClient {
  // `invalid_credentials` 也是 401，但必須留在登入頁，因此只判斷 code
  const onError = (error: Error) => {
    if (hasCode(error, 'unauthenticated')) revalidateSession(queryClient)
  }
  const queryClient: QueryClient = new QueryClient({
    queryCache: new QueryCache({ onError }),
    mutationCache: new MutationCache({ onError }),
    defaultOptions: {
      queries: {
        // 預設會在離線時暫停，恢復後才送出。改為直接失敗，使用者才知道發生什麼事
        networkMode: 'always',
        refetchOnReconnect: true,
        // 業務上的拒絕重試也不會成功
        retry: (count, error) => count < MAX_RETRIES && isSystemError(error),
      },
      // 是否重送由各操作自行決定，見下單的 idempotency key
      // 離線時不可暫停：使用者可能已離開頁面，恢復連線後仍會下單或付款
      mutations: { networkMode: 'always', retry: false },
    },
  })
  return queryClient
}
