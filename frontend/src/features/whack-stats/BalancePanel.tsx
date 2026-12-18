import { useEffect, useMemo, useState } from 'react'
import { ChartLine as ChartIcon, LoaderCircle, Sheet } from 'lucide-react'
import {
  balanceGain, getWhackBalance, moneyText, stakeText, type WhackBalanceCurve, type WhackSessionRow,
} from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { formatDuration } from '../../shared/lib'
import { BalanceChart } from './BalanceChart'
import {
  curveLength, extremeIndex, gainPercent, readingClock, stakeAt, stakeLanes, type StakeLanes,
} from './balance'
import { Fact } from './Fact'
import { count, durationText, sessionNote, sharePercent } from './format'

/** 最低（最高）是什么时候到的，比本金差多少。 */
function extremeDetail(curve: WhackBalanceCurve, balance: number, start: number): string {
  const index = extremeIndex(curve.points, balance)
  const when = index === null ? '' : `开始后 ${formatDuration(curve.points[index].t)}`
  const share = balance === start ? '' : `比本金 ${gainPercent(balance, start)}`
  return [when, share].filter(Boolean).join(' · ') || '—'
}

function Facts({ curve, running }: { curve: WhackBalanceCurve; running: boolean }) {
  const { points, start, end, low, high } = curve
  const none = '—'
  const gain = balanceGain(curve)
  const first = points.length > 0 ? readingClock(curve.startedAt, points[0].t) : ''
  const last = points.length > 0 ? readingClock(curve.startedAt, points[points.length - 1].t) : ''
  return (
    <dl className="ws-figures ws-balance-figures" aria-label="这一次的余额">
      <Fact label="本金" value={start !== null ? moneyText(start) : none}
        title="开始点击后第一次读到的余额（画面左下角）"
        detail={start === null ? '没读到余额' : first ? `${first} 读到的第一笔` : '读到的第一笔'} />
      <Fact label={running ? '现在' : '结束时'} value={end !== null ? moneyText(end) : none}
        title={running ? '点击中最近读到的余额' : '这一次最后读到的余额'}
        detail={end === null ? '没读到余额' : running ? '还在点击，最近读到的' : last ? `${last} 的最后一笔` : '最后一笔'} />
      <Fact label="盈亏" value={gain !== null ? moneyText(gain, true) : none}
        title="最后一笔比本金多（少）了多少；小怪、大怪、钥匙的输赢都在里面"
        detail={gain === null || start === null || end === null ? '最后一笔 − 本金'
          : gain === 0 ? '和本金一样' : `比本金 ${gainPercent(end, start)}`} />
      <Fact label="最低" value={low !== null ? moneyText(low) : none}
        detail={low !== null && start !== null ? extremeDetail(curve, low, start) : none} />
      <Fact label="最高" value={high !== null ? moneyText(high) : none}
        detail={high !== null && start !== null ? extremeDetail(curve, high, start) : none} />
      <Fact label="时长" value={durationText(curve.durationS)}
        title="从开始点击到停止；还在点击时到最近一条记录为止"
        detail={`余额记了 ${count(curve.samples)} 笔`} />
    </dl>
  )
}

