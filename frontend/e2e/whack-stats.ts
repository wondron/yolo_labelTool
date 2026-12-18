import type {
  WhackEventWire, WhackGainRowWire, WhackSessionsResponseWire, WhackStatsResponseWire,
} from '../src/shared/api'

/**
 * 打地鼠统计页的样本：真后端在临时目录里记了一场 23 只（小怪老鼠、鼹鼠、小狗，大怪白熊、狮子；有被抢、超时，3 只不确定，
 * 「发现」里有「看不确定的那些」），回的 GET /api/whack/sessions、/api/whack/stats 和 /api/whack/events，2026-12-14 取的。
 * 后端的字段有增减时照样重新取一份：在 backend 下用 tests.test_whack_api 里的 WhackCase 起一个，用 tests.test_whack_store
 * 的 settled 往引擎的 store 里记这样一场，读这几个接口。
 */
export const WHACK_SESSIONS: WhackSessionsResponseWire = {
  ok: true,
  sessions: [
    {
      id: 1, started_at: '2026-12-14T02:36:17-07:00', ended_at: '2026-12-14T02:36:17-07:00', duration_s: 74.5,
      lasted_s: 74.5, purged_s: 0, device: 'phone', model: 'yolo26.onnx', frame_width: 320, frame_height: 148,
      moles: 23, killed: 16, stolen: 1, escaped: 3, uncertain: 3, clicks: 172,
    },
  ],
}

/** 同一场在 GET /api/whack/gains 里的那一行：这一场的点击都没有余额，所以没有本金和最后一笔。 */
export const WHACK_GAINS: readonly WhackGainRowWire[] = [
  {
    session_id: 1, started_at: '2026-12-14T02:36:17-07:00', ended_at: '2026-12-14T02:36:17-07:00', lasted_s: 74.5,
    purged_s: 0, source: 'clicks', start: null, end: null,
  },
]

export const WHACK_STATS: WhackStatsResponseWire = {
  ok: true, session_id: null, effect: 'all',
  classes: [
    {
      class_name: '老鼠', kind: 'small', taps: 36, tap_split: { killed: 29, stolen: 7, escaped: 0, uncertain: 0 },
      samples: 10, mode: 3, mode_share: 0.6, share_of_samples: 0.5882, mean: 3.6, median: 3, min: 2, max: 7,
      histogram: [
        { clicks: 2, count: 1 },
        { clicks: 3, count: 6 },
        { clicks: 4, count: 1 },
        { clicks: 5, count: 1 },
        { clicks: 7, count: 1 },
      ],
      forecast: {
        expected: 3, low: 3, high: 3.75, p90: 5.2, recent: 10, recent_mean: 3.6, before: 0, before_mean: null,
        trend: null, p_value: null,
      },
      kill_seconds: 2, killed: 10, kill_self: 9, kill_other: 1, escaped: 0, uncertain: 0,
      payout: { samples: 9, read: 0, left_out: 0, mean: 2, median: 2, min: 2, max: 2 },
    },
    {
      class_name: '鼹鼠', kind: 'small', taps: 24, tap_split: { killed: 9, stolen: 0, escaped: 5, uncertain: 10 },
      samples: 4, mode: 2, mode_share: 0.75, share_of_samples: 0.2353, mean: 2.25, median: 2, min: 2, max: 3,
      histogram: [{ clicks: 2, count: 3 }, { clicks: 3, count: 1 }], forecast: null, kill_seconds: 2, killed: 4,
      kill_self: 4, kill_other: 0, escaped: 1, uncertain: 2,
      payout: { samples: 4, read: 0, left_out: 0, mean: 3, median: 3, min: 3, max: 3 },
    },
    {
      class_name: '白熊', kind: 'boss', taps: 86, tap_split: { killed: 56, stolen: 0, escaped: 30, uncertain: 0 },
      samples: 2, mode: 26, mode_share: 0.5, share_of_samples: 0.1176, mean: 28, median: 28, min: 26, max: 30,
      histogram: [{ clicks: 26, count: 1 }, { clicks: 30, count: 1 }], forecast: null, kill_seconds: 2, killed: 2,
      kill_self: 2, kill_other: 0, escaped: 1, uncertain: 0, payout: null,
    },
    {
      class_name: '狮子', kind: 'boss', taps: 20, tap_split: { killed: 12, stolen: 0, escaped: 0, uncertain: 8 },
      samples: 1, mode: 12, mode_share: 1, share_of_samples: 0.0588, mean: 12, median: 12, min: 12, max: 12,
      histogram: [{ clicks: 12, count: 1 }], forecast: null, kill_seconds: 2, killed: 1, kill_self: 1, kill_other: 0,
      escaped: 0, uncertain: 1, payout: null,
    },
    {
      class_name: '小狗', kind: 'small', taps: 6, tap_split: { killed: 0, stolen: 0, escaped: 6, uncertain: 0 },
      samples: 0, mode: null, mode_share: null, share_of_samples: 0, mean: null, median: null, min: null, max: null,
      histogram: [], forecast: null, kill_seconds: null, killed: 0, kill_self: 0, kill_other: 0, escaped: 1,
      uncertain: 0, payout: null,
    },
  ],
  total_samples: 17, total_moles: 23, reasons: { boss_unresolved: 1, frame_gap: 1, vanished_early: 1 },
  summary: { sessions: 1, seconds: 74.5, first_tap_ms: -30300 },
}

