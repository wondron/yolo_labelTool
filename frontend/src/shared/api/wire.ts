/** The JSON the backend sends and accepts (backend/app/schemas). Read responses through shared/lib/parse. */

export interface ErrorResponseWire {
  ok: false
  error: string
  detail: string
  trace_id: string
}

// -- /api/workspace -----------------------------------------------------------------------

export interface VideoLimitsWire {
  extensions: string[]
  max_video_bytes: number
  max_frames_per_video: number
  default_interval_seconds: number
  min_interval_seconds: number
  max_interval_seconds: number
}

export interface WorkspaceResponseWire {
  ok: true
  path: string
  available: boolean
  problem: string | null
  free_bytes: number | null
  limits: VideoLimitsWire
}

// -- /api/classes -------------------------------------------------------------------------

export interface ClassItemWire {
  id: number
  name: string
}

export interface ClassListResponseWire {
  ok: true
  classes: ClassItemWire[]
}

export interface ClassUsageResponseWire {
  ok: true
  boxes: Record<string, number>
}

// -- /api/videos --------------------------------------------------------------------------

export type VideoStatusWire = 'queued' | 'extracting' | 'ready' | 'failed' | 'interrupted'

export interface VideoItemWire {
  key: string
  name: string
  size_bytes: number
  width: number
  height: number
  fps: number
  duration_seconds: number
  interval_seconds: number
  imported_at: string
  status: VideoStatusWire
  progress: number
  added: number | null
  error: string | null
  warning: string | null
  frame_count: number
  done_count: number
  suggested_count: number
  skipped_count: number
  cover_index: number | null
  /**
   * whack_lowconf：打地鼠的低置信度截图；whack_uncertain：打地鼠记成不确定的动物的画面。都是每次点击一个，
   * 帧号是开始点击后的第几个 0.1 秒。whack_clip：打地鼠「保留数据」存下的片段。null：上传的视频。
   * 不为 null 的没有视频文件：size_bytes 是现有帧图像一共多大，删掉几张会跟着变小。
   */
  source?: 'whack_clip' | 'whack_lowconf' | 'whack_uncertain' | null
}

export interface VideoListResponseWire {
  ok: true
  videos: VideoItemWire[]
}

export interface VideoResponseWire {
  ok: true
  video: VideoItemWire
}

// -- /api/videos/{key}/frames ---------------------------------------------------------------

export type FrameStatusWire = 'pending' | 'suggested' | 'done' | 'skipped'

export interface FrameItemWire {
  index: number
  seconds: number
  status: FrameStatusWire
  has_boxes: boolean
  /**
   * 框用到的类别 id，升序、不重复；待确认的帧是模型建议里的。只有请求带 ?classes=true 才有（后端要逐个读标注
   * 文件），否则为 null。
   */
  class_ids: number[] | null
}

export interface FrameListResponseWire {
  ok: true
  frames: FrameItemWire[]
}

export interface BoxWire {
  class_id: number
  x1: number
  y1: number
  x2: number
  y2: number
  /** Only the boxes of a suggested frame have one. */
  confidence?: number | null
}

export interface AnnotationResponseWire {
  ok: true
  status: FrameStatusWire
  version: string
  boxes: BoxWire[]
}

export interface SaveAnnotationRequestWire {
  version: string
  status: FrameStatusWire
  boxes: BoxWire[]
}

/** POST /api/videos/{key}/frames/delete: images and labels go for good; frames already gone are ignored. */
export interface DeleteFramesRequestWire {
  indexes: number[]
}

export interface DeleteFramesResponseWire {
  ok: true
  /** How many of them were there. */
  deleted: number
  /** The video with its counts after deleting. */
  video: VideoItemWire
}

// -- /api/auto-label and /api/videos/{key}/suggestions ----------------------------------------

export type AutoLabelStatusWire = 'loading' | 'running' | 'finished' | 'cancelled' | 'failed'

export interface AutoLabelChoicesWire {
  model_path: string
  confidence: number
  class_map: Record<string, number>
}

export interface AutoLabelJobWire {
  status: AutoLabelStatusWire
  device: string | null
  video_keys: string[]
  total: number
  done: number
  labelled: number
  boxes: number
  error: string | null
}

export interface AutoLabelResponseWire {
  ok: true
  choices: AutoLabelChoicesWire
  job: AutoLabelJobWire | null
}

export interface ReadModelResponseWire {
  ok: true
  model_path: string
  classes: string[]
}

export interface StartAutoLabelRequestWire {
  model_path: string
  confidence: number
  video_keys: string[]
  class_map: Record<string, number>
}

export interface SuggestionsResponseWire {
  ok: true
  frames: number
}

/** POST /api/videos/{key}/frames/{index}/detect: one frame on request; nothing is written. */
export interface DetectFrameRequestWire {
  model_path: string
  confidence: number
  /** Classes without an entry get the model's class of the same name. */
  class_map: Record<string, number>
}

export interface DetectFrameResponseWire {
  ok: true
  model_path: string
  device: string
  boxes: BoxWire[]
}

// -- /api/label-check：标注质检 ------------------------------------------------------------------

export type LabelCheckStatusWire = 'loading' | 'running' | 'finished' | 'cancelled' | 'failed'

/**
 * 一处差异的种类。missing：模型找到了、标注里没有；extra：标注里有、模型没找到；class：位置对得上、类别不同；
 * shifted：同一类、有重叠但没对齐。
 */
export type LabelDifferenceWire = 'missing' | 'extra' | 'class' | 'shifted'

/** 一处差异现在怎么样了。open：还没处理；applied：按模型的把标注改了；kept：看过了，标注没错，不改。 */
export type LabelFixStateWire = 'open' | 'applied' | 'kept'

/**
 * 对一帧的几处差异做什么。apply：按模型的改标注（漏标的加上模型的框，多标的删掉标注的框，类别不同的改成模型说的
 * 类别，没对齐的换成模型的框）；keep：标注没错，不改；undo：撤销这两种。
 */
export type LabelFixActionWire = 'apply' | 'keep' | 'undo'

/** 页面先填上的设置：自动标注在这个保存位置上次用的模型（没有就是默认模型）。 */
export interface LabelCheckChoicesWire {
  model_path: string
  confidence: number
  iou: number
}

/** 一个类别：比过多少个它的标注框，各种差异各多少处。 */
export interface LabelCheckClassWire {
  class_id: number
  labels: number
  /** 模型找到了这一类、标注里没有 */
  missing: number
  /** 标注了这一类、模型没找到 */
  extra: number
  /** 标注是这一类、模型说是别的类 */
  wrong: number
  /** 标注和模型都是这一类、但框没对齐 */
  shifted: number
}

export interface LabelCheckJobWire {
  status: LabelCheckStatusWire
  /** GPU 或 CPU；模型加载完才有 */
  device: string | null
  model_path: string
  confidence: number
  iou: number
  video_keys: string[]
  /** 要比的帧数：所选视频里已标注的帧 */
  total: number
  done: number
  /** 其中和模型对不上的帧数 */
  differing: number
  /** 对不上的帧里，还有差异没处理的帧数（处理：按模型改了、标明不改，或在标注工作台改好了） */
  open: number
  /** 其中图片或标注文件读不出来、没有比的帧数 */
  unreadable: number
  /** 比过的标注框数 */
  boxes: number
  /** 模型里没有对应的类别：它们的标注框没有比 */
  skipped_class_ids: number[]
  skipped_boxes: number
  /** 检查时比出来的各种差异各多少处：之后处理了也不变 */
  counts: Record<LabelDifferenceWire, number>
  /** 只列出现过的类别 */
  classes: LabelCheckClassWire[]
  error: string | null
  started_at: string
  finished_at: string | null
}

