import type { Page, Route } from '@playwright/test'
import type {
  AnnotationResponseWire, ApplyDefaultOnnxRequestWire, AutoLabelJobWire, BoxWire, BuildDatasetRequestWire,
  ChangeLabelCheckFrameRequestWire, DeleteFramesRequestWire, DetectFrameRequestWire, FrameStatusWire, LabelCheckClassWire,
  LabelCheckDifferenceWire, LabelCheckFrameWire, LabelCheckJobWire,
  SaveAnnotationRequestWire, StartAutoLabelRequestWire, StartExportRequestWire, StartLabelCheckRequestWire,
  StartTrainRequestWire, TrainExportJobWire, VideoItemWire, WhackBalanceResponseWire, WhackConfigPatchWire,
  WhackEventWire, WhackGainRowWire, WhackKeyframesDeleteRequestWire, WhackNotifySentWire, WhackNotifyWire,
  WhackFlowWire, WhackRemoteCommandWire, WhackRemoteHeardWire, WhackRemoteLinkWire, WhackRemotePatchWire,
  WhackRemotePendingWire, WhackRemoteResponseWire, WhackRemoteTryRequestWire, WhackRemoteUnsentWire, WhackRemoteWire,
} from '../src/shared/api'
import { WHACK_CONFIG } from './whack-config'
import { whackData } from './whack-data'
import { WHACK_EVENTS, WHACK_GAINS, WHACK_SESSIONS, WHACK_STATS } from './whack-stats'

/** 飞书机器人的指令表：真后端那张表里的几条。 */
const WHACK_REMOTE_COMMANDS: WhackRemoteCommandWire[] = [
  { group: '查看', usage: '状态', what: '现在在做什么、余额、倍率' },
  { group: '查看', usage: '帮助', what: '列出能发的指令' },
  { group: '点击', usage: '开始', what: '开始点击' },
  { group: '点击', usage: '停止', what: '停止点击' },
  { group: '动作', usage: '动作 换房间', what: '执行叫这个名字的动作' },
  { group: '倍率', usage: '倍率 5万', what: '把游戏里的倍率调到这一档' },
  { group: '通知', usage: '通知 开', what: '打开通知，之后发到说这句话的会话；「通知 关」关掉' },
  { group: '通知', usage: '盈亏提醒 300', what: '大怪盈亏每多赚或多亏 300 提醒一次；「盈亏提醒 关」关掉' },
]

/** An 800×400 grey picture; size matters because boxes are fractions of it. */
const PICTURE = `<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400"><rect width="800" height="400" fill="#888"/></svg>`

export const MODEL_PATH = 'D:\\models\\yolo26.onnx'

/** Where a training in the fake backend writes, and the model files it knows. */
export const TRAINED = {
  yaml: 'D:\\datasets\\kitchen\\data.yaml',
  runDir: 'D:\\runs\\train',
  best: 'D:\\runs\\train\\weights\\best.pt',
  last: 'D:\\runs\\train\\weights\\last.pt',
  onnx: 'D:\\runs\\train\\weights\\best.onnx',
  defaultModel: 'D:\\app\\config\\model\\yolo26.onnx',
}

const ESC = '\u001b'

/** 来财统计页所说的结果 → 记录里的 (outcome, effect_role)，和真后端的 RESULTS 一样（null：不看）。 */
const WHACK_RESULTS: Readonly<Record<string, readonly [string, string | null]>> = {
  killed: ['killed', 'kill_self'], stolen: ['killed', 'kill_other'], escaped: ['escaped', null], uncertain: ['uncertain', null],
}

interface StoredFrame {
  status: FrameStatusWire
  boxes: AnnotationResponseWire['boxes']
  version: number
}

type StoredBox = StoredFrame['boxes'][number]

/** 标注质检里测试定的一帧：差异不用写编号和状态，开始检查时按顺序编号，都算还没处理。 */
export interface CheckFinding {
  video_key: string
  index: number
  score: number
  differences: Omit<LabelCheckDifferenceWire, 'id' | 'state'>[]
}

/** 一次检查里的一帧：现在的样子，检查时的差异（列表的筛选看它），最近一次比的时候标注的版本。 */
interface CheckResult {
  frame: LabelCheckFrameWire
  original: LabelCheckDifferenceWire[]
  version: number
}

/** 同一类、同一个位置（置信度不看），和真后端一样。 */
function sameBox(a: BoxWire, b: BoxWire): boolean {
  return a.class_id === b.class_id && (['x1', 'y1', 'x2', 'y2'] as const).every(side => Math.abs(a[side] - b[side]) < 1e-4)
}

/** 模型的框写进标注的样子：没有置信度；classId 给了就换成这个类别。 */
function asLabel({ class_id, x1, y1, x2, y2 }: BoxWire, classId = class_id): StoredBox {
  return { class_id: classId, x1, y1, x2, y2 }
}

/** 按模型改了这一处之后，标注里的那个框。 */
function madeBox({ kind, label, found }: LabelCheckDifferenceWire): StoredBox {
  if (kind === 'missing') return asLabel(found!)
  return kind === 'class' ? asLabel(label!, found!.class_id) : asLabel(found!, label!.class_id)
}

/**
 * The backend's API in memory, with the rules the page relies on (versions, conflicts). Every test gets
 * its own; nothing reaches a real backend or a real save directory.
 */
