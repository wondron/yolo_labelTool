import type { Page, Route } from '@playwright/test'
import type {
  AnnotationResponseWire, AutoLabelJobWire, BuildDatasetRequestWire, FrameStatusWire, SaveAnnotationRequestWire,
  StartAutoLabelRequestWire, VideoItemWire,
} from '../src/shared/api'

/** An 800×400 grey picture; size matters because boxes are fractions of it. */
const PICTURE = `<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400"><rect width="800" height="400" fill="#888"/></svg>`

export const MODEL_PATH = 'D:\\models\\yolo26.onnx'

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
  datasetRequest: BuildDatasetRequestWire | null = null
  /** The classes of the one model there is, at MODEL_PATH. */
  modelClasses: string[] = ['person', 'cup', 'bottle']
  autoLabelRequest: StartAutoLabelRequestWire | null = null
  /** The run; every request for its progress labels one more frame, unless it is paused. */
  job: AutoLabelJobWire | null = null
  paused = false
  private choices = { model_path: MODEL_PATH, confidence: 0.25, class_map: {} as Record<string, number> }
  /** Requests to fail with this status, as when the backend has stopped. */
  offline = false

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
      for (const video of this.videos) {
        const states = [...this.frames.get(video.key)!.values()].map(frame => frame.status)
        video.done_count = states.filter(status => status === 'done').length
        video.suggested_count = states.filter(status => status === 'suggested').length
        video.skipped_count = states.filter(status => status === 'skipped').length
      }
      await ok({ videos: this.videos })
    } else if (path === '/videos' && method === 'POST') {
      const name = url.searchParams.get('name')!
      this.uploads.push({ name, interval: url.searchParams.get('interval_seconds')!, bytes: request.postDataBuffer()?.length ?? 0 })
      this.addVideo(name.replace(/\.\w+$/, ''), 3)
      await ok({ video: this.videos[0] })
    } else if (path === '/auto-label/model') {
      const { model_path } = request.postDataJSON() as { model_path: string }
      if (model_path === MODEL_PATH) await ok({ model_path, classes: this.modelClasses })
      else await fail(404, 'MODEL_NOT_FOUND', `没有这个模型文件：${model_path}`)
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
    } else if (path === '/dataset') {
      this.datasetRequest = request.postDataJSON() as BuildDatasetRequestWire
      await ok({
        yaml_path: 'D:\\datasets\\kitchen\\data.yaml',
        train: { images: 4, backgrounds: 1, boxes: 5 }, val: { images: 1, backgrounds: 0, boxes: 1 },
        classes: this.classes.map((name, id) => ({ id, name, train: 5 - id, val: id })),
      })
    } else {
      const [, key, index, resource] = /^\/videos\/([^/]+)\/frames(?:\/(\d+)\/(\w+))?$/.exec(path) ?? []
      const frames = key === undefined ? undefined : this.frames.get(key)
      if (!frames) { await fail(404, 'NOT_FOUND', path); return }
      if (index === undefined) {
        this.frameListReads++
        await ok({ frames: [...frames].map(([number, frame]) => ({ index: number, seconds: number / 10, status: frame.status, has_boxes: frame.boxes.length > 0 })) })
        return
      }
      if (resource !== 'annotation') { await route.fulfill({ contentType: 'image/svg+xml', body: PICTURE }); return }
      const frame = frames.get(Number(index))!
      if (method === 'PUT') {
        const body = request.postDataJSON() as SaveAnnotationRequestWire
        if (body.version !== `v${frame.version}`) { await fail(409, 'FRAME_CONFLICT', '这一帧的标注已被别的窗口或工具修改'); return }
        Object.assign(frame, { status: body.status, boxes: body.boxes, version: frame.version + 1 })
      }
      await ok({ status: frame.status, version: `v${frame.version}`, boxes: frame.boxes })
    }
  }
}