/** 曲线写成表格：每一笔都能不靠指针读到；这一次读到过倍率时带上那一笔读到时用的是哪一档。 */
function BalanceTable({ curve, start, staked }: { curve: WhackBalanceCurve; start: number; staked: boolean }) {
  return (
    <div className="mg-table-scroll ws-trend-table">
      <table className="mg-table">
        <thead>
          <tr>
            <th scope="col">时刻</th>
            <th scope="col" className="mg-number">开始后</th>
            <th scope="col" className="mg-number">余额</th>
            <th scope="col" className="mg-number">比本金</th>
            {staked && <th scope="col" className="mg-number" title="这一笔余额读到的时候，点击用的是哪一档倍率">倍率</th>}
          </tr>
        </thead>
        <tbody>
          {curve.points.map((point, index) => {
            const run = staked ? stakeAt(curve.stakes, point.t) : null
            return (
              <tr key={index}>
                <th scope="row">{readingClock(curve.startedAt, point.t) || '—'}</th>
                <td className="mg-number">{formatDuration(point.t)}</td>
                <td className="mg-number">{moneyText(point.balance)}</td>
                <td className="mg-number">
                  {moneyText(point.balance - start, true)}
                  {point.balance !== start && <small>{gainPercent(point.balance, start)}</small>}
                </td>
                {staked && <td className="mg-number">{run && run.stake !== null ? stakeText(run.stake) : '—'}</td>}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** 每一档倍率一共点了几下，写成一句：「100：8,646 下（7%）；1,000：32,889 下（25%）」。 */
function levelsText(lanes: StakeLanes): string {
  return lanes.levels.map(level => `${stakeText(level.stake)}：${count(level.taps)} 下（${sharePercent(level.share)}）`).join('；')
}

/**
 * 一次点击的余额曲线：本金、最后、盈亏、最低、最高几个数，下面是余额随时间的阶梯线（或者同样内容的表格）。
 * 跟着页面上「记录」选的那一次；选的是全部记录时画最近的一次。
 */
export function BalancePanel({ sessionId, sessions, liveId, tick, onError }: {
  /** 「记录」选的哪一次；null：全部记录。 */
  sessionId: number | null
  sessions: readonly WhackSessionRow[] | null
  /** 正在点击的那一次；没在点击时为 null。 */
  liveId: number | null
  /** 页面每重读一遍就变一次。 */
  tick: number
  onError: (message: string) => void
}) {
  const [curve, setCurve] = useState<WhackBalanceCurve | null>(null)
  const [loading, setLoading] = useState(false)
  const [table, setTable] = useState(false)

  const latest = sessions && sessions.length > 0 ? Math.max(...sessions.map(entry => entry.id)) : null
  const wanted = sessionId ?? latest

  useEffect(() => {
    if (wanted === null) return
    const controller = new AbortController()
    setLoading(true)
    getWhackBalance(wanted, controller.signal)
      .then(next => { setCurve(next); setLoading(false) })
      .catch(error => {
        if (isAbort(error)) return
        onError(errorMessage(error))
        setLoading(false)
      })
    return () => controller.abort()
  }, [wanted, tick, onError])

  // 换了一次、新的还没读回来时，旧的那条先淡着留在原地；读不回来就不留：它不是要看的那一次
  const drawn = curve !== null && wanted !== null && (curve.sessionId === wanted || loading) ? curve : null
  const row = drawn ? sessions?.find(entry => entry.id === drawn.sessionId) ?? null : null
  const running = drawn !== null && drawn.sessionId === liveId
  const empty = drawn !== null && drawn.points.length === 0
  const thinned = drawn !== null && drawn.points.length < drawn.samples
  // 点击时的倍率：这一次读到过才画、才说
  const lanes = useMemo(() => (drawn ? stakeLanes(drawn, curveLength(drawn)) : null), [drawn])
  const merged = drawn !== null && lanes !== null && drawn.stakes.length < drawn.stakeRuns
  // 点过，但一下的倍率都没读到（有倍率之前记的）
  const unstaked = drawn !== null && lanes === null && drawn.stakes.length > 0

  return (
    <section className="mg-panel ws-balance" aria-busy={loading}>
      <div className="mg-panel-heading">
        <div>
          <h2>余额曲线</h2>
          <p className="ws-subtitle">
            {drawn ? `${row ? sessionNote(row) : `第 ${drawn.sessionId} 次`}。` : ''}
            余额是画面左下角读到的金币数，小怪、大怪和钥匙的输赢都在里面。
          </p>
        </div>
        <div className="ws-balance-actions">
          {loading && <LoaderCircle size={14} className="ws-spin" aria-label="正在读取" />}
          <button type="button" className="mg-btn mg-small mg-secondary" aria-pressed={table} disabled={!drawn || empty}
            onClick={() => setTable(value => !value)}>
            {table ? <ChartIcon size={14} /> : <Sheet size={14} />}{table ? '看图' : '看表格'}
          </button>
        </div>
      </div>

      {sessionId === null && wanted !== null && (
        <p className="ws-balance-scope">
          「记录」选的是全部记录：一条曲线只画一次点击，这里画的是最近的一次（第 {wanted} 次）。要看别的，在上面的「记录」里选。
        </p>
      )}

      <div className={`ws-balance-body${loading && drawn ? ' ws-refreshing' : ''}`}>
        {!drawn ? (
          <p className="ws-muted ws-trend-empty">
            {wanted === null ? (sessions ? '还没有点击的记录。' : '正在读取…') : loading ? '正在读取…' : '没有读到这一次的余额曲线。'}
          </p>
        ) : (
          <>
            <Facts curve={drawn} running={running} />
            {empty || drawn.start === null ? (
              <p className="ws-muted ws-trend-empty">
                这一次没有读到余额：画面左下角的金币数没认出来（被挡住，或者这一次很短），画不出曲线。
              </p>
            ) : table ? <BalanceTable curve={drawn} start={drawn.start} staked={lanes !== null} />
              : <BalanceChart curve={drawn} />}
          </>
        )}
      </div>

      {drawn && !empty && (
        <p className="ws-trend-hint">
          {table ? '每一行是余额变了的一笔，保持到下一行的时刻。'
            : '线是台阶状的：每一笔余额保持到下一笔；虚线是本金。指针移到图上逐笔读数，或者点一下图再按 ←/→。'}
          {drawn.source === 'clicks' && ' 这一次是有余额曲线之前记的：用的是每一下点击前读到的余额，没点的时候没有读数。'}
          {thinned && ` 余额一共变了 ${count(drawn.samples)} 笔，这里按时间抽成 ${count(drawn.points.length)} 笔（每段留头、尾、最低、最高），最低和最高不受影响。`}
          {lanes && (table
            ? ` 「倍率」是那一笔余额读到的时候点击用的那一档。这一次各档一共点了：${levelsText(lanes)}。`
            : ' 线下面是点击时的倍率：用过的每一档一行，哪段时间用哪一档就画在那一行（一档保持到换成下一档），右边是这一档一共点了几下。')}
          {merged && ` 倍率一共换了 ${count(drawn.stakeRuns)} 段，这里按时间并成 ${count(drawn.stakes.length)} 段（每小段算作点得最多的那一档），各档点了几下不受影响。`}
          {unstaked && ' 这一次的点击没有记倍率。'}
        </p>
      )}
    </section>
  )
}
