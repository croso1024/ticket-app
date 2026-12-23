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
  version_conflict: {
    tone: 'warning',
    title: '這場活動剛被其他人修改',
    body: '你的內容尚未儲存。請先查看最新版本，再重新套用你的修改。',
  },
  import_in_progress: {
    tone: 'warning',
    title: '座位匯入進行中',
    body: '匯入完成後，才能發布、刪除活動、修改區域或開始另一個匯入。',
  },
  event_has_no_seats: {
    tone: 'error',
    title: '還沒有座位，無法發布',
    body: '請先匯入至少一個座位。',
  },
  event_has_orders: {
    tone: 'error',
    title: '已有訂單，無法刪除活動',
    body: '包含已取消與逾時的訂單。',
  },
  file_too_large: {
    tone: 'error',
    title: '檔案超過 20MB',
    body: '請縮小檔案後重新上傳。單一檔案最多 100,000 列。',
  },
  event_already_published: {
    tone: 'warning',
    title: '活動已發布，無法再修改',
    body: '發布後不能修改區域與售票時間，也不能再匯入座位。',
  },
  zone_has_seats: {
    tone: 'error',
    title: '區域已有座位，無法移除',
    body: '變更區域代碼也視為移除。座位匯錯時，請刪除這個草稿後重新建立。',
  },
  sale_period_ended: {
    tone: 'error',
    title: '售票結束時間已過，無法發布',
    body: '請先修改售票時間並儲存，再重新發布。',
  },
  too_many_uploads: {
    tone: 'warning',
    title: '目前同時上傳的檔案過多',
    body: '這次沒有開始匯入。請稍後以相同的檔案再試一次。',
  },
  too_many_exports: {
    tone: 'warning',
    title: '已有 3 個匯出尚未完成',
    body: '每人最多同時 3 個，其他活動的匯出也計入，但系統無法列出是哪些活動。請等待其中一個完成，或刪除不需要的匯出。',
  },
  job_not_ready: {
    tone: 'info',
    title: '檔案還不能下載',
    body: '處理完成後才會產生檔案，請稍候再試。',
  },
  export_expired: {
    tone: 'warning',
    title: '報表已過期',
    body: '檔案只保留 24 小時，請重新匯出。',
  },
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
