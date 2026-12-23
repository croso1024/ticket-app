import { ApiError, NETWORK_ERROR, TIMEOUT } from '@/api/errors'

export interface Notice {
  /** error：操作失敗；warning：狀態已改變或不符條件；info：處理中。 */
  tone: 'error' | 'warning' | 'info'
  title: string
  body: string
  /** 管理員需要編號才能查詢日誌。 */
  showRequestId?: boolean
}

const SYSTEM_ERROR: Notice = {
  tone: 'error',
  title: '系統發生錯誤，請再試一次',
  body: '若持續發生，請聯絡管理員。',
  showRequestId: true,
}

const CONNECTION_ERROR: Notice = {
  tone: 'error',
  title: '無法連線到系統',
  body: '請確認網路連線後再試一次。',
}

/** 需要更多資訊才能說明的 code（例如 `seats_unavailable`），由各畫面自行產生。 */
const NOTICES: Record<string, Notice> = {
  invalid_credentials: { tone: 'error', title: '帳號或密碼錯誤', body: '請確認後再試一次。' },
  account_disabled: { tone: 'error', title: '帳號已停用', body: '如需恢復使用，請聯絡管理員。' },
  email_already_registered: {
    tone: 'error',
    title: '這個 email 已經註冊',
    body: '請直接登入，或改用其他 email。',
  },
  unauthenticated: { tone: 'warning', title: '登入已失效', body: '請重新登入。' },
  forbidden: { tone: 'error', title: '沒有權限執行此操作', body: '你的角色無法使用這項功能。' },
  cannot_modify_self: {
    tone: 'error',
    title: '無法修改自己的帳號',
    body: '不能停用自己，也不能變更自己的角色。請由其他管理員操作。',
  },
  not_found: { tone: 'info', title: '找不到這個頁面', body: '內容不存在，或你沒有查看的權限。' },
  validation_failed: { tone: 'error', title: '有欄位需要修正', body: '請依欄位下方的說明修改。' },
  internal_error: SYSTEM_ERROR,
  service_unavailable: {
    tone: 'error',
    title: '系統暫時無法使用',
    body: '請稍候幾秒再試一次。',
    showRequestId: true,
  },
  [NETWORK_ERROR]: CONNECTION_ERROR,
  [TIMEOUT]: { tone: 'error', title: '系統沒有回應', body: '請稍候幾秒再試一次。' },
}

/** `code` 可能隨功能增加，未知的 code 視為系統錯誤。 */
export function describeError(error: unknown): Notice {
  if (!(error instanceof ApiError)) return SYSTEM_ERROR
  return (Object.hasOwn(NOTICES, error.code) && NOTICES[error.code]) || SYSTEM_ERROR
}