export interface LabelCheckResponseWire {
  ok: true
  choices: LabelCheckChoicesWire
  /** 最近一次检查；后端重启后为 null */
  job: LabelCheckJobWire | null
}

/** POST /api/label-check：检查本身不写任何标注文件。 */
export interface StartLabelCheckRequestWire {
  model_path: string
  confidence: number
  /** 标注的框和模型的框重叠（IoU）到这个程度才算对上了 */
  iou: number
  video_keys: string[]
}

export interface LabelCheckDifferenceWire {
  /** 这一处在这一帧里的编号：处理时用它指这一处，这一帧重新比过也不变 */
  id: number
  state: LabelFixStateWire
  kind: LabelDifferenceWire
  /** 标注的框；missing 时为 null */
  label: BoxWire | null
  /** 模型的框，带置信度；extra 时为 null */
  found: BoxWire | null
  /** 两个框的重叠；只有一个框时为 null */
  iou: number | null
}

export interface LabelCheckFrameWire {
  video_key: string
  index: number
  /** 这一帧差多少：各处差异的分量之和；列表按它从大到小排 */
  score: number
  /** 检查之后这一帧的标注变过（在结果页上按模型改的，或在别处改的）：differences 是按现在的标注重新比出来的 */
  changed: boolean
  /** 这一帧不再是已标注的帧（删掉了、跳过了，或标注文件读不出来）：没有可处理的，differences 为空 */
  gone: boolean
  /** 现在还差着的（open、kept）和按模型改过的（applied）；在别处改好了的那几处不再列，所以可能是空的 */
  differences: LabelCheckDifferenceWire[]
}

/**
 * GET /api/label-check/frames：有差异的帧，差得多的在前。顺序和 kind、class_id、video_key 的筛选看检查时比出来的
 * 差异：处理过的帧留在原来的位置；open_only=true 只列还有差异没处理的。
 */
export interface LabelCheckFramesResponseWire {
  ok: true
  /** 符合筛选的帧数 */
  total: number
  offset: number
  /** 对不上的帧里现在还有差异没处理的帧数（不管筛选）；这一页的帧刚重新比过，比 job.open 新 */
  open: number
  frames: LabelCheckFrameWire[]
}

/**
 * POST /api/label-check/frames/{key}/{index}：在结果页上处理一帧的几处差异。apply 和撤销 apply 会改这一帧的标注
 * 文件；keep 只记在这次检查的结果里。differences 不给：这一帧里能做这个动作的每一处。
 */
export interface ChangeLabelCheckFrameRequestWire {
  action: LabelFixActionWire
  differences?: number[] | null
}

export interface LabelCheckFrameResponseWire {
  ok: true
  /** 这一帧现在的样子 */
  frame: LabelCheckFrameWire
  /** 这次检查现在的汇总（open 变了） */
  job: LabelCheckJobWire
}

// -- /api/dataset ---------------------------------------------------------------------------

export type SplitModeWire = 'time' | 'video' | 'random'

export interface BuildDatasetRequestWire {
  video_keys: string[]
  split: SplitModeWire
  val_ratio: number
}

export interface SplitStatsWire {
  images: number
  backgrounds: number
  boxes: number
}

export interface DatasetClassWire {
  id: number
  name: string
  train: number
  val: number
}

export interface BuildDatasetResponseWire {
  ok: true
  yaml_path: string
  train: SplitStatsWire
  val: SplitStatsWire
  classes: DatasetClassWire[]
}

// -- /api/train-export ----------------------------------------------------------------------

export type TrainExportKindWire = 'train' | 'export'
export type TrainExportStatusWire = 'starting' | 'running' | 'cancelling' | 'finished' | 'cancelled' | 'failed'

export interface TrainExportDefaultsWire {
  default_data_path: string
  default_project: string
  default_pretrained_weights: string | null
  default_model_path: string
}

export interface TrainExportJobWire {
  id: string
  kind: TrainExportKindWire
  status: TrainExportStatusWire
  current_epoch: number | null
  total_epochs: number | null
  metrics_note: string | null
  error: string | null
  data_path: string | null
  run_dir: string | null
  best_pt_path: string | null
  last_pt_path: string | null
  onnx_path: string | null
  used_weights_path: string | null
  log_tail: string[]
  log_line_count: number
  log_truncated: boolean
}

export interface TrainExportStatusResponseWire {
  ok: true
  defaults: TrainExportDefaultsWire
  job: TrainExportJobWire | null
}

export interface TrainExportJobResponseWire {
  ok: true
  job: TrainExportJobWire | null
}

export interface StartTrainRequestWire {
  data: string
  epochs: number
  device: string
  model?: string | null
  imgsz: number
  batch?: number | null
  /** Ignored by the server (fixed runs/train); omit from new clients. */
  name?: string
  /** Ignored by the server (fixed runs); omit from new clients. */
  project?: string | null
  /** Ignored by the server (always overwrite); omit from new clients. */
  exist_ok?: boolean
}

export interface StartExportRequestWire {
  model?: string | null
  imgsz: number
  simplify: boolean
}

export interface ApplyDefaultOnnxRequestWire {
  onnx_path: string
  update_workspace_model_path?: boolean
}

export interface ApplyDefaultOnnxResponseWire {
  ok: true
  default_model_path: string
  backup_path: string | null
  workspace_model_path: string | null
}

// --- Video detect demo (`/api/video-detect*`) ---

export type VideoDetectJobStatusWire =
  | 'starting'
  | 'running'
  | 'cancelling'
  | 'finished'
  | 'cancelled'
  | 'failed'

export type VideoDetectDefaultsWire = {
  model_source: 'default'
  model_name: string
  confidence: number
  max_video_bytes: number
  extensions: string[]
}

export type VideoDetectSourceWire = {
  id: string
  name: string
  size_bytes: number
  width: number
  height: number
  fps: number
  duration_seconds: number
}

export type VideoDetectJobWire = {
  id: string
  status: VideoDetectJobStatusWire
  current_frame: number | null
  total_frames: number | null
  boxes_total: number
  error: string | null
  source_id: string
  source_name: string
  model_source: 'default' | 'custom'
  model_name: string
  confidence: number
  device: string | null
  result_ready: boolean
  result_name: string | null
  result_media_type: string | null
  result_url: string | null
  download_url: string | null
  log_tail: string[]
  log_line_count: number
  log_truncated: boolean
}

export type VideoDetectStatusWire = {
  ok: true
  defaults: VideoDetectDefaultsWire
  source: VideoDetectSourceWire | null
  job: VideoDetectJobWire | null
}

export type VideoDetectSourceResponseWire = {
  ok: true
  source: VideoDetectSourceWire
}

export type VideoDetectSourceDeleteWire = {
  ok: true
  deleted: string | null
}

export type VideoDetectJobResponseWire = {
  ok: true
  job: VideoDetectJobWire | null
}

export type VideoDetectStartRequestWire = {
  source_id: string
  confidence?: number | null
  model_path?: string | null
}

// --- Whack-a-mole (`/api/whack*`) ---

/**
 * What a detected class does: a small mole to tap, a boss to tap (three holes), not to tap, a small mole's
 * effect (小怪打掉 / 小怪被抢), a boss's (X打掉: knocked down; X奖励: ours; 白熊被抢: stolen), a bonus that comes at
 * random (钥匙奖励: no taps while it shows), nothing.
 */
