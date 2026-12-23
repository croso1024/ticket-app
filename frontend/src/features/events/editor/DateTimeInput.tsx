// 月份與星期的中文名稱由 dayjs 提供，沒有載入時會顯示英文
import 'dayjs/locale/zh-tw'

import { DatePicker, type DatePickerProps } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'

const FORMAT = 'YYYY-MM-DD HH:mm'

/** 以瀏覽器的時區顯示，與輸入框的格式相同。 */
export const formatInputTime = (time: string) => dayjs(time).format(FORMAT)

type DateTimeInputProps = Pick<DatePickerProps, 'id' | 'disabled' | 'status' | 'aria-describedby'> & {
  /** UTC 的 ISO 8601。 */
  value: string | null
  onChange: (value: string | null) => void
}

/** 以瀏覽器的時區輸入到分鐘（U25）。 */
export function DateTimeInput({ value, onChange, ...props }: DateTimeInputProps) {
  // 選擇日期時會沿用原本的秒數，但畫面沒有顯示
  const change = (time: Dayjs | null) => onChange(time ? time.startOf('minute').toISOString() : null)
  return (
    <DatePicker
      {...props}
      value={value === null ? null : dayjs(value)}
      format={FORMAT}
      showTime={{ format: 'HH:mm', defaultOpenValue: dayjs().startOf('day') }}
      // 預設須按下「確定」，直接點選其他欄位時會捨棄剛選擇的時間
      needConfirm={false}
      placeholder="選擇日期與時間"
      onChange={change}
      // `onChange` 在失去焦點後才觸發，在此之前仍會顯示沒有變更，且可以發布（U26）
      onCalendarChange={(time) => change(time as Dayjs | null)}
    />
  )
}
