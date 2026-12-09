import { useState } from 'react'
import { ArrowLeftRight, LoaderCircle } from 'lucide-react'
import {
  STAKE_METHOD_LABELS, STAKE_METHODS, STAKE_ORIGIN_LABELS, STAKE_STATUS_LABELS, WHACK_STAKES, isWhackTapping,
  setWhackStake, stakeChangeBlocked, stakeLogText, stakeSummary, stakeText, stakeToTry, tableText,
  type WhackStake, type WhackStakeLog, type WhackStakeMethod, type WhackStatus,
} from '../../entities/whack'
import { errorMessage } from '../../shared/api'
import { clockTime } from './SlotsSection'
import type { ShowBanner } from './WhackPanel'

function Fact({ label, value, unsure, title }: { label: string; value: string; unsure?: boolean; title: string }) {
  return (
    <div title={title}>
      <dt>{label}</dt>
      <dd className={unsure ? 'wk-stake-unsure' : undefined}>{value}</dd>
    </div>
  )
}

/** The game's stake as read off its controls; a question mark behind one that cannot be gone by right now. */
function stakeFact(stake: WhackStake): { value: string; unsure: boolean; title: string } {
  if (stake.current === null) {
    return {
      value: '读不出', unsure: true,
      title: '控件被挡住、变暗，或者画面上不是打地鼠的桌面；刚点过控件也要等一下才读得到',
    }
  }
  if (!stake.sure) {
    return {
      value: `${stakeText(stake.current)}？`, unsure: true,
      title: '上一次读到的：现在看不到控件（被奖励挡住、变暗），或者画面上的数字正在变',
    }
  }
  return { value: stakeText(stake.current), unsure: false, title: '游戏里现在的倍率，从画面底部中间的倍率控件上读的' }
}

