import { useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, CircleAlert, History, LoaderCircle, RefreshCw, ServerOff } from 'lucide-react'
import { MessageBanner } from '../../components/MessageBanner'
import {
  SHUFFLE_TIMES, changeReplayPlans, fireCounts, getReplayPlans, getReplaySessions, planProblem, runReplay, runReplayAll,
  runReplayShuffle, samePlan, type ReplayAll, type ReplayPlan, type ReplayRun, type ReplaySessionRow, type ReplayShuffle,
} from '../../entities/whack-replay'
import { ApiError, errorMessage, isAbort } from '../../shared/api'
import { EmptyState } from '../../shared/ui'
import { Choice, EventDialog } from '../whack-stats'
import { useWorkbench } from '../workbench'
import { AllSessions } from './AllSessions'
import { BossTable } from './BossTable'
import { planNow, tidyDrafts, withDraft, withoutDraft, type Drafts } from './editor'
import {
  BANNER_MS, RUN_DEBOUNCE_MS, SCOPES, SCOPE_LABELS, ZOOM_KEYS, ZOOM_LABELS, keptSession, liveNote, loadView,
  neighbourSession, planKey, saveView, sessionOption, shuffleStale, withSaved, withoutPlan,
  type ReplayScope, type ReplayView, type ZoomKey,
} from './panel'
import { PlanEditor } from './PlanEditor'
import { ResultCard } from './ResultCard'
import { ShuffleCard } from './ShuffleCard'
import { ReplayTimeline } from './Timeline'
import '../../components/management.css'
import './replay.css'

/** 这一页读到哪一步了：正在读对局；读到了；后端没有这个接口（旧后端）；读失败了。 */
type Phase = 'loading' | 'ready' | 'missing' | 'failed'

interface Banner {
  kind: 'error' | 'success'
  text: string
}

/** 手上的结果，连同它是按什么算的：对局、方案的内容（planKey）。 */
interface HeldRun {
  result: ReplayRun
  sessionId: number
  key: string
}

interface HeldAll {
  result: ReplayAll
  key: string
  /** 算它时用的方案：方案改过以后，结果上说的止盈止损还是那时的。 */
  plan: ReplayPlan
}

interface HeldShuffle {
  result: ReplayShuffle
  key: string
}

/**
 * 手上的方案：没保存的修改，和正在用的是哪一个（null：不套规则；undefined：打开网页以后还没定，用浏览器里记着的）。
 * 放在组件外面：去别的页再回来，改到一半的还在；重新打开网页才没有。
 */
const hand: { drafts: Drafts; planId: string | null | undefined } = { drafts: new Map(), planId: undefined }

/**
 * 「来财复盘」：回看保存的一场对局，再试试换一种倍率打法它会怎样。
 *
 * 工具条选对局；左边是这一场的时间线（盈亏、每只大怪、用过的倍率）和每一只大怪的表，或者「全部场次」；右边是
 * 倍率方案（起始档加一串「条件 → 动作」）、重放结果、打乱对照。两栏和页面露出来的一样高，各自在里面滚。
 *
 * 方案只用来重放，不会接到正在打的对局上。改了方案（哪怕还没保存）页面马上按它重放这一场；「全部场次」和
 * 「打乱对照」要几秒，只在点了按钮时算，方案改过以后旧结果标成改之前的。没保存的修改换到别的方案、去别的页都留着。
 */
