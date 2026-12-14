import { useState, type CSSProperties } from 'react'
import { ChartColumn, ChartLine, Gift } from 'lucide-react'
import {
  DRAGON_SLOT, HOLE_STATE_LABELS, RESULT_LABELS, bonusNote, bonusSource, evidenceNote, forecastTitle, forecastText, payoutCell,
  payoutSource, payoutText, reasonLabel, slotLabel, tapsText,
  type WhackBonus, type WhackForecast,
  type WhackHoleState, type WhackRecent, type WhackRegion, type WhackSlot, type WhackStatus,
} from '../../entities/whack'
import { around, boardGeometry, type BoardGeometry } from './board'
import {
  ALL_RECENT, BONUS_KIND, RECENT_KIND_LABELS, RECENT_SHOWN, classFilter, emptyNote, filterRows, kindFilter,
  loadRecentFilter, missingClass, recentGroups, recentRows, saveRecentFilter, type RecentFilter,
} from './recent'

/** The colours the preview draws the holes and boss places in. */
export const STATE_COLORS: Record<WhackHoleState, string> = {
  empty: '#aaaaaa',
  confirmed: '#ffd700',
  hitting: '#ff5a00',
  beaten: '#aa3cc8',
  ended: '#00aaff',
  cooldown: '#6e6e6e',
}

/** What the next one of each type will take, by the type's name; a type with too few records has none. */
export type Forecasts = ReadonlyMap<string, WhackForecast>

/** Something stands in the slot, or is being decided. */
const OCCUPIED: ReadonlySet<WhackHoleState> = new Set<WhackHoleState>(['confirmed', 'hitting', 'beaten', 'ended'])
/** A cell's height, and from one row to the next, in pixels. */
const CELL_PX = 58
const ROW_PX = 68
/** The board's SVG is this wide in its own units; it stretches across the board. */
const SVG_WIDTH = 1000

export function clockTime(at: string): string {
  const date = new Date(at)
  return Number.isNaN(date.getTime()) ? at : date.toLocaleTimeString('zh-CN', { hour12: false })
}

/** The state's dot and name; a knocked-down boss also says what it waits for. */
function StateTag({ state }: { state: WhackHoleState }) {
  return (
    <span className="wk-state">
      <span className="wk-slot-dot" style={{ background: STATE_COLORS[state] }} aria-hidden="true" />
      <span className="wk-state-label">{HOLE_STATE_LABELS[state]}{state === 'beaten' ? ' · 等奖励' : ''}</span>
    </span>
  )
}

function forecastOf(slot: WhackSlot, forecasts: Forecasts): WhackForecast | undefined {
  return slot.className ? forecasts.get(slot.className) : undefined
}

/** Who stands there, how often it has been tapped and about how many taps its type takes: 「狼人 · 5／约 7 下」. */
function present(slot: WhackSlot, forecasts: Forecasts): string {
  const name = slot.className ?? '未知'
  const forecast = forecastOf(slot, forecasts)
  if (!forecast) return slot.clicks > 0 ? `${name} · 已点 ${slot.clicks}` : name
  return slot.clicks > 0 ? `${name} · ${slot.clicks}／约 ${tapsText(forecast.expected)} 下` : `${name} · ${forecastText(forecast)}`
}

/** The same in a whole sentence, for the tooltip. */
function presentTitle(slot: WhackSlot, forecasts: Forecasts): string {
  const name = slot.className ?? '未知'
  const forecast = forecastOf(slot, forecasts)
  const tapped = `${name}：已点 ${slot.clicks} 下`
  return forecast ? `${tapped}。${forecastTitle(name, forecast)}` : tapped
}

/** Under the state: who stands there now, else how the last one ended. */
function SlotDetail({ slot, forecasts }: { slot: WhackSlot | undefined; forecasts: Forecasts }) {
  if (slot && OCCUPIED.has(slot.state)) return <p title={presentTitle(slot, forecasts)}>{present(slot, forecasts)}</p>
  if (!slot?.lastResult) return <p className="wk-muted">—</p>
  const name = slot.lastClassName ?? '未知'
  const clicks = slot.lastClicks !== null ? ` · ${slot.lastClicks} 下` : ''
  return (
    <p className="wk-muted" title={`上一只：${name} ${RESULT_LABELS[slot.lastResult]}${clicks}`}>
      上一只 {name} <span className={`wk-result-${slot.lastResult}`}>{RESULT_LABELS[slot.lastResult]}</span>{clicks}
    </p>
  )
}

