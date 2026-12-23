import { CloseOutlined } from '@ant-design/icons'
import { Button, Input, InputNumber } from 'antd'
import { memo, useId, type Dispatch } from 'react'

import type { EditorAction } from './editor'
import styles from './EventForm.module.css'
import type { FormErrors, ZoneRow } from './values'

interface ZoneInputsProps {
  zone: ZoneRow
  /** 第幾個區域，由 1 開始。 */
  number: number
  errors: FormErrors['rows'][number] | undefined
  isDisabled: boolean
  isRemovable: boolean
  dispatch: Dispatch<EditorAction>
}

/** 無法解析的文字保持原樣。 */
const withCommas = (value: string | number | undefined) =>
  String(value ?? '').replace(/^-?\d+(?=\.?\d*$)/, (digits) =>
    digits.replace(/\B(?=(\d{3})+$)/g, ','),
  )
/** 也接受全形的數字與逗號。 */
const withoutCommas = (text: string | undefined) =>
  (text ?? '').normalize('NFKC').replaceAll(',', '').trim()
const isNumeric = (text: string) => /^-?(\d+\.?\d*|\.\d+)$/.test(text)

/** 最多 100 個區域，因此只在自己的內容改變時才重新繪製。 */
export const ZoneInputs = memo(function ZoneInputs({
  zone,
  number,
  errors,
  isDisabled,
  isRemovable,
  dispatch,
}: ZoneInputsProps) {
  const id = useId()
  const change = (changed: Partial<Omit<ZoneRow, 'key'>>) =>
    dispatch({ type: 'zoneChanged', key: zone.key, zone: changed })
  const control = (name: 'zone_code' | 'price') => ({
    disabled: isDisabled,
    status: errors?.[name] ? ('error' as const) : undefined,
    'aria-describedby': errors?.[name] ? `${id}-${name}` : undefined,
  })
  const error = (name: 'zone_code' | 'price') =>
    errors?.[name] && (
      <span id={`${id}-${name}`} role="alert" className={styles.error}>
        {errors[name]}
      </span>
    )
  return (
    <div className={styles.zone}>
      <div>
        <Input
          {...control('zone_code')}
          aria-label={`第 ${number} 個區域的代碼`}
          value={zone.zone_code}
          placeholder="例如：A"
          onChange={(event) => change({ zone_code: event.target.value })}
        />
        {error('zone_code')}
      </div>
      <div>
        {/* 不設定 min 與 max：超出範圍時會自動改為上限，而不是提示使用者 */}
        <InputNumber<string | number>
          {...control('price')}
          aria-label={`第 ${number} 個區域的票價`}
          className={styles.price}
          value={zone.price}
          placeholder="0"
          controls={false}
          keyboard={false}
          formatter={withCommas}
          parser={withoutCommas}
          onChange={(price) => change({ price })}
          // 無法解析時不會觸發 `onChange`，若不處理就會送出先前輸入的部分數字
          onInput={(text) => {
            if (!isNumeric(withoutCommas(text))) change({ price: text.trim() ? text : null })
          }}
        />
        {error('price')}
      </div>
      {isRemovable && (
        <Button
          type="text"
          aria-label={`移除第 ${number} 個區域`}
          icon={<CloseOutlined />}
          disabled={isDisabled}
          onClick={() => dispatch({ type: 'zoneRemoved', key: zone.key })}
        />
      )}
    </div>
  )
})