export type WhackClassRoleWire =
  | 'mole' | 'boss' | 'skip' | 'kill_self' | 'kill_other' | 'boss_hit' | 'boss_reward' | 'boss_stolen' | 'bonus'
  | 'ignore'
/** killed covers both 打掉 and 被抢 (told apart by the effect role); escaped is 超时. */
export type WhackOutcomeWire = 'killed' | 'escaped' | 'uncertain'
/** Of a killed mole: kill_self 打掉 (ours), kill_other 被抢. */
export type WhackEffectRoleWire = 'kill_self' | 'kill_other'
/** The four results as the events filter takes them: killed is 打掉 only. */
export type WhackResultWire = 'killed' | 'stolen' | 'escaped' | 'uncertain'
export type WhackHoleStateWire = 'empty' | 'confirmed' | 'hitting' | 'beaten' | 'ended' | 'cooldown'
export type WhackKeyframeModeWire = 'all' | 'uncertain' | 'none'

/** 「不确定的画面」可以选的原因：一只动物记成不确定的原因，和后端 config.UNCERTAIN_REASONS 一样。 */
export type WhackUncertainReasonWire =
  | 'vanished_early' | 'type_unclear' | 'stood_up' | 'boss_unresolved' | 'contested_effect' | 'no_clicks' | 'hidden'
  | 'scene_change' | 'frame_gap' | 'max_clicks' | 'tap_failed' | 'tap_blocked' | 'started_midway' | 'stopped' | 'left'
export type WhackEffectFilterWire = 'all' | 'kill_self' | 'kill_other'
export type WhackEngineStateWire = 'idle' | 'connecting' | 'connected' | 'error'
export type WhackCalibrationStatusWire = 'running' | 'computing' | 'done' | 'failed'
/** The stakes the game has. */
export type WhackStakeValueWire = 100 | 1000 | 10000 | 50000 | 100000 | 200000
/** arrows: the arrows beside the stake, a step a tap; panel: the stake opens a panel, the stake wanted is tapped there. */
export type WhackStakeMethodWire = 'arrows' | 'panel'
/**
 * Why 自动倍率 wants the stake it wants. off: switched off; idle: not tapping; misfit: the picture is of another
 * shape than the one the controls were measured on; others: somebody else is at the table; unsure: not known yet
 * whether somebody is; quiet: alone, no boss up; boss: alone with a boss up; poor: the same, but the balance does
 * not allow the boss stake (or cannot be read)；dragon：龙头在场，用打龙头的倍率，不看桌上有没有别人（自动倍率关着
 * 时也是）；back：自动倍率关着，龙头走了，调回它出来之前游戏里的倍率。
 */
export type WhackStakeWhyWire =
  | 'off' | 'misfit' | 'idle' | 'others' | 'unsure' | 'quiet' | 'boss' | 'poor' | 'dragon' | 'back'
/** What is tapped at the stake the game shows. */
export type WhackStakeTapsWire = 'all' | 'bosses' | 'nothing'
/** auto: 自动倍率; manual: asked for on the page; restore: back to the low stake once tapping is over. */
export type WhackStakeOriginWire = 'auto' | 'manual' | 'restore'

export type WhackConfigWire = {
  confidence: number
  effect_confidence: number
  tap_interval_ms: number
  hole_interval_ms: number
  press_ms: number
  max_clicks_per_mole: number
  /** A boss takes many more taps than a small mole: a limit of its own. */
  max_clicks_per_boss: number
  /** 龙头（「龙」的横幅之后进场的那条龙）单独一个上限。 */
  max_clicks_per_dragon: number
  /**
   * 自动停止：本次点击里，我们打掉的大怪读到的倍数之和减去点在大怪上的下数，达到这个数就停止点击（和按「停止」一样）；
   * 0：不自动停。
   */
  stop_profit: number
  /** 自动停止：点击满多少分钟就停；0：不按时间停。 */
  stop_minutes: number
  /** 自动停止：余额比本金（开始点击后第一次读到的余额）多出多少万就停；0：不用这一条。 */
  stop_gain_wan: number
  /** 自动停止：余额比本金多出本金的百分之多少就停；0：不用这一条。 */
  stop_gain_pct: number
  /** 自动停止：余额比本金少了多少万就停；0：不用这一条。 */
  stop_loss_wan: number
  /** 自动停止：余额比本金少了本金的百分之多少就停；0：不用这一条。 */
  stop_loss_pct: number
  /**
   * 自动停止：余额比这个号今天的起点（北京时间零点起第一次读到的余额，同一个号今天的几场合起来算）多出多少万就停；
   * 0：不用这一条。
   */
  day_gain_wan: number
  /**
   * 自动停止：这个号今天的净亏再点一下就到多少万时停，会让净亏到它的点击不发；设了它又读不了余额时不让开始点击；
   * 0：不用这一条。
   */
  day_loss_wan: number
  appear_frames: number
  appear_ms: number
  vanish_frames: number
  vanish_ms: number
  switch_frames: number
  switch_ms: number
  cooldown_ms: number
  effect_wait_ms: number
  effect_lead_ms: number
  effect_margin: number
  reward_wait_ms: number
  /** 白熊、龙龟的奖励后面没有结算页，赢了多少写在头像旁的「白熊龙龟结算」上；模型不认识这一类时，我们打掉的这两种按这个倍数记；0：不记。 */
  plain_payout: number
  /** Gone no earlier than this before its lifetime is up, and no kill effect: timed out. */
  life_tolerance_ms: number
  /** 「龙」（强敌来袭）出现后，场上的动物最多再停留这么久；本来剩得更少的照旧。 */
  dragon_stay_ms: number
  min_vote_share: number
  max_frame_gap_ms: number
  stale_frame_ms: number
  scene_change_holes: number
  scene_change_ms: number
  keyframes: WhackKeyframeModeWire
  preview_fps: number
  /** 保留数据: how many seconds of the screen are kept in memory. */
  clip_seconds: number
  /** 保留数据: how many frames of each second. */
  clip_fps: number
  /**
   * 低置信度截图: while tapping, a frame with a box of confidence lowconf_min up to (not including) lowconf_max is
   * kept in the save directory, a video per session, the model's boxes as suggestions.
   */
  lowconf: boolean
  lowconf_min: number
  lowconf_max: number
  /** At most one frame every this many seconds. */
  lowconf_gap_s: number
  /** At most this many frames of a session. */
  lowconf_max_frames: number
  /**
   * 低置信度截图不看这些类型（类别名）：它们的框落在区间里不算拿不准，只有它们拿不准的画面不存，也不占间隔和张数的
   * 名额；因为别的类型存下的画面里，它们的框照样是待确认的标注。
   */
  lowconf_skip_classes: string[]
  /**
   * 不确定的画面：点击时，记成不确定、原因在 uncertain_reasons 里的动物，它的原始画面（不带框：第一帧没看到它的
   * 那一张、确认出现时的那一张，带特效的再加特效那一张）自动放进保存位置，每次点击一个视频，不带标注。
   * 和 keyframes 各管各的。
   */
  uncertain_frames: boolean
  /** 不确定的画面：每次点击最多放几张（点击时放的；「把记录里的放进来」不算在内）。 */
  uncertain_max_frames: number
  /** 不确定的画面：只放这些原因的；点击时和「把记录里的放进来」都按它。 */
  uncertain_reasons: WhackUncertainReasonWire[]
  /**
   * 自动倍率: while tapping, the game's stake is kept at stake_low, and raised to stake_boss while we are alone
   * at the table with a boss up.
   */
  stake_auto: boolean
  stake_low: WhackStakeValueWire
  /** Not below stake_low. */
  stake_boss: WhackStakeValueWire
  /** 龙头在场时的倍率，不看桌上有没有别人，自动倍率关着时也用它；和 stake_low 谁高谁低都行。 */
  stake_dragon: WhackStakeValueWire
  /** The balance has to be this many times a stake for it to be played at. */
  stake_bankroll: number
  /**
   * 追分：离最近的一条「赚了就停」还差的金币够得上「倍率 × 这个数」的最高一档，就是独自打大怪时的倍率（不低于
   * stake_boss）；0：不用，一直是 stake_boss。
   */
  stake_chase: number
  stake_method: WhackStakeMethodWire
  class_roles: Record<string, WhackClassRoleWire>
  /** By class name: how long an animal of it stays up when nobody knocks it out (ms); 0: not known. */
  class_life_ms: Record<string, number>
  /** 按类别名：这类大怪从第一次被看到起等多少毫秒才点它；0：一出来就点。 */
  class_wait_ms: Record<string, number>
}

