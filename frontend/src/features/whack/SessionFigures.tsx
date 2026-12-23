import {
  balanceStopText, bossFree, bossNet, dayText, moneyText, percent, sessionGain, signedWhole, type WhackAutoStop,
  type WhackSession,
} from '../../entities/whack'
import { formatDuration } from '../../shared/lib'

function Figure({ label, value, note, title }: { label: string; value: string; note: string; title: string }) {
  return (
    <div className="wk-figure" title={title}>
      <dt>{label}</dt>
      <dd><strong>{value}</strong><small>{note}</small></dd>
    </div>
  )
}

/**
 * 大怪赚了多少个倍率怎么来的：倍数之和 − 击打数（实际扣了钱的下数），另有几下点了没扣钱，还没读到倍数的有几只，
 * 设了自动停止的话到多少停。
 */
function bossNote(shown: WhackSession, running: boolean, stopProfit: number): string {
  const parts = [`倍数 ${shown.bossPayout.toLocaleString('zh-CN', { maximumFractionDigits: 0 })} − 击打 `
    + shown.bossTaps.toLocaleString('zh-CN')]
  const free = bossFree(shown)
  if (free !== null && free > 0) parts.push(`另有 ${free.toLocaleString('zh-CN')} 下没扣钱`)
  const unread = shown.bossKills - shown.bossPaid
  if (unread > 0) parts.push(`${unread} 只的倍数还没读到`)
  if (running && stopProfit > 0) parts.push(`达到 +${stopProfit.toLocaleString('zh-CN')} 自动停`)
  return parts.join(' · ')
}

/**
 * 盈亏怎么来的：本金，占本金多少；这个号今天的起点和今天的净盈亏（同一个号今天更早打过、或者设了当日的两条时）；
 * 点击中设了按余额自动停的话，到哪儿停。
 */
function gainNote(shown: WhackSession, running: boolean, autoStop: WhackAutoStop): string {
  const start = shown.balanceStart
  const gain = sessionGain(shown)
  const parts = [start === null ? '本金还没读到' : `本金 ${moneyText(start)}`]
  if (gain !== null && start !== null && start > 0 && gain !== 0) {
    parts.push(`${gain < 0 ? '−' : '+'}${percent(Math.abs(gain) / start, 1)}`)
  }
  const day = dayText(shown, running ? autoStop.dayLossWan : 0, running ? autoStop.dayGainWan : 0)
  if (day) parts.push(day)
  const stops = running ? balanceStopText(autoStop) : ''
  if (stops) parts.push(stops)
  return parts.join(' · ')
}

/**
 * 本次点击（没在点击时是上一次）的七个数：点了几下、动物的结果、余额比本金多了还是少了、大怪赚了多少个倍率。
 */
export function SessionFigures({ session, last, stopProfit, autoStop }: {
  session: WhackSession | null
  last: WhackSession | null
  /** 现在设的自动停止（「参数 → 点击」）；0：不自动停 */
  stopProfit: number
  /** 现在设的另外几种自动停止 */
  autoStop: WhackAutoStop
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
  const timer = session && autoStop.minutes > 0 ? ` · 满 ${autoStop.minutes.toLocaleString('zh-CN')} 分钟停` : ''
  const gain = shown ? sessionGain(shown) : null
  const stops = balanceStopText(autoStop)
  return (
    <dl className="wk-figures" aria-label={shown ? `${what}点击的结果` : '点击的结果'}>
      <Figure label="已点" value={count(shown?.taps)} title="发出去的点击"
        note={shown ? `${what} · 用时 ${formatDuration(shown.elapsedS)}${timer}` : what} />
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
      <Figure label="盈亏" value={gain !== null ? moneyText(gain, true) : '—'}
        title={'余额比本金多（少）了多少：本金是开始点击后第一次读到的余额（画面左下角），余额是点击期间最近读到的，'
          + '停止后是停止时的。小怪、大怪、钥匙都算在里面。「参数 → 点击 → 自动停止」设了赚、亏多少就停的话，'
          + '到了就自动停止点击。「今天起点」是这个号今天（北京时间）最早读到的余额，当日赚、亏多少就停和它比：'
          + '同一个号今天更早打过（停下以后控件一直看得见，或者余额接得上）就从那一场开头算，对不上时那两条就不准'}
        note={shown ? gainNote(shown, session !== null, autoStop) : stops || '余额 − 本金'} />
      <Figure label="大怪盈亏" value={shown ? signedWhole(bossNet(shown)) : '—'}
        title={'大怪赚了多少个倍率：本次点击里我们打掉的大怪读到的倍数加起来，减去击打数（一下花一个倍率）。'
          + '击打数按实际扣的钱算（扣的钱 ÷ 倍率）：大怪刚被打倒、超时退场时还在点的那些下，游戏不收钱，不算；'
          + '点出去半秒左右才对得出来，这之前先按扣了钱算。和小怪同一档点的（没开自动倍率、桌上有别人、'
          + '还没升到打大怪的倍率时）扣的钱分不清是谁的，按发出去的下数算'
          + (shown && shown.bossUnread > 0 ? `（这一次有 ${shown.bossUnread.toLocaleString('zh-CN')} 下是这样算的）` : '')
          + '。只算大怪，龙头、小怪和钥匙不算；倍率不同的大怪直接相加，不按金额折算；倍数还没读到（或没读出来）的不算赢。'
          + '「参数 → 点击 → 自动停止」设了数时，达到就自动停止点击'}
        note={shown ? bossNote(shown, session !== null, stopProfit)
          : stopProfit > 0 ? `达到 +${stopProfit.toLocaleString('zh-CN')} 自动停` : '倍数 − 击打数'} />
    </dl>
  )
}
