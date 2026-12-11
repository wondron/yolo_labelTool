import { bossNet, percent, signedWhole, type WhackSession } from '../../entities/whack'
import { formatDuration } from '../../shared/lib'

function Figure({ label, value, note, title }: { label: string; value: string; note: string; title: string }) {
  return (
    <div className="wk-figure" title={title}>
      <dt>{label}</dt>
      <dd><strong>{value}</strong><small>{note}</small></dd>
    </div>
  )
}

/** 大怪赚了多少个倍率怎么来的：倍数之和 − 击打数，还没读到倍数的有几只，设了自动停止的话到多少停。 */
function bossNote(shown: WhackSession, running: boolean, stopProfit: number): string {
  const parts = [`倍数 ${shown.bossPayout.toLocaleString('zh-CN', { maximumFractionDigits: 0 })} − 击打 `
    + shown.bossTaps.toLocaleString('zh-CN')]
  const unread = shown.bossKills - shown.bossPaid
  if (unread > 0) parts.push(`${unread} 只的倍数还没读到`)
  if (running && stopProfit > 0) parts.push(`达到 +${stopProfit.toLocaleString('zh-CN')} 自动停`)
  return parts.join(' · ')
}

/**
 * This session in six numbers, the last one while not tapping: the taps, what became of the animals, and how many
 * stakes the bosses made.
 */
export function SessionFigures({ session, last, stopProfit }: {
  session: WhackSession | null
  last: WhackSession | null
  /** 现在设的自动停止（「参数 → 点击」）；0：不自动停 */
  stopProfit: number
}) {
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
      <Figure label="大怪盈亏" value={shown ? signedWhole(bossNet(shown)) : '—'}
        title={'大怪赚了多少个倍率：本次点击里我们打掉的大怪读到的倍数加起来，减去点在大怪上的下数（一下花一个倍率）。'
          + '只算大怪；倍率不同的大怪直接相加，不按金额折算；倍数还没读到（或没读出来）的不算赢。'
          + '「参数 → 点击 → 自动停止」设了数时，达到就自动停止点击'}
        note={shown ? bossNote(shown, session !== null, stopProfit)
          : stopProfit > 0 ? `达到 +${stopProfit.toLocaleString('zh-CN')} 自动停` : '倍数 − 击打数'} />
    </dl>
  )
}
