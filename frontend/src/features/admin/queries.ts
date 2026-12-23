import {
  infiniteQueryOptions,
  keepPreviousData,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query'

import { listLogs, listUsers, updateUser, type UserChanges, type UserFilter } from '@/api/admin'
import { hasCode } from '@/api/errors'
import { revalidateSession } from '@/features/auth/session'

const USERS = ['admin', 'users'] as const

export const userListQuery = (filter: UserFilter) =>
  infiniteQueryOptions({
    queryKey: [...USERS, filter],
    queryFn: ({ pageParam, signal }) => listUsers(filter, pageParam, signal),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    placeholderData: keepPreviousData,
  })

export const logListQuery = (requestId: string) =>
  infiniteQueryOptions({
    queryKey: ['admin', 'logs', requestId],
    queryFn: ({ pageParam, signal }) => listLogs(requestId, pageParam, signal),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: requestId !== '',
  })

export function useUpdateUser(id: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (changes: UserChanges) => updateUser(id, changes),
    // 自己剛被其他 Admin 降級（A10）
    onError: (error) => {
      if (hasCode(error, 'forbidden')) revalidateSession(queryClient)
    },
    // 沒有收到回應時可能已經修改，因此失敗時也重新取得
    onSettled: () => void queryClient.invalidateQueries({ queryKey: USERS }),
  })
}
