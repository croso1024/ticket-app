import { useQuery } from '@tanstack/react-query'
import { Button, Spin } from 'antd'
import type { ReactNode } from 'react'

import { hasCode } from '@/api/errors'
import type { Event, EventContent, SeatLayout } from '@/api/types'
import { layoutQuery } from '@/features/seats/queries'
import { ConfirmModal } from '@/shared/ConfirmModal'
import { ErrorNotice, NoticeBox } from '@/shared/errors/NoticeBox'
import { formatDateTime, formatNumber } from '@/shared/format'
import { useServerClock } from '@/shared/time/serverClock'

import { useLoadLatest, usePublishEvent } from '../queries'
import { FIELD_LABELS, type FieldName } from './values'

interface PublishModalProps {
  /** 畫面上的版本。與最新版本不同時，後端會拒絕發布。 */
  event: EventContent
  offset: number
  /** 發布後無法再套用的輸入。 */
  unapplied: FieldName[]
  onPublished: (event: Event) => void
  /** 使用者查看了最新版本。 */
  onLoaded: (event: Event) => void
  /** 關閉視窗，前往匯入的區塊。 */
  onViewImport: () => void
  /** 關閉視窗，前往售票時間的輸入框。 */
  onEditSalePeriod: () => void
  onClose: () => void
}

/** 發布前的確認（U22）。每次開啟都重新取得座位數，漏匯入的區域在發布後無法補救。 */
export function PublishModal({
  event,
  offset,
  unapplied,
  onPublished,
  onLoaded,
  onViewImport,
  onEditSalePeriod,
  onClose,
}: PublishModalProps) {
  const publish = usePublishEvent(event.id)
  const load = useLoadLatest(event.id)
  const layout = useQuery({ ...layoutQuery(event), staleTime: 0 })
  // 開啟之前的快取可能是匯入前的內容，因此不使用
  const seats = layout.isFetchedAfterMount && layout.isSuccess ? countByZone(event, layout.data) : null
  const layoutError = layout.isFetchedAfterMount && !layout.isFetching ? layout.error : null
  const startsImmediately = useServerClock(
    offset,
    (now) => now >= Date.parse(event.sale_starts_at) && now < Date.parse(event.sale_ends_at),
  )
  const emptyZones = seats?.filter(({ count }) => count === 0).map(({ name }) => name) ?? []
  const { error } = publish
  const isOutdated = hasCode(error, 'version_conflict', 'event_already_published')

  return (
    <ConfirmModal
      open
      title="要發布這場活動嗎？"
      description={event.title}
      warning="此動作無法復原，發布後不能改回草稿。"
      effects={[
        { title: '票價、區域與售票時間不能再修改', body: '標題、描述、分類與場地仍可修改。' },
        { title: '不能再匯入座位', body: describeSeats(seats, layoutError !== null) },
        ...(startsImmediately
          ? []
          : [
              {
                title: `${formatDateTime(event.sale_starts_at)} 開賣`,
                body: `${formatDateTime(event.sale_ends_at)} 結束售票。`,
              },
            ]),
      ]}
      okText="發布活動"
      cancelText="返回編輯"
      isDanger={false}
      isPending={publish.isPending}
      // 不知道哪些區域沒有座位時，不可進行無法復原的操作
      isConfirmDisabled={seats === null}
      // 使用者沒有看過最新的內容，不可直接重試
      canConfirm={!isOutdated && !hasCode(error, 'forbidden', 'not_found')}
      onConfirm={() => publish.run(event.version, { onSuccess: onPublished })}
      onCancel={onClose}
      {...describePublishError(
        error,
        // 載入成功後才關閉視窗，失敗時才能說明原因
        <>
          <button
            type="button"
            disabled={load.isPending}
            onClick={() => load.mutate(undefined, { onSuccess: onLoaded })}
          >
            {load.isPending ? '載入中…' : '查看最新版本'}
          </button>
          {load.error && <ErrorNotice error={load.error} />}
        </>,
        { onViewImport, onEditSalePeriod },
      )}
    >
      {unapplied.length > 0 && (
        <NoticeBox
          notice={{
            tone: 'warning',
            title: `你原本輸入的${unapplied.map((field) => FIELD_LABELS[field]).join('、')}尚未套用`,
            body: '將發布目前顯示的內容，發布後無法再套用。',
          }}
        />
      )}
      {startsImmediately && (
        <NoticeBox
          notice={{
            tone: 'warning',
            title: '發布後立即開賣',
            body: `開賣時間 ${formatDateTime(event.sale_starts_at)} 已經過了，使用者馬上就能購票。`,
          }}
        />
      )}
      {emptyZones.length > 0 && (
        <NoticeBox
          notice={{
            tone: 'warning',
            title: `${emptyZones.join('、')}沒有座位`,
            body: `發布後不能再匯入，${emptyZones.length > 1 ? '這些' : '這個'}區域將沒有票可以賣。`,
          }}
        />
      )}
      {layoutError && (
        <>
          <NoticeBox
            notice={{
              tone: 'error',
              title: '無法取得座位數',
              body: '必須先確認各區域都已匯入座位，才能發布。',
            }}
          />
          <ErrorNotice error={layoutError} />
          <div>
            <Button onClick={() => void layout.refetch()}>重新取得座位數</Button>
          </div>
        </>
      )}
      {seats === null && !layoutError && <Spin aria-label="正在取得座位數" />}
    </ConfirmModal>
  )
}

