import { App, Modal, Radio } from 'antd'
import { useState } from 'react'

import type { UserChanges } from '@/api/admin'
import type { ManagedUser, Role } from '@/api/types'
import { ErrorNotice, NoticeBox } from '@/shared/errors/NoticeBox'
import ui from '@/shared/ui.module.css'

import styles from './AdminPages.module.css'
import { useUpdateUser } from './queries'
import { ROLE_DESCRIPTIONS, ROLE_NAMES, ROLES } from './roles'

/** 修改角色或停用帳號。`user` 為開啟當時的內容，用來判斷改了哪些欄位。 */
export function EditUserModal({ user, onClose }: { user: ManagedUser; onClose: () => void }) {
  const { message } = App.useApp()
  const updateUser = useUpdateUser(user.id)
  const [role, setRole] = useState<Role>(user.role)
  const [isActive, setIsActive] = useState(user.is_active)

  const changes: UserChanges = {
    ...(role !== user.role && { role }),
    ...(isActive !== user.is_active && { is_active: isActive }),
  }
  const hasChanges = Object.keys(changes).length > 0
  const isDisabling = changes.is_active === false

  const save = () =>
    updateUser.mutate(changes, {
      onSuccess: () => {
        void message.success(`已更新 ${user.email}`)
        onClose()
      },
    })

  return (
    <Modal
      open
      title="修改使用者"
      okText={isDisabling ? '停用帳號' : '儲存'}
      cancelText="取消"
      okButtonProps={{ danger: isDisabling, disabled: !hasChanges }}
      cancelButtonProps={{ disabled: updateUser.isPending }}
      confirmLoading={updateUser.isPending}
      mask={{ closable: false }}
      closable={false}
      onOk={save}
      onCancel={onClose}
    >
      <div className={ui.stack}>
        <strong className={styles.breakable}>{user.email}</strong>
        <Radio.Group
          aria-label="角色"
          className={styles.options}
          value={role}
          disabled={updateUser.isPending}
          onChange={(event) => setRole(event.target.value as Role)}
        >
          {ROLES.map((item) => (
            <Radio key={item} value={item}>
              {ROLE_NAMES[item]}
              <span className={`${ui.secondary} ${ui.small} ${styles.hint}`}>
                {ROLE_DESCRIPTIONS[item]}
              </span>
            </Radio>
          ))}
        </Radio.Group>
        <Radio.Group
          aria-label="狀態"
          value={isActive}
          disabled={updateUser.isPending}
          onChange={(event) => setIsActive(event.target.value as boolean)}
        >
          <Radio value={true}>啟用</Radio>
          <Radio value={false}>停用</Radio>
        </Radio.Group>
        {updateUser.error ? (
          <ErrorNotice error={updateUser.error} />
        ) : (
          // 已停用的使用者原本就無法登入，修改後不會有變化
          hasChanges &&
          user.is_active && (
            <NoticeBox
              notice={
                isDisabling
                  ? {
                      tone: 'warning',
                      title: '此使用者會立即登出，且無法再登入',
                      body: '已付款的訂單與進行中的付款不受影響；未付款的座位於保留期限到達後釋出。',
                    }
                  : {
                      tone: 'warning',
                      title: '此使用者會立即登出',
                      body: '重新登入後才能繼續使用。',
                    }
              }
            />
          )
        )}
      </div>
    </Modal>
  )
}