/**
 * PUT /api/whack/config：只传要改的；class_roles、class_life_ms、class_wait_ms 整张替换（没列出的类别用默认的
 * 作用、出场时长和出来后先等的时间）。uncertain_reasons 也整张替换（给空的就是哪种原因都不放），lowconf_skip_classes
 * 也是（给空的就是每一类都看）。
 */
export type WhackConfigPatchWire = Partial<WhackConfigWire>

export type WhackClassWire = {
  id: number
  name: string
  role: WhackClassRoleWire
  /** Its lifetime (ms); 0: not known. */
  life_ms: number
}

export type WhackConfigResponseWire = {
  ok: true
  config: WhackConfigWire
  defaults: WhackConfigWire
  /** [min, max] of each numeric tunable. */
  limits: Record<string, [number, number]>
  classes: WhackClassWire[]
}

/** Where a mole of the hole stands (bottom middle of its box), as fractions of the frame. */
export type WhackHolePointWire = {
  x: number
  y: number
}

export type WhackHolesWire = {
  frame_width: number
  frame_height: number
  /** In frame heights. */
  radius: number
  /** The hole number is the index. */
  points: WhackHolePointWire[]
  /**
   * The places a boss can stand, each the holes it covers. Left out when saving: kept while the number of
   * holes stays, else the defaults (1·4·5 / 2·5·6 / 3·6·7 for 10 holes, none otherwise), and the holes are
   * numbered left to right, top to bottom.
   */
  boss_regions?: number[][]
}

export type WhackFrameSizeWire = {
  width: number
  height: number
}

export type WhackHolesResponseWire = {
  ok: true
  holes: WhackHolesWire
  is_default: boolean
  frame: WhackFrameSizeWire | null
  matches_frame: boolean | null
}

export type WhackCalibrateRequestWire = {
  seconds?: number
}

export type WhackConnectRequestWire = {
  serial?: string | null
  model_path?: string | null
}

export type WhackDeviceEntryWire = {
  serial: string
  state: string
  transport: 'usb' | 'tcp'
  model: string | null
  product: string | null
}

export type WhackScrcpyServerWire = {
  version: string
  source: string
}

export type WhackDevicesResponseWire = {
  ok: true
  adb: boolean
  adb_error: string | null
  devices: WhackDeviceEntryWire[]
  connected_serial: string | null
  scrcpy_server: WhackScrcpyServerWire | null
  scrcpy_error: string | null
}

export type WhackDeviceInfoWire = {
  serial?: string | null
  name?: string | null
  label?: string | null
  width?: number | null
  height?: number | null
  fps?: number | null
  frames?: number | null
  decode_errors?: number | null
  server_version?: string | null
  server_source?: string | null
}

export type WhackModelInfoWire = {
  name: string
  device: string
  classes: number
}

export type WhackLoopInfoWire = {
  fps: number
  detect_ms: number
  frame_age_ms: number
  frames: number
  taps: number
  tap_errors: number
  pending: number
  orphan_effects: number
}

export type WhackSessionWire = {
  id: number
  started_at: string
  ended_at: string | null
  elapsed_s: number
  taps: number
  /** 打掉 (ours) */
  killed: number
  /** 被抢 */
  stolen: number
  /** 超时 */
  escaped: number
  uncertain: number
  /**
   * 击打数：点在大怪上实际扣了钱的下数（扣的钱 ÷ 倍率，后端按余额对出来；对不出来的、刚点出去还在等余额的
   * 按扣了钱算）。只算大怪，龙头、小怪不算。旧后端没有；不报 boss_sent 的后端，这里是发出去的下数（龙头也算在里面）
   */
  boss_taps?: number
  /** 点在大怪上发出去的下数；减去 boss_taps 是没扣钱的。旧后端没有 */
  boss_sent?: number
  /** boss_taps 里从余额上对不出来、按发出去算的下数（和小怪同一档点的、倍率不知道的、扣的钱被奖励盖住的）。旧后端没有 */
  boss_unread?: number
  /** 我们打掉的大怪（奖励是我们的，记成不确定的也算；龙头不算）；旧后端没有 */
  boss_kills?: number
  /** 其中读到了倍数的；旧后端没有 */
  boss_paid?: number
  /** 它们的倍数之和；减去 boss_taps 是大怪赚了多少个倍率。旧后端没有 */
  boss_payout?: number
  /** 本金：开始点击后第一次读到的余额；还没读到为 null。旧后端没有 */
  balance_start?: number | null
  /** 点击期间最近读到的余额（停止后是停止时的）；还没读到为 null。旧后端没有 */
  balance?: number | null
  /**
   * 这个号今天（北京时间）的起点：当日赚、亏多少就停和它比。没换号、或者本金接得上今天更早某一场结束时的余额，就是
   * 今天最早那一场开头的余额；点着点着过了零点，换成那时的余额；还没读到余额为 null。旧后端没有
   */
  day_start?: number | null
  /** day_start 是今天哪一场开头的余额；null：就是这一场的。旧后端没有 */
  day_first?: number | null
  /** day_start 是零点那一刻的余额（那一场零点前就开始了）。旧后端没有 */
  day_midnight?: boolean
}

export type WhackSlotWire = {
  /**
   * Hole number from 0; a boss place -2, -3 … in the order of the boss regions; -1 every boss when there are none.
   * -100：龙头的槽位（模型认识「龙头」这一类才有），它不站在哪个位置上。
   */
  slot: number
  /** A hole: itself; a boss place: the holes it covers；龙头的槽位：空。 */
  holes: number[]
  state: WhackHoleStateWire
  class_name: string | null
  clicks: number
  confidence: number | null
  last_outcome: WhackOutcomeWire | null
  last_effect_role: WhackEffectRoleWire | null
  last_class_name: string | null
  last_clicks: number | null
}

export type WhackRegionWire = {
  slot: number
  holes: number[]
}

/** The holes (fractions of the frame, the hole number is the index) and the boss places, to draw the board. */
export type WhackLayoutWire = {
  points: WhackHolePointWire[]
  regions: WhackRegionWire[]
}

export type WhackRecentWire = {
  id: number | null
  session_id: number
  slot: number
  class_name: string | null
  outcome: WhackOutcomeWire
  reason: string | null
  clicks: number
  effect_class: string | null
  effect_role: WhackEffectRoleWire | null
  at: string
  /** 我们打掉的大怪：结算页上读到的赢得的金币；还没读到、或没有结算页时为 null。这三项旧后端没有。 */
  reward?: number | null
  /** 打倒它时的倍率。 */
  reward_stake?: number | null
  /** 倍数：reward ÷ reward_stake；白熊、龙龟按默认倍数；我们打掉的小怪是它固定的倍数（旧后端没有）。 */
  payout?: number | null
}

