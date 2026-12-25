import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, type KeyboardEvent } from 'react'
import { signedWhole, stakeText } from '../../entities/whack'
import {
  REPLAY_SERIES_LABELS, type ReplayBoss, type ReplayFire, type ReplayPlan, type ReplayRun,
} from '../../entities/whack-replay'
import { formatDuration } from '../../shared/lib'
import { OUTCOME_COLORS, count } from '../whack-stats'
import {
  MIXED_TITLE, bossPayout, firedTags, hasRuleSide, ledgerText, paidOfSent, resultParts, revealRow, ruleSide, stakeMoves,
  stepIndex,
} from './table'
import '../../components/management.css'
import './table.css'

/** 表格里的一只。换选中的那一只时别的行不用重画：一场最多有三百多只。 */
const BossRow = memo(function BossRow({
  boss, index, chosen, tabbable, ruled, plan, fires, movedTo, onPick, onOpen, onKey,
}: {
  boss: ReplayBoss
  /** 按开打的先后是第几只，从 0 起。 */
  index: number
  chosen: boolean
  /** Tab 键进表格时落在这一行。 */
  tabbable: boolean
  /** 这次重放有规则那一半：多出「规则下」「触发」两列。 */
  ruled: boolean
  plan: ReplayPlan | null
  fires: readonly ReplayFire[]
  /** 这只判定以后档位变成了哪一档；没变为 null。 */
  movedTo: number | null
  onPick: (id: number) => void
  onOpen: (id: number) => void
  onKey: (event: KeyboardEvent<HTMLTableRowElement>, index: number) => void
}) {
  const result = resultParts(boss)
  const payout = bossPayout(boss)
  const actual = ledgerText(boss.actual)
  const side = ruled ? ruleSide(boss) : null
  const tags = ruled ? firedTags(boss.fired, plan, fires) : []
  return (
    <tr className="wr-row" aria-selected={chosen} tabIndex={tabbable ? 0 : -1} onClick={() => onPick(boss.id)}
      onKeyDown={event => onKey(event, index)}>
      <td className="mg-number">{index + 1}</td>
      <td className="mg-number">{formatDuration(boss.tFirst)}</td>
      <td>{boss.className}</td>
      <td>
        <span className="ws-result">
          <i className="ws-swatch" style={{ background: OUTCOME_COLORS[boss.result] }} />
          {result.label}
        </span>
        {result.note && <small className="wr-result-note">{result.note}</small>}
      </td>
      <td className="mg-number">{paidOfSent(boss)}</td>
      <td className="mg-number" title={payout.title || undefined}>{payout.text}</td>
      <td className="mg-number">{signedWhole(boss.net)}</td>
      <td className="mg-number" title={boss.actual.mixed ? MIXED_TITLE : undefined}>
        {actual.stake}<small>{actual.gain}</small>
      </td>
      {side && (side.kind === 'own' ? (
        <td className="mg-number" title={side.mixed ? MIXED_TITLE : undefined}>
          {side.ledger.stake}<small>{side.ledger.gain}</small>
        </td>
      ) : (
        <td className="mg-number wr-dim" title={side.title}>{side.text}</td>
      ))}
      {ruled && (
        <td>
          {tags.length > 0 && (
            <span className="wr-tags">
              {tags.map((tag, at) => (
                <span key={`${tag.ruleId}:${at}`} className="wr-tag" title={tag.title}>{tag.label}</span>
              ))}
            </span>
          )}
          {movedTo !== null && <small title="这只判定以后规则要用的档">{`→ ${stakeText(movedTo)}`}</small>}
        </td>
      )}
      <td className="wr-open">
        {/* 键盘走行上的回车；这个按钮不占 Tab 键的一站，不然一场三百多只要按三百多下才出得了表格 */}
        <button type="button" className="mg-text-button" tabIndex={-1}
          aria-label={`第 ${index + 1} 只${boss.className}的每一下`}
          onClick={event => {
            event.stopPropagation()
            onOpen(boss.id)
          }}>
          每一下
        </button>
      </td>
    </tr>
  )
})

/**
 * 这一场的每一只大怪，按开打的先后：什么时候开打、结果、实扣和发出的下数、倍数、这只的盈亏（次），实际用的档和
 * 金币盈亏；重放带着方案时再多两列：规则下用的档和金币盈亏，判定时触发了哪几条规则、档位变成了多少。时间线图上
 * 读得到的数这里都有。
 *
 * 点一行选中它（再点一下取消），图上那只跟着标出来；在图上选了一只，表格把那一行滚进来。键盘：↑ ↓、Home、End
 * 换一只，回车看它的每一下，空格选中或取消，Esc 取消选中。整张表只占 Tab 键的一站。
 */
