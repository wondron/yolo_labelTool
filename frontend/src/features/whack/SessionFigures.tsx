import { percent, type WhackSession } from '../../entities/whack'
import { formatDuration } from '../../shared/lib'

function Figure({ label, value, note, title }: { label: string; value: string; note: string; title: string }) {
  return (
    <div className="wk-figure" title={title}>
      <dt>{label}</dt>
      <dd><strong>{value}</strong><small>{note}</small></dd>
    </div>
  )
}

/** This session in five numbers, the last one while not tapping: the taps, and what became of the animals. */
export function SessionFigures({ session, last }: { session: WhackSession | null; last: WhackSession | null }) {
  const shown = session ?? last
  const what = session ? '本次' : last ? '上一次' : '还没有开始'
  // The ones a result is known of: the uncertain ones say nothing about how well it went
  const decided = shown ? shown.killed + shown.stolen + shown.escaped : 0
  const count = (value: number | undefined) => value === undefined ? '—' : String(value)
  // Of the decided ones; while there is none, what the number counts
  const share = (value: number | undefined, meaning: string) =>
    value !== undefined && decided > 0 ? percent(value / decided) : meaning
  // All the taps over the kills: what one kill cost, the taps that knocked nothing out included
  const perKill = shown && shown.killed > 0 ? ` · 每只花 ${(shown.taps / shown.killed).toFixed(1)} 下` : ''
  return (
    <dl className="wk-figures" aria-label={shown ? `${what}点击的结果` : '点击的结果'}>
      <Figure label="已点" value={count(shown?.taps)} title="发出去的点击"
        note={shown ? `${what} · 用时 ${formatDuration(shown.elapsedS)}` : what} />
      <Figure label="打掉" value={count(shown?.killed)}
        title="小怪打掉；大怪等到奖励。打掉率 = 打掉 ÷（打掉 + 被抢 + 超时）；每只花几下 = 全部点击 ÷ 打掉的只数"
        note={!shown ? '大怪等到奖励也算'
          : decided > 0 ? `${percent(shown.killed / decided)}${perKill}` : `${what}还没有判定的`} />
      <Figure label="被抢" value={count(shown?.stolen)} title="小怪被抢；大怪没等到奖励。百分比是占打掉、被抢、超时三样的多少"
        note={share(shown?.stolen, '大怪没等到奖励也算')} />
      <Figure label="超时" value={count(shown?.escaped)} title="没被打掉就不见了。百分比是占打掉、被抢、超时三样的多少"
        note={share(shown?.escaped, '没打掉就不见了')} />
      <Figure label="不确定" value={count(shown?.uncertain)} title="判断不了是打掉、被抢还是超时的，不计入统计"
        note="不计入统计" />
    </dl>
  )
}