/** 一次随机奖励（「钥匙奖励」）：钥匙飞过，接着是宝库开奖，最后是写着开出多少的「奖励结算」。 */
export type WhackBonusWire = {
  /** 它的记录；没能写进数据库时为 null。 */
  id: number | null
  session_id: number
  /** 模型的类别名：钥匙奖励。 */
  class_name: string
  at: string
  /** 那时的倍率：最后一下点击的（钥匙是一下攻击带来的）；没读到时为 null。 */
  stake: number | null
  /** 宝库开出的金币，结算牌子上读到的；还没读到或没读出来时为 null。 */
  reward: number | null
  /** 倍数：reward ÷ stake。 */
  payout: number | null
}

export type WhackCalibrationWire = {
  status: WhackCalibrationStatusWire
  seconds: number
  elapsed_s: number
  frames: number
  samples: number
  holes: number | null
  error: string | null
}

/** 保留数据: the frames in memory now; kept after disconnecting, emptied by saving them. */
export type WhackClipWire = {
  frames: number
  /** The time they cover. */
  seconds: number
  bytes: number
  /** The settings clip_seconds and clip_fps. */
  keep_seconds: number
  fps: number
}

/** 低置信度截图 of the latest session that kept any (the one under way, else the one before). */
export type WhackLowconfWire = {
  /** null: none kept since the backend started. */
  session_id: number | null
  saved: number
  /** lowconf_max_frames reached: no more of this session. */
  full: boolean
  video_key: string | null
  video_name: string | null
  /** Picked but not written: the disk too slow, or no save directory. */
  dropped: number
  /** Why the latest one was not written; cleared by the next one that is. */
  error: string | null
}

/** POST /api/whack/clip: the frames in memory became a video of the save directory. */
export type WhackClipResponseWire = {
  ok: true
  video: VideoItemWire
  frames: number
  seconds: number
}

// 动作和触发条件（/api/whack/flows；接口里动作叫 flow）：动作是设备上的一串固定操作，触发条件说明什么时候自动执行它

/**
 * seen：看到 classes 之一；absent：classes 都看不到（没列：看不到任何动物）；players：桌上有别的玩家；
 * alone：桌上只有自己；player_stake / stake / balance：别的玩家的倍率 / 自己的倍率 / 自己的余额和 value 相比满足 op。
 */
export type WhackFlowConditionKindWire = 'seen' | 'absent' | 'players' | 'alone' | 'player_stake' | 'stake' | 'balance'
/** 至少、至多、等于、不等于 */
export type WhackFlowComparisonWire = 'gte' | 'lte' | 'eq' | 'ne'
export type WhackFlowStepKindWire = 'tap' | 'swipe' | 'back' | 'wait' | 'wait_for'
export type WhackFlowOnTimeoutWire = 'next' | 'stop'

/** 每个字段都会发回来；某一种用不到的保持默认值。 */
export type WhackFlowConditionWire = {
  kind: WhackFlowConditionKindWire
  /** seen、absent */
  classes: string[]
  confidence: number
  /** player_stake、stake、balance */
  op: WhackFlowComparisonWire
  value: number
}

/** 它的条件全部满足并持续 hold_ms 时执行 flow_id 这个动作；动作执行完后它休息 cooldown_ms。 */
export type WhackFlowTriggerWire = {
  id: string
  flow_id: string
  enabled: boolean
  conditions: WhackFlowConditionWire[]
  hold_ms: number
  cooldown_ms: number
  /** 条件一直满足时只执行一次：要等条件不满足（持续 hold_ms）之后再满足才再执行。旧后端没有这一项。 */
  once?: boolean
}

/** Every field is always sent back; those a kind does not use are at their defaults. */
export type WhackFlowStepWire = {
  kind: WhackFlowStepKindWire
  /** tap, swipe: where (from), fractions of the frame */
  x: number
  y: number
  /** swipe: to */
  x2: number
  y2: number
  /** tap: held (0: press_ms); swipe: how long; wait: how long; wait_for: at most */
  ms: number
  /** wait_for */
  classes: string[]
  gone: boolean
  on_timeout: WhackFlowOnTimeoutWire
  note: string
}

export type WhackFlowWire = {
  id: string
  name: string
  steps: WhackFlowStepWire[]
  leaves_board: boolean
  /** The frame the points were picked on; null: not checked. */
  frame_width: number | null
  frame_height: number | null
  /** 实时画面上它的快捷按钮摆在哪里（画面的比例）；null：不放 */
  button: { x: number; y: number } | null
}

/** GET and PUT /api/whack/flows */
export type WhackFlowsResponseWire = {
  ok: true
  flows: WhackFlowWire[]
  triggers: WhackFlowTriggerWire[]
}

/** PUT /api/whack/flows：整份；触发条件的顺序就是同时到期时的先后。 */
export type WhackFlowsBodyWire = {
  flows: WhackFlowWire[]
  triggers: WhackFlowTriggerWire[]
}

/** POST /api/whack/operate */
export type WhackOperateRequestWire = {
  kind: 'tap' | 'swipe' | 'back'
  x?: number
  y?: number
  x2?: number
  y2?: number
  ms?: number
}

export type WhackFlowRunWire = {
  flow_id: string
  name: string
  trigger: 'auto' | 'manual'
  /** auto：启动它的触发条件 */
  trigger_id?: string | null
  /** waiting: for the tap under way */
  status: 'waiting' | 'running'
  leaves_board: boolean
  /** from 0 */
  step: number
  steps: number
  step_kind: WhackFlowStepKindWire
  step_note: string | null
  elapsed_s: number
  cancelling: boolean
}

export type WhackFlowLogWire = {
  flow_id: string
  name: string
  trigger: 'auto' | 'manual'
  /** auto：启动它的触发条件 */
  trigger_id?: string | null
  status: 'done' | 'cancelled' | 'failed'
  error: string | null
  started_at: string
  elapsed_s: number
  steps_done: number
  steps: number
}

/** 一个触发条件现在的情况。 */
export type WhackTriggerStateWire = {
  id: string
  /** 最新一帧上它的条件满不满足（不看持续多久、启用没有）；null：看不出来，或没有连接 */
  holds: boolean | null
  /** 冷却还剩几秒；0：不在冷却 */
  rest_s: number
  /** 只执行一次的已经执行过，在等条件变化。旧后端没有这一项。 */
  spent?: boolean
}

/** A change of the stake ordered or under way: no mole is tapped meanwhile. */
export type WhackStakeChangeWire = {
  target: number
  origin: WhackStakeOriginWire
  method: WhackStakeMethodWire
  /** waiting: for the tap under way to be done. */
  status: 'waiting' | 'running'
  /** Taps on the game's controls so far. */
  taps: number
  elapsed_s: number
  cancelling: boolean
}

export type WhackStakeLogWire = {
  target: number
  origin: WhackStakeOriginWire
  method: WhackStakeMethodWire
  /** The panel did not do it: the arrows were used after all. */
  fell_back: boolean
  status: 'done' | 'cancelled' | 'failed'
  error: string | null
  started_at: string
  elapsed_s: number
  taps: number
  /** The stake read when it started, and once it was done (null when it was not). */
  before: number | null
  after: number | null
}