export class FakeBackend {
  classes: string[] = []
  videos: VideoItemWire[] = []
  readonly frames = new Map<string, Map<number, StoredFrame>>()
  readonly uploads: { name: string; interval: string; bytes: number }[] = []
  /** How often the list of frames was read: with thousands of frames the page must not do that for every key press. */
  frameListReads = 0
  /** 其中带 classes=true 的：真后端要为它读每个标注文件，只有按类型筛选时才该要。 */
  classListReads = 0
  datasetRequest: BuildDatasetRequestWire | null = null
  /** The classes of the one model there is, at MODEL_PATH. */
  modelClasses: string[] = ['person', 'cup', 'bottle']
  autoLabelRequest: StartAutoLabelRequestWire | null = null
  /** What the model finds when one frame is labelled on request, and the requests for it. */
  detected: BoxWire[] = []
  readonly detectRequests: DetectFrameRequestWire[] = []
  /** Labelling one frame fails with this. */
  detectFailure: { status: number; code: string; detail: string } | null = null
  /** The run; every request for its progress labels one more frame, unless it is paused. */
  job: AutoLabelJobWire | null = null
  paused = false
  private choices = { model_path: MODEL_PATH, confidence: 0.25, class_map: {} as Record<string, number> }
  /** Requests to fail with this status, as when the backend has stopped. */
  offline = false
  /** The latest train or export job; every read of it moves it one step on, unless paused. */
  trainJob: TrainExportJobWire | null = null
  trainPaused = false
  /** The next training fails at its first epoch with these log lines. */
  trainFailure: { lines: string[]; error: string } | null = null
  readonly trainRequests: StartTrainRequestWire[] = []
  readonly exportRequests: StartExportRequestWire[] = []
  readonly applyRequests: ApplyDefaultOnnxRequestWire[] = []
  /** The frame numbers of each delete, as the page sent them. */
  readonly deleteRequests: number[][] = []
  cancelRequests = 0
  private trainLog: string[] = []
  private jobCount = 0
  /** 标注质检：模型和标注对不上的帧（测试定的）；比到那一帧时才列出来。 */
  checkFindings: CheckFinding[] = []
  /** 这一次检查比出来的，和每一帧处理到哪儿了。 */
  private checkResults: CheckResult[] = []
  /** 页面处理差异时发来的，按先后。 */
  readonly checkChanges: (ChangeLabelCheckFrameRequestWire & { key: string; index: number })[] = []
  /** 最近一次检查；每读一次进度多比一帧，除非暂停。 */
  checkJob: LabelCheckJobWire | null = null
  checkPaused = false
  /** 比到这么多帧就停住不往前走（像暂停，但停在哪一帧是定的）。 */
  checkHoldAt: number | null = null
  /** 每读一次进度比几帧：帧多的测试调大，不用等几十秒。 */
  checkStride = 1
  checkRequest: StartLabelCheckRequestWire | null = null
  /** 这一次检查要比的帧，按比的先后。 */
  private checkFrames: [string, number][] = []
  private checkCount = 0
  /** 来财的参数：现在保存的。保存的和默认的分开复制：样本里它们是同一个对象，存参数时不能把默认的也改了。 */
  whackConfig = {
    ...WHACK_CONFIG, config: structuredClone(WHACK_CONFIG.config), defaults: structuredClone(WHACK_CONFIG.defaults),
  }
  /** 保存参数时发来的，按先后。 */
  readonly whackConfigPuts: WhackConfigPatchWire[] = []
  /** 给了时，保存参数的请求等它放行才回（看请求还在路上时页面怎么样）。 */
  whackConfigHold: Promise<void> | null = null
  /**
   * 通知的设置：真后端里是在飞书里对机器人说出来的（页面只读），这里由测试直接改；chat 是发到哪个会话，还没定为 null。
   * 整个为 null：通知另外配置的旧后端，机器人的状态里没有这一块。
   */
  whackNotify: WhackNotifyWire | null = { enabled: true, chat: null, on_stop: true, on_error: true, boss_net_threshold: 0 }
  /** 最近一次发通知的结果。 */
  whackNotified: WhackNotifySentWire | null = null
  /** 点了几次「发一条测试通知」。 */
  whackNotifyTests = 0
  /** 给了时，测试通知发不出去，这是飞书不收的原因。 */
  whackNotifyRefusal: string | null = null
  /** 飞书机器人：现在保存的设置、和飞书的连接、等着被允许的人、最近的指令（最新的在前）。 */
  whackRemote: WhackRemoteWire = { enabled: false, app_id: '', app_secret: '', users: [] }
  whackRemoteLink: WhackRemoteLinkWire = { state: 'off', error: null, since: '2026-12-18T22:00:00' }
  whackRemotePending: WhackRemotePendingWire | null = null
  whackRemoteRecent: WhackRemoteHeardWire[] = []
  /** 给了时，最近一句回话没发出去，这是原因。 */
  whackRemoteUnsent: WhackRemoteUnsentWire | null = null
  /** 保存机器人设置时发来的，按先后。 */
  readonly whackRemotePuts: WhackRemotePatchWire[] = []
  /** 给了时，打开机器人后飞书不让连，这是原因；点了「重新连接」就连上。 */
  whackRemoteRefusal: string | null = null
  /** 点了几次「重新连接」；「试一句」发来的话，按先后。 */
  whackRemoteReconnects = 0
  readonly whackRemoteTries: string[] = []
  /** 存着的动作：给机器人发名字就执行的那些。 */
  whackFlows: WhackFlowWire[] = []
  /** 统计页「每一只」每次读记录时的条件，按先后。 */
  readonly whackEventQueries: URLSearchParams[] = []
  /** 「每一只」的记录：样本那一场；用例可以加上新判定的（id 更大）。 */
  readonly whackEvents: WhackEventWire[] = [...WHACK_EVENTS]
  /** GET /api/whack/gains 给的每一次点击的本金和最后一笔余额，最早的在前：一开始是样本里那一场（没读到余额）。 */
  whackGains: WhackGainRowWire[] = [...WHACK_GAINS]
  /** GET /api/whack/sessions/{id}/balance 给的余额曲线，按第几次放；没放的那一次回 404。 */
  readonly whackBalances = new Map<number, WhackBalanceResponseWire>()
  /** 「来财数据」页的记录；只删关键帧时跟着变。 */
  whackData = whackData()
  /** 每次只删关键帧时给的场次，按先后。 */
  readonly whackKeyframeDeletes: number[][] = []

