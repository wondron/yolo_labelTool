import { describe, expect, it } from 'vitest'
import type { WhackConfigWire, WhackStakeWire, WhackStatusWire } from '../../shared/api'
import {
  DRAGON_SLOT, NO_AUTO_STOP, REASON_LABELS, UNCERTAIN_REASONS, balanceStopText, bonusNote, bonusSource, bossFree, bossNet,
  dayGain, dayText, moneyText, sessionGain, signedWhole, uncertainReasonsOf, lowconfSkipOf,
  clampTunable, evidenceNote, holesForFrame, isWhackActive, isWhackTapping, lifetimeText, parseLifetime, payoutCell,
  parseWait, payoutSource, payoutText, reasonLabel, resultOf, waitText,
  slotLabel, statusTitle,
  toConfigPatch, toHolesBody, toWhackConfigState, toWhackEventDetail, toWhackHolesState, toWhackSessions,
  toWhackKeptClip, toWhackStats, toWhackStatus, toWhackTrend,
} from './model'

const SESSION = {
  id: 3, started_at: '2026-12-06T10:00:00+08:00', ended_at: null, elapsed_s: 12.5,
  taps: 40, killed: 9, stolen: 2, escaped: 2, uncertain: 1,
}

const REGIONS = [{ slot: -2, holes: [0, 3, 4] }, { slot: -3, holes: [1, 4, 5] }, { slot: -4, holes: [2, 5, 6] }]

const STAKE: WhackStakeWire = {
  ready: true, auto: true, stakes: [100, 1000, 10000, 50000, 100000, 200000], panel: true, layout_width: 1280,
  layout_height: 800, fits: true, current: 1000, sure: true, seen: true, wanted: 1000, why: 'boss', taps: 'bosses',
  others: 0, seats: [null, null], balance: 2_350_000, changing: null, error: null, changes: 3,
  log: [{ target: 1000, origin: 'auto', method: 'arrows', fell_back: false, status: 'done', error: null,
    started_at: '2026-12-06T10:00:09+08:00', elapsed_s: 0.6, taps: 1, before: 100, after: 1000 }],
}

function status(patch: Partial<WhackStatusWire> = {}): WhackStatusWire {
  return {
    ok: true,
    state: 'connected',
    error: null,
    notice: null,
    device: { serial: 'R58M', name: 'SM-G973F', label: 'SM G973F (R58M)', width: 1280, height: 592, fps: 59.8,
      frames: 1200, decode_errors: 0, server_version: '3.3.4', server_source: 'config' },
    model: { name: 'yolo26.onnx', device: 'CUDA', classes: 17 },
    loop: { fps: 31.2, detect_ms: 18.4, frame_age_ms: 22, frames: 900, taps: 40, tap_errors: 0, pending: 1, orphan_effects: 0 },
    frame: { width: 1280, height: 592 },
    holes_match: true,
    session: SESSION,
    last_session: null,
    slots: [
      { slot: 0, holes: [0], state: 'hitting', class_name: '老鼠', clicks: 2, confidence: 0.91, last_outcome: null,
        last_effect_role: null, last_class_name: null, last_clicks: null },
      { slot: -3, holes: [1, 4, 5], state: 'beaten', class_name: '狮子', clicks: 14, confidence: 0.88,
        last_outcome: 'killed', last_effect_role: 'kill_other', last_class_name: '白熊', last_clicks: 30 },
    ],
    reward_showing: false,
    reward_due: true,
    layout: { points: [{ x: 0.32, y: 0.37 }, { x: 0.5, y: 0.37 }], regions: REGIONS },
    recent: [
      { id: 7, session_id: 3, slot: 4, class_name: '鼹鼠', outcome: 'uncertain', reason: 'frame_gap', clicks: 3,
        effect_class: null, effect_role: null, at: '2026-12-06T10:00:11+08:00' },
      { id: 8, session_id: 3, slot: -2, class_name: '狮子', outcome: 'killed', reason: null, clicks: 12,
        effect_class: '狮子打掉', effect_role: 'kill_other', at: '2026-12-06T10:00:15+08:00' },
      { id: 9, session_id: 3, slot: -4, class_name: '牛魔王', outcome: 'killed', reason: null, clicks: 40,
        effect_class: '牛魔王奖励', effect_role: 'kill_self', at: '2026-12-06T10:00:21+08:00',
        reward: 12000, reward_stake: 100, payout: 120 },
      { id: 10, session_id: 3, slot: 2, class_name: '野猪', outcome: 'killed', reason: null, clicks: 9,
        effect_class: '小怪打掉', effect_role: 'kill_self', at: '2026-12-06T10:00:22+08:00',
        reward: null, reward_stake: null, payout: 10 },
    ],
    bonuses: [
      { id: 2, session_id: 3, class_name: '钥匙奖励', at: '2026-12-06T10:00:20+08:00', stake: 100, reward: null,
        payout: null },
      { id: 1, session_id: 3, class_name: '钥匙奖励', at: '2026-12-06T10:00:05+08:00', stake: 100, reward: 5000,
        payout: 50 },
    ],
    calibration: null,
    clip: { frames: 98, seconds: 9.8, bytes: 5_200_000, keep_seconds: 10, fps: 10 },
    lowconf: { session_id: 3, saved: 12, full: false, video_key: '打地鼠低置信度_第3次_09da66d8',
      video_name: '打地鼠低置信度 第3次 2026-12-06 10:00:02', dropped: 1, error: null },
    flow: null,
    flow_runs: [],
    triggers: [{ id: 'dragon', holds: null, rest_s: 4.5 }],
    stake: STAKE,
    store_error: null,
    ...patch,
  }
}