/** 倍率: what the game's own controls show, read off every frame while connected, and what 自动倍率 makes of it. */
export type WhackStakeWire = {
  /** The digits it reads with are loaded; false: nothing can be read. */
  ready: boolean
  /** The setting stake_auto. */
  auto: boolean
  /** The game's stakes, lowest first. */
  stakes: number[]
  /** The layout of the controls has the panel: it can be used to change the stake. */
  panel: boolean
  /** The size of the picture the controls were measured on; one of another shape cannot be read. */
  layout_width: number
  layout_height: number
  /** The picture has that shape; null while not connected. */
  fits: boolean | null
  /** The game's stake; null when it cannot be read (or was just changed and not read again). */
  current: number | null
  /** current can be gone by: seen in the last two seconds, and the latest frame shows no other. */
  sure: boolean
  /** The latest frame shows a stake: the controls are in sight. */
  seen: boolean
  /** The stake 自动倍率 plays at now; null while it leaves the stake alone. */
  wanted: number | null
  why: WhackStakeWhyWire
  /** null: 自动倍率 leaves the stake alone, everything is tapped as ever. */
  taps: WhackStakeTapsWire | null
  /** How many others are at the table; null: not known yet. */
  others: number | null
  /** The stake of whoever sits in each of the other seats; null for an empty one. */
  seats: (number | null)[]
  balance: number | null
  changing: WhackStakeChangeWire | null
  /** Why the latest change failed; gone once one works. */
  error: string | null
  /** Changes done since connecting. */
  changes: number
  /** The latest changes, newest first. */
  log: WhackStakeLogWire[]
}

/** POST /api/whack/stake: the stake set by hand, to see that the controls are where the layout says. */
export type WhackStakeRequestWire = {
  stake: number
  /** Omitted: the setting stake_method. */
  method?: WhackStakeMethodWire
}

/** GET /api/whack/status, and what /api/whack/ws pushes. */
export type WhackStatusWire = {
  ok: true
  state: WhackEngineStateWire
  error: string | null
  notice: string | null
  device: WhackDeviceInfoWire | null
  model: WhackModelInfoWire | null
  loop: WhackLoopInfoWire | null
  frame: WhackFrameSizeWire | null
  holes_match: boolean | null
  session: WhackSessionWire | null
  last_session: WhackSessionWire | null
  slots: WhackSlotWire[]
  /** A reward (a boss's, or a bonus such as the key) is on the screen: it takes no taps, so none are sent. */
  reward_showing: boolean
  /** 我们点过的大怪被打倒了，它的奖励还没出来（也还没判定被抢）：这期间不点。 */
  reward_due: boolean
  layout: WhackLayoutWire
  /** 最近判定的动物，最新的在前：小怪、大怪各最多 30 只。 */
  recent: WhackRecentWire[]
  /** 最近的随机奖励（钥匙），最新的在前，最多 30 次；旧后端没有。 */
  bonuses?: WhackBonusWire[]
  calibration: WhackCalibrationWire | null
  clip: WhackClipWire
  lowconf: WhackLowconfWire
  /** The flow ordered or running: no mole is tapped meanwhile. */
  flow: WhackFlowRunWire | null
  /** The flows run lately, newest first. */
  flow_runs: WhackFlowLogWire[]
  /** 每个触发条件现在的情况，顺序和 GET /api/whack/flows 的 triggers 相同 */
  triggers?: WhackTriggerStateWire[]
  stake: WhackStakeWire
  /** 现在设的自动停止（参数里的 stop_profit）；0：不自动停。旧后端没有 */
  stop_profit?: number
  /** 现在设的另外几种自动停止（参数里的同名项）；0：不用那一种。旧后端没有 */
  stop_minutes?: number
  stop_gain_wan?: number
  stop_gain_pct?: number
  stop_loss_wan?: number
  stop_loss_pct?: number
  /** 现在设的当日赚、亏多少万就停（和这个号今天的起点比）；0：不用那一种。旧后端没有 */
  day_gain_wan?: number
  day_loss_wan?: number
  store_error: string | null
}

export type WhackHistogramBinWire = {
  clicks: number
  count: number
}

/** small: 小怪 (recorded in a hole); boss: 大怪 (recorded in a boss place). */
export type WhackKindWire = 'small' | 'boss'

/** Where the taps on a type went, by what became of the animal they fell on. */
export type WhackTapSplitWire = Record<WhackResultWire, number>

/** The latest killed ones against those before them: they took more taps (up), fewer (down), or neither. */
export type WhackTrendDirectionWire = 'up' | 'down' | 'flat'

/** How many taps the next one of a type will take, from its latest killed ones. */
export type WhackForecastWire = {
  /** Their median. */
  expected: number
  /** Their middle half. */
  low: number
  high: number
  /** Nine in ten of them took no more. */
  p90: number
  /** How many of them (30 at most). */
  recent: number
  recent_mean: number
  /** How many before them they are compared with (90 at most). */
  before: number
  before_mean: number | null
  /** null: too few to tell. */
  trend: WhackTrendDirectionWire | null
  p_value: number | null
}

/**
 * 一类的倍数：大怪是牌子上赢得的金币 ÷ 打倒它时的倍率（白熊、龙龟读头像旁的「白熊龙龟结算」，模型不认识它时按默认倍数记）；
 * 小怪是固定的。有读出来的就只算读出来的。
 */
export type WhackPayoutStatsWire = {
  /** 算进平均、中位数和范围的只数。 */
  samples: number
  /** 其中从牌子上读出来的只数；一只都没有时，算进来的全是按默认倍数记的（小怪全是）。 */
  read: number
  /** 按默认倍数记、因为这一类有读出来的而没算进来的只数（旧后端没有）。 */
  left_out?: number
  mean: number
  median: number
  min: number
  max: number
}

export type WhackClassStatsWire = {
  class_name: string
  kind: WhackKindWire
  /** Every tap on the type, whatever the outcome. */
  taps: number
  tap_split: WhackTapSplitWire
  /** Killed and not uncertain: what the numbers below are about. */
  samples: number
  mode: number | null
  mode_share: number | null
  share_of_samples: number | null
  mean: number | null
  median: number | null
  min: number | null
  max: number | null
  histogram: WhackHistogramBinWire[]
  /** null: fewer than five samples. */
  forecast: WhackForecastWire | null
  /** How long the samples were up, first seen to last seen: the median, in seconds. */
  kill_seconds: number | null
  killed: number
  kill_self: number
  kill_other: number
  escaped: number
  uncertain: number
  /** 我们打掉的这一类的倍数（小怪是固定的）；一只都没有时为 null（旧后端没有这一项，也没有小怪的）。 */
  payout?: WhackPayoutStatsWire | null
}

export type WhackStatsResponseWire = {
  ok: true
  session_id: number | null
  effect: WhackEffectFilterWire
  classes: WhackClassStatsWire[]
  total_samples: number
  total_moles: number
  /** Why moles were uncertain: reason → count. */
  reasons: Record<string, number>
  summary: WhackStatsSummaryWire
}

export type WhackStatsSummaryWire = {
  /** Sessions with records in the range. */
  sessions: number
  /** How long tapping went on in them. */
  seconds: number
  /** From first seen to our first tap on it: the median (uncertain ones left out). */
  first_tap_ms: number | null
}

/** timeline: the sessions one after the other, each cut from its start; hour: the hours of the day. */
export type WhackTrendAxisWire = 'timeline' | 'hour'

