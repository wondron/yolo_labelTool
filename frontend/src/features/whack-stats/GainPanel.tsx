import { useCallback, useEffect, useMemo, useState } from 'react'
import { gainOf, getWhackGains, moneyText, type WhackGainRow } from '../../entities/whack'
import { errorMessage, isAbort } from '../../shared/api'
import { gainPercent } from './balance'
import { Choice } from './Choice'
import { Fact } from './Fact'
import { count, durationText, sharePercent } from './format'
import {
  GAIN_COLORS, GAIN_GROUPS, GAIN_PRESETS, GROUP_LABELS, PRESET_LABELS, bucketsOf, gainsIn, hoursParts, loadGainView,
  saveGainView, spanDays, spanOf, spanText, startedText, summarize, type GainBucket, type GainPreset, type GainSummary,
  type GainView,
} from './gain'
import { GainChart } from './GainChart'
import { ZONE_HOURS, localOffset, localOffsets, nowZoneText, toZone, zoneLabel, zoneNote, type Zone } from './zone'

/** 日子按哪个时区分：跟着这台电脑，或者西十二区到东十四区里固定的一个。 */
function ZoneSelect({ zone, now, onChange }: {
  zone: Zone
  /** 这台电脑现在是哪个时区，按这个时刻看。 */
  now: Date
  onChange: (zone: Zone) => void
}) {
  return (
    <label className="ws-select ws-gain-zone"
      title="「今天」是哪天、一次点击算在哪一天、这一页的时刻怎么写，都按这个时区">时区
      <select value={String(zone)} onChange={event => {
        const { value } = event.target
        onChange(value === 'local' ? 'local' : toZone(Number(value)))
      }}>
        <option value="local">跟着这台电脑（{nowZoneText(localOffset(now))}）</option>
        {ZONE_HOURS.map(hours => <option key={hours} value={hours}>{zoneLabel(hours)}</option>)}
      </select>
    </label>
  )
}

/** 范围里的几个数：合计、赚的、亏的、赚得最多和亏得最多的一次、点了多久。 */
function Facts({ summary, zone }: {
  summary: GainSummary
  /** 「赚得最多的一次」是什么时候开始的，按这个时区写。 */
  zone: Zone
}) {
  const none = '—'
  const { won, lost, even, best, worst } = summary
  const unread = summary.sessions - summary.read
  const share = (times: number) => (summary.read > 0 ? ` · 占 ${sharePercent(times / summary.read)}` : '')
  const one = (row: WhackGainRow | null) => (row ? `第 ${row.sessionId} 次 · ${startedText(row, zone)}` : none)
  const amount = (row: WhackGainRow | null) => {
    const gain = row ? gainOf(row) : null
    return gain === null ? none : moneyText(gain, true)
  }
  const length = hoursParts(summary.seconds)
  return (
    <dl className="ws-figures ws-balance-figures" aria-label="这个范围的盈亏">
      <Fact label="盈亏合计" value={summary.read > 0 ? moneyText(summary.total, true) : none}
        title="范围里每一次点击的盈亏（最后一笔余额 − 本金）加起来"
        detail={unread > 0 ? `${count(summary.sessions)} 次点击，${count(unread)} 次没读到余额`
          : `${count(summary.sessions)} 次点击`} />
      <Fact label="赚了的" value={won.count > 0 ? moneyText(won.sum, true) : none}
        title="最后一笔余额比本金多的那些次，一共多了多少"
        detail={won.count > 0 ? `${count(won.count)} 次${share(won.count)}` : '没有赚的'} />
      <Fact label="亏了的" value={lost.count > 0 ? moneyText(lost.sum, true) : none}
        title="最后一笔余额比本金少的那些次，一共少了多少"
        detail={[lost.count > 0 ? `${count(lost.count)} 次${share(lost.count)}` : '没有亏的',
          even > 0 ? `另有 ${count(even)} 次持平` : ''].filter(Boolean).join(' · ')} />
      <Fact label="赚得最多的一次" value={amount(best)} detail={one(best)} />
      <Fact label="亏得最多的一次" value={amount(worst)} detail={one(worst)} />
      <Fact label="点了多久" value={length.value} unit={length.unit}
        title={`一共 ${durationText(summary.seconds)}：范围里每一次点击的时长加起来，在「数据管理」里清理掉的那些段不算；`
          + '每小时多少只按读到余额的那些次算'}
        detail={summary.perHour !== null ? `平均每小时 ${moneyText(summary.perHour, true)}`
          : summary.read > 0 ? '不到一分钟，不算每小时多少' : none} />
    </dl>
  )
}