/** 这一场的每一只，最新的在前（真后端一次给 50 只，这里一页就是全部）。 */
export const WHACK_EVENTS: readonly WhackEventWire[] = [
  {
    id: 23, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 3,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -64800, last_click_ms: -62800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 2,
  },
  {
    id: 22, session_id: 1, slot: -3, class_name: '白熊', vote_share: 0.9, votes: { '白熊': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'escaped', reason: null, effect_class: null, effect_role: null, clicks: 30,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -61800, last_click_ms: -32800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: null, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 21, session_id: 1, slot: 3, class_name: '鼹鼠', vote_share: 0.9, votes: { '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 2,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -58800, last_click_ms: -57800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 3,
  },
  {
    id: 20, session_id: 1, slot: -1, class_name: '狮子', vote_share: 0.9, votes: { '狮子': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'uncertain', reason: 'boss_unresolved', effect_class: null, effect_role: null, clicks: 8,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -55800, last_click_ms: -48800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: null, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 19, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 3,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -52800, last_click_ms: -50800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 2,
  },
  {
    id: 18, session_id: 1, slot: 3, class_name: '鼹鼠', vote_share: 0.9, votes: { '鼹鼠': 1 }, frames: 10,
    outcome: 'uncertain', reason: 'vanished_early', effect_class: null, effect_role: null, clicks: 1,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -49800, last_click_ms: -49800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: null, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 17, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 5,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -46800, last_click_ms: -42800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 2,
  },
  {
    id: 16, session_id: 1, slot: -3, class_name: '白熊', vote_share: 0.9, votes: { '白熊': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 26,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -43800, last_click_ms: -18800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 15, session_id: 1, slot: 3, class_name: '鼹鼠', vote_share: 0.9, votes: { '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 3,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -40800, last_click_ms: -38800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 3,
  },
  {
    id: 14, session_id: 1, slot: 3, class_name: '小狗', vote_share: 0.9, votes: { '小狗': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'escaped', reason: null, effect_class: null, effect_role: null, clicks: 6,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -37800, last_click_ms: -32800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: null, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 13, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 3,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -34800, last_click_ms: -32800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 2,
  },
  {
    id: 12, session_id: 1, slot: 3, class_name: '鼹鼠', vote_share: 0.9, votes: { '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 2,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -31800, last_click_ms: -30800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 3,
  },
  {
    id: 11, session_id: 1, slot: -1, class_name: '狮子', vote_share: 0.9, votes: { '狮子': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 12,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -28800, last_click_ms: -17800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 10, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 3,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -25800, last_click_ms: -23800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 2,
  },
  {
    id: 9, session_id: 1, slot: 3, class_name: '鼹鼠', vote_share: 0.9, votes: { '鼹鼠': 1 }, frames: 10,
    outcome: 'uncertain', reason: 'frame_gap', effect_class: null, effect_role: null, clicks: 9,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -22800, last_click_ms: -14800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: null, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 8, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪被抢', effect_role: 'kill_other', clicks: 7,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -19800, last_click_ms: -13800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 7, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 2,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -16800, last_click_ms: -15800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 2,
  },
  {
    id: 6, session_id: 1, slot: -3, class_name: '白熊', vote_share: 0.9, votes: { '白熊': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 30,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -13800, last_click_ms: 15200,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 5, session_id: 1, slot: 3, class_name: '鼹鼠', vote_share: 0.9, votes: { '鼹鼠': 1 }, frames: 10,
    outcome: 'escaped', reason: null, effect_class: null, effect_role: null, clicks: 5,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -10800, last_click_ms: -6800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: null, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: null,
  },
  {
    id: 4, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 4,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -7800, last_click_ms: -4800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 2,
  },
  {
    id: 3, session_id: 1, slot: 3, class_name: '鼹鼠', vote_share: 0.9, votes: { '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 2,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -4800, last_click_ms: -3800,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 3,
  },
  {
    id: 2, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 3,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: -1800, last_click_ms: 200,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 2,
  },
  {
    id: 1, session_id: 1, slot: 3, class_name: '老鼠', vote_share: 0.9, votes: { '老鼠': 9, '鼹鼠': 1 }, frames: 10,
    outcome: 'killed', reason: null, effect_class: '小怪打掉', effect_role: 'kill_self', clicks: 3,
    created_at: '2026-12-14T02:36:17-07:00', confirm_ms: 100, first_click_ms: 1200, last_click_ms: 3200,
    last_seen_ms: 2000, vanish_ms: 2050, effect_ms: 2400, decided_ms: 2800,
    keyframes: { appear: null, last: null, effect: null }, reward: null, reward_stake: null, payout: 2,
  },
]
