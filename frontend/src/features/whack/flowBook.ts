import { useCallback, useEffect, useState } from 'react'
import {
  flowFits, getWhackConfig, getWhackFlows, putWhackFlows, runWhackFlow, type WhackClass, type WhackFlow,
  type WhackFlowBook, type WhackStatus,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import type { ShowBanner } from './WhackPanel'

export interface FlowBookStore {
  /** 全部动作和触发条件；null：还在读 */
  book: WhackFlowBook | null
  saving: boolean
  /** 整份存下去（立即生效）；存成了为 true。success：存成以后说的话，null：不说。 */
  store: (next: WhackFlowBook, success: string | null) => Promise<boolean>
}

/** 动作和触发条件：打开页面时读一次，改了就整份存回去。 */
export function useFlowBook(onBanner: ShowBanner): FlowBookStore {
  const [book, setBook] = useState<WhackFlowBook | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    getWhackFlows(controller.signal)
      .then(setBook)
      .catch(error => { if (!isAbort(error)) onBanner({ kind: 'error', text: errorMessage(error) }) })
    return () => controller.abort()
  }, [onBanner])

  const store = useCallback(async (next: WhackFlowBook, success: string | null) => {
    setSaving(true)
    try {
      setBook(await putWhackFlows(next))
      if (success !== null) onBanner({ kind: 'success', text: success })
      return true
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
      return false
    } finally {
      setSaving(false)
    }
  }, [onBanner])

  return { book, saving, store }
}

/** 模型的类别，给条件和「等类别」的步骤选；连上另一个模型时重新读。 */
export function useModelClasses(model: string): readonly WhackClass[] {
  const [classes, setClasses] = useState<readonly WhackClass[]>([])
  useEffect(() => {
    const controller = new AbortController()
    getWhackConfig(controller.signal)
      .then(state => setClasses(state.classes))
      .catch(() => {})  // 读不了的时候，参数那一栏会说
    return () => controller.abort()
  }, [model])
  return classes
}

/** 这个动作现在为什么不能手动执行；可以执行时是 undefined。 */
export function runBlocked(flow: Pick<WhackFlow, 'frameWidth' | 'frameHeight'>, whack: WhackStatus | null): string | undefined {
  if (whack?.state !== 'connected') return '先连接设备'
  if (!whack.frame) return '还没有收到画面'
  if (whack.flow) return `动作「${whack.flow.name}」正在执行，等它结束`
  const calibration = whack.calibration?.status
  if (calibration === 'running' || calibration === 'computing') return '正在标定洞位，等它结束'
  if (!flowFits(flow, whack.frame)) {
    return `动作的点是在 ${flow.frameWidth}×${flow.frameHeight} 的画面上选的，和现在的画面比例不同：`
      + '请到「打地鼠动作」页重新选点'
  }
  return undefined
}

export interface FlowRunner {
  /** 刚下令、后端还没回话的那个动作 */
  ordering: string | null
  run: (flow: Pick<WhackFlow, 'id'>) => void
}

/** 手动执行一个动作（列表里的按钮、画面上的快捷按钮）：下令，把回来的状态交出去。 */
export function useFlowRunner(onStatus: (status: WhackStatus) => void, onBanner: ShowBanner): FlowRunner {
  const [ordering, setOrdering] = useState<string | null>(null)
  const run = useCallback((flow: Pick<WhackFlow, 'id'>) => {
    setOrdering(flow.id)
    runWhackFlow(flow.id)
      .then(onStatus)
      .catch(error => onBanner({ kind: 'error', text: errorMessage(error) }))
      .finally(() => setOrdering(null))
  }, [onStatus, onBanner])
  return { ordering, run }
}
