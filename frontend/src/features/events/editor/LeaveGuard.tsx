import { Modal } from 'antd'
import { useContext, useEffect, useRef, useState } from 'react'
import { useBlocker } from 'react-router'

import { ConfirmLeaveContext } from '@/shared/leaveConfirm'

interface LeaveGuardProps {
  /** 有尚未儲存的內容。 */
  when: boolean
  /** 離開頁面會中斷上傳。已經開始的匯入不受影響，不需詢問。 */
  isUploading?: boolean
}

/** 離開頁面或登出會遺失內容或中斷上傳時，先確認。重新整理與關閉分頁由瀏覽器詢問。 */
export function LeaveGuard({ when, isUploading = false }: LeaveGuardProps) {
  const isGuarding = when || isUploading
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      isGuarding && currentLocation.pathname !== nextLocation.pathname,
  )
  const confirmLeaveRef = useContext(ConfirmLeaveContext)
  const [leave, setLeave] = useState<(() => Promise<unknown>) | null>(null)
  // 登出後會重新載入頁面，已經確認過就不再由瀏覽器詢問一次
  const isLeaving = useRef(false)
  useEffect(() => {
    if (!isGuarding) return
    const ask = (event: BeforeUnloadEvent) => {
      if (!isLeaving.current) event.preventDefault()
    }
    window.addEventListener('beforeunload', ask)
    confirmLeaveRef.current = (action) => setLeave(() => action)
    return () => {
      window.removeEventListener('beforeunload', ask)
      confirmLeaveRef.current = null
    }
  }, [isGuarding, confirmLeaveRef])

  const proceed = () => {
    if (leave === null) return blocker.proceed?.()
    setLeave(null)
    isLeaving.current = true
    leave().catch(() => {
      isLeaving.current = false
    })
  }
  const stay = () => {
    setLeave(null)
    blocker.reset?.()
  }

  return (
    <Modal
      open={blocker.state === 'blocked' || leave !== null}
      title="要離開這個頁面嗎？"
      okText={when ? '捨棄並離開' : isUploading ? '中斷並離開' : '離開'}
      cancelText={when ? '繼續編輯' : '留在此頁'}
      okButtonProps={{ danger: isGuarding }}
      mask={{ closable: false }}
      closable={false}
      onOk={proceed}
      onCancel={stay}
    >
      {when && <p>你輸入的內容尚未儲存，離開後會遺失。</p>}
      {isUploading && <p>座位檔案還在上傳，離開後會中斷，之後需要重新上傳。</p>}
      {/* 詢問期間已經儲存，或上傳已經結束 */}
      {!isGuarding && <p>現在離開不會遺失任何內容。</p>}
    </Modal>
  )
}