  addVideo(key: string, frameCount: number): void {
    this.videos.unshift({
      key, name: `${key}.mp4`, size_bytes: 1000, width: 800, height: 400, fps: 10, duration_seconds: frameCount / 10,
      interval_seconds: 0.1, imported_at: '2026-12-02T00:00:00+00:00', status: 'ready', progress: 1, added: frameCount,
      error: null, warning: null, frame_count: frameCount, done_count: 0, suggested_count: 0, skipped_count: 0, cover_index: 0,
    })
    this.frames.set(key, new Map(Array.from({ length: frameCount }, (_, index) => [index, { status: 'pending', boxes: [], version: 0 }])))
  }

  frame(key: string, index: number): StoredFrame {
    return this.frames.get(key)!.get(index)!
  }

  /** What a run does to a frame nobody has decided. */
  suggest(key: string, index: number, classId = 0): void {
    Object.assign(this.frame(key, index), { status: 'suggested', boxes: [{ class_id: classId, x1: 0.25, y1: 0.25, x2: 0.5, y2: 0.5, confidence: 0.87 }] })
  }

  /** The counts of a video from its frames, as the real backend works them out on every read. */
  private count(video: VideoItemWire): VideoItemWire {
    const states = [...this.frames.get(video.key)!.values()].map(frame => frame.status)
    video.frame_count = states.length
    video.done_count = states.filter(status => status === 'done').length
    video.suggested_count = states.filter(status => status === 'suggested').length
    video.skipped_count = states.filter(status => status === 'skipped').length
    return video
  }

  private openFrames(keys: string[]): [string, number][] {
    return keys.flatMap(key => [...this.frames.get(key)!].flatMap(([index, { status }]): [string, number][] =>
      status === 'pending' || status === 'suggested' ? [[key, index]] : []))
  }

  private advance(): void {
    const { job } = this
    if (!job || this.paused || (job.status !== 'loading' && job.status !== 'running')) return
    if (job.status === 'loading') { Object.assign(job, { status: 'running', device: 'CPU' }); return }
    const next = this.openFrames(job.video_keys).filter(([key, index]) => this.frame(key, index).status === 'pending')[0]
    if (next) {
      this.suggest(...next, Object.values(this.autoLabelRequest!.class_map)[0])
      job.done++
      job.labelled++
      job.boxes++
    } else job.status = 'finished'
  }

  /** 已经比到的帧里和模型对不上的。 */
  private checkFound(): CheckResult[] {
    const compared = new Set(this.checkFrames.slice(0, this.checkJob?.done ?? 0).map(([key, index]) => `${key}/${index}`))
    return this.checkResults.filter(({ frame }) => compared.has(`${frame.video_key}/${frame.index}`))
  }

  /**
   * 这一帧现在的标注；不再是已标注的帧（删掉了、跳过了）时为 null，并记成 gone。标注在别处改过（版本变了）的话像
   * 真后端那样重新看：没处理的、说过不改的那几处，说的那个标注框不在了（漏标的：模型的框已经标上了）就不再列；
   * 按模型改过的留着。
   */
  private syncCheck(result: CheckResult): StoredFrame | null {
    const { frame } = result
    const stored = this.frames.get(frame.video_key)?.get(frame.index)
    if (!stored || stored.status !== 'done') {
      Object.assign(frame, { gone: true, changed: true })
      return null
    }
    frame.gone = false
    if (stored.version !== result.version) {
      const has = (box: BoxWire) => stored.boxes.some(entry => sameBox(entry, box))
      frame.differences = frame.differences.filter(difference => difference.state === 'applied'
        || (difference.kind === 'missing' ? !has(asLabel(difference.found!)) : has(difference.label!)))
      frame.changed = true
      result.version = stored.version
    }
    return stored
  }

  /** 一帧发给页面的样子：不再是已标注的帧时没有可处理的。 */
  private checkItem({ frame }: CheckResult): LabelCheckFrameWire {
    return frame.gone ? { ...frame, differences: [] } : frame
  }

  /** 对不上的帧里还有差异没处理的帧数。 */
  private checkOpen(): number {
    return this.checkFound().filter(({ frame }) => !frame.gone && frame.differences.some(entry => entry.state === 'open')).length
  }

  /** 最近一次检查，带上现在还有几帧没处理。 */
  private checkAnswer(): LabelCheckJobWire | null {
    return this.checkJob && { ...this.checkJob, open: this.checkOpen() }
  }