export type WhackTrendBucketWire = {
  /** timeline: the session the piece belongs to. */
  session_id: number | null
  /** timeline: local time the piece starts (ISO 8601). */
  start: string | null
  /** timeline: seconds after the session started. */
  offset_s: number | null
  /** hour: 0–23, local time when recorded. */
  hour: number | null
  /** timeline: how long the piece is (its width; the last one of a session takes what was left). */
  span_s: number | null
  /** How long tapping went on in it: the base of every per-minute rate. Less than span_s when records of it were taken out (数据管理). */
  seconds: number
}

export type WhackTrendCellWire = {
  moles: number
  /** 打掉 (ours) */
  killed: number
  /** 被抢 */
  stolen: number
  /** 超时 */
  escaped: number
  uncertain: number
  /** Taps on all of them, whatever the outcome. */
  taps: number
  /** Killed ones counted for 打掉要几下 (by the effect filter). */
  samples: number
  median: number | null
  p25: number | null
  p75: number | null
  mean: number | null
}

export type WhackTrendSeriesWire = {
  /** small / boss, or the type's name. */
  key: string
  kind: WhackKindWire
  class_name: string | null
  /** One per bucket, in order. */
  cells: WhackTrendCellWire[]
}

export type WhackTrendResponseWire = {
  ok: true
  session_id: number | null
  effect: WhackEffectFilterWire
  axis: WhackTrendAxisWire
  /** timeline: seconds per piece, 0 one piece per session; hour: null. */
  bucket_s: number | null
  buckets: WhackTrendBucketWire[]
  kinds: WhackTrendSeriesWire[]
  classes: WhackTrendSeriesWire[]
}

export type WhackSessionRowWire = {
  id: number
  started_at: string
  ended_at: string | null
  /** null: it never ended (the backend stopped under it). */
  duration_s: number | null
  /** How long it went on: till it ended, or its last record. */
  lasted_s: number
  /** How much of lasted_s was taken out since (数据管理). */
  purged_s: number
  device: string | null
  model: string | null
  frame_width: number | null
  frame_height: number | null
  moles: number
  /** 打掉 (ours) */
  killed: number
  /** 被抢 */
  stolen: number
  /** 超时 */
  escaped: number
  uncertain: number
  clicks: number
}

export type WhackSessionsResponseWire = {
  ok: true
  sessions: WhackSessionRowWire[]
}

/** samples：点击进行中存下的余额（变了才存，每秒最多一笔）；clicks：旧记录，用每一下点击前读到的余额。 */
export type WhackBalanceSourceWire = 'samples' | 'clicks'

export type WhackBalancePointWire = {
  /** 这一次开始后的秒数。 */
  t: number
  balance: number
}

/** 连着用同一档倍率点的一段。 */
export type WhackStakeRunWire = {
  /** 这一段的第一下在这一次开始后的第几秒。 */
  t: number
  /** 倍率；这一段的点击没读到倍率时为 null。 */
  stake: number | null
  /** 这一段点了几下。 */
  taps: number
}

export type WhackStakeLevelWire = {
  stake: number
  taps: number
}

/** GET /api/whack/sessions/{id}/balance：一次点击的余额曲线，和点击时的倍率。 */
export type WhackBalanceResponseWire = {
  ok: true
  session_id: number
  started_at: string
  ended_at: string | null
  /** 这一次持续了多少秒；还在进行时到最后一条记录或最后一笔余额为止。 */
  duration_s: number
  source: WhackBalanceSourceWire
  /** 余额变了多少次；points 最多约 800 个，更多时按时间分段，每段留头、尾、最低、最高。 */
  samples: number
  /** 读到的第一笔余额；一笔都没读到时为 null（end、low、high 也是）。 */
  start: number | null
  end: number | null
  low: number | null
  high: number | null
  /** 按时间排；余额没变的不重复给，每个点的余额一直保持到下一个点。 */
  points: WhackBalancePointWire[]
  /** 点击时的倍率换了多少段；stakes 最多约 1200 段，更多时按时间分格并起来。 */
  stake_runs: number
  /** 点击时的倍率，按时间排：连着用同一档点的算一段，一段保持到下一段开始。 */
  stakes: WhackStakeRunWire[]
  /** 这一次里每一档倍率一共点了几下，从低到高；没读到倍率的不在里面。 */
  stake_levels: WhackStakeLevelWire[]
}

/** GET /api/whack/gains 里的一行：一次点击的本金和最后一笔余额，盈亏 = end − start。 */
export type WhackGainRowWire = {
  session_id: number
  started_at: string
  /** 还在进行（或者后端在它进行中停了）时为 null。 */
  ended_at: string | null
  /** 这一次持续了多少秒：到结束为止；没结束的到最后一条记录或最后一笔余额为止。 */
  lasted_s: number
  /** 其中已在「数据管理」里清理掉的秒数。 */
  purged_s: number
  source: WhackBalanceSourceWire
  /** 本金：读到的第一笔余额；一笔都没读到时为 null（end 也是）。 */
  start: number | null
  /** 最后一笔；还在进行的那一次是最近存下的一笔。 */
  end: number | null
}

/** GET /api/whack/gains：每一次点击一行，最早的在前，不限个数。 */
export type WhackGainsResponseWire = {
  ok: true
  sessions: WhackGainRowWire[]
}

export type WhackKeyframesWire = {
  appear: string | null
  last: string | null
  effect: string | null
}

export type WhackEventWire = {
  id: number
  session_id: number
  slot: number
  class_name: string | null
  vote_share: number
  votes: Record<string, number>
  frames: number
  outcome: WhackOutcomeWire
  reason: string | null
  effect_class: string | null
  effect_role: WhackEffectRoleWire | null
  clicks: number
  created_at: string
  /** Milliseconds after the mole was first seen. */
  confirm_ms: number | null
  first_click_ms: number | null
  last_click_ms: number | null
  last_seen_ms: number | null
  vanish_ms: number | null
  effect_ms: number | null
  decided_ms: number | null
  keyframes: WhackKeyframesWire
  /** 我们打掉的大怪：结算页上读到的赢得的金币；没读到、或没有结算页时为 null。这三项旧后端没有。 */
  reward?: number | null
  /** 打倒它时的倍率。 */
  reward_stake?: number | null
  /** 倍数：reward ÷ reward_stake；白熊、龙龟按默认倍数；我们打掉的小怪是它固定的倍数（旧后端没有）。 */
  payout?: number | null
}

export type WhackTapWire = {
  n: number
  x: number
  y: number
  frame_width: number
  frame_height: number
  frame_seq: number
  t_frame: number
  t_sent: number
  t_down: number | null
  t_up: number | null
  ok: boolean
  error: string | null
  /** The game's stake and the balance as read off the frame the tap was decided on; null: not read. */
  stake: number | null
  balance: number | null
}

export type WhackEventDetailWire = WhackEventWire & {
  taps: WhackTapWire[]
}

export type WhackEventsResponseWire = {
  ok: true
  events: WhackEventWire[]
  next_before_id: number | null
}

export type WhackEventResponseWire = {
  ok: true
  event: WhackEventDetailWire
}

// -- 数据管理: records out of the database into the trash, and back

export type WhackDataScopeWire = 'sessions' | 'range' | 'all'
export type WhackDataBusyWire = 'tapping' | 'tidying'

export type WhackDataSelectionWire = {
  scope: WhackDataScopeWire
  /** scope sessions */
  session_ids?: number[]
  /** scope range: ISO 8601; without a zone it is the backend's local time. Left out: no bound on that side. */
  start?: string
  end?: string
}

export type WhackDataPartWire = {
  session_id: number
  started_at: string
  /** The session goes with its records. */
  whole: boolean
  moles: number
  clicks: number
  keyframes: number
  seconds: number
}