export function BossTable({ run, plan, selected, onSelect, onOpen }: {
  run: ReplayRun
  /** 现在选着的方案：规则的序号和句子从它来。有没有「规则下」那两列看的是 `run`，不是它。 */
  plan: ReplayPlan | null
  /** 选中的大怪 id。 */
  selected: number | null
  onSelect: (id: number | null) => void
  /** 看这只的每一下。 */
  onOpen: (id: number) => void
}) {
  const { bosses, fires } = run
  const scrollRef = useRef<HTMLDivElement>(null)
  const ruled = hasRuleSide(run)
  const base = plan?.base ?? null
  const moves = useMemo(() => stakeMoves(bosses, base), [bosses, base])
  const chosenAt = bosses.findIndex(boss => boss.id === selected)

  // 行上的回调不跟着每次重画换新的（不然每一行都得重画）：要用的东西从这里拿最新的
  const latest = useRef({ bosses, selected, onSelect, onOpen })
  useLayoutEffect(() => {
    latest.current = { bosses, selected, onSelect, onOpen }
  })

  const pick = useCallback((id: number) => {
    const now = latest.current
    now.onSelect(now.selected === id ? null : id)
  }, [])

  const open = useCallback((id: number) => {
    const now = latest.current
    // 看完回来还找得到是哪一只
    if (now.selected !== id) now.onSelect(id)
    now.onOpen(id)
  }, [])

  const onKey = useCallback((event: KeyboardEvent<HTMLTableRowElement>, index: number) => {
    // 行里的按钮自己管自己的键
    if (event.target !== event.currentTarget) return
    const now = latest.current
    const boss = now.bosses[index]
    if (event.key === 'Enter') {
      event.preventDefault()
      if (now.selected !== boss.id) now.onSelect(boss.id)
      now.onOpen(boss.id)
      return
    }
    if (event.key === ' ') {
      event.preventDefault()
      now.onSelect(now.selected === boss.id ? null : boss.id)
      return
    }
    if (event.key === 'Escape') {
      if (now.selected === null) return
      event.preventDefault()
      now.onSelect(null)
      return
    }
    const next = stepIndex(event.key, index, now.bosses.length, 'rows')
    if (next === null) return
    event.preventDefault()
    const row = event.currentTarget.parentElement?.children[next]
    // 滚动交给下面选中变了以后的那一步：这里只挪焦点
    if (row instanceof HTMLElement) row.focus({ preventScroll: true })
    if (now.bosses[next].id !== now.selected) now.onSelect(now.bosses[next].id)
  }, [])

  // 选中的那只换了（在这里点的，或者在图上选的）：把它那一行滚进看得见的地方
  useEffect(() => {
    const scroller = scrollRef.current
    const row = scroller?.querySelector<HTMLElement>('tr[aria-selected="true"]')
    if (scroller && row) revealRow(scroller, row)
  }, [selected, bosses])

  return (
    <section className="mg-panel wr-boss" aria-labelledby="wr-boss-title">
      {/* 标题和那一句排在一行：这块面板的高度要留给表格 */}
      <div className="mg-panel-heading wr-boss-heading">
        <h2 id="wr-boss-title">每一只大怪</h2>
        {bosses.length > 0 && <p className="ws-subtitle">{count(bosses.length)} 只，按开打的先后</p>}
      </div>
      {bosses.length === 0 ? (
        <p className="ws-panel-body ws-muted">这一场没有点过大怪</p>
      ) : (
        <div ref={scrollRef} className="wr-table-scroll">
          <table className="mg-table">
            <caption className="sr-only">
              每一只大怪，按开打的先后。点一行选中它，上下方向键换一只，回车看这只的每一下。
            </caption>
            <thead>
              <tr>
                <th scope="col" className="mg-number">#</th>
                <th scope="col" className="mg-number" title="第一下点击在这一场开始后多久">开始后</th>
                <th scope="col">类型</th>
                <th scope="col">结果</th>
                <th scope="col" className="mg-number" title="扣了钱的下数 / 发出的下数">实扣 / 发出</th>
                <th scope="col" className="mg-number" title="我们打掉的这一只赢了倍率的几倍：奖励 ÷ 打掉那一下的档">倍数</th>
                <th scope="col" className="mg-number"
                  title="这只的盈亏，按次算：我们打掉的是倍数 − 实扣下数，别的是 −实扣下数">
                  这只（次）
                </th>
                <th scope="col" className="mg-number" title="实际用的档（这只的点击里用得最多的），下面是这只的金币盈亏：拿回的 − 扣的">
                  {REPLAY_SERIES_LABELS.actual}
                </th>
                {ruled && (
                  <th scope="col" className="mg-number" title="规则下用的档，下面是这只的金币盈亏；不归规则管的点击照实际的档">
                    {REPLAY_SERIES_LABELS.rule}
                  </th>
                )}
                {ruled && <th scope="col" title="这只判定时触发的规则，写的是它在方案里是第几条；档位变了写在下面">触发</th>}
                <th scope="col"><span className="sr-only">操作</span></th>
              </tr>
            </thead>
            <tbody>
              {bosses.map((boss, index) => (
                <BossRow key={boss.id} boss={boss} index={index} chosen={index === chosenAt}
                  tabbable={index === Math.max(chosenAt, 0)} ruled={ruled} plan={plan} fires={fires}
                  movedTo={moves.get(boss.id) ?? null} onPick={pick} onOpen={open} onKey={onKey} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
