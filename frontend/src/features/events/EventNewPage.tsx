import { App, Button } from 'antd'
import { useReducer } from 'react'
import { Link, Navigate, useNavigate } from 'react-router'

import { NoticeBox } from '@/shared/errors/NoticeBox'
import ui from '@/shared/ui.module.css'

import { FailedNotice } from './editor/EditorNoticeBox'
import { editorReducer, isDirty, newEditor } from './editor/editor'
import styles from './editor/EventForm.module.css'
import { EventFields } from './editor/EventFields'
import { LeaveGuard } from './editor/LeaveGuard'
import { bodyOf, validate } from './editor/values'
import { useCreateEvent } from './queries'

/** 建立草稿，成功後進入管理頁匯入座位。 */
export function EventNewPage() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const create = useCreateEvent()
  const [state, dispatch] = useReducer(editorReducer, undefined, newEditor)
  const { notice } = state

  // 取代目前的紀錄，返回時才不會回到表單再建立一次
  if (create.data) return <Navigate to={`/events/${create.data.id}/manage`} replace />

  const submit = () => {
    const errors = validate(state.values, null)
    if (errors) return dispatch({ type: 'invalid', errors })
    create.run(bodyOf(state.values), {
      onSuccess: () => void message.success('已建立草稿'),
      onError: (error) => dispatch({ type: 'rejected', error }),
    })
  }

  return (
    <main className={`${ui.page} ${ui.narrow}`}>
      <Link to="/events" className={styles.back}>
        返回活動列表
      </Link>
      <div>
        <h1>建立活動</h1>
        <span className={ui.secondary}>先建立草稿，接著匯入座位，確認後再發布。</span>
      </div>
      <section className={`${ui.card} ${styles.form}`}>
        <h2>活動內容</h2>
        {notice?.kind === 'failed' && <FailedNotice notice={notice} />}
        {/* 建立活動沒有冪等機制，重送會多建立一筆，因此必須先由使用者確認 */}
        {notice?.kind === 'unknown' && (
          <NoticeBox
            notice={{
              tone: 'warning',
              title: '無法確認活動是否已建立',
              body: '沒有收到系統的回應，但活動可能已經建立。請先到「我的活動」確認，避免重複建立。',
            }}
          >
            {/* 開啟新的分頁，保留此頁輸入的內容 */}
            <Link to="/events?mine=true" target="_blank">
              在新分頁開啟「我的活動」
            </Link>
            <button type="button" onClick={() => dispatch({ type: 'acknowledged' })}>
              已確認沒有建立，繼續編輯
            </button>
          </NoticeBox>
        )}
        <EventFields state={state} dispatch={dispatch} isDisabled={create.isPending} />
        <div className={styles.footer}>
          <span className={ui.secondary}>建立後為草稿，只有你與管理員看得到。</span>
          <div className={styles.actions}>
            <Button disabled={create.isPending} onClick={() => void navigate('/events')}>
              取消
            </Button>
            <Button
              type="primary"
              loading={create.isPending}
              disabled={notice?.kind === 'unknown'}
              onClick={submit}
            >
              建立活動
            </Button>
          </div>
        </div>
      </section>
      <LeaveGuard when={isDirty(state)} />
    </main>
  )
}
