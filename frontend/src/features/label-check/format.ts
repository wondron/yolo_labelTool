import type { Box } from '../../entities/frame'
import { className, type LabelClass } from '../../entities/label-class'
import type { LabelCheckClass, LabelCheckJob, LabelDifference, LabelDifferenceKind } from '../../entities/label-check'

/**
 * 标注质检页上的写法：一处差异怎么说、处理它的按钮上写什么、一次检查怎么概括、各种差异在图上用什么颜色。都是
 * 纯函数。
 */

/**
 * 四种差异在图上的颜色：dataviz 色板的前四档，按固定顺序（蓝、橙、青、黄），用校验脚本查过（色觉异常下也分得开）。
 * 颜色只是帮着看：图上每个框有编号，下面的清单用文字写明是哪一种。
 */
export const KIND_COLORS: Record<LabelDifferenceKind, string> = {
  missing: '#257de0',
  extra: '#f47230',
  class: '#00b894',
  shifted: '#f2a600',
}

/** 编号压在这些颜色上用什么字色：黄色上用黑字，其余用白字。 */
export const KIND_INK: Record<LabelDifferenceKind, string> = {
  missing: '#fff',
  extra: '#fff',
  class: '#fff',
  shifted: '#0b0b0b',
}

/** 每种差异一句话：是什么意思，该怎么看。 */
export const KIND_NOTES: Record<LabelDifferenceKind, string> = {
  missing: '模型找到了、标注里没有：可能漏标了',
  extra: '标注里有、模型没找到：可能多标了，也可能模型还认不出',
  class: '位置对得上、类别不同：可能标错了类别',
  shifted: '同一类、有重叠但没对齐：框的位置或大小差得多',
}

/** 「0.93」：置信度、重叠都这样写。 */
export function ratio(value: number): string {
  return value.toFixed(2)
}

function sure(box: Box): string {
  return box.confidence === undefined ? '' : `（置信度 ${ratio(box.confidence)}）`
}

/** 一处差异写成一句话。 */
export function differenceText(difference: LabelDifference, classes: readonly LabelClass[]): string {
  const { kind, label, found, iou } = difference
  const name = (box: Box | null) => (box ? `「${className(classes, box.classId)}」` : '')
  if (kind === 'missing') return `模型找到${name(found)}${found ? sure(found) : ''}，标注里没有`
  if (kind === 'extra') return `标注了${name(label)}，模型没找到`
  if (kind === 'class') return `标注是${name(label)}，模型说是${name(found)}${found ? sure(found) : ''}`
  return `${name(label)}的框没对齐${iou === null ? '' : `：重叠只有 ${ratio(iou)}`}`
}

function named(box: Box | null, classes: readonly LabelClass[]): string {
  return box ? `「${className(classes, box.classId)}」` : ''
}

/** 「按模型改」这一处的按钮上写什么：漏标的加上，多标的删掉，类别不同的改成模型说的，没对齐的用模型的框。 */
export function applyText({ kind, found }: LabelDifference, classes: readonly LabelClass[]): string {
  if (kind === 'missing') return '加上'
  if (kind === 'extra') return '删掉'
  if (kind === 'class') return `改成${named(found, classes)}`
  return '用模型的框'
}

/** 鼠标停在「按模型改」的按钮上时说清楚会把标注改成什么。 */
export function applyNote({ kind, label, found }: LabelDifference, classes: readonly LabelClass[]): string {
  if (kind === 'missing') return `把模型找到的${named(found, classes)}的框加进这一帧的标注`
  if (kind === 'extra') return `把标注里这个${named(label, classes)}的框删掉`
  if (kind === 'class') return `把这个框的类别从${named(label, classes)}改成${named(found, classes)}，位置不动`
  return `把标注的这个${named(label, classes)}的框换成模型的框，类别不动`
}

/** 处理过的一处后面写什么：按模型改了的写改成了什么，标明不改的写「没改」。 */
export function handledText({ kind, state, found }: LabelDifference, classes: readonly LabelClass[]): string {
  if (state === 'kept') return '没改'
  if (kind === 'missing') return '已加上'
  if (kind === 'extra') return '已删掉'
  if (kind === 'class') return `已改成${named(found, classes)}`
  return '已换成模型的框'
}

/** 列表上方的一句：对不上的帧里还有多少没处理；一帧对不上的都没有时为空串。 */
export function openText({ differing, open }: Pick<LabelCheckJob, 'differing' | 'open'>): string {
  if (differing === 0) return ''
  if (open === 0) return `${differing} 帧都处理过了`
  return open >= differing ? `${differing} 帧都还没处理` : `还有 ${open} 帧没处理（共 ${differing} 帧）`
}

/** 「12.5%」「<0.1%」「0%」：part 占 whole 的多少；whole 是 0 时为「—」。 */
export function shareText(part: number, whole: number): string {
  if (whole <= 0) return '—'
  if (part <= 0) return '0%'
  const percent = (part / whole) * 100
  if (percent < 0.1) return '<0.1%'
  return `${percent >= 10 ? Math.round(percent) : percent.toFixed(1)}%`
}

export const STATUS_TITLES: Record<LabelCheckJob['status'], string> = {
  loading: '正在加载模型…',
  running: '正在检查',
  finished: '检查完成',
  cancelled: '检查已停止',
  failed: '检查出错',
}

/** 一次检查的一两句话：比了多少帧，多少帧对不上。 */
export function jobSummary(job: LabelCheckJob): string {
  const { status, total, done, differing, unreadable, error } = job
  if (status === 'loading') return `第一次要几秒。一共 ${total} 帧已标注的。`
  const found = differing > 0 ? `${differing} 帧和模型对不上` : '还没有和模型对不上的'
  if (status === 'running') return `已比 ${done} / ${total} 帧，${found}。`
  const skipped = unreadable > 0 ? `；另有 ${unreadable} 帧的图片或标注读不出来，没有比` : ''
  if (status === 'failed') {
    return `${error ?? '请查看后端日志'}${done > 0 ? `（停下前比了 ${done} / ${total} 帧，${found}）` : ''}`
  }
  const compared = `比了 ${done}${done < total ? ` / ${total}` : ''} 帧`
  if (differing === 0) return `${compared}，标注和模型全都对得上${skipped}。`
  return `${compared}：${differing} 帧和模型对不上（${shareText(differing, done)}）${skipped}。`
}

/** 按类别的表里的一行：这一类的名字、比过的标注框、各种差异。差异多的在前，一样多的按类别 id。 */
export function classRows(job: LabelCheckJob): LabelCheckClass[] {
  const total = (entry: LabelCheckClass) => entry.missing + entry.extra + entry.wrong + entry.shifted
  return [...job.classes].sort((a, b) => total(b) - total(a) || a.classId - b.classId)
}

/** 按类别的表里某一格是哪一种差异的数。 */
export function classCount(entry: LabelCheckClass, kind: LabelDifferenceKind): number {
  return kind === 'missing' ? entry.missing : kind === 'extra' ? entry.extra : kind === 'class' ? entry.wrong : entry.shifted
}

/** 列表翻到第几页时页脚怎么写：「第 25–48 帧，共 131 帧」；一帧都没有时为空串。 */
export function pageText(offset: number, shown: number, total: number): string {
  if (total === 0 || shown === 0) return ''
  return `第 ${offset + 1}–${offset + shown} 帧，共 ${total} 帧`
}