  /**
   * 页面处理一帧的几处差异，规则和真后端一样：apply 按模型的改这一帧的标注，keep 只记下不改，undo 撤销这两种；
   * 指的那一处现在做不了这个动作，或要动的那个标注框找不到了：冲突，什么都不改。返回 [状态码, 错误码, 说明]，
   * 做成了为 null。
   */
  private changeCheck(result: CheckResult, { action, differences: ids }: ChangeLabelCheckFrameRequestWire): [number, string, string] | null {
    const stored = this.syncCheck(result)
    if (!stored) return [409, 'FRAME_CONFLICT', '这一帧已经不是已标注的帧了（删掉了、跳过了，或标注文件读不出来），这里改不了']
    const entries = result.frame.differences.filter(entry => (action === 'undo' ? entry.state !== 'open' : entry.state === 'open')
      && (ids == null || ids.includes(entry.id)))
    if (ids != null && entries.length !== new Set(ids).size) {
      return [409, 'FRAME_CONFLICT', '这一帧的差异刚变过（标注在别处改了，或这一处已经处理过），请再看一下']
    }
    const boxes = [...stored.boxes]
    const lost: [number, string, string] = [409, 'FRAME_CONFLICT', '这一帧的标注在别处改过，这一处说的那个框找不到了：到标注工作台看一下这一帧']
    for (const entry of entries) {
      if (action === 'keep' || (action === 'undo' && entry.state === 'kept')) continue
      const { kind, label } = entry
      if (action === 'apply') {
        if (kind === 'missing') { boxes.push(madeBox(entry)); continue }
        const at = boxes.findIndex(box => sameBox(box, label!))
        if (at < 0) return lost
        if (kind === 'extra') boxes.splice(at, 1)
        else boxes[at] = madeBox(entry)
      } else if (kind === 'extra') boxes.push(label!)
      else {
        const at = boxes.findIndex(box => sameBox(box, madeBox(entry)))
        if (at < 0) return lost
        if (kind === 'missing') boxes.splice(at, 1)
        else boxes[at] = label!
      }
    }
    for (const entry of entries) entry.state = action === 'apply' ? 'applied' : action === 'keep' ? 'kept' : 'open'
    if (JSON.stringify(boxes) !== JSON.stringify(stored.boxes)) {
      Object.assign(stored, { boxes, version: stored.version + 1 })
      result.version = stored.version
      result.frame.changed = true
    }
    return null
  }

  /** 检查往前走一步：加载完模型，再一帧一帧地比；汇总按已经比到的帧算，和真后端一样记在标注的类别上。 */
  private advanceCheck(): void {
    const job = this.checkJob
    if (!job || this.checkPaused || (job.status !== 'loading' && job.status !== 'running')) return
    if (job.status === 'loading') { Object.assign(job, { status: 'running', device: 'CPU' }); return }
    if (this.checkHoldAt !== null && job.done >= this.checkHoldAt) return
    if (job.done >= job.total) { Object.assign(job, { status: 'finished', finished_at: '2026-12-02T00:10:00+00:00' }); return }
    job.done = Math.min(job.total, job.done + this.checkStride)
    const classes = new Map<number, LabelCheckClassWire>()
    const of = (class_id: number) => {
      if (!classes.has(class_id)) classes.set(class_id, { class_id, labels: 0, missing: 0, extra: 0, wrong: 0, shifted: 0 })
      return classes.get(class_id)!
    }
    const counts = { missing: 0, extra: 0, class: 0, shifted: 0 }
    let boxes = 0
    for (const [key, index] of this.checkFrames.slice(0, job.done)) {
      for (const box of this.frame(key, index).boxes) { of(box.class_id).labels++; boxes++ }
    }
    const found = this.checkFound()
    for (const { kind, label, found: box } of found.flatMap(result => result.original)) {
      counts[kind]++
      if (kind === 'missing') of(box!.class_id).missing++
      else if (kind === 'extra') of(label!.class_id).extra++
      else if (kind === 'class') of(label!.class_id).wrong++
      else of(label!.class_id).shifted++
    }
    Object.assign(job, { differing: found.length, boxes, counts, classes: [...classes.values()].sort((a, b) => a.class_id - b.class_id) })
  }

  /** A finished export of TRAINED.best, as if it ran before the page was opened. */
  exported(): void {
    this.trainLog = ['Exported: ' + TRAINED.onnx]
    this.trainJob = this.newJob('export', { status: 'finished', used_weights_path: TRAINED.best, onnx_path: TRAINED.onnx })
    this.trainJob.log_line_count = 1
  }

  private newJob(kind: TrainExportJobWire['kind'], patch: Partial<TrainExportJobWire> = {}): TrainExportJobWire {
    return {
      id: `job-${++this.jobCount}`, kind, status: 'starting', current_epoch: null, total_epochs: null, metrics_note: null,
      error: null, data_path: null, run_dir: null, best_pt_path: null, last_pt_path: null, onnx_path: null,
      used_weights_path: null, log_tail: [], log_line_count: 0, log_truncated: false, ...patch,
    }
  }

  private log(line: string): void {
    this.trainLog.push(line)
    this.trainJob!.log_line_count = this.trainLog.length
  }