interface ZoneSeats {
  name: string
  count: number
}

/** 以活動的區域為準，座位配置中沒有的區域即為沒有座位。 */
function countByZone(event: EventContent, layout: SeatLayout): ZoneSeats[] {
  const counts = new Map(
    layout.zones.map(({ zone_code, rows }) => [
      zone_code,
      rows.reduce((total, row) => total + row.seats.length, 0),
    ]),
  )
  return event.zones.map(({ zone_code }) => ({
    name: `${zone_code} 區`,
    count: counts.get(zone_code) ?? 0,
  }))
}

function describeSeats(seats: ZoneSeats[] | null, isFailed: boolean): string {
  if (seats === null) return isFailed ? '目前的座位數無法取得。' : '正在取得目前的座位數…'
  const filled = seats.filter(({ count }) => count > 0)
  if (filled.length === 0) return '目前沒有任何座位。'
  const total = filled.reduce((sum, { count }) => sum + count, 0)
  const zones = filled.map(({ name, count }) => `${name} ${formatNumber(count)}`)
  return `目前共 ${formatNumber(total)} 個座位：${zones.join('、')}。`
}

/** `version_conflict` 的共用說明是給編輯者看的，此處沒有尚未儲存的內容。 */
function describePublishError(
  error: unknown,
  viewLatest: ReactNode,
  { onViewImport, onEditSalePeriod }: Pick<PublishModalProps, 'onViewImport' | 'onEditSalePeriod'>,
): { error: unknown; errorAction?: ReactNode; errorNotice?: ReactNode } {
  if (hasCode(error, 'version_conflict')) {
    return {
      error,
      errorNotice: (
        <NoticeBox
          notice={{
            tone: 'warning',
            title: '這場活動剛被其他人修改',
            body: '活動尚未發布。請先查看最新版本，確認內容後再發布。',
          }}
        >
          {viewLatest}
        </NoticeBox>
      ),
    }
  }
  if (hasCode(error, 'event_already_published')) return { error, errorAction: viewLatest }
  const action = (text: string, onClick: () => void) => ({
    error,
    errorAction: (
      <button type="button" onClick={onClick}>
        {text}
      </button>
    ),
  })
  if (hasCode(error, 'import_in_progress')) return action('查看匯入進度', onViewImport)
  if (hasCode(error, 'event_has_no_seats')) return action('匯入座位', onViewImport)
  if (hasCode(error, 'sale_period_ended')) return action('修改售票時間', onEditSalePeriod)
  return { error }
}
