import { Modal } from 'antd'
import { useEffect } from 'react'
import { useBlocker } from 'react-router'

/** 有尚未儲存的內容時，離開頁面前先確認。重新整理與關閉分頁由瀏覽器詢問。 */
export function LeaveGuard({ when }: { when: boolean }) {
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      when && currentLocation.pathname !== nextLocation.pathname,
  )
  useEffect(() => {
    if (!when) return
    const ask = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', ask)
    return () => window.removeEventListener('beforeunload', ask)
  }, [when])

  return (
    <Modal
      open={blocker.state === 'blocked'}
      title="要離開這個頁面嗎？"
      okText="捨棄並離開"
      cancelText="繼續編輯"
      okButtonProps={{ danger: true }}
      mask={{ closable: false }}
      closable={false}
      onOk={() => blocker.proceed?.()}
      onCancel={() => blocker.reset?.()}
    >
      你輸入的內容尚未儲存，離開後會遺失。
    </Modal>
  )
}