const CONFIG: WhackConfigWire = {
  confidence: 0.35, effect_confidence: 0.3, tap_interval_ms: 150, hole_interval_ms: 350,
  press_ms: 40, max_clicks_per_mole: 80, max_clicks_per_boss: 200, max_clicks_per_dragon: 240, stop_profit: 0,
  stop_minutes: 120,
  stop_gain_wan: 500, stop_gain_pct: 0, stop_loss_wan: 0, stop_loss_pct: 30, day_gain_wan: 0, day_loss_wan: 19800,
  appear_frames: 2, appear_ms: 120, vanish_frames: 3, vanish_ms: 250, switch_frames: 6,
  switch_ms: 800, cooldown_ms: 300, effect_wait_ms: 1500, effect_lead_ms: 600, effect_margin: 0.25,
  reward_wait_ms: 3000, plain_payout: 85, life_tolerance_ms: 1000, dragon_stay_ms: 5000, min_vote_share: 0.5, max_frame_gap_ms: 500, stale_frame_ms: 300, scene_change_holes: 4,
  scene_change_ms: 400, keyframes: 'all', preview_fps: 12, clip_seconds: 10, clip_fps: 10,
  lowconf: true, lowconf_min: 0.15, lowconf_max: 0.5, lowconf_gap_s: 2, lowconf_max_frames: 500,
  lowconf_skip_classes: ['小怪打掉'],
  uncertain_frames: true, uncertain_max_frames: 100,
  uncertain_reasons: ['vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved'],
  stake_auto: false, stake_low: 100, stake_boss: 1000, stake_dragon: 10000, stake_bankroll: 500, stake_chase: 800,
  stake_method: 'arrows',
  class_roles: { 小怪打掉: 'kill_self', 小怪被抢: 'kill_other', 龙: 'skip', 狮子打掉: 'boss_hit', 狮子奖励: 'boss_reward',
    钥匙奖励: 'bonus' },
  class_life_ms: { 老鼠: 10600, 狮子: 51400, 狼人: 0 },
  class_wait_ms: { 狮子: 1500, 白熊: 0 },
}