  /** One step of the job: what the backend would have seen of the script's output by the next read. */
  stepTrain(): void {
    const job = this.trainJob
    if (!job) return
    if (job.status === 'cancelling') { job.status = 'cancelled'; return }
    if (job.status === 'starting') {
      job.status = 'running'
      this.log(`${ESC}[34m${ESC}[1mUltralytics:${ESC}[0m starting ${job.kind}`)
      return
    }
    if (job.status !== 'running') return
    if (job.kind === 'export') {
      Object.assign(job, { status: 'finished', onnx_path: job.used_weights_path!.replace(/\.pt$/, '.onnx') })
      this.log(`Exported: ${job.onnx_path}`)
      return
    }
    if (this.trainFailure) {
      for (const line of this.trainFailure.lines) this.log(line)
      Object.assign(job, { status: 'failed', error: this.trainFailure.error })
      this.trainFailure = null
      return
    }
    const epoch = (job.current_epoch ?? 0) + 1
    if (epoch > job.total_epochs!) {
      Object.assign(job, { status: 'finished', run_dir: TRAINED.runDir, best_pt_path: TRAINED.best, last_pt_path: TRAINED.last })
      this.log(`Results saved to ${ESC}[1m${TRAINED.runDir}${ESC}[0m`)
      return
    }
    // From the second epoch on, the previous one has written its weights
    Object.assign(job, { current_epoch: epoch, metrics_note: epoch > 1 ? `mAP50 0.${epoch}00` : null },
      epoch > 1 ? { run_dir: TRAINED.runDir, best_pt_path: TRAINED.best, last_pt_path: TRAINED.last } : {})
    this.log(`${ESC}[1m      ${epoch}/${job.total_epochs}${ESC}[0m      1.2G      1.234      2.345`)
  }

  private trainAnswer(sinceLine: number) {
    const job = this.trainJob && { ...this.trainJob, log_tail: this.trainLog.slice(sinceLine) }
    return {
      defaults: {
        default_data_path: TRAINED.yaml, default_project: 'D:\\runs',
        default_pretrained_weights: 'D:\\weights\\yolo26n.pt', default_model_path: TRAINED.defaultModel,
      },
      job,
    }
  }

  /** 机器人的状态：它的设置和现在的情况；通知的设置和最近一次发通知的结果也在里面（旧后端没有这两样）。 */
  private whackRemoteAnswer(): Omit<WhackRemoteResponseWire, 'ok'> {
    return {
      remote: this.whackRemote, link: this.whackRemoteLink, pending: this.whackRemotePending,
      recent: this.whackRemoteRecent, unsent: this.whackRemoteUnsent, commands: WHACK_REMOTE_COMMANDS,
      ...(this.whackNotify ? { notify: this.whackNotify, notified: this.whackNotified } : {}),
    }
  }

  async install(page: Page): Promise<void> {
    // Not '**/api/**': that also catches the source files under src/shared/api
    await page.route(url => url.pathname.startsWith('/api/'), route => this.answer(route))
  }