export function WhackReplayPanel({ onLive }: {
  /** 去「来财」页（还没有保存的对局时）。 */
  onLive?: () => void
}) {
  const { whack } = useWorkbench()
  const [banner, setBanner] = useState<Banner | null>(null)

  /** 记在浏览器里的：上次用的方案、时间线放大了几倍。 */
  const [view, setView] = useState<ReplayView>(loadView)
  useEffect(() => saveView(view), [view])

  const [phase, setPhase] = useState<Phase>('loading')
  const [sessions, setSessions] = useState<readonly ReplaySessionRow[]>([])
  /** 正在打的那一场。 */
  const [running, setRunning] = useState<number | null>(null)
  const [listLoading, setListLoading] = useState(true)
  const [sessionId, setSessionId] = useState<number | null>(null)
  const [scope, setScope] = useState<ReplayScope>('one')
  /** 点一次「刷新」加一：重读对局列表，重放这一场。 */
  const [tick, setTick] = useState(0)

  const [plans, setPlans] = useState<readonly ReplayPlan[]>([])
  const [examples, setExamples] = useState<readonly ReplayPlan[]>([])
  /** 方案读过了（读到了，或者没读出来）：第一次重放等它，不然刚打开会重放两遍。 */
  const [plansRead, setPlansRead] = useState(false)
  /** 已保存的方案没读出来：下拉里没有它们，编辑器里说一声、给一个再读一次的按钮。 */
  const [plansFailed, setPlansFailed] = useState(false)
  const [plansTry, setPlansTry] = useState(0)
  /** 手上的方案（见 hand）：页面照这两样画，改的时候 hand 跟着一起改。 */
  const [drafts, setDrafts] = useState<Drafts>(hand.drafts)
  /** 正在用哪一个；方案还没读出来、或者它已经被删了，就当不套规则（见 draft）。 */
  const [planId, setPlanId] = useState<string | null>(() => {
    if (hand.planId === undefined) hand.planId = view.planId
    return hand.planId
  })
  const [saving, setSaving] = useState(false)

  const [run, setRun] = useState<HeldRun | null>(null)
  const [runLoading, setRunLoading] = useState(false)
  /** 最近一次重放没成：这一场还没有结果时，左栏写一句、给一个再试的按钮。 */
  const [runFailed, setRunFailed] = useState(false)
  /** 选中的大怪。 */
  const [selected, setSelected] = useState<number | null>(null)
  /** 正在看「每一下」的那只。 */
  const [openEvent, setOpenEvent] = useState<number | null>(null)

  const [all, setAll] = useState<HeldAll | null>(null)
  const [allLoading, setAllLoading] = useState(false)
  const [shuffle, setShuffle] = useState<HeldShuffle | null>(null)
  const [shuffleLoading, setShuffleLoading] = useState(false)

  // 只是说一声「成了」的提示过一会儿自己消失；出错的留着，等人关
  useEffect(() => {
    if (banner?.kind !== 'success') return
    const timer = window.setTimeout(() => setBanner(null), BANNER_MS)
    return () => window.clearTimeout(timer)
  }, [banner])

  const fail = useCallback((error: unknown) => setBanner({ kind: 'error', text: errorMessage(error) }), [])

  // --- 读对局、读方案 ---

  useEffect(() => {
    const controller = new AbortController()
    setListLoading(true)
    getReplaySessions(controller.signal)
      .then(list => {
        setSessions(list.sessions)
        setRunning(list.running)
        setSessionId(current => keptSession(list.sessions, current))
        setPhase('ready')
        setListLoading(false)
      })
      .catch(error => {
        if (isAbort(error)) return
        setListLoading(false)
        // 旧后端没有这个接口：不是出错，是还没重启
        if (error instanceof ApiError && error.status === 404) {
          setPhase('missing')
          return
        }
        setPhase(current => (current === 'ready' ? current : 'failed'))
        fail(error)
      })
    return () => controller.abort()
  }, [tick, fail])

  const editDrafts = useCallback((change: (drafts: Drafts) => Drafts) => {
    hand.drafts = change(hand.drafts)
    setDrafts(hand.drafts)
  }, [])
  const choosePlan = useCallback((next: string | null) => {
    hand.planId = next
    setPlanId(next)
  }, [])

  /** 存成了几次方案：读方案的回答在存好以后才到的，说的是存之前的，不要它。 */
  const stored = useRef(0)
  useEffect(() => {
    const controller = new AbortController()
    const before = stored.current
    getReplayPlans(controller.signal)
      .then(book => {
        if (stored.current === before) {
          setPlans(book.plans)
          setExamples(book.examples)
        }
        setPlansFailed(false)
        setPlansRead(true)
      })
      .catch(error => {
        if (isAbort(error)) return
        // 方案没读出来：实际的那一半照样能看，新建的也照样能用
        setPlansRead(true)
        setPlansFailed(true)
        if (!(error instanceof ApiError && error.status === 404)) fail(error)
      })
    return () => controller.abort()
  }, [plansTry, fail])

  // --- 重放这一场 ---

  /** 正在用的方案，可能还没保存；null：不套规则。 */
  const draft = planNow(plans, drafts, planId)
  const problem = draft ? planProblem(draft) : null
  const key = planKey(draft)
  /** 按哪个方案重放：和 key 一样；方案不合格时不按它放，是 null。 */
  const runKey = problem === null ? key : null
  /** 重放要用的方案：依赖里放的是 runKey（改名不重放），用的时候从这里拿最新的那一份。 */
  const latestDraft = useRef(draft)
  latestDraft.current = draft
  /** 手上的结果是哪一场的；还没有结果为 null。 */
  const heldSession = useRef<number | null>(null)
  heldSession.current = run?.sessionId ?? null
  /** 上一次发出去的重放是哪一场、第几次刷新：都没变，就是只改了方案，等手停下来再算。 */
  const asked = useRef<{ sessionId: number; tick: number } | null>(null)

  useEffect(() => {
    if (phase !== 'ready' || !plansRead || sessionId === null) return
    const was = asked.current
    const again = was !== null && was.sessionId === sessionId && was.tick === tick
    // 方案不合格：不按它重放，结果卡上写着那句话。这一场已经有结果就留着它（改之前的）；换了一场、点了刷新，先读
    // 这一场实际的那一半，图和表不停在别的场次上
    if (runKey === null && again && heldSession.current === sessionId) {
      setRunLoading(false)
      return
    }
    const controller = new AbortController()
    setRunLoading(true)
    setRunFailed(false)
    const timer = window.setTimeout(() => {
      asked.current = { sessionId, tick }
      runReplay(sessionId, runKey === null ? null : latestDraft.current, controller.signal)
        .then(result => {
          setRun({ result, sessionId, key: runKey ?? planKey(null) })
          setRunLoading(false)
          // 选中的那只不在这次的结果里（换了一场）：不再选着
          setSelected(current => (current !== null && result.bosses.some(boss => boss.id === current) ? current : null))
        })
        .catch(error => {
          if (isAbort(error)) return
          setRunLoading(false)
          setRunFailed(true)
          // 手上那一份是别的场次的：不留着冒充这一场
          setRun(current => (current !== null && current.sessionId !== sessionId ? null : current))
          fail(error)
        })
    }, again ? RUN_DEBOUNCE_MS : 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [phase, plansRead, sessionId, runKey, tick, fail])

  // --- 要几秒的两样：只在点了按钮时算 ---

  const allCall = useRef<AbortController | null>(null)
  const shuffleCall = useRef<AbortController | null>(null)
  useEffect(() => () => {
    allCall.current?.abort()
    shuffleCall.current?.abort()
  }, [])

  function runAll() {
    if (draft === null || problem !== null) return
    const ran = draft
    allCall.current?.abort()
    const controller = new AbortController()
    allCall.current = controller
    setAllLoading(true)
    runReplayAll(ran, controller.signal)
      .then(result => {
        setAll({ result, key, plan: ran })
        setAllLoading(false)
      })
      .catch(error => {
        if (isAbort(error)) return
        setAllLoading(false)
        fail(error)
      })
  }

  function runShuffle(seed: number) {
    if (draft === null || problem !== null) return
    if (scope === 'one' && sessionId === null) return
    shuffleCall.current?.abort()
    const controller = new AbortController()
    shuffleCall.current = controller
    setShuffleLoading(true)
    runReplayShuffle({ plan: draft, sessionId: scope === 'one' ? sessionId : null, times: SHUFFLE_TIMES, seed }, controller.signal)
      .then(result => {
        setShuffle({ result, key })
        setShuffleLoading(false)
      })
      .catch(error => {
        if (isAbort(error)) return
        setShuffleLoading(false)
        fail(error)
      })
  }

  // --- 对局 ---

  const chooseSession = useCallback((id: number) => {
    setSessionId(id)
    setSelected(null)
    setOpenEvent(null)
    // 选了一场就是要看这一场
    setScope('one')
  }, [])

  /** 重读对局列表、重放这一场；上次没读出来的方案也再读一次。再试一次了，上一次的报错先收掉。 */
  function refresh() {
    setTick(value => value + 1)
    if (plansFailed) reloadPlans()
    else setBanner(null)
  }

  function reloadPlans() {
    setBanner(null)
    setPlansTry(value => value + 1)
  }

  /** 旧后端、读失败以后再试：对局和方案都重读。 */
  function retry() {
    setPhase('loading')
    setPlansRead(false)
    reloadPlans()
    setTick(value => value + 1)
  }

  // --- 方案 ---

  const saved = draft ? plans.find(plan => plan.id === draft.id) ?? null : null
  /** 有没保存的修改，或者是新建的还没保存。 */
  const dirty = draft !== null && (saved === null || !samePlan(draft, saved))

  function pickPlan(next: string | null) {
    editDrafts(current => tidyDrafts(current, plans))
    choosePlan(next)
    // 新建的、还没保存的不记：重新打开网页就没有它了
    if (next === null || plans.some(plan => plan.id === next)) setView(current => ({ ...current, planId: next }))
  }

  function createPlan(plan: ReplayPlan) {
    editDrafts(current => withDraft(tidyDrafts(current, plans), plan))
    choosePlan(plan.id)
  }

  function changePlan(plan: ReplayPlan) {
    editDrafts(current => withDraft(current, plan))
  }

  /** 改后端存着的方案；done：存好以后。离开这一页也照样存完，不半路停掉。 */
  function store(change: (plans: readonly ReplayPlan[]) => ReplayPlan[], done: () => void) {
    setSaving(true)
    changeReplayPlans(change)
      .then(book => {
        stored.current += 1
        setPlans(book.plans)
        setExamples(book.examples)
        setPlansFailed(false)
        setSaving(false)
        done()
      })
      .catch(error => {
        setSaving(false)
        fail(error)
      })
  }

  function savePlan() {
    if (draft === null || problem !== null || saving) return
    const wanted = draft
    store(current => withSaved(current, wanted), () => {
      // 保存的这一会儿没再改：用存好的那一份；又改过了就留着改的，它还是「没保存」
      editDrafts(current => (samePlan(current.get(wanted.id) ?? null, wanted) ? withoutDraft(current, wanted.id) : current))
      setView(current => ({ ...current, planId: wanted.id }))
      setBanner({ kind: 'success', text: `方案「${wanted.name}」已保存` })
    })
  }

  function revertPlan() {
    if (draft === null) return
    editDrafts(current => withoutDraft(current, draft.id))
    // 新建还没保存的没有可回的：不要它了，回到「不套规则」
    if (saved === null) choosePlan(null)
  }

  function deletePlan(gone: string) {
    if (saving) return
    const name = plans.find(plan => plan.id === gone)?.name ?? gone
    store(current => withoutPlan(current, gone), () => {
      editDrafts(current => withoutDraft(current, gone))
      if (hand.planId === gone) choosePlan(null)
      setView(current => (current.planId === gone ? { ...current, planId: null } : current))
      setBanner({ kind: 'success', text: `方案「${name}」已删除` })
    })
  }

  // --- 画 ---

  // 左栏（图和三百多行的表）跟着方案的字走，但让着正在打字的右栏
  const shownPlan = useDeferredValue(draft)
  const fires = useMemo(
    () => (run !== null && run.result.rule !== null ? fireCounts(run.result.fires) : null),
    [run],
  )
  const regions = whack?.layout?.regions ?? []
  const zoomKey = String(view.zoom) as ZoomKey
  const older = neighbourSession(sessions, sessionId, -1)
  const newer = neighbourSession(sessions, sessionId, 1)
  const note = liveNote(sessionId, running, scope)
  const bannerLine = banner && (
    <MessageBanner kind={banner.kind} onClose={() => setBanner(null)}>{banner.text}</MessageBanner>
  )

  if (phase === 'loading') {
    return (
      <div className="mg-page">
        {bannerLine}
        <div className="loading-state" role="status"><LoaderCircle size={22} className="spin" /><h3>正在读取对局…</h3></div>
      </div>
    )
  }

  if (phase !== 'ready' || sessions.length === 0) {
    return (
      <div className="mg-page">
        {bannerLine}
        <section className="mg-panel">
          {phase === 'missing' ? (
            <EmptyState icon={ServerOff} title="后端还没有复盘的接口" description="重启后端以后再打开这一页。">
              <button type="button" className="mg-btn mg-secondary" onClick={retry}>再试一次</button>
            </EmptyState>
          ) : phase === 'failed' ? (
            <EmptyState icon={CircleAlert} title="对局没读出来" description="后端没回答，或者回的读不懂。确认后端开着以后再试一次。">
              <button type="button" className="mg-btn mg-secondary" onClick={retry}>再试一次</button>
            </EmptyState>
          ) : (
            <EmptyState icon={History} title="还没有保存的对局" description="在「来财」页打过一场以后，这里就能回看。">
              {onLive && <button type="button" className="mg-btn mg-primary" onClick={onLive}>去来财</button>}
            </EmptyState>
          )}
        </section>
      </div>
    )
  }

  /** 手上的结果是另一场的（刚换了一场，新的还没回来）：先淡着。 */
  const otherSession = run !== null && run.sessionId !== sessionId
  /** 改了方案以后重放没成：手上的是这一场改之前的结果。 */
  const runStale = runFailed && problem === null && run !== null && !otherSession && run.key !== key
  return (
    <div className="mg-page wr-page">
      {bannerLine}

      <div className="mg-page-toolbar ws-toolbar wr-toolbar">
        <label className="ws-select">对局
          <select aria-label="对局" value={sessionId ?? ''} onChange={event => chooseSession(Number(event.target.value))}>
            {sessions.map(row => <option key={row.id} value={row.id}>{sessionOption(row, running)}</option>)}
          </select>
        </label>
        <div className="wr-step" role="group" aria-label="换一场">
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={older === null}
            title="更早的那一场" onClick={() => older !== null && chooseSession(older)}>
            <ChevronLeft size={14} />上一场
          </button>
          <button type="button" className="mg-btn mg-small mg-secondary" disabled={newer === null}
            title="更晚的那一场" onClick={() => newer !== null && chooseSession(newer)}>
            下一场<ChevronRight size={14} />
          </button>
        </div>
        <Choice id="wr-scope" label="范围" options={SCOPES} labels={SCOPE_LABELS} value={scope} onChange={setScope} />
        <button type="button" className="mg-btn mg-small mg-secondary" disabled={listLoading} onClick={refresh}>
          {listLoading ? <LoaderCircle size={14} className="ws-spin" /> : <RefreshCw size={14} />}刷新
        </button>
        {/* 时间线图的宽是这一栏的几倍；放在这里不占图上面的一行。「全部场次」没有这张图 */}
        {scope === 'one' && (
          <Choice id="wr-zoom" label="时间线放大" options={ZOOM_KEYS} labels={ZOOM_LABELS} value={zoomKey}
            onChange={next => setView(current => ({ ...current, zoom: Number(next) }))} />
        )}
        {note && <span className="mg-toolbar-summary">{note}</span>}
      </div>

      <div className="wr-split">
        <div className={`wr-main${scope === 'one' && otherSession ? ' ws-refreshing' : ''}`}>
          {scope === 'all' ? (
            <AllSessions plan={draft} problem={problem} all={all?.result ?? null} ran={all?.plan ?? null}
              stale={all !== null && all.key !== key}
              loading={allLoading} running={running} onRun={runAll} onPick={chooseSession} />
          ) : run === null ? (
            <section className="mg-panel wr-waiting">
              {runFailed ? (
                <EmptyState icon={CircleAlert} title="这一场没读出来" description="看一眼上面的提示，再试一次；或者换一场。">
                  <button type="button" className="mg-btn mg-secondary" onClick={refresh}>再试一次</button>
                </EmptyState>
              ) : (
                <div className="loading-state" role="status">
                  <LoaderCircle size={22} className="spin" /><h3>正在读这一场…</h3>
                </div>
              )}
            </section>
          ) : (
            <>
              <section className="mg-panel wr-chart" aria-labelledby="wr-chart-title">
                {/* 这一块不占一行写标题：是哪一场写在上面的对局下拉里，「时间线放大」在工具条上，高度留给图和下面的表 */}
                <h2 id="wr-chart-title" className="sr-only">时间线</h2>
                <div className="wr-chart-body">
                  <ReplayTimeline run={run.result} plan={shownPlan} selected={selected} zoom={view.zoom}
                    onSelect={setSelected} onOpen={setOpenEvent} />
                </div>
              </section>
              <BossTable run={run.result} plan={shownPlan} selected={selected} onSelect={setSelected}
                onOpen={setOpenEvent} />
            </>
          )}
        </div>

        <div className="wr-side">
          <PlanEditor plans={plans} examples={examples} drafts={drafts} draft={draft} dirty={dirty} unread={plansFailed}
            saving={saving} fires={fires} onReload={reloadPlans} onPick={pickPlan} onCreate={createPlan}
            onChange={changePlan} onSave={savePlan} onRevert={revertPlan} onDelete={deletePlan} />
          <ResultCard run={run?.result ?? null} plan={draft} loading={runLoading} problem={problem} stale={runStale} />
          <ShuffleCard plan={draft} problem={problem} scope={scope} shuffle={shuffle?.result ?? null}
            stale={shuffle !== null && shuffleStale(shuffle, key, sessionId)} loading={shuffleLoading}
            onRun={runShuffle} />
        </div>
      </div>

      {openEvent !== null && <EventDialog id={openEvent} regions={regions} onClose={() => setOpenEvent(null)} />}
    </div>
  )
}
