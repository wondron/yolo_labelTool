import { Info } from 'lucide-react'
import { className as nameOfClass, type LabelClass } from '../../entities/label-class'
import {
  DIFFERENCE_KINDS, DIFFERENCE_LABELS, classDifferences, totalDifferences,
  type LabelCheckFilter, type LabelCheckJob, type LabelDifferenceKind,
} from '../../entities/label-check'
import { fileName } from '../../shared/lib'
import { KIND_COLORS, KIND_NOTES, classCount, classRows, ratio, shareText } from './format'

function whole(value: number): string {
  return value.toLocaleString('zh-CN')
}

/** 汇总里的一个数：叫什么、多少、下面一行说它是什么。 */
function Figure({ label, value, unit, detail, title, color }: {
  label: string
  value: string
  unit?: string
  detail: string
  title?: string
  /** 这种差异在图上的颜色：名字前面的小色块。 */
  color?: string
}) {
  return (
    <div className="lc-figure" title={title}>
      <dt>{color && <i className="lc-swatch" style={{ background: color }} aria-hidden="true" />}{label}</dt>
      <dd>
        <span className="lc-figure-value"><strong>{value}</strong>{unit}</span>
        <small>{detail}</small>
      </dd>
    </div>
  )
}

const KIND_DETAILS: Record<LabelDifferenceKind, string> = {
  missing: '模型找到、标注里没有',
  extra: '标注里有、模型没找到',
  class: '位置对得上、类别不同',
  shifted: '同一类、框没对齐',
}

/**
 * 一次检查的汇总：比了多少帧、多少帧对不上、四种差异各多少处，再按类别分开。表里的数可以点：下面的列表就只列
 * 这一类的这种差异。
 */
export function CheckSummary({ job, classes, filter, onFilter }: {
  job: LabelCheckJob
  classes: readonly LabelClass[]
  filter: LabelCheckFilter
  /** 点了表里的一个数：只看这一类的这种差异。 */
  onFilter: (filter: LabelCheckFilter) => void
}) {
  const rows = classRows(job)
  const total = totalDifferences(job)
  const skipped = job.skippedClassIds.map(id => `「${nameOfClass(classes, id)}」`)
  return (
    <section className="mg-panel" aria-label="检查的汇总">
      <div className="mg-panel-heading">
        <div>
          <h2>汇总</h2>
          <p className="lc-subtitle">
            模型 <code title={job.modelPath}>{fileName(job.modelPath)}</code> · 置信度 {ratio(job.confidence)} · 重叠阈值 {ratio(job.iou)}
            {job.device ? ` · ${job.device}` : ''}
          </p>
        </div>
      </div>
      <dl className="lc-figures">
        <Figure label="比过的帧" value={whole(job.done)} unit="帧"
          detail={job.done < job.total ? `一共要比 ${whole(job.total)} 帧` : `${whole(job.boxes)} 个标注框`} />
        <Figure label="对不上的帧" value={whole(job.differing)} unit="帧" title="至少有一处和模型对不上的帧"
          detail={job.done > 0 ? `占比过的 ${shareText(job.differing, job.done)} · 共 ${whole(total)} 处` : '还没有比完一帧'} />
        {DIFFERENCE_KINDS.map(kind => (
          <Figure key={kind} label={DIFFERENCE_LABELS[kind]} value={whole(job.counts[kind])} unit="处" color={KIND_COLORS[kind]}
            title={KIND_NOTES[kind]} detail={KIND_DETAILS[kind]} />
        ))}
      </dl>

      {rows.length > 0 && (
        <div className="mg-table-scroll lc-classes">
          <table className="mg-table">
            <thead>
              <tr>
                <th scope="col">类别</th>
                <th scope="col" className="mg-number" title="比过的标注框里这一类有多少个">标注框</th>
                {DIFFERENCE_KINDS.map(kind => (
                  <th key={kind} scope="col" className="mg-number" title={KIND_NOTES[kind]}>{DIFFERENCE_LABELS[kind]}</th>
                ))}
                <th scope="col" className="mg-number">合计</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(entry => {
                const name = nameOfClass(classes, entry.classId)
                return (
                  <tr key={entry.classId}>
                    <th scope="row">{name}</th>
                    <td className="mg-number">{whole(entry.labels)}</td>
                    {DIFFERENCE_KINDS.map(kind => {
                      const value = classCount(entry, kind)
                      const mine = filter.kind === kind && filter.classId === entry.classId
                      return (
                        <td key={kind} className="mg-number">
                          {value === 0 ? <span className="lc-zero">0</span> : (
                            <button type="button" className={`lc-count${mine ? ' lc-count-on' : ''}`} aria-pressed={mine}
                              title={mine ? '不再只看这些' : `只看「${name}」${DIFFERENCE_LABELS[kind]}的帧`}
                              onClick={() => onFilter(mine ? { ...filter, kind: null, classId: null }
                                : { ...filter, kind, classId: entry.classId })}>
                              {whole(value)}
                            </button>
                          )}
                        </td>
                      )
                    })}
                    <td className="mg-number">{whole(classDifferences(entry))}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {(skipped.length > 0 || job.unreadable > 0) && (
        <div className="mg-info lc-notes">
          <Info size={14} />
          <div>
            {skipped.length > 0 && (
              <p>
                模型里没有{skipped.join('')}{skipped.length > 1 ? `这 ${skipped.length} 个类别` : '这个类别'}
                ：它们的 {whole(job.skippedBoxes)} 个标注框没有比（模型不可能找到它们）。要比的话，用含这些类别的标注训练出来的模型。
              </p>
            )}
            {job.unreadable > 0 && <p>{whole(job.unreadable)} 帧的图片或标注文件读不出来，没有比。</p>}
          </div>
        </div>
      )}
    </section>
  )
}