export type WhackDataPreviewResponseWire = {
  ok: true
  sessions: number
  whole_sessions: number
  moles: number
  clicks: number
  keyframes: number
  seconds: number
  parts: WhackDataPartWire[]
}

export type WhackDataSessionRowWire = WhackSessionRowWire & {
  /** Local time its records end. */
  until: string | null
  keyframes: number
  keyframe_bytes: number
  running: boolean
}

export type WhackTrashEntryWire = {
  name: string
  created_at: string
  scope: WhackDataScopeWire | 'unknown'
  start: string | null
  end: string | null
  session_ids: number[]
  whole_session_ids: number[]
  moles: number
  clicks: number
  keyframes: number
  bytes: number
  first_at: string | null
  last_at: string | null
  left_behind: number
  problem: string | null
}

export type WhackDataTotalsWire = {
  sessions: number
  moles: number
  clicks: number
  keyframes: number
  keyframe_bytes: number
  db_bytes: number
  first_at: string | null
  last_at: string | null
}

export type WhackDataResponseWire = {
  ok: true
  busy: WhackDataBusyWire | null
  totals: WhackDataTotalsWire
  /** Newest first. */
  sessions: WhackDataSessionRowWire[]
  /** Newest first. */
  trash: WhackTrashEntryWire[]
  trash_bytes: number
}

export type WhackDataChangeResponseWire = WhackDataResponseWire & {
  /** Taken out: the new entry; brought back: the entry that was; thrown away: null. */
  entry: WhackTrashEntryWire | null
  discarded: number
}

/** POST /api/whack/data/keyframes/delete：只删这几次的关键帧，记录留着。 */
export interface WhackKeyframesDeleteRequestWire {
  session_ids: number[]
}

/** 删了多少关键帧。 */
export interface WhackKeyframesDeletedWire {
  /** 真的删了东西的场次。 */
  session_ids: number[]
  /** 不再带关键帧的动物（记录都还在）。 */
  moles: number
  keyframes: number
  /** 腾出的磁盘空间（字节）。 */
  bytes: number
  /** 有人正在读、没删掉的张数。 */
  left_behind: number
}

export type WhackKeyframesDeleteResponseWire = WhackDataResponseWire & {
  deleted: WhackKeyframesDeletedWire
}

/** POST /api/whack/data/uncertain-frames：从记录里把不确定的画面放进保存位置。 */
export interface WhackUncertainFramesResponseWire {
  ok: true
  videos: number
  added: number
  existing: number
  before_start: number
  missing: number
  other_size: number
  /** 记成不确定的原因不在设置的 uncertain_reasons 里：不放。 */
  other_reason: number
}

/** GET、PUT /api/whack/notify 和 POST /api/whack/notify/test：把打地鼠的事发到飞书的设置。 */
export interface WhackNotifyWire {
  /** 飞书群自定义机器人的 Webhook 地址；空的：不发。 */
  feishu_webhook: string
  /** 机器人的安全设置开了「签名校验」时的密钥；没开就空着。 */
  feishu_secret: string
  /** 自动停止点击时发一条。 */
  on_stop: boolean
  /** 点击中出错、设备断开时发一条。 */
  on_error: boolean
  /** 大怪盈亏每多赚或多亏一个阈值就通知，0 关闭。旧后端没有。 */
  boss_net_threshold?: number
}

/** boss_net：大怪盈亏提醒；stop：自动停止；error：点击中出错；test：测试消息。 */
export type WhackNotifyKindWire = 'boss_net' | 'stop' | 'error' | 'test'

/** 一次发送的结果。 */
export interface WhackNotifySentWire {
  /** 发的时刻（本地时间）。 */
  at: string
  kind: WhackNotifyKindWire
  ok: boolean
  /** 没发出去的原因。 */
  error?: string | null
}

export interface WhackNotifyResponseWire {
  ok: true
  notify: WhackNotifyWire
  /** 后端启动以来最近一次发送的结果；还没发过为 null。 */
  last?: WhackNotifySentWire | null
}

/** PUT /api/whack/notify：只传要改的。 */
export type WhackNotifyPatchWire = Partial<WhackNotifyWire>

/** POST /api/whack/notify/test：用这里给的地址和密钥发，没给的用存着的。 */
export interface WhackNotifyTestRequestWire {
  feishu_webhook?: string
  feishu_secret?: string
}

/**
 * 飞书遥控（GET / PUT /api/whack/remote）：在飞书里给机器人发一句话，后端照着做再回一句。机器人是飞书「企业自建应用」
 * 的机器人（用长连接收消息），和发通知的群机器人不是一个。设置存在数据目录的 remote.json 里，和可调参数分开。
 */
export interface WhackRemoteUserWire {
  /** 飞书给的 open_id（这个人在这个应用下的 ID）。 */
  id: string
  /** 当时问到的名字，只是给人看的；没问到是空的。 */
  name?: string
}

export interface WhackRemoteWire {
  /** 开着：后端连着飞书收指令。 */
  enabled: boolean
  /** 飞书应用的 App ID（cli_ 开头）。 */
  app_id: string
  /** 飞书应用的 App Secret。 */
  app_secret: string
  /** 允许发指令的人；别人发来的一概不做。 */
  users: WhackRemoteUserWire[]
}

/** off 没开；connecting 正在连（断了也会自己重连）；connected 连着；failed 没连上。 */
export type WhackRemoteLinkStateWire = 'off' | 'connecting' | 'connected' | 'failed'

export interface WhackRemoteLinkWire {
  state: WhackRemoteLinkStateWire
  /** 没连上的原因。 */
  error?: string | null
  /** 从什么时候起是这样（本地时间）。 */
  since: string
}

/** 名单外的人里最近给机器人发过消息的一个。 */
export interface WhackRemotePendingWire {
  id: string
  name: string
  at: string
}

/** 一条指令和回的话的第一行。 */
export interface WhackRemoteHeardWire {
  at: string
  name: string
  text: string
  reply: string
}

/** 最近一句没回出去的话：指令照做了，只是飞书里看不到回答。 */
export interface WhackRemoteUnsentWire {
  at: string
  /** 没回出去的原因。 */
  error: string
}

/** 能发的一种指令：页面上的指令表照它画，后端加一种这里就多一行。 */
export interface WhackRemoteCommandWire {
  /** 归在哪一类：查看、点击、设备、动作、倍率。 */
  group: string
  /** 怎么写（一个例子）。 */
  usage: string
  /** 做什么。 */
  what: string
}

export interface WhackRemoteResponseWire {
  ok: true
  remote: WhackRemoteWire
  link: WhackRemoteLinkWire
  pending?: WhackRemotePendingWire | null
  /** 后端启动以来最近的指令，最新的在前，最多 20 条。 */
  recent: WhackRemoteHeardWire[]
  /** 最近一句回话没发出去时是它；之后回成了一句就又是 null。 */
  unsent?: WhackRemoteUnsentWire | null
  /** 能发哪些指令，按类排好了。 */
  commands: WhackRemoteCommandWire[]
}

/** PUT /api/whack/remote：只传要改的；users 整个替换。 */
export type WhackRemotePatchWire = Partial<WhackRemoteWire>

/** POST /api/whack/remote/try：这一句发给机器人会被认成什么；只认，不真的去做。 */
export interface WhackRemoteTryRequestWire {
  text: string
}

export interface WhackRemoteTryResponseWire {
  ok: true
  /** 认不认得这一句。 */
  understood: boolean
  /** 会做什么；不认得时是哪里不对。 */
  meaning: string
}
