import { useRef, useState } from 'react'

interface Props {
  children: React.ReactNode
  /** 同时挂到原生 title 上，鼠标悬停还能看到系统提示 */
  title?: string
}

/**
 * 溢出内容悬停横向滚动。
 *
 * 用在「数值区间」这类格子放不下的地方（如 ¥24.40 – ¥31.65）：鼠标移入时内容向左平移，
 * 把被裁掉的后半截露出来，移出立刻复位。只做 transform 位移，不动布局，
 * 所以单元格宽度、行高、右对齐都不受影响（td 上禁止 flex 的那条红线依然守得住）。
 * 内容没超出时不产生任何位移，等于没包这一层。
 */
export default function HoverScroll({ children, title }: Props) {
  const boxRef = useRef<HTMLSpanElement>(null)
  const [shift, setShift] = useState(0)

  const enter = () => {
    const el = boxRef.current
    if (!el) return
    const over = el.scrollWidth - el.clientWidth
    // 留 4px 余量，免得最后一两个字符还贴着裁边
    if (over > 1) setShift(over + 4)
  }

  const leave = () => setShift(0)

  return (
    <span className="hscroll" ref={boxRef} onMouseEnter={enter} onMouseLeave={leave} title={title}>
      <span
        className="hscroll-in"
        style={{
          transform: `translateX(-${shift}px)`,
          // 距离越长滚得越慢才看得清（约 45px/秒），复位用固定快时长
          transitionDuration: shift ? `${Math.min(5, Math.max(0.6, shift / 45))}s` : '0.28s',
        }}
      >
        {children}
      </span>
    </span>
  )
}