describe('whack status', () => {
  it('maps the pushed status', () => {
    const mapped = toWhackStatus(status())!
    expect(mapped.session?.killed).toBe(9)
    expect(mapped.session?.stolen).toBe(2)
    expect(mapped.loop?.detectMs).toBe(18.4)
    expect(mapped.slots.map(slot => slotLabel(slot.slot, mapped.layout?.regions))).toEqual(['1 号洞', '大怪 2·5·6'])
    expect(mapped.slots[1].holes).toEqual([1, 4, 5])
    expect(mapped.slots[1].state).toBe('beaten')
    expect(mapped.slots[1].lastResult).toBe('stolen')
    expect(mapped.recent[0].reason).toBe('frame_gap')
    expect(mapped.recent.map(entry => entry.result)).toEqual(['uncertain', 'stolen', 'killed', 'killed'])
    // 我们打掉的带着倍数：大怪还有赢了多少，小怪的是固定的；别的（和旧后端的）没有
    expect(mapped.recent.map(entry => [entry.reward, entry.rewardStake, entry.payout])).toEqual([
      [null, null, null], [null, null, null], [12000, 100, 120], [null, null, 10],
    ])
    // 「倍数」一格只写数字，从哪来放在提示里
    expect(mapped.recent.map(payoutCell)).toEqual(['', '', '120', '10'])
    expect(mapped.recent.map(payoutSource)).toEqual(['', '', '结算页上赢 12,000 ÷ 倍率 100', '小怪的倍数是固定的'])
    // 钥匙奖励：宝库开出多少，读完结算牌子才有
    expect(mapped.bonuses).toEqual([
      { id: 2, sessionId: 3, className: '钥匙奖励', at: '2026-12-06T10:00:20+08:00', stake: 100, reward: null,
        payout: null },
      { id: 1, sessionId: 3, className: '钥匙奖励', at: '2026-12-06T10:00:05+08:00', stake: 100, reward: 5000,
        payout: 50 },
    ])
    expect(mapped.bonuses.map(bonusNote)).toEqual(['宝库开出多少还没读到', '宝库开出 5,000 ÷ 倍率 100'])
    // 旧后端不报钥匙奖励：当作没有
    const { bonuses: __, ...older } = status()
    expect(toWhackStatus(older)?.bonuses).toEqual([])
    expect(mapped.rewardShowing).toBe(false)
    expect(mapped.rewardDue).toBe(true)
    expect(mapped.layout?.points).toHaveLength(2)
    expect(mapped.clip).toEqual({ frames: 98, seconds: 9.8, bytes: 5_200_000, keepSeconds: 10, fps: 10 })
    expect(mapped.lowconf).toEqual({
      sessionId: 3, saved: 12, full: false, videoKey: '打地鼠低置信度_第3次_09da66d8',
      videoName: '打地鼠低置信度 第3次 2026-12-06 10:00:02', dropped: 1, error: null,
    })
    expect(mapped.stake).toMatchObject({
      auto: true, current: 1000, sure: true, wanted: 1000, why: 'boss', taps: 'bosses', others: 0, balance: 2_350_000,
      layoutWidth: 1280, layoutHeight: 800, changes: 3,
    })
    expect(mapped.stake?.log[0]).toMatchObject({ target: 1000, origin: 'auto', fellBack: false, before: 100, after: 1000 })
    expect(mapped.triggers).toEqual([{ id: 'dragon', holds: null, restS: 4.5, spent: false }])  // 没报 spent：没执行过
    // 旧后端不报触发条件的情况：当作没有
    const { triggers: _, ...old } = status()
    expect(toWhackStatus(old)?.triggers).toEqual([])
    expect(isWhackTapping(mapped)).toBe(true)
    expect(statusTitle(mapped)).toBe('正在点击')
  })

  it('counts what the bosses made', () => {
    // 击打数是实际扣了钱的下数：发出去 131 下，其中 11 下游戏没收钱；5 下对不出来、按发出去的算在击打数里
    const mapped = toWhackStatus(status({
      session: {
        ...SESSION, boss_taps: 120, boss_sent: 131, boss_unread: 5, boss_kills: 3, boss_paid: 2, boss_payout: 254.5,
      },
      stop_profit: 100,
    }))!
    expect(mapped.session).toMatchObject({
      bossTaps: 120, bossSent: 131, bossUnread: 5, bossKills: 3, bossPaid: 2, bossPayout: 254.5,
    })
    expect(bossNet(mapped.session!)).toBe(134.5)
    expect(signedWhole(bossNet(mapped.session!))).toBe('+135')
    expect(bossFree(mapped.session!)).toBe(11)
    expect(mapped.stopProfit).toBe(100)
    // 刚点出去的几下先按扣了钱算，对出来之前击打数不会比发出去的多；真多了也不写成负的
    expect(bossFree({ ...mapped.session!, bossSent: 118 })).toBe(0)
    // 不报发出去的下数的后端：击打数就是发出去的，没扣钱的有几下不知道
    const before = toWhackStatus(status({
      session: { ...SESSION, boss_taps: 120, boss_kills: 3, boss_paid: 2, boss_payout: 254.5 },
    }))!
    expect(before.session).toMatchObject({ bossTaps: 120, bossSent: null, bossUnread: 0 })
    expect(bossFree(before.session!)).toBeNull()
    // 旧后端不报这几个数、也没有自动停止：当 0
    const older = toWhackStatus(status())!
    expect(older.session).toMatchObject({ bossTaps: 0, bossSent: null, bossKills: 0, bossPaid: 0, bossPayout: 0 })
    expect(older.stopProfit).toBe(0)
  })

  it('knows what the balance did and when it stops by itself', () => {
    const mapped = toWhackStatus(status({
      session: { ...SESSION, balance_start: 7_677_600, balance: 5_431_000 },
      stop_minutes: 120, stop_gain_wan: 500, stop_gain_pct: 0, stop_loss_wan: 0, stop_loss_pct: 30,
    }))!
    expect(mapped.session).toMatchObject({ balanceStart: 7_677_600, balance: 5_431_000 })
    expect(sessionGain(mapped.session!)).toBe(-2_246_600)
    expect(mapped.autoStop).toEqual({
      minutes: 120, gainWan: 500, gainPct: 0, lossWan: 0, lossPct: 30, dayGainWan: 0, dayLossWan: 0,
    })
    // 本金还没读到，或者旧后端：不知道盈亏，也没有这几种自动停止
    const unread = toWhackStatus(status({ session: { ...SESSION, balance_start: null, balance: null } }))!
    expect(sessionGain(unread.session!)).toBeNull()
    const older = toWhackStatus(status())!
    expect(older.session).toMatchObject({ balanceStart: null, balance: null })
    expect(older.autoStop).toEqual(NO_AUTO_STOP)
  })

  it('knows where the account started the day', () => {
    // 同一个号今天的第二场：今天的起点是第 208 场开头的余额，当日亏损线和它比
    const mapped = toWhackStatus(status({
      session: {
        ...SESSION, balance_start: 290_000_000, balance: 286_000_000, day_start: 302_000_000, day_first: 208,
        day_midnight: false,
      },
      day_gain_wan: 3500, day_loss_wan: 19800,
    }))!
    const session = mapped.session!
    expect([session.dayStart, session.dayFirst, session.dayMidnight]).toEqual([302_000_000, 208, false])
    expect([sessionGain(session), dayGain(session)]).toEqual([-4_000_000, -16_000_000])
    expect([mapped.autoStop.dayGainWan, mapped.autoStop.dayLossWan]).toEqual([3500, 19800])
    expect(dayText(session, 19800, 3500)).toBe('今天起点 3.02亿（接第 208 场） · 今天 −1600万 · 离当日亏损线 1.82亿')
    expect(dayText(session, 0)).toBe('今天起点 3.02亿（接第 208 场） · 今天 −1600万')
    expect(dayText({ ...session, balance: 104_000_000 }, 19800)).toContain('到了当日亏损线')
    // 这个号今天的第一场：起点就是本金，没设当日的两条时不用说
    const own = { ...session, dayStart: 290_000_000, dayFirst: null }
    expect(dayText(own, 0)).toBe('')
    expect(dayText(own, 19800)).toBe('今天起点 2.9亿 · 离当日亏损线 1.94亿')
    expect(dayText(own, 0, 3500)).toBe('今天起点 2.9亿')
    // 点着点着过了零点：起点是那时的余额
    expect(dayText({ ...session, dayStart: 288_000_000, dayFirst: null, dayMidnight: true }, 0))
      .toBe('今天起点 2.88亿（零点时的余额） · 今天 −200万')
    expect(dayText({ ...session, dayMidnight: true }, 0)).toContain('（第 208 场零点时的余额）')
    // 还没读到余额，或者旧后端
    const older = toWhackStatus(status({ session: SESSION }))!.session!
    expect([older.dayStart, older.dayFirst, older.dayMidnight, dayGain(older), dayText(older, 19800)])
      .toEqual([null, null, false, null, ''])
  })

  it('writes coins the way the game does', () => {
    expect([103_450_000, 140_590_000, 7_677_600, 100_000, 25_314_700, 8500, 0, 0.4].map(coins => moneyText(coins)))
      .toEqual(['1.0345亿', '1.4059亿', '767.76万', '10万', '2531.47万', '8,500', '0', '0'])
    expect([-2_246_600, 123_400, 0].map(coins => moneyText(coins, true))).toEqual(['−224.66万', '+12.34万', '0'])
  })

  it('says in a few words where the balance stops it', () => {
    const none = { ...NO_AUTO_STOP, minutes: 60 }
    expect(balanceStopText(none)).toBe('')
    expect(balanceStopText({ ...none, gainWan: 1500, gainPct: 20, lossPct: 30 })).toBe('赚 1,500万或 20%、亏 30% 自动停')
    expect(balanceStopText({ ...none, lossWan: 300 })).toBe('亏 300万 自动停')
    expect(balanceStopText({ ...none, gainWan: 3500, dayGainWan: 5000, dayLossWan: 19800 }))
      .toBe('赚 3,500万、当日赚 5,000万、当日亏 19,800万 自动停')
  })

  it('writes a whole number of stakes with its sign', () => {
    expect([1234.4, -35, 0, 0.4, -0.4, 0.5, -1_234_567.6].map(signedWhole))
      .toEqual(['+1,234', '−35', '0', '0', '0', '+1', '−1,234,568'])
  })

  it('knows when nothing is going on', () => {
    const idle = toWhackStatus(status({
      state: 'idle', device: null, model: null, loop: null, frame: null, holes_match: null, session: null, slots: [],
    }))!
    expect(isWhackActive(idle)).toBe(false)
    expect(isWhackTapping(idle)).toBe(false)
    const watching = toWhackStatus(status({ session: null }))!
    expect(isWhackActive(watching)).toBe(true)
    expect(statusTitle(watching)).toBe('已连接，只检测不点击')
  })

  it('rejects a body that is not the contract', () => {
    expect(toWhackStatus({ ...status(), flow: { flow_id: 'x' } })).toBeNull()
    expect(toWhackStatus({ ...status(), flow_runs: [{ flow_id: 'x' }] })).toBeNull()
    expect(toWhackStatus({ ...status(), triggers: [{ id: 'dragon', holds: true }] })).toBeNull()
    expect(toWhackStatus({ ...status(), state: 'running' })).toBeNull()
    expect(toWhackStatus({ ...status(), slots: [{ slot: 0, state: 'gone', clicks: 0 }] })).toBeNull()
    expect(toWhackStatus({ ...status(), session: { id: 1 } })).toBeNull()
    expect(toWhackStatus({ ...status(), layout: { points: [{ x: 2, y: 0 }], regions: [] } })).toBeNull()
    expect(toWhackStatus({ ...status(), layout: { points: [], regions: [{ slot: 2, holes: [] }] } })).toBeNull()
    expect(toWhackStatus({ ...status(), clip: { frames: -1, seconds: 0, bytes: 0, keep_seconds: 10, fps: 10 } })).toBeNull()
    expect(toWhackStatus({ ...status(), lowconf: { saved: 1, dropped: 0, full: 'no' } })).toBeNull()
    expect(toWhackStatus({ ...status(), stake: { ...STAKE, why: 'bored' } })).toBeNull()
    expect(toWhackStatus({ ...status(), stake: { ...STAKE, changing: { target: 1000 } } })).toBeNull()
    expect(toWhackStatus({ ...status(), bonuses: [{ id: 1, session_id: 3, class_name: '钥匙奖励' }] })).toBeNull()
    expect(toWhackStatus({ ...status(), bonuses: null })).toBeNull()
  })

  it('says what a key brought', () => {
    const base = { id: 1, sessionId: 3, className: '钥匙奖励', at: '2026-12-06T10:00:05+08:00' }
    const paid = { ...base, stake: 1000, reward: 1_000_000, payout: 1000 }
    expect(bonusNote(paid)).toBe('宝库开出 1,000,000 ÷ 倍率 1,000')
    expect(bonusSource(paid)).toContain('小奖 50 倍')
    const unknownStake = { ...base, stake: null, reward: 5000, payout: null }
    expect(bonusNote(unknownStake)).toBe('宝库开出 5,000，倍率没读到')
    expect(bonusSource(unknownStake)).toBe('宝库开出 5,000，倍率没读到：算不出倍数')
    expect(bonusSource({ ...base, stake: 100, reward: null, payout: null })).toContain('还没读到，或者没读出来')
  })

  it('takes a backend that does not read the stake', () => {
    const { stake: _, ...older } = status()
    const mapped = toWhackStatus(older)!
    expect(mapped.stake).toBeNull()
    expect(mapped.session?.taps).toBe(40)
  })

  it('takes a backend that keeps nothing in memory', () => {
    const { clip: _, lowconf: __, ...older } = status()
    expect(toWhackStatus(older)?.clip).toBeNull()
    expect(toWhackStatus(older)?.lowconf).toBeNull()
  })

  it('reads the video 保留数据 made', () => {
    const video = { key: '打地鼠_2026-12-07_18_47_07_09da66d8', name: '打地鼠 2026-12-07 18:47:07' }
    expect(toWhackKeptClip({ ok: true, video, frames: 98, seconds: 9.8 })).toEqual({
      videoKey: video.key, videoName: video.name, frames: 98, seconds: 9.8,
    })
    expect(toWhackKeptClip({ ok: true, video: null, frames: 98, seconds: 9.8 })).toBeNull()
  })

  it('tells 打掉 from 被抢 and names the boss places', () => {
    expect(resultOf('killed', 'kill_self')).toBe('killed')
    expect(resultOf('killed', 'kill_other')).toBe('stolen')
    expect(resultOf('killed', null)).toBe('killed')
    expect(resultOf('escaped', null)).toBe('escaped')
    expect(slotLabel(-2)).toBe('大怪 1·4·5')
    expect(slotLabel(-4, [])).toBe('大怪 3·6·7')
    expect(slotLabel(-2, [{ slot: -2, holes: [0, 1] }])).toBe('大怪 1·2')
    expect(slotLabel(-1)).toBe('大怪')
    expect(slotLabel(9)).toBe('10 号洞')
    // 龙头有它自己的槽位，不在哪个大怪位置上
    expect(slotLabel(DRAGON_SLOT)).toBe('龙头')
    expect(slotLabel(-100, [{ slot: -100, holes: [0, 1] }])).toBe('龙头')
  })

  it('says why a mole is uncertain', () => {
    expect(reasonLabel('scene_change')).toContain('换场景')
    expect(reasonLabel('something_new')).toBe('something_new')
    expect(reasonLabel(null)).toBe('')
  })

  it('says what a result went by: its effect, or for 被抢 without one that it went under a reward page', () => {
    expect(evidenceNote('killed', '小怪打掉')).toBe('特效：小怪打掉')
    expect(evidenceNote('stolen', '狮子打掉')).toBe('特效：狮子打掉')
    expect(evidenceNote('stolen', null)).toBe('奖励页期间不见了，没到出场时长')
    expect(evidenceNote('killed', null)).toBe('')
    expect(evidenceNote('escaped', null)).toBe('')
  })
})

