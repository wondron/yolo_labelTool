import type { Page, Route } from '@playwright/test'
import type {
  AnnotationResponseWire, ApplyDefaultOnnxRequestWire, AutoLabelJobWire, BoxWire, BuildDatasetRequestWire,
  DeleteFramesRequestWire, DetectFrameRequestWire, FrameStatusWire, SaveAnnotationRequestWire, StartAutoLabelRequestWire, StartExportRequestWire,
  StartTrainRequestWire, TrainExportJobWire, VideoItemWire,
} from '../src/shared/api'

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

interface StoredFrame {
  status: FrameStatusWire
  boxes: AnnotationResponseWire['boxes']
  version: number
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
    } else if (path === '/video-detect' && method === 'GET') {
      // Also read on every page: the detect demo with nothing uploaded and nothing running
      await ok({
        defaults: { model_source: 'default', model_name: 'yolo26.onnx', confidence: 0.25, max_video_bytes: 2 ** 30, extensions: ['mp4', 'mov'] },
        source: null, job: null,
      })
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
