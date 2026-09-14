import { useEffect, useRef, useState } from 'react'
import { Input } from 'antd'

interface Props {
  value: string | null
  onSave: (v: string) => void
  placeholder?: string
  style?: React.CSSProperties
  ellipsis?: boolean
}

/** 单击进入编辑的文本单元格 */
export default function EditableText({ value, onSave, placeholder, style, ellipsis }: Props) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(value ?? '')
  const inputRef = useRef<any>(null)

  useEffect(() => setDraft(value ?? ''), [value])
  useEffect(() => {
    if (editing) setTimeout(() => inputRef.current?.focus(), 50)
  }, [editing])

  if (editing) {
    return (
      <Input
        ref={inputRef}
        size="small"
        value={draft}
        placeholder={placeholder}
        onChange={(e) => setDraft(e.target.value)}
        onPressEnter={() => {
          setEditing(false)
          if (draft !== (value ?? '')) onSave(draft.trim())
        }}
        onBlur={() => {
          setEditing(false)
          if (draft !== (value ?? '')) onSave(draft.trim())
        }}
        style={{ width: '100%', ...style }}
      />
    )
  }
  return (
    <span
      className="editable-cell"
      style={{ width: '100%', ...(ellipsis ? {
        display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
      } : {}), ...style }}
      onClick={() => setEditing(true)}
      title={value ?? ''}
    >
      {value || <span style={{ color: 'var(--label-4)' }}>{placeholder || '点击编辑'}</span>}
    </span>
  )
}
