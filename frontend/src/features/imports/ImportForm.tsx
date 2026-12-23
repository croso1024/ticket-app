import { CloseOutlined, UploadOutlined } from '@ant-design/icons'
import { Button, Radio, Upload } from 'antd'
import { useId, type KeyboardEvent } from 'react'

import type { ImportMode, Zone } from '@/api/types'
import { NoticeBox } from '@/shared/errors/NoticeBox'
import { formatFileSize } from '@/shared/format'
import ui from '@/shared/ui.module.css'

import { ACCEPTED_TYPES } from './checkFile'
import styles from './ImportSection.module.css'
import { MODE_NAMES } from './importState'

const MODES: { value: ImportMode; hint: string }[] = [
  { value: 'all_or_nothing', hint: '只要有一列錯誤，就不寫入任何座位。' },
  { value: 'skip_invalid', hint: '寫入其餘的座位，略過的列會列在錯誤報告。' },
]

/** 選擇檔案的區塊是以 `role="button"` 呈現的元素，本身只處理 Enter。 */
function openOnSpace(event: KeyboardEvent) {
  if (event.key !== ' ' || !(event.target instanceof HTMLElement)) return
  // 否則會捲動頁面
  event.preventDefault()
  if (!event.repeat) event.target.click()
}

interface ImportFormProps {
  file: File | null
  mode: ImportMode
  /** 已儲存的區域，後端以此檢查檔案。 */
  zones: Zone[]
  hasUnsavedZones: boolean
  isUploading: boolean
  onPick: (file: File | null) => void
  onModeChange: (mode: ImportMode) => void
  onSubmit: () => void
}

export function ImportForm({
  file,
  mode,
  zones,
  hasUnsavedZones,
  isUploading,
  onPick,
  onModeChange,
  onSubmit,
}: ImportFormProps) {
  const labelId = useId()
  const zoneCodes = zones.map(({ zone_code }) => zone_code).join('、')
  return (
    <>
      {hasUnsavedZones && (
        <NoticeBox
          notice={{
            tone: 'warning',
            title: '區域有尚未儲存的變更',
            body: `匯入時以已儲存的區域檢查，目前為 ${zoneCodes}。請先儲存變更，否則新區域的座位都會視為錯誤。`,
          }}
        />
      )}
      <div className={styles.columns}>
        <div className={styles.picker}>
          <div onKeyDown={openOnSpace}>
            <Upload.Dragger
              accept={ACCEPTED_TYPES}
              multiple={false}
              showUploadList={false}
              disabled={isUploading}
              // 只取得檔案，按下「開始匯入」後才上傳
              beforeUpload={(picked) => {
                onPick(picked)
                return false
              }}
            >
              <span className={styles.hint}>
                <UploadOutlined aria-hidden className={styles.icon} />
                <strong>拖曳檔案到這裡，或點選檔案</strong>
                <span className={`${ui.secondary} ${ui.small}`}>
                  CSV 或 JSON，20MB、100,000 列以內
                </span>
              </span>
            </Upload.Dragger>
          </div>
          {file && (
            <div className={styles.file}>
              <span>
                <strong>
                  <bdi>{file.name}</bdi>
                </strong>
                <span className={ui.secondary}>{formatFileSize(file.size)}</span>
              </span>
              <Button
                type="text"
                aria-label="移除檔案"
                icon={<CloseOutlined />}
                disabled={isUploading}
                onClick={() => onPick(null)}
              />
            </div>
          )}
        </div>
        <div className={styles.modes}>
          <span id={labelId}>檔案中有錯誤的列時</span>
          <Radio.Group
            aria-labelledby={labelId}
            className={styles.options}
            value={mode}
            disabled={isUploading}
            onChange={(event) => onModeChange(event.target.value as ImportMode)}
          >
            {MODES.map(({ value, hint }) => (
              <Radio key={value} value={value}>
                <span className={styles.option}>
                  <strong>{MODE_NAMES[value]}</strong>
                  <span className={`${ui.secondary} ${ui.small}`}>{hint}</span>
                </span>
              </Radio>
            ))}
          </Radio.Group>
          <Button type="primary" disabled={file === null} loading={isUploading} onClick={onSubmit}>
            {isUploading ? '正在上傳' : '開始匯入'}
          </Button>
          {isUploading && (
            <span role="status" className={`${ui.secondary} ${ui.small}`}>
              上傳完成前請不要離開此頁。
            </span>
          )}
        </div>
      </div>
      <span className={`${ui.secondary} ${ui.small} ${styles.breakable}`}>
        {`必要欄位為 zone_code、row_label、seat_number。zone_code 必須是已儲存的區域，目前為 ${zoneCodes}。`}
        座位寫入後無法修改或清空，匯錯時只能刪除草稿重新建立。
      </span>
    </>
  )
}
