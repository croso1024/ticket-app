import { Input } from 'antd'
import { useState, type ComponentProps } from 'react'

type SearchProps = ComponentProps<typeof Input.Search>

interface SearchInputProps extends Omit<SearchProps, 'value' | 'defaultValue' | 'onChange'> {
  /** 已套用的內容。由其他方式改變時，例如返回上一頁，輸入框也會更新。 */
  value: string
}

/** 按下 Enter 才以 `onSearch` 套用的輸入框。不可改用 `key` 重新建立，否則套用後會失去 focus。 */
export function SearchInput({ value, ...props }: SearchInputProps) {
  const [text, setText] = useState(value)
  const [applied, setApplied] = useState(value)
  if (applied !== value) {
    setApplied(value)
    setText(value)
  }
  return <Input.Search {...props} value={text} onChange={({ target }) => setText(target.value)} />
}
