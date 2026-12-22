import { queryOptions } from '@tanstack/react-query'

import { getEvent } from '@/api/events'

export const eventQuery = (id: number) =>
  queryOptions({
    queryKey: ['events', 'detail', id],
    queryFn: ({ signal }) => getEvent(id, signal),
  })
