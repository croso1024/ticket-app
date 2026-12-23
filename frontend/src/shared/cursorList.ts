import { noop, type InfiniteData, type QueryClient, type QueryKey } from '@tanstack/react-query'

import type { CursorPage } from '@/api/types'

export type CursorPages<T> = InfiniteData<CursorPage<T>, string | undefined>

export const itemsOf = <T>(data: CursorPages<T> | undefined): T[] =>
  data?.pages.flatMap((page) => page.items) ?? []

/** 正在「載入更多」時的 query。取消後不會自動重做，使用者的點擊就會失效。 */
function findLoadingMore(queryClient: QueryClient, queryKey: QueryKey) {
  const query = queryClient.getQueryCache().find({ queryKey })
  const isLoadingMore = query?.state.fetchStatus === 'fetching' && query.state.fetchMeta?.fetchMore
  return isLoadingMore ? query : undefined
}

/**
 * 修改已顯示的列表。先取消進行中的查詢，否則操作之前的內容會覆蓋這次的結果。
 *
 * 不可只依賴之後的重新取得：第一次載入尚未完成時，它會沿用進行中的查詢。
 */
export async function updateCursorList<T>(
  queryClient: QueryClient,
  queryKey: QueryKey,
  update: (items: T[], pageIndex: number) => T[],
): Promise<void> {
  const loadingMore = findLoadingMore(queryClient, queryKey)
  await queryClient.cancelQueries({ queryKey })
  queryClient.setQueryData<CursorPages<T>>(
    queryKey,
    (data) =>
      data && {
        ...data,
        pages: data.pages.map((page, index) => ({ ...page, items: update(page.items, index) })),
      },
  )
  loadingMore?.fetch(undefined, { meta: { fetchMore: { direction: 'forward' } } }).catch(noop)
}

export async function refreshCursorList(queryClient: QueryClient, queryKey: QueryKey): Promise<void> {
  // 重新取得會取消「載入更多」，因此先等它結束。進行中時 fetch 只回傳同一個 promise
  await findLoadingMore(queryClient, queryKey)?.fetch().catch(noop)
  await queryClient.invalidateQueries({ queryKey })
}
