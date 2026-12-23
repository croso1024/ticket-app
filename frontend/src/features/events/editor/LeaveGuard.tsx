import { Modal } from 'antd'
import { useEffect } from 'react'
import { useBlocker } from 'react-router'

interface LeaveGuardProps {
  /** 有尚未儲存的內容。 */
  when: boolean
  /** 離開頁面會中斷上傳。已經開始的匯入不受影響，不需詢問。 */
  isUploading?: boolean
}

/** 離開頁面會遺失內容或中斷上傳時，先確認。重新整理與關閉分頁由瀏覽器詢問。 */
export function LeaveGuard({ when, isUploading = false }: LeaveGuardProps) {
  const isGuarding = when || isUploading
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      isGuarding && currentLocation.pathname !== nextLocation.pathname,
  )
  useEffect(() => {
    if (!isGuarding) return
    const ask = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', ask)
    return () => window.removeEventListener('beforeunload', ask)
  }, [isGuarding])

  return (
    <Modal
      open={blocker.state === 'blocked'}
      title="要離開這個頁面嗎？"
      okText={when ? '捨棄並離開' : isUploading ? '中斷並離開' : '離開'}
      cancelText={when ? '繼續編輯' : '留在此頁'}
      okButtonProps={{ danger: isGuarding }}
      mask={{ closable: false }}
      closable={false}
      onOk={() => blocker.proceed?.()}
      onCancel={() => blocker.reset?.()}
    >
      {when && <p>你輸入的內容尚未儲存，離開後會遺失。</p>}
      {isUploading && <p>座位檔案還在上傳，離開後會中斷，之後需要重新上傳。</p>}
      {/* 詢問期間上傳已經結束 */}
      {!isGuarding && <p>上傳已經結束，可以離開。</p>}
    </Modal>
  )
}
