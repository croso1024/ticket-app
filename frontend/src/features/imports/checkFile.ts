import { ApiError } from '@/api/errors'
import { MAX_FILE_BYTES } from '@/api/imports'
import { describeError, type Notice } from '@/shared/errors/messages'

export const ACCEPTED_TYPES = '.csv,.json'

export const rejectedFile = (body: string): Notice => ({
  tone: 'error',
  title: '無法使用這個檔案',
  body,
})

/**
 * 選擇檔案時的檢查，只擋下後端一定會拒絕的檔案。
 *
 * 後端以副檔名決定格式，不看內容與 MIME type；空的檔案會被接受，並以 `invalid_file` 失敗。
 */
export function checkFile(file: File): Notice | null {
  if (!/\.(csv|json)$/i.test(file.name.trim())) return rejectedFile('副檔名必須是 .csv 或 .json。')
  return file.size > MAX_FILE_BYTES ? describeError(new ApiError('file_too_large')) : null
}