function Changes({ log, changes }: { log: readonly WhackStakeLog[]; changes: number }) {
  return (
    <details className="wk-stake-log">
      <summary>最近的切换（这次连接切成 {changes} 次）</summary>
      <div className="wk-recent">
        <table className="mg-table">
          <thead>
            <tr>
              <th>时间</th><th>怎么开始的</th><th className="mg-number">调到</th><th>结果</th>
              <th className="mg-number">点了几下</th><th className="mg-number">用时</th>
            </tr>
          </thead>
          <tbody>
            {log.map((entry, index) => (
              <tr key={`${entry.startedAt}-${index}`}>
                <td className="wk-nowrap">{clockTime(entry.startedAt)}</td>
                <td className="wk-nowrap">{STAKE_ORIGIN_LABELS[entry.origin]}</td>
                <td className="mg-number">{stakeText(entry.target)}</td>
                <td>
                  <span className={`wk-flow-status-${entry.status}`}>{STAKE_STATUS_LABELS[entry.status]}</span>
                  {entry.status === 'done' && entry.before !== null && entry.after !== null && entry.before !== entry.after && (
                    <span className="wk-muted">　{stakeText(entry.before)} → {stakeText(entry.after)}</span>
                  )}
                  {entry.fellBack && <span className="wk-muted">　面板没切成，改用了箭头</span>}
                  {entry.error && <span className="wk-flow-error">：{entry.error}</span>}
                </td>
                <td className="mg-number">{entry.taps}</td>
                <td className="mg-number">{entry.elapsedS.toFixed(1)} 秒</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

/**
 * 倍率: what the game's own controls show (the stake, the balance, who else is at the table), what 自动倍率 is
 * doing about it and why, and changing the stake by hand: the way to see that the controls are where the layout
 * says before 自动倍率 is trusted with them.
 */
export function StakeBar({ whack, onStatus, onBanner }: {
  whack: WhackStatus | null
  onStatus: (status: WhackStatus) => void
  onBanner: ShowBanner
}) {
  /** null: the stake suggested, which follows the one the game shows. */
  const [picked, setPicked] = useState<number | null>(null)
  const [method, setMethod] = useState<WhackStakeMethod>('arrows')
  const [ordering, setOrdering] = useState(false)

  const stake = whack?.stake ?? null
  if (!whack || !stake) return null // a backend that does not read the stake

  const connected = whack.state === 'connected'
  const tapping = isWhackTapping(whack)
  const summary = stakeSummary(stake, connected, tapping)
  const stakes = stake.stakes.length > 0 ? stake.stakes : WHACK_STAKES
  const target = picked !== null && stakes.includes(picked) ? picked : stakeToTry(stake)
  const methods = stake.panel ? STAKE_METHODS : STAKE_METHODS.filter(entry => entry !== 'panel')
  const how = methods.includes(method) ? method : 'arrows'
  const blocked = stakeChangeBlocked(stake, { connected, tapping, flowName: whack.flow?.name ?? null })
  const reading = connected && stake.ready && stake.fits === true
  const shown = stakeFact(stake)
  const latest = stake.log.length > 0 ? stake.log[0] : null
  // A failure the line above has just told in full is not told again under it
  const told = latest !== null && latest.status === 'failed' && latest.error !== null && summary.text.includes(latest.error)

  async function change() {
    setOrdering(true)
    try {
      onStatus(await setWhackStake(target, how))
      setPicked(null) // the next one suggested is the way back
    } catch (error) {
      onBanner({ kind: 'error', text: errorMessage(error) })
    } finally {
      setOrdering(false)
    }
  }

  return (
    <div className="wk-stake" role="group" aria-label="游戏里的倍率">
      <div className="wk-stake-top">
        <dl className="wk-stake-facts">
          <Fact label="倍率" value={reading ? shown.value : '—'} unsure={reading && shown.unsure}
            title={reading ? shown.title : '游戏里现在的倍率'} />
          <Fact label="余额" value={!reading ? '—' : stake.balance !== null ? stakeText(stake.balance) : '读不出'}
            unsure={reading && stake.balance === null} title="画面左下角的余额；被飘过的金币数字挡住时读不出" />
          <Fact label="桌上" value={reading ? tableText(stake) : '—'} unsure={reading && stake.others === null}
            title="看左右两侧的玩家位上有没有人（头像下面是他用的倍率）；有别人在时自动倍率只用平时的倍率" />
        </dl>
        {connected && (
          <span className="wk-stake-try">
            <label htmlFor="wk-stake-target">手动调到</label>
            <select id="wk-stake-target" value={target} disabled={blocked !== undefined || ordering}
              onChange={event => setPicked(Number(event.target.value))}>
              {stakes.map(entry => <option key={entry} value={entry}>{stakeText(entry)}</option>)}
            </select>
            {methods.length > 1 && (
              <select aria-label="怎么切换" value={how} disabled={blocked !== undefined || ordering}
                onChange={event => setMethod(event.target.value as WhackStakeMethod)}>
                {methods.map(entry => <option key={entry} value={entry}>{STAKE_METHOD_LABELS[entry]}</option>)}
              </select>
            )}
            <button type="button" className="mg-btn mg-small mg-secondary" disabled={blocked !== undefined || ordering}
              title={blocked ?? '点游戏里的倍率控件，把倍率调到选的那一档；切换不花钱，之后每一下都按新的倍率算'}
              onClick={() => void change()}>
              {ordering || stake.changing ? <LoaderCircle size={14} className="wk-spin" /> : <ArrowLeftRight size={14} />}切换
            </button>
          </span>
        )}
      </div>
      <p className={`wk-stake-line wk-stake-${summary.tone}`}>{summary.text}</p>
      {latest && !told && (
        <p className={`wk-stake-last${latest.status === 'failed' ? ' wk-stake-warn' : ''}`}>
          最近一次（{clockTime(latest.startedAt)}）：{stakeLogText(latest)}
        </p>
      )}
      {stake.log.length > 1 && <Changes log={stake.log} changes={stake.changes} />}
    </div>
  )
}
