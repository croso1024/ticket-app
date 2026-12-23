import { useIsMutating, useQuery, useQueryClient } from '@tanstack/react-query'
import { App, Button } from 'antd'
import { useEffect, useReducer, useRef, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router'

import { ApiError } from '@/api/errors'
import type { Event } from '@/api/types'
import { canManageEvent, useUser } from '@/features/auth/session'
import { ImportSection } from '@/features/imports/ImportSection'
import { uploadKey } from '@/features/imports/keys'
import { PageError, PageLoading } from '@/shared/PageState'
import { clockOffset, useServerClock } from '@/shared/time/serverClock'
import ui from '@/shared/ui.module.css'
import { useIdParam } from '@/shared/useIdParam'

import { DeleteModal } from './editor/DeleteModal'
import {
  changesOf,
  editorReducer,
  hasInput,
  hasUnsavedZones,
  isDirty,
  lostOnPublish,
  openEditor,
} from './editor/editor'
import { EditorNoticeBox } from './editor/EditorNoticeBox'
import styles from './editor/EventForm.module.css'
import { EventFields, inputId } from './editor/EventFields'
import { LeaveGuard } from './editor/LeaveGuard'
import { PublishModal } from './editor/PublishModal'
import { validate } from './editor/values'
import { eventQuery, forgetEvent, useLoadLatest, useUpdateEvent } from './queries'
import { SaleBadge } from './SaleBadge'
import { salePhase } from './salePhase'

export function EventManagePage() {
  const id = useIdParam('eventId')
  const [deleted, setDeleted] = useState<{ id: number; listPath: string } | null>(null)
  if (id === null) return <PageError error={new ApiError('not_found')} />
  if (deleted?.id === id) return <DeletedEvent {...deleted} />
  return (
    <ManageLoader key={id} id={id} onDeleted={(listPath) => setDeleted({ id, listPath })} />
  )
}

/** 離開已刪除的活動。先卸載管理頁再清除快取，否則會重新查詢已刪除的活動。 */
function DeletedEvent({ id, listPath }: { id: number; listPath: string }) {
  const queryClient = useQueryClient()
  useEffect(() => forgetEvent(queryClient, id), [queryClient, id])
  return <Navigate to={listPath} replace />
}

interface ManageLoaderProps {
  id: number
  onDeleted: (listPath: string) => void
}

function ManageLoader({ id, onDeleted }: ManageLoaderProps) {
  const user = useUser()
  const { data: event, dataUpdatedAt, error, refetch } = useQuery(eventQuery(id))
  if (event === undefined) {
    return error ? <PageError error={error} onRetry={() => void refetch()} /> : <PageLoading />
  }
  if (!canManageEvent(user, event)) return <PageError error={new ApiError('forbidden')} />
  const listPath = event.created_by === user.id ? '/events?mine=true' : '/events'
  return (
    <EventManager
      latest={event}
      offset={clockOffset(event.server_time, dataUpdatedAt)}
      listPath={listPath}
      onDeleted={() => onDeleted(listPath)}
    />
  )
}

/** 關閉確認視窗後，focus 要移到的位置。活動已發布時沒有「發布活動」的按鈕，改為 `title`。 */
type Destination = 'title' | 'import' | 'salePeriod' | 'publish' | 'delete'

interface EventManagerProps {
  /** 查詢的結果，會在背景更新。畫面與操作一律使用 `state.base`，見 `EditorState`。 */
  latest: Event
  offset: number
  listPath: string
  onDeleted: () => void
}

function EventManager({ latest, offset, listPath, onDeleted }: EventManagerProps) {
  const { id } = latest
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { message } = App.useApp()
  const [state, dispatch] = useReducer(editorReducer, latest, openEditor)
  const [dialog, setDialog] = useState<'publish' | 'delete' | null>(null)
  const update = useUpdateEvent(id)
  const load = useLoadLatest(id)
  const event = state.base ?? latest
  const phase = useServerClock(offset, (now) => salePhase(event, now))
  const hasChanges = isDirty(state)
  const isUploading = useIsMutating({ mutationKey: uploadKey(id) }) > 0
  const titleHeading = useRef<HTMLHeadingElement>(null)
  const importHeading = useRef<HTMLHeadingElement>(null)
  const publishButton = useRef<HTMLButtonElement>(null)
  const deleteButton = useRef<HTMLButtonElement>(null)
  const [destination, setDestination] = useState<{ name: Destination } | null>(null)

  // 確認視窗開啟時不更新，否則使用者會在沒有看過的情況下發布別人剛修改的內容
  const isPaused = dialog !== null || update.isPending
  useEffect(() => {
    if (!isPaused) dispatch({ type: 'fetched', event: latest })
  }, [latest, isPaused])

  // 確認視窗卸載後才能移動 focus，否則會被視窗移回。視窗直接卸載時，不會自行還原 focus
  useEffect(() => {
    if (destination === null) return
    const targets: Record<Destination, HTMLElement | null> = {
      title: titleHeading.current,
      import: importHeading.current,
      salePeriod: document.getElementById(inputId('sale_ends_at')),
      publish: publishButton.current,
      delete: deleteButton.current,
    }
    targets[destination.name]?.focus()
  }, [destination])
  const goTo = (name: Destination) => {
    setDialog(null)
    setDestination({ name })
  }
  const leavePublish = ({ status }: Event) => goTo(status === 'draft' ? 'publish' : 'title')

  const save = () => {
    const errors = validate(state.values, event)
    if (errors) return dispatch({ type: 'invalid', errors })
    load.reset()
    update.run(changesOf(state, event), {
      onSuccess: (saved) => {
        dispatch({ type: 'saved', event: saved })
        void message.success('已儲存變更')
      },
      onError: (error) =>
        dispatch({
          type: 'rejected',
          error,
          latest: queryClient.getQueryData(eventQuery(id).queryKey),
        }),
    })
  }

  return (
    <main className={`${ui.page} ${ui.narrow}`}>
      <Link to={listPath} className={styles.back}>
        返回活動列表
      </Link>
      <div className={styles.head}>
        <div>
          <div className={styles.title}>
            <h1 ref={titleHeading} tabIndex={-1}>
              {event.title}
            </h1>
            <SaleBadge state={phase} />
          </div>
          <span className={ui.secondary}>管理活動，活動編號 {id}</span>
        </div>
        <div className={styles.controls}>
          <div className={styles.actions}>
            <Button onClick={() => void navigate(`/events/${id}`)}>查看活動頁</Button>
            <Button onClick={() => void navigate(`/events/${id}/reports`)}>報表</Button>
            <Button
              ref={deleteButton}
              danger
              disabled={update.isPending}
              onClick={() => setDialog('delete')}
            >
              刪除活動
            </Button>
            {event.status === 'draft' && (
              <Button
                ref={publishButton}
                type="primary"
                // 載入完成後會更換版本，不可在確認視窗開啟後才發生
                disabled={hasChanges || update.isPending || load.isPending}
                onClick={() => setDialog('publish')}
              >
                發布活動
              </Button>
            )}
          </div>
          {event.status === 'draft' && hasChanges && (
            <span className={`${ui.secondary} ${ui.small}`}>儲存變更後才能發布</span>
          )}
        </div>
      </div>
      <section className={`${ui.card} ${styles.form}`}>
        <h2>活動內容</h2>
        <EditorNoticeBox
          state={state}
          isLoading={load.isPending}
          loadError={load.error}
          onViewLatest={() =>
            load.mutate(undefined, { onSuccess: (event) => dispatch({ type: 'loaded', event }) })
          }
          onViewImport={() => goTo('import')}
        />
        <EventFields state={state} dispatch={dispatch} isDisabled={update.isPending} />
        <div className={styles.footer}>
          <span className={ui.secondary}>
            {hasChanges
              ? '有尚未儲存的變更'
              : hasInput(state)
                ? '原本的輸入尚未套用'
                : '沒有未儲存的變更'}
          </span>
          <div className={styles.actions}>
            {hasInput(state) && (
              <Button
                disabled={update.isPending}
                onClick={() => dispatch({ type: 'discarded', latest })}
              >
                捨棄變更
              </Button>
            )}
            <Button type="primary" disabled={!hasChanges} loading={update.isPending} onClick={save}>
              儲存變更
            </Button>
          </div>
        </div>
      </section>
      {/* 後端以目前儲存的區域檢查，因此使用查詢的結果，而不是編輯所依據的版本 */}
      <ImportSection
        event={latest}
        hasUnsavedZones={hasUnsavedZones(state)}
        headingRef={importHeading}
      />
      {dialog === 'publish' && (
        <PublishModal
          event={event}
          offset={offset}
          unapplied={lostOnPublish(state)}
          onPublished={(published) => {
            // 已經發布時後端不檢查 version，因此可能是其他人修改後發布的內容
            const isAsConfirmed = published.version === event.version + 1
            dispatch({ type: 'published', event: published, isAsConfirmed })
            leavePublish(published)
            if (isAsConfirmed) void message.success('活動已發布')
          }}
          onLoaded={(loaded) => {
            dispatch({ type: 'loaded', event: loaded })
            leavePublish(loaded)
          }}
          onViewImport={() => goTo('import')}
          onEditSalePeriod={() => goTo('salePeriod')}
          // 沒有收到發布的回應時，可能已經發布
          onClose={() => leavePublish(latest)}
        />
      )}
      {dialog === 'delete' && (
        <DeleteModal
          event={event}
          onDeleted={() => {
            void message.success(`已刪除「${event.title}」`)
            onDeleted()
          }}
          onViewImport={() => goTo('import')}
          onClose={() => goTo('delete')}
        />
      )}
      <LeaveGuard when={hasInput(state)} isUploading={isUploading} />
    </main>
  )
}