function Cell({ hole, slot, forecasts, coveredBy, regions, style }: {
  hole: number
  slot: WhackSlot | undefined
  forecasts: Forecasts
  /** The boss standing over this hole: then only the hole's number shows. */
  coveredBy?: WhackSlot
  regions: readonly WhackRegion[]
  style?: CSSProperties
}) {
  const state = slot?.state ?? 'empty'
  return (
    <li className={`wk-cell ${coveredBy ? 'wk-cell-covered' : `wk-tone-${state}`}`} style={style}
      title={coveredBy ? `${hole + 1} 号洞在${slotLabel(coveredBy.slot, regions)}下面` : undefined}>
      <div className="wk-cell-head">
        <strong>{hole + 1}</strong>
        {!coveredBy && <StateTag state={state} />}
      </div>
      {!coveredBy && <SlotDetail slot={slot} forecasts={forecasts} />}
    </li>
  )
}

/** The holes as in the game (3-4-3 for the default ones); a boss standing in its place is drawn over its three holes. */
function Board({ geometry, slots, regions, forecasts }: {
  geometry: BoardGeometry
  slots: readonly WhackSlot[]
  regions: readonly WhackRegion[]
  forecasts: Forecasts
}) {
  const count = geometry.cells.length
  const bySlot = new Map(slots.map(slot => [slot.slot, slot]))
  const bosses = slots.filter(slot => slot.slot < 0 && OCCUPIED.has(slot.state) && slot.holes.some(hole => hole < count))
  const coveredBy = new Map<number, WhackSlot>()
  for (const boss of bosses) for (const hole of boss.holes) coveredBy.set(hole, boss)
  const height = (geometry.rows - 1) * ROW_PX + CELL_PX
  const holesOf = (boss: WhackSlot) => boss.holes.filter(hole => hole < count).map(hole => geometry.cells[hole])

  return (
    <div className="wk-board" style={{ height }}>
      <svg className="wk-board-hull" viewBox={`0 0 ${SVG_WIDTH} ${height}`} preserveAspectRatio="none" aria-hidden="true">
        {bosses.map(boss => {
          const corners = around(holesOf(boss).map(cell => ({ x: cell.x * SVG_WIDTH, y: cell.row * ROW_PX + CELL_PX / 2 })))
          const color = STATE_COLORS[boss.state]
          return (
            <g key={boss.slot} opacity={0.24}>
              <polygon points={corners.map(corner => `${corner.x},${corner.y}`).join(' ')} fill={color} stroke={color}
                strokeWidth={CELL_PX} strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
            </g>
          )
        })}
      </svg>
      <ol className="wk-board-holes" aria-label="各洞">
        {geometry.cells.map((cell, hole) => (
          <Cell key={hole} hole={hole} slot={bySlot.get(hole)} forecasts={forecasts} coveredBy={coveredBy.get(hole)}
            regions={regions}
            style={{ left: `${cell.x * 100}%`, top: cell.row * ROW_PX, width: `${geometry.width * 100}%` }} />
        ))}
      </ol>
      {bosses.map(boss => {
        const cells = holesOf(boss)
        const x = cells.reduce((sum, cell) => sum + cell.x, 0) / cells.length
        const row = cells.reduce((sum, cell) => sum + cell.row, 0) / cells.length
        return (
          <div key={boss.slot} className={`wk-boss-tag wk-tone-${boss.state}`}
            title={`${slotLabel(boss.slot, regions)}，${presentTitle(boss, forecasts)}`}
            style={{
              left: `${x * 100}%`, top: row * ROW_PX + CELL_PX / 2, maxWidth: `${geometry.width * 150}%`,
              borderColor: STATE_COLORS[boss.state],
            }}>
            <strong>{present(boss, forecasts)}</strong>
            <StateTag state={boss.state} />
          </div>
        )
      })}
    </div>
  )
}

