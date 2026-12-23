import { AutoComplete, type AutoCompleteProps } from 'antd'
import { useRef, useState, type KeyboardEvent } from 'react'

const CATEGORIES = ['演唱會', '音樂節', '舞台劇', '運動賽事', '展覽'].map((value) => ({ value }))

type CategoryInputProps = Pick<
  AutoCompleteProps,
  'id' | 'value' | 'disabled' | 'status' | 'aria-describedby'
> & { onChange: (value: string) => void }

/** 可選擇常用的分類或自行輸入（U23）。 */
export function CategoryInput({ onChange, ...props }: CategoryInputProps) {
  const [isOpen, setIsOpen] = useState(false)
  const hasNavigated = useRef(false)

  // 輸入的文字為選項的開頭時（例如「音樂」），元件會自動選取該選項，按下 Enter 或 Tab 就會取代輸入的內容。
  // 因此沒有以上下鍵選擇過時，不讓元件處理這兩個按鍵
  const keepText = (event: KeyboardEvent) => {
    if (event.key === 'ArrowUp' || event.key === 'ArrowDown') hasNavigated.current = true
    const isAccepting = event.key === 'Enter' || event.key === 'Tab'
    if (!isOpen || !isAccepting || hasNavigated.current) return
    event.stopPropagation()
    setIsOpen(false)
  }

  return (
    <div onKeyDownCapture={keepText}>
      <AutoComplete
        {...props}
        style={{ width: '100%' }}
        options={CATEGORIES}
        // 隨時列出所有常用的分類
        showSearch={{ filterOption: false, onSearch: () => (hasNavigated.current = false) }}
        defaultActiveFirstOption={false}
        open={isOpen}
        onOpenChange={(open) => {
          hasNavigated.current = false
          setIsOpen(open)
        }}
        placeholder="選擇或自行輸入"
        onChange={(category: string | undefined) => onChange(category ?? '')}
      />
    </div>
  )
}