describe('whack config', () => {
  const state = toWhackConfigState({
    ok: true, config: { ...CONFIG, tap_interval_ms: 200 }, defaults: CONFIG,
    limits: { tap_interval_ms: [30, 5000], confidence: [0.01, 0.99] },
    classes: [{ id: 0, name: '老鼠', role: 'mole', life_ms: 10600 }, { id: 15, name: '小怪打掉', role: 'kill_self' },
      { id: 19, name: '白熊被抢', role: 'boss_stolen' }],
  })!

  it('maps the tunables, their defaults and limits', () => {
    expect(state.config.tapIntervalMs).toBe(200)
    expect(state.defaults.tapIntervalMs).toBe(150)
    expect(state.limits.tapIntervalMs).toEqual([30, 5000])
    expect(state.config.classRoles['龙']).toBe('skip')
    expect(state.config.classRoles['狮子奖励']).toBe('boss_reward')
    expect(state.config.rewardWaitMs).toBe(3000)
    expect(state.config.lifeToleranceMs).toBe(1000)
    expect(state.config.dragonStayMs).toBe(5000)
    expect(state.config.classRoles['钥匙奖励']).toBe('bonus')
    expect(state.config.classLifeMs).toEqual({ 老鼠: 10600, 狮子: 51400, 狼人: 0 })
    expect(state.config.classWaitMs).toEqual({ 狮子: 1500, 白熊: 0 })
    expect(state.classes[1].role).toBe('kill_self')
    expect(state.classes[2].role).toBe('boss_stolen')
    expect(state.classes.map(entry => entry.lifeMs)).toEqual([10600, 0, 0])
    expect([state.config.lowconf, state.config.lowconfMin, state.config.lowconfMax, state.config.lowconfGapS,
      state.config.lowconfMaxFrames]).toEqual([true, 0.15, 0.5, 2, 500])
    expect([state.config.stakeAuto, state.config.stakeLow, state.config.stakeBoss, state.config.stakeBankroll,
      state.config.stakeMethod]).toEqual([false, 100, 1000, 500, 'arrows'])
    // 龙头：它自己的点击上限和倍率
    expect([state.config.maxClicksPerDragon, state.config.stakeDragon]).toEqual([240, 10000])
  })

  it('rejects stakes the game does not have, and a way to change them it does not know', () => {
    const body = (patch: object) => ({ ok: true, config: { ...CONFIG, ...patch }, defaults: CONFIG, limits: {}, classes: [] })
    expect(toWhackConfigState(body({}))).not.toBeNull()
    expect(toWhackConfigState(body({ stake_low: 500 }))).toBeNull()
    expect(toWhackConfigState(body({ stake_boss: '1000' }))).toBeNull()
    expect(toWhackConfigState(body({ stake_dragon: 300 }))).toBeNull()
    expect(toWhackConfigState(body({ stake_dragon: undefined }))).toBeNull()
    expect(toWhackConfigState(body({ max_clicks_per_dragon: undefined }))).toBeNull()
    expect(toWhackConfigState(body({ stake_method: 'swipe' }))).toBeNull()
    expect(toWhackConfigState(body({ stake_auto: 1 }))).toBeNull()
  })

  it('rejects 低置信度截图 that is not on or off', () => {
    expect(toWhackConfigState({
      ok: true, config: { ...CONFIG, lowconf: 'yes' }, defaults: CONFIG, limits: {}, classes: [],
    })).toBeNull()
  })

  it('读低置信度截图不看的类型：按给的顺序、不重复，不是名字的不要', () => {
    expect(state.config.lowconfSkipClasses).toEqual(['小怪打掉'])
    const body = (patch: object) => ({ ok: true, config: { ...CONFIG, ...patch }, defaults: CONFIG, limits: {}, classes: [] })
    expect(toWhackConfigState(body({ lowconf_skip_classes: [] }))!.config.lowconfSkipClasses).toEqual([])
    expect(toWhackConfigState(body({ lowconf_skip_classes: ['老鼠', '小怪打掉', '老鼠', '', 7, null] }))!
      .config.lowconfSkipClasses).toEqual(['老鼠', '小怪打掉'])
    expect(toWhackConfigState(body({ lowconf_skip_classes: '老鼠' }))).toBeNull()
    expect(toWhackConfigState(body({ lowconf_skip_classes: undefined }))).toBeNull()
    expect(lowconfSkipOf(['白熊龙龟结算', '白熊龙龟结算', '小怪打掉'])).toEqual(['白熊龙龟结算', '小怪打掉'])
  })

  it('读「不确定的画面」的开关、上限和选了的原因', () => {
    expect([state.config.uncertainFrames, state.config.uncertainMaxFrames, state.config.uncertainReasons])
      .toEqual([true, 100, ['vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved']])
    const body = (patch: object) => ({ ok: true, config: { ...CONFIG, ...patch }, defaults: CONFIG, limits: {}, classes: [] })
    // 一种都不选也是一种设置
    expect(toWhackConfigState(body({ uncertain_frames: false, uncertain_reasons: [] }))!.config.uncertainReasons).toEqual([])
    // 按固定的顺序、不重复；不认识的不要
    expect(toWhackConfigState(body({ uncertain_reasons: ['left', '没有这种', 'vanished_early', 'left', 7] }))!
      .config.uncertainReasons).toEqual(['vanished_early', 'left'])
    expect(toWhackConfigState(body({ uncertain_frames: 'yes' }))).toBeNull()
    expect(toWhackConfigState(body({ uncertain_frames: undefined }))).toBeNull()
    expect(toWhackConfigState(body({ uncertain_reasons: 'left' }))).toBeNull()
    expect(toWhackConfigState(body({ uncertain_reasons: undefined }))).toBeNull()
    expect(toWhackConfigState(body({ uncertain_max_frames: undefined }))).toBeNull()
  })

  it('可以选的原因每一种都有中文说明，旧记录才有的不在里面', () => {
    expect(UNCERTAIN_REASONS).toHaveLength(15)
    expect(new Set(UNCERTAIN_REASONS).size).toBe(15)
    expect(UNCERTAIN_REASONS.filter(reason => !REASON_LABELS[reason])).toEqual([])
    expect(UNCERTAIN_REASONS).not.toContain('reward_block')
    // 可能和模型漏认、认错有关的四种在最前面
    expect(UNCERTAIN_REASONS.slice(0, 4)).toEqual(['vanished_early', 'type_unclear', 'stood_up', 'boss_unresolved'])
    expect(uncertainReasonsOf(['stopped', 'reward_block', 'hidden', 'stopped'])).toEqual(['hidden', 'stopped'])
  })

  it('sends only what changed, in wire names', () => {
    expect(toConfigPatch({ tapIntervalMs: 120, rewardWaitMs: 2500, classRoles: { 龙: 'mole' } })).toEqual({
      tap_interval_ms: 120, reward_wait_ms: 2500, class_roles: { 龙: 'mole' },
    })
    expect(toConfigPatch({ clipSeconds: 20, clipFps: 5 })).toEqual({ clip_seconds: 20, clip_fps: 5 })
    expect(toConfigPatch({ lowconf: false, lowconfMin: 0.2, lowconfMaxFrames: 50 })).toEqual({
      lowconf: false, lowconf_min: 0.2, lowconf_max_frames: 50,
    })
    expect(toConfigPatch({ lifeToleranceMs: 800, dragonStayMs: 4000, classLifeMs: { 老鼠: 11000 } })).toEqual({
      life_tolerance_ms: 800, dragon_stay_ms: 4000, class_life_ms: { 老鼠: 11000 },
    })
    expect(toConfigPatch({ stakeAuto: true, stakeBoss: 10000, stakeBankroll: 300, stakeMethod: 'panel' })).toEqual({
      stake_auto: true, stake_boss: 10000, stake_bankroll: 300, stake_method: 'panel',
    })
    expect(toConfigPatch({ stakeLow: 1000 })).toEqual({ stake_low: 1000 })
    expect(toConfigPatch({ stakeDragon: 1000, maxClicksPerDragon: 150 }))
      .toEqual({ stake_dragon: 1000, max_clicks_per_dragon: 150 })
    expect(toConfigPatch({ classWaitMs: { 狮子: 1750, 腾蛇: 2000 } })).toEqual({ class_wait_ms: { 狮子: 1750, 腾蛇: 2000 } })
    // 不确定的画面：原因整张发，按固定的顺序
    expect(toConfigPatch({ uncertainFrames: false, uncertainMaxFrames: 20, uncertainReasons: ['left', 'vanished_early'] }))
      .toEqual({ uncertain_frames: false, uncertain_max_frames: 20, uncertain_reasons: ['vanished_early', 'left'] })
    expect(toConfigPatch({ uncertainReasons: [] })).toEqual({ uncertain_reasons: [] })
    // 低置信度截图不看的类型：整张发，不重复；空的是每一类都看
    expect(toConfigPatch({ lowconfSkipClasses: ['小怪打掉', '老鼠', '小怪打掉'] }))
      .toEqual({ lowconf_skip_classes: ['小怪打掉', '老鼠'] })
    expect(toConfigPatch({ lowconfSkipClasses: [] })).toEqual({ lowconf_skip_classes: [] })
    expect(state.config.clipSeconds).toBe(10)
  })

  it('keeps a typed value inside its limits', () => {
    expect(clampTunable('tapIntervalMs', 10, state)).toBe(30)
    expect(clampTunable('confidence', 0.456, state)).toBe(0.46)
    expect(clampTunable('tapIntervalMs', Number.NaN, state)).toBeNull()
  })

  it('reads and writes lifetimes in seconds', () => {
    expect(lifetimeText(10600)).toBe('10.6')
    expect(lifetimeText(0)).toBe('')
    expect(parseLifetime(' 10.6 ')).toBe(10600)
    expect(parseLifetime('')).toBe(0)
    expect(parseLifetime('-1')).toBeNull()
    expect(parseLifetime('abc')).toBeNull()
    expect(parseLifetime('601')).toBeNull()
  })

  it('reads and writes the waits of the bosses in seconds', () => {
    expect(waitText(1500)).toBe('1.5')
    expect(waitText(0)).toBe('')
    expect(parseWait(' 1.75 ')).toBe(1750)
    expect(parseWait('')).toBe(0)
    expect(parseWait('30')).toBe(30000)
    expect(parseWait('30.001')).toBeNull()
    expect(parseWait('-1')).toBeNull()
    expect(parseWait('abc')).toBeNull()
  })

  it('rejects waits that are not a table of whole milliseconds by class', () => {
    const body = (waits: unknown) => ({ ok: true, config: { ...CONFIG, class_wait_ms: waits }, defaults: CONFIG, limits: {}, classes: [] })
    expect(toWhackConfigState(body({}))).not.toBeNull()
    expect(toWhackConfigState(body({ 狮子: -5 }))).toBeNull()
    expect(toWhackConfigState(body({ 狮子: 1.5 }))).toBeNull()
    expect(toWhackConfigState(body([1500]))).toBeNull()
    expect(toWhackConfigState(body(undefined))).toBeNull()
  })

  it('rejects a lifetime that is not a whole number of milliseconds', () => {
    expect(toWhackConfigState({
      ok: true, config: { ...CONFIG, class_life_ms: { 老鼠: -5 } }, defaults: CONFIG, limits: {}, classes: [],
    })).toBeNull()
  })

  it('rejects an unknown role', () => {
    expect(toWhackConfigState({
      ok: true, config: { ...CONFIG, class_roles: { 龙: 'dragon' } }, defaults: CONFIG, limits: {}, classes: [],
    })).toBeNull()
  })
})