/** The whole board small, the holes of one place picked out. */
function PlaceMap({ geometry, holes, color }: { geometry: BoardGeometry; holes: readonly number[]; color: string }) {
  const rows = Math.max(geometry.rows - 1, 1)
  return (
    <svg className="wk-place-map" width={48} height={30} viewBox="0 0 48 30" aria-hidden="true">
      {geometry.cells.map((cell, hole) => {
        const mine = holes.includes(hole)
        return <circle key={hole} cx={5 + cell.x * 38} cy={5 + (cell.row / rows) * 20} r={mine ? 3.8 : 2.6}
          fill={mine ? color : '#d5dbe5'} />
      })}
    </svg>
  )
}

/** One card per place a boss can stand, in the order of the places (left, middle, right for the default holes). */
function BossPlaces({ places, geometry, regions, forecasts }: {
  places: readonly WhackSlot[]
  geometry: BoardGeometry | null
  regions: readonly WhackRegion[]
  forecasts: Forecasts
}) {
  return (
    <ol className="wk-places">
      {places.map(place => {
        const occupied = OCCUPIED.has(place.state)
        const blocker = occupied ? undefined : places.find(other => other.slot !== place.slot
          && OCCUPIED.has(other.state) && other.holes.some(hole => place.holes.includes(hole)))
        return (
          <li key={place.slot} className={`wk-place wk-tone-${place.state}`}>
            {geometry && place.holes.length > 0 && (
              <PlaceMap geometry={geometry} holes={place.holes} color={occupied ? STATE_COLORS[place.state] : '#2c56a0'} />
            )}
            <div className="wk-place-body">
              <div className="wk-cell-head">
                <strong>{slotLabel(place.slot, regions)}</strong>
                <StateTag state={place.state} />
              </div>
              {blocker
                ? <p className="wk-muted">{slotLabel(blocker.slot, regions)} 占着共用的洞</p>
                : <SlotDetail slot={place} forecasts={forecasts} />}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

function resultNote(entry: WhackRecent): string {
  if (entry.result === 'uncertain') return reasonLabel(entry.reason)
  return evidenceNote(entry.result, entry.effectClass)
}

/** 「倍数」一格只写数字，大怪的醒目一些；鼠标停在上面说它从哪来。大怪的要等结算页读完才有。 */
function PayoutCell({ entry }: { entry: WhackRecent }) {
  const shown = entry.payout !== null
  const tone = shown ? (entry.slot < 0 ? ' wk-payout-boss' : '') : ' wk-payout-none'
  return (
    <td className={`mg-number wk-payout${tone}`} title={payoutSource(entry) || undefined}>{payoutCell(entry)}</td>
  )
}

function MoleRow({ entry, regions }: { entry: WhackRecent; regions: readonly WhackRegion[] }) {
  return (
    <tr>
      <td className="wk-nowrap">{clockTime(entry.at)}</td>
      <td className="wk-nowrap">{slotLabel(entry.slot, regions)}</td>
      <td>{entry.className ?? '未知'}</td>
      <td className={`wk-nowrap wk-result-${entry.result}`}>{RESULT_LABELS[entry.result]}</td>
      <td className="mg-number">{entry.clicks}</td>
      <PayoutCell entry={entry} />
      <td className="wk-muted wk-nowrap">{resultNote(entry)}</td>
    </tr>
  )
}

/** 一次随机奖励（钥匙）：不在哪个洞，也没点它；倍数是宝库开出的 ÷ 那时的倍率，宝库的结算牌子读完才有。 */
function BonusRow({ entry }: { entry: WhackBonus }) {
  const payout = entry.payout
  return (
    <tr>
      <td className="wk-nowrap">{clockTime(entry.at)}</td>
      <td className="wk-nowrap wk-dim">—</td>
      <td>{entry.className}</td>
      <td className="wk-nowrap wk-result-bonus">宝库开奖</td>
      <td className="mg-number" />
      <td className={`mg-number wk-payout ${payout !== null ? 'wk-payout-boss' : 'wk-payout-none'}`}
        title={bonusSource(entry)}>
        {payout !== null ? payoutText(payout) : '—'}
      </td>
      <td className="wk-muted wk-nowrap">{bonusNote(entry)}</td>
    </tr>
  )
}

const FILTER_TITLE = `不筛选时列出最新的 ${RECENT_SHOWN} 条；筛选时列出页面留着的里面符合的全部`
  + '（小怪、大怪各最近 30 只，钥匙奖励最近 30 次）。选的类型下次打开页面还在'

/** 「最近判定」：动物和随机奖励（钥匙），最新的在前；可以只看一类（全部小怪、全部大怪）或一个类型。 */
function RecentSection({ recent, bonuses, regions }: {
  recent: readonly WhackRecent[]
  bonuses: readonly WhackBonus[]
  regions: readonly WhackRegion[]
}) {
  const [filter, setFilter] = useState<RecentFilter>(loadRecentFilter)
  const rows = recentRows(recent, bonuses)
  const groups = recentGroups(recent, bonuses)
  const missing = missingClass(filter, groups)
  const shown = filterRows(rows, filter)

  function choose(value: RecentFilter) {
    setFilter(value)
    saveRecentFilter(value)
  }

  return (
    <>
      <div className="wk-recent-head">
        <h3 className="wk-subhead">最近判定</h3>
        {rows.length > 0 && (
          <label className="wk-recent-filter" title={FILTER_TITLE}>类型
            <select value={filter} onChange={event => choose(event.target.value)}>
              <option value={ALL_RECENT}>全部类型</option>
              {missing !== null && <option value={classFilter(missing)}>{missing}</option>}
              {groups.map(group => (
                <optgroup key={group.kind} label={RECENT_KIND_LABELS[group.kind]}>
                  {/* 随机奖励一般只有钥匙一种：它就是全部 */}
                  {(group.kind !== BONUS_KIND || group.classes.length > 1 || filter === kindFilter(BONUS_KIND)) && (
                    <option value={kindFilter(group.kind)}>全部{RECENT_KIND_LABELS[group.kind]}</option>
                  )}
                  {group.classes.map(name => <option key={name} value={classFilter(name)}>{name}</option>)}
                </optgroup>
              ))}
            </select>
          </label>
        )}
        {rows.length > 0 && filter !== ALL_RECENT && <span className="wk-recent-count">{shown.length} 条</span>}
      </div>
      {rows.length === 0 ? (
        <p className="wk-muted">
          {'每只判定后出现在这里：打掉、被抢、超时，或判断不了（不确定，不计入统计）。我们打掉的写着倍数：赢了倍率的几倍。'
            + '钥匙奖励也列在这里，宝库开出多少读完结算牌子后补上。'}
        </p>
      ) : shown.length === 0 ? (
        <p className="wk-muted">{emptyNote(filter)}</p>
      ) : (
        <div className="mg-table-scroll wk-recent">
          <table className="mg-table">
            <thead>
              <tr>
                <th>时间</th><th>位置</th><th>类型</th><th>结果</th><th className="mg-number">点了</th>
                <th className="mg-number"
                  title={'我们打掉的这一只赢了倍率的几倍：小怪是固定的；大怪是结算页上赢得的金币 ÷ 打倒它时的倍率，'
                    + '结算页读完才有。钥匙奖励是宝库开出的金币 ÷ 那时的倍率'}>
                  倍数
                </th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {shown.map(row => row.type === 'mole'
                ? <MoleRow key={row.key} entry={row.entry} regions={regions} />
                : <BonusRow key={row.key} entry={row.entry} />)}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}

/**
 * Each hole's state machine laid out as the game shows the holes, the boss places, and what was decided last.
 * Whoever stands in a hole shows its taps so far against what its type takes (from the records).
 */
export function SlotsSection({ whack, forecasts, onStats, onBalance }: {
  whack: WhackStatus | null
  forecasts: Forecasts
  onStats: () => void
  /** 去「打地鼠统计」页看余额曲线 */
  onBalance: () => void
}) {
  const slots = whack?.slots ?? []
  const regions = whack?.layout?.regions ?? []
  const geometry = whack?.layout ? boardGeometry(whack.layout.points) : null
  const holes = slots.filter(slot => slot.slot >= 0)
  const places = slots.filter(slot => slot.slot < 0)
  const fits = geometry !== null && holes.every(slot => slot.slot < geometry.cells.length)
  return (
    <section className="mg-panel">
      <div className="mg-panel-heading">
        <div><h2>各洞状态</h2></div>
        <div className="wk-heading-links">
          <button type="button" className="mg-text-button" onClick={onBalance}
            title="这一次（没在点击时是最近一次）的金币余额随时间怎么变">
            <ChartLine size={14} />余额曲线
          </button>
          <button type="button" className="mg-text-button" onClick={onStats}><ChartColumn size={14} />看统计</button>
        </div>
      </div>
      <div className="wk-panel-body">
        {whack?.rewardShowing && (
          <p className="wk-reward" role="status">
            <Gift size={15} aria-hidden="true" />奖励出现中：屏幕点不了，暂停点击；挡住的动物等奖励消失后再看还在不在。
          </p>
        )}
        {whack?.rewardDue && !whack.rewardShowing && (
          <p className="wk-reward" role="status">
            <Gift size={15} aria-hidden="true" />大怪被打倒，等它的奖励：暂停点击；奖励出来、或判定被抢后接着点。
          </p>
        )}
        {slots.length === 0 ? (
          <p className="wk-muted">
            {'连接设备后按游戏里的排布显示每个洞（从上到下 3-4-3 个，从左往右、从上到下编号）：空、确认出现、打击中、等判定、冷却；'
              + '大怪一只占三个洞，画在它占的洞上。'}
          </p>
        ) : fits ? (
          <Board geometry={geometry} slots={slots} regions={regions} forecasts={forecasts} />
        ) : (
          <ol className="wk-slots">
            {holes.map(slot => (
              <Cell key={slot.slot} hole={slot.slot} slot={slot} forecasts={forecasts} regions={regions} />
            ))}
          </ol>
        )}
        {slots.length > 0 && forecasts.size > 0 && (
          <p className="wk-hint">
            「5／约 7 下」：已经点了 5 下，这一类照最近被打掉的 30 只估，大约 7 下打掉；还没点的只写预计。把鼠标停在上面看常见的范围。
          </p>
        )}

        {places.length > 0 && (
          <>
            <h3 className="wk-subhead">大怪位置</h3>
            <BossPlaces places={places} geometry={fits ? geometry : null} regions={regions} forecasts={forecasts} />
            <details className="wk-more wk-rules">
              <summary>大怪怎么算打掉</summary>
              <p className="wk-hint">
                {'大怪一只占三个洞，只站在这几个位置；共用洞的两个位置不会同时有大怪。大怪倒下离场才算打倒：'
                  + '「X打掉」出现在还站着的大怪身上只是疑似，先停手一会儿，它不见了才不再点；'
                  + '之后等到「X奖励」算打掉，没等到或它的位置上出现别的动物算被抢（中间来了别的奖励页的，从奖励页结束算起）。'
                  + '判为打倒后又站稳了的撤销、接着点，这一只记为不确定。'}
              </p>
              {places.some(place => place.slot === DRAGON_SLOT) && (
                <p className="wk-hint">
                  {'龙头不站在洞上：它在「龙」的横幅之后进场，认出后先等几秒再点（「参数 → 类别」里龙头那一行），'
                    + '用「参数 → 倍率」里「龙头在场时」的倍率打。它没有「打掉」「奖励」特效：我们打掉它，'
                    + '屏幕上直接弹出「奖励结算」，凭这个算打掉，牌子上赢得的金币 ÷ 倍率是它的倍数。'}
                </p>
              )}
            </details>
          </>
        )}

        <RecentSection recent={whack?.recent ?? []} bonuses={whack?.bonuses ?? []} regions={regions} />
      </div>
    </section>
  )
}
