import { useState, type CSSProperties } from 'react'
import { frameImageUrl, type Box } from '../../entities/frame'
import type { LabelCheckFrame } from '../../entities/label-check'
import { KIND_COLORS, KIND_INK } from './format'

/** 框离图片上边这么近（占图高的比例）时，编号放到框里面：放在上面会伸出图片。 */
const TAG_INSIDE_UNDER = 0.07

function Outline({ box, color, dashed }: { box: Box; color: string; dashed: boolean }) {
  const rect = { x: box.x1, y: box.y1, width: Math.max(0, box.x2 - box.x1), height: Math.max(0, box.y2 - box.y1) }
  return (
    <>
      {/* 底下一圈深色：图片什么颜色都看得见框 */}
      <rect className="lc-box-halo" {...rect} />
      <rect className={`lc-box${dashed ? ' lc-box-found' : ''}`} stroke={color} {...rect} />
    </>
  )
}

/**
 * 一帧的图片，上面画出和模型对不上的地方：标注的框是实线，模型的框是虚线，颜色是差异的种类，编号和旁边清单里
 * 的一样。只画有差异的框：对得上的不画。处理过的那几处（按模型改了、标明不改）画得淡。
 */
export function FrameShot({ frame, ratio, maxHeight }: {
  frame: LabelCheckFrame
  /** 图片的宽 ÷ 高，图片读出来之前先用它占位；不知道时为 null。 */
  ratio: number | null
  /** 最高多少像素：竖屏的图不至于占满一屏。 */
  maxHeight: number
}) {
  const [natural, setNatural] = useState<number | null>(null)
  const shape = natural ?? ratio ?? 16 / 9
  const style = { '--lc-ratio': String(shape), '--lc-max-height': `${maxHeight}px` } as CSSProperties
  return (
    <span className="lc-shot" style={style}>
      <img src={frameImageUrl(frame.videoKey, frame.index)} alt="" loading="lazy" decoding="async"
        onLoad={event => {
          const { naturalWidth, naturalHeight } = event.currentTarget
          if (naturalWidth > 0 && naturalHeight > 0) setNatural(naturalWidth / naturalHeight)
        }} />
      <svg viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
        {frame.differences.map(difference => (
          <g key={difference.id} className={difference.state === 'open' ? undefined : 'lc-mark-done'}>
            {difference.label && <Outline box={difference.label} color={KIND_COLORS[difference.kind]} dashed={false} />}
            {difference.found && <Outline box={difference.found} color={KIND_COLORS[difference.kind]} dashed />}
          </g>
        ))}
      </svg>
      {frame.differences.map((difference, position) => {
        const box = difference.label ?? difference.found
        if (!box) return null
        const inside = box.y1 < TAG_INSIDE_UNDER
        return (
          <i key={difference.id} aria-hidden="true"
            className={`lc-tag${inside ? ' lc-tag-inside' : ''}${difference.state === 'open' ? '' : ' lc-mark-done'}`}
            style={{
              left: `${box.x1 * 100}%`, top: `${box.y1 * 100}%`, background: KIND_COLORS[difference.kind],
              color: KIND_INK[difference.kind],
            }}>
            {position + 1}
          </i>
        )
      })}
    </span>
  )
}
