/** 自定义连线：贝塞尔曲线 + 青色流向动画；悬停 1 秒后在中点出「剪断」按钮。 */

import { EdgeLabelRenderer, getBezierPath, type EdgeProps } from '@xyflow/react'
import { createContext, useContext, useEffect, useRef, useState } from 'react'

import { Icon } from './icons'

/** 删除一条连线（由画布注入） */
export const EdgeCutCtx = createContext<(id: string) => void>(() => {})

export function LiblibEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  selected,
}: EdgeProps) {
  const [path, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  })

  const cut = useContext(EdgeCutCtx)
  const [showCut, setShowCut] = useState(false)
  const showTimer = useRef<number | null>(null)
  const hideTimer = useRef<number | null>(null)

  const clearShow = () => {
    if (showTimer.current) {
      window.clearTimeout(showTimer.current)
      showTimer.current = null
    }
  }
  const clearHide = () => {
    if (hideTimer.current) {
      window.clearTimeout(hideTimer.current)
      hideTimer.current = null
    }
  }

  // 悬停 1 秒才出按钮：避免划过连线时满屏乱冒剪刀
  const onEnterLine = () => {
    clearHide()
    if (showCut || showTimer.current) return
    showTimer.current = window.setTimeout(() => {
      showTimer.current = null
      setShowCut(true)
    }, 1000)
  }
  // 离开连线给 220ms 宽限，好把鼠标挪进按钮
  const onLeaveLine = () => {
    clearShow()
    clearHide()
    hideTimer.current = window.setTimeout(() => {
      hideTimer.current = null
      setShowCut(false)
    }, 220)
  }

  useEffect(
    () => () => {
      clearShow()
      clearHide()
    },
    [],
  )

  const cutEdge = (e: React.MouseEvent) => {
    e.stopPropagation()
    e.preventDefault()
    clearShow()
    clearHide()
    setShowCut(false)
    cut(id)
  }

  return (
    <>
      {/* 底：静态细线（不吃鼠标事件） */}
      <path
        d={path}
        fill="none"
        stroke={selected ? 'rgba(4,202,246,0.35)' : 'rgba(255,255,255,0.16)'}
        strokeWidth={1.5}
        strokeLinecap="round"
        style={{ pointerEvents: 'none' }}
      />
      {/* 上：流动的点，方向 源 → 目标 */}
      <path
        className="edge-flow"
        d={path}
        fill="none"
        stroke={selected ? 'rgba(4,202,246,1)' : 'rgba(4,202,246,0.7)'}
        strokeWidth={1.8}
        strokeLinecap="round"
        style={{ pointerEvents: 'none' }}
      />
      {/* 命中层：加宽的透明线，鼠标好对准 */}
      <path
        d={path}
        fill="none"
        stroke="transparent"
        strokeWidth={22}
        style={{ cursor: 'pointer' }}
        onMouseEnter={onEnterLine}
        onMouseLeave={onLeaveLine}
      />

      <EdgeLabelRenderer>
        {showCut && (
          <div
            className="nodrag nopan absolute"
            style={{
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
              pointerEvents: 'all',
            }}
            onMouseEnter={clearHide}
            onMouseLeave={() => setShowCut(false)}
          >
            <button
              className="anim-pop flex h-9 w-9 items-center justify-center rounded-full bg-[#232323] text-white/85 shadow-[0_6px_18px_rgba(0,0,0,0.55)] ring-1 ring-white/10 transition-colors hover:bg-[#2f2f2f] hover:text-white"
              title="删除这条连线"
              onClick={cutEdge}
            >
              <Icon name="scissors" className="h-4 w-4" />
            </button>
          </div>
        )}
      </EdgeLabelRenderer>
    </>
  )
}