  private async answer(route: Route): Promise<void> {
    if (this.offline) { await route.abort('connectionrefused'); return }
    const request = route.request()
    const url = new URL(request.url())
    const path = decodeURIComponent(url.pathname).replace(/^.*\/api/, '')
    const method = request.method()
    const ok = (body: object) => route.fulfill({ json: { ok: true, ...body } })
    const fail = (status: number, error: string, detail: string) => route.fulfill({ status, json: { ok: false, error, detail, trace_id: 'test' } })
    const classes = () => ({ classes: this.classes.map((name, id) => ({ id, name })) })

    if (path === '/workspace') {
      await ok({
        path: 'D:\\datasets\\kitchen', available: true, problem: null, free_bytes: 50 * 2 ** 30,
        limits: {
          extensions: ['mp4', 'mov'], max_video_bytes: 2 ** 30, max_frames_per_video: 5000,
          default_interval_seconds: 1, min_interval_seconds: 0.01, max_interval_seconds: 3600,
        },
      })
    } else if (path === '/classes' && method === 'GET') await ok(classes())
    else if (path === '/classes' && method === 'POST') {
      this.classes.push((request.postDataJSON() as { name: string }).name)
      await ok(classes())
    } else if (path === '/videos' && method === 'GET') {
      await ok({ videos: this.videos.map(video => this.count(video)) })
    } else if (path === '/videos' && method === 'POST') {
      const name = url.searchParams.get('name')!
      this.uploads.push({ name, interval: url.searchParams.get('interval_seconds')!, bytes: request.postDataBuffer()?.length ?? 0 })
      this.addVideo(name.replace(/\.\w+$/, ''), 3)
      await ok({ video: this.videos[0] })
    } else if (path === '/auto-label/model') {
      const { model_path } = request.postDataJSON() as { model_path: string }
      if ([MODEL_PATH, TRAINED.onnx, TRAINED.defaultModel].includes(model_path)) await ok({ model_path, classes: this.modelClasses })
      else await fail(404, 'MODEL_NOT_FOUND', `没有这个模型文件：${model_path}`)
    } else if (path === '/train-export' && method === 'GET') {
      if (!this.trainPaused) this.stepTrain()
      await ok(this.trainAnswer(Number(url.searchParams.get('since_line') ?? 0)))
    } else if (path === '/train-export' && method === 'DELETE') {
      this.cancelRequests++
      const job = this.trainJob
      if (job && (job.status === 'starting' || job.status === 'running')) job.status = 'cancelling'
      await ok({ job: this.trainAnswer(0).job }) // the whole log, like the real one
    } else if (path.startsWith('/train-export/')) {
      const active = ['starting', 'running', 'cancelling'].includes(this.trainJob?.status ?? '')
      if (path === '/train-export/default-onnx') {
        this.applyRequests.push(request.postDataJSON() as ApplyDefaultOnnxRequestWire)
        this.choices.model_path = TRAINED.defaultModel
        await ok({ default_model_path: TRAINED.defaultModel, backup_path: `${TRAINED.defaultModel}.bak`, workspace_model_path: TRAINED.defaultModel })
      } else if (active) await fail(409, 'TRAIN_EXPORT_BUSY', '正在训练或导出，请稍候再试')
      else if (path === '/train-export/train') {
        const body = request.postDataJSON() as StartTrainRequestWire
        this.trainRequests.push(body)
        this.trainLog = []
        this.trainJob = this.newJob('train', { total_epochs: body.epochs, data_path: body.data, used_weights_path: body.model ?? 'D:\\weights\\yolo26n.pt' })
        await ok({ job: this.trainAnswer(0).job })
      } else {
        const body = request.postDataJSON() as StartExportRequestWire
        this.exportRequests.push(body)
        const weights = body.model ?? (this.trainJob?.kind === 'train' ? this.trainJob.best_pt_path : null)
        if (!weights) { await fail(404, 'WEIGHTS_NOT_FOUND', '找不到权重文件；可在高级参数中指定 best.pt 或 last.pt'); return }
        this.trainLog = []
        this.trainJob = this.newJob('export', { used_weights_path: weights })
        await ok({ job: this.trainAnswer(0).job })
      }
    } else if (path === '/auto-label') {
      if (method === 'POST') {
        this.autoLabelRequest = request.postDataJSON() as StartAutoLabelRequestWire
        const { video_keys, ...choices } = this.autoLabelRequest
        this.choices = choices
        this.job = {
          status: 'loading', device: null, video_keys, total: this.openFrames(video_keys).length, done: 0, labelled: 0, boxes: 0, error: null,
        }
      } else if (method === 'DELETE') this.job!.status = 'cancelled'
      else this.advance()
      await ok({ choices: this.choices, job: this.job })
    } else if (path.includes('/suggestions')) {
      const key = path.split('/')[2]
      const waiting = [...this.frames.get(key)!.values()].filter(frame => frame.status === 'suggested')
      for (const frame of waiting) Object.assign(frame, path.endsWith('/confirm') ? { status: 'done', version: frame.version + 1 } : { status: 'pending', boxes: [] })
      await ok({ frames: waiting.length })
    } else if (path === '/label-check') {
      // GET 每个页面都会读：没检查过时 job 是 null
      if (method === 'POST') {
        const body = request.postDataJSON() as StartLabelCheckRequestWire
        if (![MODEL_PATH, TRAINED.onnx, TRAINED.defaultModel].includes(body.model_path)) {
          await fail(404, 'MODEL_NOT_FOUND', `没有这个模型文件：${body.model_path}`)
          return
        }
        this.checkRequest = body
        // 只比人标注过的帧
        this.checkFrames = body.video_keys.flatMap(key => [...this.frames.get(key)!].flatMap(([index, { status }]): [string, number][] =>
          status === 'done' ? [[key, index]] : []))
        // 每检查一次是一份新的结果：之前处理到哪儿不算了
        this.checkResults = this.checkFindings.map(({ video_key, index, score, differences }) => {
          const entries = differences.map((difference, id): LabelCheckDifferenceWire => ({ ...difference, id, state: 'open' }))
          return {
            frame: { video_key, index, score, changed: false, gone: false, differences: entries },
            original: entries.map(entry => ({ ...entry })),
            version: this.frames.get(video_key)?.get(index)?.version ?? 0,
          }
        })
        this.checkJob = {
          status: 'loading', device: null, model_path: body.model_path, confidence: body.confidence, iou: body.iou,
          video_keys: body.video_keys, total: this.checkFrames.length, done: 0, differing: 0, open: 0, unreadable: 0, boxes: 0,
          skipped_class_ids: [], skipped_boxes: 0, counts: { missing: 0, extra: 0, class: 0, shifted: 0 }, classes: [],
          error: null, started_at: `2026-12-02T00:0${++this.checkCount}:00+00:00`, finished_at: null,
        }
      } else if (method === 'DELETE') Object.assign(this.checkJob!, { status: 'cancelled', finished_at: '2026-12-02T00:10:00+00:00' })
      else this.advanceCheck()
      await ok({ choices: { model_path: this.choices.model_path, confidence: this.choices.confidence, iou: 0.5 }, job: this.checkAnswer() })
    } else if (path === '/label-check/frames') {
      const kind = url.searchParams.get('kind')
      const classId = url.searchParams.get('class_id')
      const videoKey = url.searchParams.get('video_key')
      const openOnly = url.searchParams.get('open_only') === 'true'
      const offset = Number(url.searchParams.get('offset') ?? 0)
      const limit = Number(url.searchParams.get('limit') ?? 50)
      // 种类和类别都给时要同一处差异都符合；类别看标注的框或模型的框
      const fits = (difference: LabelCheckDifferenceWire) => (kind === null || difference.kind === kind)
        && (classId === null || [difference.label, difference.found].some(box => box?.class_id === Number(classId)))
      // 种类、类别看检查时的差异：处理过的帧留在原位；只看没处理的时，要没处理的那一处符合
      const picked = this.checkFound().filter(({ frame, original }) => (videoKey === null || frame.video_key === videoKey)
        && (openOnly ? !frame.gone && frame.differences.some(entry => entry.state === 'open' && fits(entry)) : original.some(fits)))
        .sort((a, b) => b.frame.score - a.frame.score)
      // 和真后端一样：先挑，再把这一页的帧重新比（在别处改过的），最后数还有几帧没处理
      const shown = picked.slice(offset, offset + limit)
      for (const result of shown) this.syncCheck(result)
      await ok({ total: picked.length, offset, open: this.checkOpen(), frames: shown.map(result => this.checkItem(result)) })
    } else if (method === 'POST' && /^\/label-check\/frames\/[^/]+\/\d+$/.test(path)) {
      const [key, index] = path.split('/').slice(3)
      const body = request.postDataJSON() as ChangeLabelCheckFrameRequestWire
      this.checkChanges.push({ key, index: Number(index), ...body })
      const result = this.checkFound().find(({ frame }) => frame.video_key === key && frame.index === Number(index))
      if (!result) { await fail(404, 'FRAME_NOT_FOUND', '最近一次检查的结果里没有这一帧：可能已经重新检查过，请刷新页面'); return }
      const refused = this.changeCheck(result, body)
      if (refused) { await fail(...refused); return }
      await ok({ frame: this.checkItem(result), job: this.checkAnswer() })
    } else if (path === '/video-detect' && method === 'GET') {
      // Also read on every page: the detect demo with nothing uploaded and nothing running
      await ok({
        defaults: { model_source: 'default', model_name: 'yolo26.onnx', confidence: 0.25, max_video_bytes: 2 ** 30, extensions: ['mp4', 'mov'] },
        source: null, job: null,
      })
    } else if (path === '/whack/config') {
      if (method === 'PUT') {
        const body = request.postDataJSON() as WhackConfigPatchWire
        this.whackConfigPuts.push(body)
        await this.whackConfigHold
        Object.assign(this.whackConfig.config, body)
      } else if (method === 'DELETE') {
        this.whackConfig.config = structuredClone(this.whackConfig.defaults)
      }
      await ok(this.whackConfig)
    } else if (path === '/whack/remote/notify/test' && method === 'POST') {
      // 和真后端一样：机器人没开着、通知关着、还没定会话时不发；发了的，发没发出去都记成最近一次
      this.whackNotifyTests++
      const notify = this.whackNotify
      const refusal = this.whackNotifyRefusal
      if (!notify) await fail(404, 'NOT_FOUND', path)
      else if (!this.whackRemote.enabled || !this.whackRemote.app_id || !this.whackRemote.app_secret) {
        await fail(422, 'VALIDATION_ERROR', '飞书机器人没开着：先填好凭据、打开它')
      } else if (!notify.enabled) await fail(422, 'VALIDATION_ERROR', '通知关着：在飞书里给机器人发一句「通知 开」')
      else if (!notify.chat) await fail(422, 'VALIDATION_ERROR', '还没定通知发到哪个会话：在飞书里给机器人发一句「通知 开」')
      else {
        this.whackNotified = { at: '2026-12-18T21:30:05', kind: 'test', ok: refusal === null, error: refusal }
        if (refusal !== null) await fail(502, 'WHACK_NOTIFY_FAILED', refusal)
        else await ok(this.whackRemoteAnswer())
      }
    } else if (path === '/whack/remote') {
      if (method === 'PUT') {
        const body = request.postDataJSON() as WhackRemotePatchWire
        this.whackRemotePuts.push(body)
        const app = this.whackRemote.app_id
        Object.assign(this.whackRemote, body)
        // 和真后端一样：换了一个应用，原来定的通知会话不再用
        if (this.whackNotify && this.whackRemote.app_id !== app) this.whackNotify.chat = null
        // 和真后端一样：开着就去连（这里算马上有了结果），关了就断；被允许了的人不再等着
        const refusal = this.whackRemote.enabled ? this.whackRemoteRefusal : null
        this.whackRemoteLink = {
          state: !this.whackRemote.enabled ? 'off' : refusal === null ? 'connected' : 'failed', error: refusal,
          since: '2026-12-18T22:30:00',
        }
        const pending = this.whackRemotePending
        if (pending && this.whackRemote.users.some(user => user.id === pending.id)) this.whackRemotePending = null
      }
      await ok(this.whackRemoteAnswer())
    } else if (path === '/whack/remote/reconnect' && method === 'POST') {
      // 人在飞书那边改好了：这一次连上
      this.whackRemoteReconnects++
      this.whackRemoteRefusal = null
      if (this.whackRemote.enabled) this.whackRemoteLink = { state: 'connected', error: null, since: '2026-12-18T22:40:00' }
      await ok(this.whackRemoteAnswer())
    } else if (path === '/whack/remote/try' && method === 'POST') {
      // 只认不做：表里的一句、存着的动作的名字认得，别的不认得
      const { text } = request.postDataJSON() as WhackRemoteTryRequestWire
      this.whackRemoteTries.push(text)
      const known = WHACK_REMOTE_COMMANDS.find(command => command.usage === text)
      const flow = this.whackFlows.find(entry => entry.name === text)
      await ok(known ? { understood: true, meaning: known.what }
        : flow ? { understood: true, meaning: `执行动作「${flow.name}」` }
          : { understood: false, meaning: '没看懂这一句' })
    } else if (path === '/whack/flows' && method === 'GET') {
      await ok({ flows: this.whackFlows, triggers: [] })
    } else if (path === '/whack/sessions') {
      await ok(WHACK_SESSIONS)
    } else if (path === '/whack/gains') {
      await ok({ sessions: this.whackGains })
    } else if (/^\/whack\/sessions\/\d+\/balance$/.test(path)) {
      // 和真后端一样：没有这一次的回 404
      const curve = this.whackBalances.get(Number(path.split('/')[3]))
      if (curve) await ok(curve)
      else await fail(404, 'NOT_FOUND', '没有这一次的记录')
    } else if (path === '/whack/stats') {
      await ok(WHACK_STATS)
    } else if (path === '/whack/events') {
      // 和真后端一样筛：大类按记录时的位置（大怪的洞号是负的），结果按 (outcome, effect_role)；
      // 也一样翻页：最新的在前，before_id 只要更小的，满一页时 next_before_id 是这一页最后一只
      const query = url.searchParams
      this.whackEventQueries.push(query)
      const kind = query.get('kind')
      const className = query.get('class_name')
      const result = query.get('outcome')
      const [outcome, role] = result === null ? [null, null] : WHACK_RESULTS[result]
      const beforeId = query.has('before_id') ? Number(query.get('before_id')) : null
      const limit = Number(query.get('limit') ?? 100)
      const events = this.whackEvents
        .filter(event => (kind === null || (event.slot < 0) === (kind === 'boss'))
          && (className === null || event.class_name === className)
          && (outcome === null || event.outcome === outcome) && (role === null || event.effect_role === role)
          && (beforeId === null || event.id < beforeId))
        .sort((a, b) => b.id - a.id)
        .slice(0, limit)
      await ok({ events, next_before_id: events.length === limit ? events[events.length - 1].id : null })
    } else if (path === '/whack/data' && method === 'GET') {
      await ok(this.whackData)
    } else if (path === '/whack/data/keyframes/delete' && method === 'POST') {
      // 和真后端一样：只动这几次的关键帧，记录留着
      const { session_ids: ids } = request.postDataJSON() as WhackKeyframesDeleteRequestWire
      this.whackKeyframeDeletes.push(ids)
      const hit = this.whackData.sessions.filter(entry => ids.includes(entry.id) && entry.keyframes > 0)
      const deleted = {
        session_ids: hit.map(entry => entry.id).sort((a, b) => a - b), moles: hit.length * 10,
        keyframes: hit.reduce((sum, entry) => sum + entry.keyframes, 0),
        bytes: hit.reduce((sum, entry) => sum + entry.keyframe_bytes, 0), left_behind: 0,
      }
      for (const entry of hit) Object.assign(entry, { keyframes: 0, keyframe_bytes: 0 })
      this.whackData.totals.keyframes -= deleted.keyframes
      this.whackData.totals.keyframe_bytes -= deleted.bytes
      await ok({ ...this.whackData, deleted })
    } else if (path === '/whack/status') {
      // Read on every page: the whack-a-mole loop as the backend answers it with no device connected
      await ok({
        state: 'idle', error: null, notice: null, device: null, model: null, loop: null, frame: null, holes_match: null,
        session: null, last_session: null, slots: [], reward_showing: false, reward_due: false,
        layout: { points: [], regions: [] },
        recent: [], calibration: null, store_error: null,
      })
    } else if (path === '/dataset') {
      this.datasetRequest = request.postDataJSON() as BuildDatasetRequestWire
      await ok({
        yaml_path: 'D:\\datasets\\kitchen\\data.yaml',
        train: { images: 4, backgrounds: 1, boxes: 5 }, val: { images: 1, backgrounds: 0, boxes: 1 },
        classes: this.classes.map((name, id) => ({ id, name, train: 5 - id, val: id })),
      })
    } else if (method === 'POST' && /^\/videos\/[^/]+\/frames\/delete$/.test(path)) {
      const key = path.split('/')[2]
      const frames = this.frames.get(key)
      const video = this.videos.find(entry => entry.key === key)
      if (!frames || !video) { await fail(404, 'VIDEO_NOT_FOUND', '没有这个视频，可能已被删除'); return }
      const { indexes } = request.postDataJSON() as DeleteFramesRequestWire
      this.deleteRequests.push(indexes)
      const deleted = [...new Set(indexes)].filter(number => frames.delete(number)).length
      await ok({ deleted, video: this.count(video) })
    } else {
      const [, key, index, resource] = /^\/videos\/([^/]+)\/frames(?:\/(\d+)\/(\w+))?$/.exec(path) ?? []
      const frames = key === undefined ? undefined : this.frames.get(key)
      if (!frames) { await fail(404, 'NOT_FOUND', path); return }
      if (index === undefined) {
        this.frameListReads++
        const withClasses = url.searchParams.get('classes') === 'true'
        if (withClasses) this.classListReads++
        await ok({
          frames: [...frames].map(([number, frame]) => ({
            index: number, seconds: number / 10, status: frame.status, has_boxes: frame.boxes.length > 0,
            class_ids: withClasses ? [...new Set(frame.boxes.map(box => box.class_id))].sort((a, b) => a - b) : null,
          })),
        })
        return
      }
      if (resource === 'detect') {
        const body = request.postDataJSON() as DetectFrameRequestWire
        this.detectRequests.push(body)
        const failure = this.detectFailure
        if (failure) await fail(failure.status, failure.code, failure.detail)
        else await ok({ model_path: body.model_path, device: 'CPU', boxes: this.detected })
        return
      }
      if (resource !== 'annotation') { await route.fulfill({ contentType: 'image/svg+xml', body: PICTURE }); return }
      const frame = frames.get(Number(index))
      if (!frame) { await fail(404, 'FRAME_NOT_FOUND', '没有这一帧，可能已被删除'); return }
      if (method === 'PUT') {
        const body = request.postDataJSON() as SaveAnnotationRequestWire
        if (body.version !== `v${frame.version}`) { await fail(409, 'FRAME_CONFLICT', '这一帧的标注已被别的窗口或工具修改'); return }
        Object.assign(frame, { status: body.status, boxes: body.boxes, version: frame.version + 1 })
      }
      await ok({ status: frame.status, version: `v${frame.version}`, boxes: frame.boxes })
    }
  }
}