describe('whack holes', () => {
  it('round-trips the hole positions', () => {
    const state = toWhackHolesState({
      ok: true, is_default: false, frame: { width: 2560, height: 1184 }, matches_frame: true,
      holes: { frame_width: 1280, frame_height: 592, radius: 0.09, points: [{ x: 0.32031, y: 0.36991 }] },
    })!
    const moved = holesForFrame(state.holes, state.frame!)
    expect(toHolesBody(moved)).toEqual({
      frame_width: 2560, frame_height: 1184, radius: 0.09, points: [{ x: 0.3203, y: 0.3699 }],
    })
  })

  it('refuses points off the frame', () => {
    expect(toWhackHolesState({
      ok: true, is_default: false, frame: null, matches_frame: null,
      holes: { frame_width: 1280, frame_height: 592, radius: 0.09, points: [{ x: 1.2, y: 0.5 }] },
    })).toBeNull()
  })
})

describe('whack records', () => {
  it('maps the statistics per type', () => {
    const stats = toWhackStats({
      ok: true, session_id: null, effect: 'all', total_samples: 7, total_moles: 9,
      reasons: { frame_gap: 1, stopped: 3 },
      classes: [{
        class_name: '老鼠', kind: 'small', taps: 22, samples: 6, mode: 3, mode_share: 0.5, share_of_samples: 0.8571,
        mean: 3.667, median: 3, min: 2, max: 7,
        histogram: [{ clicks: 2, count: 1 }, { clicks: 3, count: 3 }, { clicks: 4, count: 1 }, { clicks: 7, count: 1 }],
        killed: 6, kill_self: 5, kill_other: 1, escaped: 0, uncertain: 0,
        tap_split: { killed: 15, stolen: 7, escaped: 0, uncertain: 0 }, kill_seconds: 1.27,
        forecast: {
          expected: 3, low: 2, high: 4, p90: 5, recent: 30, recent_mean: 3.1, before: 90, before_mean: 2.89,
          trend: 'flat', p_value: 0.274,
        },
      }],
      summary: { sessions: 13, seconds: 18478.7, first_tap_ms: 276 },
    })!
    expect(stats.classes[0].mode).toBe(3)
    expect(stats.classes[0].modeShare).toBe(0.5)
    expect([stats.classes[0].kind, stats.classes[0].taps]).toEqual(['small', 22])
    expect(stats.reasons).toEqual([{ reason: 'stopped', count: 3 }, { reason: 'frame_gap', count: 1 }])
    expect(stats.classes[0].tapSplit).toEqual({ killed: 15, stolen: 7, escaped: 0, uncertain: 0 })
    expect(stats.classes[0].killSeconds).toBe(1.27)
    expect(stats.classes[0].forecast).toEqual({
      expected: 3, low: 2, high: 4, p90: 5, recent: 30, recentMean: 3.1, before: 90, beforeMean: 2.89, trend: 'flat',
      pValue: 0.274,
    })
    expect(stats.summary).toEqual({ sessions: 13, seconds: 18478.7, firstTapMs: 276 })
  })

  it('reads statistics without a forecast: too few samples, or a backend that has none yet', () => {
    const entry = {
      class_name: '白熊', kind: 'boss', taps: 40, samples: 2, mode: 20, mode_share: 1, share_of_samples: 1, mean: 20,
      median: 20, min: 20, max: 20, histogram: [{ clicks: 20, count: 2 }], killed: 2, kill_self: 2, kill_other: 0,
      escaped: 0, uncertain: 0,
    }
    const few = toWhackStats({
      ok: true, session_id: 3, effect: 'kill_self', total_samples: 2, total_moles: 2, reasons: {},
      classes: [{ ...entry, tap_split: { killed: 40, stolen: 0, escaped: 0, uncertain: 0 }, forecast: null, kill_seconds: null }],
      summary: { sessions: 1, seconds: 60, first_tap_ms: null },
    })!
    expect([few.classes[0].forecast, few.classes[0].killSeconds, few.summary?.firstTapMs]).toEqual([null, null, null])
    expect(few.classes[0].payout).toBeNull()
    const old = toWhackStats({
      ok: true, session_id: 3, effect: 'kill_self', total_samples: 2, total_moles: 2, reasons: {}, classes: [entry],
    })!
    expect([old.classes[0].forecast, old.classes[0].tapSplit, old.summary]).toEqual([null, null, null])
    // a forecast that is not one is no forecast; a trend that is not one is no trend
    const odd = toWhackStats({
      ok: true, session_id: 3, effect: 'kill_self', total_samples: 2, total_moles: 2, reasons: {},
      classes: [
        { ...entry, forecast: { expected: 'three' } },
        { ...entry, class_name: '狮子', forecast: {
          expected: 3, low: 2, high: 4, p90: 5, recent: 12, recent_mean: 3, before: 0, before_mean: null,
          trend: 'sideways', p_value: null,
        } },
      ],
    })!
    expect(odd.classes[0].forecast).toBeNull()
    expect([odd.classes[1].forecast?.expected, odd.classes[1].forecast?.trend]).toEqual([3, null])
  })

  it('maps the trend and checks every series against the pieces', () => {
    const cell = { moles: 5, killed: 2, stolen: 1, escaped: 1, uncertain: 1, taps: 14, samples: 3, median: 3, p25: 2.5,
      p75: 4, mean: 3.33 }
    const empty = { moles: 0, killed: 0, stolen: 0, escaped: 0, uncertain: 0, taps: 0, samples: 0, median: null,
      p25: null, p75: null, mean: null }
    const body = {
      ok: true, session_id: null, effect: 'all', axis: 'timeline', bucket_s: 60,
      buckets: [
        { session_id: 1, start: '2026-12-07T06:27:45-07:00', offset_s: 0, hour: null, span_s: 60, seconds: 60 },
        { session_id: 1, start: '2026-12-07T06:28:45-07:00', offset_s: 60, hour: null, span_s: 70, seconds: 40 },
      ],
      kinds: [{ key: 'small', kind: 'small', class_name: null, cells: [cell, empty] }],
      classes: [{ key: '白熊', kind: 'boss', class_name: '白熊', cells: [empty, { ...empty, moles: 1, escaped: 1, taps: 30 }] }],
    }
    const trend = toWhackTrend(body)!
    expect([trend.axis, trend.bucketS, trend.buckets.length]).toEqual(['timeline', 60, 2])
    // 30 of its 70 seconds were taken out (数据管理): the piece is as long as it was, tapping counts for 40
    expect(trend.buckets[1]).toEqual({ sessionId: 1, start: '2026-12-07T06:28:45-07:00', offsetS: 60, hour: null, spanS: 70, seconds: 40 })
    expect(trend.kinds[0].cells[0]).toEqual(cell)
    expect(trend.kinds[0].cells[1].median).toBeNull()
    expect([trend.classes[0].kind, trend.classes[0].className, trend.classes[0].cells[1].taps]).toEqual(['boss', '白熊', 30])

    expect(toWhackTrend({ ...body, kinds: [{ ...body.kinds[0], cells: [cell] }] })).toBeNull() // one cell short
    expect(toWhackTrend({ ...body, axis: 'week' })).toBeNull()
    expect(toWhackTrend({ ...body, buckets: [{ ...body.buckets[0], session_id: null }, body.buckets[1]] })).toBeNull()
    const hours = toWhackTrend({ ...body, axis: 'hour', bucket_s: null, kinds: [], classes: [],
      buckets: [{ session_id: null, start: null, offset_s: null, hour: 6, span_s: null, seconds: 600 }] })!
    expect([hours.buckets[0].hour, hours.buckets[0].spanS]).toEqual([6, null])
    // An older backend does not say how long a piece is
    const { span_s: _, ...old } = body.buckets[0]
    expect(toWhackTrend({ ...body, buckets: [old, body.buckets[1]] })!.buckets[0].spanS).toBeNull()
    expect(toWhackTrend({ ...body, axis: 'hour', buckets: [{ ...body.buckets[0], hour: 24 }] })).toBeNull()
  })

  it('maps the sessions with 打掉 and 被抢 apart', () => {
    const wire = { id: 2, started_at: '2026-12-06T10:00:00+08:00', ended_at: null, duration_s: null, lasted_s: 412.5,
      purged_s: 120, device: null, model: null, frame_width: null, frame_height: null, moles: 9, killed: 6, stolen: 1,
      escaped: 1, uncertain: 1, clicks: 38 }
    const [row] = toWhackSessions({ ok: true, sessions: [wire] })!
    expect([row.killed, row.stolen, row.escaped]).toEqual([6, 1, 1])
    // It never ended: it lasted till its last record, and two minutes of that were taken out since
    expect([row.durationS, row.lastedS, row.purgedS]).toEqual([null, 412.5, 120])
    expect(toWhackSessions({ ok: true, sessions: [{ ...wire, stolen: undefined }] })).toBeNull()
    // An older backend says neither: as long as it was, nothing taken out
    const { lasted_s: _, purged_s: __, ...old } = wire
    const [before] = toWhackSessions({ ok: true, sessions: [{ ...old, duration_s: 300 }] })!
    expect([before.lastedS, before.purgedS]).toEqual([300, 0])
  })

  it('reads what the bosses we killed paid', () => {
    const entry = {
      class_name: '狮子', kind: 'boss', taps: 300, samples: 3, mode: 60, mode_share: 0.3333, share_of_samples: 1,
      mean: 80, median: 62, min: 60, max: 118, histogram: [{ clicks: 60, count: 1 }], killed: 3, kill_self: 3,
      kill_other: 0, escaped: 0, uncertain: 0, tap_split: { killed: 300, stolen: 0, escaped: 0, uncertain: 0 },
      forecast: null, kill_seconds: 30,
    }
    const stats = toWhackStats({
      ok: true, session_id: 3, effect: 'all', total_samples: 3, total_moles: 5, reasons: {},
      classes: [
        { ...entry, payout: { samples: 3, read: 3, mean: 111.13, median: 123.4, min: 60, max: 150 } },
        { ...entry, class_name: '白熊', payout: { samples: 2, read: 0, mean: 85, median: 85, min: 85, max: 85 } },
        {
          ...entry, class_name: '龙龟',
          payout: { samples: 4, read: 4, left_out: 7, mean: 100, median: 95, min: 70, max: 140 },
        },
        { ...entry, class_name: '腾蛇', payout: null },
        { ...entry, class_name: '火焰鸟', payout: { samples: 0, read: 0, mean: 0, median: 0, min: 0, max: 0 } },
        { ...entry, class_name: '牛魔王', payout: { samples: 1, read: 1, mean: 'many' } },
      ],
      summary: { sessions: 1, seconds: 600, first_tap_ms: 250 },
    })!
    // 旧后端不说有几只按默认倍数记的没算进来：0
    expect(stats.classes[0].payout)
      .toEqual({ samples: 3, read: 3, leftOut: 0, mean: 111.13, median: 123.4, min: 60, max: 150 })
    expect(stats.classes[1].payout?.read).toBe(0)
    expect([stats.classes[2].payout?.read, stats.classes[2].payout?.leftOut]).toEqual([4, 7])
    // 没有、一只都没有、或者不是那么回事：都当作没有
    expect(stats.classes.slice(3).map(item => item.payout)).toEqual([null, null, null])
  })

  it('shows a payout as a bare number and says where it came from', () => {
    expect([payoutText(111.13), payoutText(85), payoutText(57.6), payoutText(2), payoutText(1260)])
      .toEqual(['111.1', '85', '57.6', '2', '1,260'])
    const boss = { slot: -2, result: 'killed' as const, reward: 5760, rewardStake: 100, payout: 57.6 }
    expect([payoutCell(boss), payoutSource(boss)]).toEqual(['57.6', '结算页上赢 5,760 ÷ 倍率 100'])
    expect(payoutSource({ ...boss, reward: 123_400, rewardStake: 1000, payout: 123.4 }))
      .toBe('结算页上赢 123,400 ÷ 倍率 1,000')
    // 结算页读出了金币，倍率不知道（或算出来的倍数不像话）：没有数字，提示里说赢了多少
    const odd = { ...boss, rewardStake: 100000, payout: null }
    expect([payoutCell(odd), payoutSource(odd)]).toEqual(['—', '结算页上赢 5,760，倍率不知道，或者算出来的倍数不像话'])
    // 白熊、龙龟：没有结算页，赢了多少写在头像旁的牌子上；没读那块牌子（模型不认识它）的按默认倍数
    const bear = { ...boss, className: '白熊', reward: 8500, rewardStake: 100, payout: 85 }
    expect([payoutCell(bear), payoutSource(bear)]).toEqual(['85', '头像旁的牌子上赢 8,500 ÷ 倍率 100'])
    expect(payoutSource({ ...bear, className: '龙龟', reward: null, payout: null }))
      .toBe('头像旁的牌子上赢了多少还没读到，或者没读出来')
    const assumed = { ...bear, reward: null }
    expect([payoutCell(assumed), payoutSource(assumed)])
      .toEqual(['85', '没读头像旁写着赢了多少的牌子（模型不认识「白熊龙龟结算」），按「参数 → 判定」里的默认倍数记'])
    expect(payoutSource({ ...boss, className: '狮子' })).toBe('结算页上赢 5,760 ÷ 倍率 100')
    // 打掉了，结算页还没读到（或者没读出来）
    const waiting = { ...boss, reward: null, payout: null }
    expect([payoutCell(waiting), payoutSource(waiting)]).toEqual(['—', '结算页上赢了多少还没读到，或者没读出来'])
    // 小怪：固定的；表里没有的类别没有
    const mouse = { slot: 3, result: 'killed' as const, reward: null, rewardStake: null, payout: 2 }
    expect([payoutCell(mouse), payoutSource(mouse)]).toEqual(['2', '小怪的倍数是固定的'])
    const unknown = { ...mouse, payout: null }
    expect([payoutCell(unknown), payoutSource(unknown)]).toEqual(['—', '这一类没有固定的倍数'])
    // 记成不确定、特效却是我们的：照样有倍数
    expect(payoutCell({ ...mouse, result: 'uncertain' })).toBe('2')
    // 被抢、超时、不确定又没有倍数的：什么都不写
    for (const result of ['stolen', 'escaped', 'uncertain'] as const) {
      for (const entry of [{ ...waiting, result }, { ...unknown, result }]) {
        expect([payoutCell(entry), payoutSource(entry)]).toEqual(['', ''])
      }
    }
  })

  it('keeps keyframe links on our own API only', () => {
    const event = toWhackEventDetail({
      id: 12, session_id: 3, slot: 2, class_name: '老鼠', vote_share: 0.9, votes: { 鼹鼠: 1, 老鼠: 9 }, frames: 10,
      outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 3,
      created_at: '2026-12-06T10:00:11+08:00', confirm_ms: 120, first_click_ms: 150, last_click_ms: 900,
      last_seen_ms: 1000, vanish_ms: 1050, effect_ms: 1300, decided_ms: 1400,
      keyframes: { appear: '/api/whack/keyframes/3/12_appear.jpg', last: 'https://example.com/x.jpg', effect: null },
      taps: [
        { n: 1, x: 410, y: 220, frame_width: 1280, frame_height: 592, frame_seq: 88, t_frame: 1.0, t_sent: 1.02,
          t_down: 1.021, t_up: 1.061, ok: true, error: null, stake: 1000, balance: 2_350_000 },
        // A record from before the stake was read: the two are not there
        { n: 2, x: 410, y: 220, frame_width: 1280, frame_height: 592, frame_seq: 96, t_frame: 1.3, t_sent: 1.32,
          t_down: 1.321, t_up: 1.361, ok: true, error: null },
      ],
    })!
    expect(event.keyframes).toEqual({ appear: '/api/whack/keyframes/3/12_appear.jpg', last: null, effect: null })
    expect(event.votes[0]).toEqual({ name: '老鼠', frames: 9 })
    expect(event.taps[0].tDown).toBe(1.021)
    expect(event.taps.map(tap => [tap.stake, tap.balance])).toEqual([[1000, 2_350_000], [null, null]])
    expect(event.result).toBe('killed')
    expect([event.reward, event.rewardStake, event.payout]).toEqual([null, null, null])  // 旧后端没给
    const boss = toWhackEventDetail({
      id: 13, session_id: 3, slot: -2, class_name: '火焰鸟', vote_share: 1, votes: { 火焰鸟: 900 }, frames: 900,
      outcome: 'killed', reason: null, effect_class: '火焰鸟奖励', effect_role: 'kill_self', clicks: 79,
      created_at: '2026-12-06T10:05:11+08:00', confirm_ms: 120, first_click_ms: 150, last_click_ms: 30000,
      last_seen_ms: 30500, vanish_ms: 30550, effect_ms: 33700, decided_ms: 33700,
      keyframes: { appear: null, last: null, effect: null }, taps: [],
      reward: 5760, reward_stake: 100, payout: 57.6,
    })!
    expect([boss.reward, boss.rewardStake, boss.payout]).toEqual([5760, 100, 57.6])
  })
})