/** 盈亏那一格：和柱子同色的小方块，带正负号的数。数字本身不上色。 */
function GainCell({ gain }: { gain: number | null }) {
  if (gain === null) return <>—</>
  return (
    <span className="ws-gain-value">
      {gain !== 0 && <i className="ws-swatch" style={{ background: gain > 0 ? GAIN_COLORS.up : GAIN_COLORS.down }} />}
      {moneyText(gain, true)}
    </span>
  )
}

/** 一天一行，最新的在上。 */
function DayTable({ buckets, onDay }: {
  buckets: readonly GainBucket[]
  /** 只看这一天的每一次。 */
  onDay: (day: string) => void
}) {
  return (
    <div className="mg-table-scroll ws-trend-table ws-gain-table">
      <table className="mg-table">
        <thead>
          <tr>
            <th scope="col">日期</th>
            <th scope="col" className="mg-number">点击</th>
            <th scope="col" className="mg-number">点了多久</th>
            <th scope="col" className="mg-number">盈亏</th>
            <th scope="col" className="mg-number" title="从范围里最早的一天加到这一天">累计</th>
            <th scope="col"><span className="sr-only">操作</span></th>
          </tr>
        </thead>
        <tbody>
          {[...buckets].reverse().map(bucket => {
            const { day } = bucket
            return (
              <tr key={bucket.key}>
                <th scope="row">{bucket.when}</th>
                <td className="mg-number">
                  {count(bucket.rows.length)} 次
                  {bucket.unread > 0 && <small>{count(bucket.unread)} 次没读到余额</small>}
                </td>
                <td className="mg-number">{durationText(bucket.seconds)}</td>
                <td className="mg-number"><GainCell gain={bucket.gain} /></td>
                <td className="mg-number">{moneyText(bucket.cumulative, true)}</td>
                <td className="ws-gain-action">
                  {day !== null && (
                    <button type="button" className="mg-text-button" onClick={() => onDay(day)}>只看这一天</button>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** 一次点击一行，最新的在上。 */
function SessionTable({ buckets, picked, liveId, onOpen }: {
  buckets: readonly GainBucket[]
  /** 页面上「记录」选的那一次：标出来。 */
  picked: number | null
  liveId: number | null
  /** 去看这一次的余额曲线。 */
  onOpen: (sessionId: number) => void
}) {
  return (
    <div className="mg-table-scroll ws-trend-table ws-gain-table">
      <table className="mg-table">
        <thead>
          <tr>
            <th scope="col">点击</th>
            <th scope="col">开始</th>
            <th scope="col" className="mg-number">点了多久</th>
            <th scope="col" className="mg-number" title="开始点击后读到的第一笔余额">本金</th>
            <th scope="col" className="mg-number" title="这一次最后读到的余额；还在进行的是最近读到的">最后一笔</th>
            <th scope="col" className="mg-number">盈亏</th>
            <th scope="col" className="mg-number" title="从范围里最早的一次加到这一次">累计</th>
            <th scope="col"><span className="sr-only">操作</span></th>
          </tr>
        </thead>
        <tbody>
          {[...buckets].reverse().map(bucket => {
            const row = bucket.rows[0]
            const share = row.start !== null && row.end !== null && bucket.gain !== 0 ? gainPercent(row.end, row.start) : ''
            return (
              <tr key={bucket.key} className={row.sessionId === picked ? 'ws-gain-picked' : undefined}>
                <th scope="row">
                  第 {row.sessionId} 次{row.sessionId === liveId && <small className="ws-kind">还在进行</small>}
                </th>
                <td>{bucket.when}</td>
                <td className="mg-number">
                  {durationText(bucket.seconds)}
                  {row.purgedS >= 1 && <small>另有 {durationText(row.purgedS)}已清理</small>}
                </td>
                <td className="mg-number">{row.start !== null ? moneyText(row.start) : '—'}</td>
                <td className="mg-number">{row.end !== null ? moneyText(row.end) : '—'}</td>
                <td className="mg-number">
                  <GainCell gain={bucket.gain} />
                  {bucket.gain === null ? <small>没读到余额</small> : share && <small>比本金 {share}</small>}
                </td>
                <td className="mg-number">{moneyText(bucket.cumulative, true)}</td>
                <td className="ws-gain-action">
                  <button type="button" className="mg-text-button" onClick={() => onOpen(row.sessionId)}>看余额曲线</button>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/**
 * 盈亏：全部点击记录，或者一段时间里（今天、昨天、近 7 天、近 30 天、自选的日期）每一次点击的盈亏加起来是多少。
 * 上面是合计的几个数，中间是按天（或按次）的瀑布图，下面是同样内容的表格。范围是这个页签自己的：页面上的「记录」
 * 选了哪一次都不影响合计，只在按次的表格里把那一次标出来。
 *
 * 「时区」定的是这一页的日子怎么分：「今天」是哪天、一次点击算在哪一天、自选的日期是哪个时区的日期，时刻也按它写。
 * 默认跟着这台电脑；换成西七区、西六区这样固定的一个，范围和按天的格当场重新分。
 */
export function GainPanel({ sessionId, liveId, tick, onError, onOpenSession }: {
  /** 「记录」选的哪一次；null：全部记录。 */
  sessionId: number | null
  /** 正在点击的那一次；没在点击时为 null。 */
  liveId: number | null
  /** 页面每重读一遍就变一次。 */
  tick: number
  onError: (message: string) => void
  /** 去看这一次的余额曲线。 */
  onOpenSession: (sessionId: number) => void
}) {
  const [rows, setRows] = useState<WhackGainRow[] | null>(null)
  const [failed, setFailed] = useState(false)
  /** 「今天」是哪一天：每读一遍数据对一次表，过了零点范围跟着走。 */
  const [now, setNow] = useState(() => new Date())
  const [view, setView] = useState<GainView>(loadGainView)

  useEffect(() => {
    const controller = new AbortController()
    getWhackGains(controller.signal)
      .then(next => {
        setRows(next)
        setNow(new Date())
        setFailed(false)
      })
      .catch(error => {
        if (isAbort(error)) return
        onError(errorMessage(error))
        setFailed(true)
      })
    return () => controller.abort()
  }, [tick, onError])

  const change = useCallback((patch: Partial<GainView>) => {
    setView(current => {
      const next = { ...current, ...patch }
      saveGainView(next)
      return next
    })
  }, [])

  const { zone } = view
  const span = useMemo(() => spanOf(view, now), [view, now])
  const inRange = useMemo(() => gainsIn(rows ?? [], span), [rows, span])
  const summary = useMemo(() => summarize(inRange), [inRange])
  const buckets = useMemo(() => bucketsOf(inRange, view.group, zone), [inRange, view.group, zone])

  const pickPreset = (preset: GainPreset) => {
    // 第一次用自选：先把两个日期填成现在看着的范围，再改
    if (preset === 'custom' && !view.from && !view.to) change({ preset, ...spanDays(span, rows ?? [], now, zone) })
    else change({ preset })
  }

  const range = spanText(span, rows ?? [], now, zone)
  /** 页面最下面那一句：日期和时刻是按哪个时区写的。 */
  const zoned = zoneNote(zone, localOffset(now), localOffsets(now.getFullYear()))
  const unread = summary.sessions - summary.read
  const marked = sessionId !== null && view.group === 'session' && inRange.some(row => row.sessionId === sessionId)
  const live = liveId !== null && inRange.some(row => row.sessionId === liveId)
  return (
    <section className="mg-panel ws-gain" aria-busy={rows === null && !failed}>
      <div className="mg-panel-heading">
        <div>
          <h2>盈亏</h2>
          <p className="ws-subtitle">
            一次点击的盈亏 = 它的最后一笔余额 − 本金（开始点击后读到的第一笔），小怪、大怪和钥匙的输赢都在里面；
            两次点击之间余额的变化（充值、转出、在别处玩）不算。
          </p>
        </div>
      </div>

      <div className="ws-trend-controls">
        <Choice id="ws-gain-preset" label="范围" options={GAIN_PRESETS} labels={PRESET_LABELS} value={view.preset}
          onChange={pickPreset} />
        {view.preset === 'custom' ? (
          <div className="ws-gain-dates">
            <label className="ws-select">从
              <input type="date" value={view.from} onChange={event => change({ from: event.target.value })} />
            </label>
            <label className="ws-select">到
              <input type="date" value={view.to} onChange={event => change({ to: event.target.value })} />
            </label>
          </div>
        ) : range && <span className="ws-muted ws-gain-range">{range}</span>}
        <Choice id="ws-gain-group" label="分成" options={GAIN_GROUPS} labels={GROUP_LABELS} value={view.group}
          onChange={group => change({ group })} />
        <ZoneSelect zone={zone} now={now} onChange={next => change({ zone: next })} />
      </div>

      {sessionId !== null && (
        <p className="ws-balance-scope">
          「记录」选的是第 {sessionId} 次：这一页按上面的范围把每一次点击的盈亏加起来，不只算那一次
          {marked ? '；表格里标出来的那一行是它' : ''}。
        </p>
      )}

      <div className="ws-balance-body">
        {rows === null ? (
          <p className="ws-muted ws-trend-empty">{failed ? '没有读到盈亏。' : '正在读取…'}</p>
        ) : rows.length === 0 ? (
          <p className="ws-muted ws-trend-empty">还没有点击的记录。</p>
        ) : inRange.length === 0 ? (
          <p className="ws-muted ws-trend-empty">
            这个范围里没有点击的记录{view.preset !== 'all' ? '：换一个范围，或者选「全部」' : ''}。
          </p>
        ) : (
          <>
            <Facts summary={summary} zone={zone} />
            {summary.read === 0 ? (
              <p className="ws-muted ws-trend-empty">
                这个范围里的点击都没读到余额（画面左下角的金币数没认出来），算不出盈亏。
              </p>
            ) : (
              <div className="ws-gain-plot">
                <ul className="ws-legend" aria-label="图例">
                  <li><i className="ws-swatch" style={{ background: GAIN_COLORS.up }} />赚</li>
                  <li><i className="ws-swatch" style={{ background: GAIN_COLORS.down }} />亏</li>
                  <li className="ws-gain-legend-note">
                    每根柱子从前一{view.group === 'day' ? '天' : '次'}的累计画到这一{view.group === 'day' ? '天' : '次'}的累计
                  </li>
                </ul>
                <GainChart buckets={buckets} group={view.group} liveId={liveId} />
              </div>
            )}
            {view.group === 'day' ? (
              <DayTable buckets={buckets} onDay={day => change({ preset: 'custom', from: day, to: day, group: 'session' })} />
            ) : (
              <SessionTable buckets={buckets} picked={sessionId} liveId={liveId} onOpen={onOpenSession} />
            )}
          </>
        )}
      </div>

      {rows !== null && inRange.length > 0 && (
        <p className="ws-trend-hint">
          一次点击算在它开始的那一天，跨过零点的不拆开；{zoned}。
          {` 表格里最新的在上，「累计」从范围里最早的一${view.group === 'day' ? '天' : '次'}加起。`}
          {summary.read > 0 && ' 指针移到图上逐格读数，或者点一下图再按 ←/→。'}
          {unread > 0 && summary.read > 0 && ` 有 ${count(unread)} 次没读到余额，不计入盈亏。`}
          {live && ' 正在点击的那一次算到最近读到的余额为止。'}
        </p>
      )}
    </section>
  )
}
