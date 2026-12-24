import type { Page, Route } from '@playwright/test'
import type {
  WhackFlowLogWire, WhackFlowStepWire, WhackFlowTriggerWire, WhackFlowWire, WhackFlowsBodyWire,
} from '../src/shared/api'

/** 设备画面的替身：一张 1280×800 的深色图。大小要紧：页面按它的比例给画面定高。 */
const SCREEN = '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="800"><rect width="1280" height="800" fill="#27364b"/></svg>'

const STEP: WhackFlowStepWire = {
  kind: 'tap', x: 0.5, y: 0.5, x2: 0.5, y2: 0.5, ms: 100, classes: [], gone: false, on_timeout: 'next', note: '',
}

/** 一个动作：一步点击，点是在 1280×800 的画面上选的，没有放快捷按钮。 */
export function actionFlow(id: string, name: string, patch: Partial<WhackFlowWire> = {}): WhackFlowWire {
  return { id, name, steps: [STEP], leaves_board: false, frame_width: 1280, frame_height: 800, button: null, ...patch }
}

/** 一个触发条件：桌上有别的玩家，持续 1 秒就执行，执行完歇 10 秒；开着。 */
export function actionTrigger(id: string, flowId: string, patch: Partial<WhackFlowTriggerWire> = {}): WhackFlowTriggerWire {
  return {
    id, flow_id: flowId, enabled: true,
    conditions: [{ kind: 'players', classes: [], confidence: 0.5, op: 'gte', value: 0 }],
    hold_ms: 1000, cooldown_ms: 10_000, once: false, ...patch,
  }
}

/**
 * 「来财动作」页用的假后端：只管这一页要的几样（动作和触发条件、设备状态、实时画面、手动执行），别的仍由
 * FakeBackend 回。要在 FakeBackend 之后装：后装的先接到请求。
 * 状态走的是每秒读一次的那条路（这里没有 WebSocket）。
 */
export class WhackActionsBackend {
  /** 换房间放了快捷按钮、没有触发条件；延时点击有一个开着的；调倍率有两个，一开一关。 */
  flows: WhackFlowWire[] = [
    actionFlow('f-room', '换房间', { leaves_board: true, button: { x: 0.9, y: 0.2 } }),
    actionFlow('f-delay', '延时点击'),
    actionFlow('f-stake', '调倍率'),
  ]
  /** 顺序就是同时到期时的先后 */
  triggers: WhackFlowTriggerWire[] = [
    actionTrigger('t-players', 'f-stake'),
    actionTrigger('t-key', 'f-delay', { conditions: [{ kind: 'seen', classes: ['钥匙奖励'], confidence: 0.5, op: 'gte', value: 0 }], hold_ms: 500 }),
    actionTrigger('t-alone', 'f-stake', { enabled: false, conditions: [{ kind: 'alone', classes: [], confidence: 0.5, op: 'gte', value: 0 }], once: true }),
  ]
  /** 连着设备、有画面；false：没有连接 */
  connected = true
  /** 最近执行过的动作，新的在前 */
  runs: WhackFlowLogWire[] = []
  /** 页面存下来的每一份，按先后 */
  readonly puts: WhackFlowsBodyWire[] = []
  /** 页面下令手动执行的动作，按先后 */
  readonly ordered: string[] = []

  async install(page: Page): Promise<void> {
    const at = (path: string | RegExp) => (url: URL) => typeof path === 'string' ? url.pathname === path : path.test(url.pathname)
    await page.route(at('/api/whack/flows'), route => this.book(route))
    await page.route(at(/^\/api\/whack\/flows\/[^/]+\/run$/), async route => {
      this.ordered.push(decodeURIComponent(new URL(route.request().url()).pathname.split('/')[4]))
      await route.fulfill({ json: this.status() })
    })
    await page.route(at('/api/whack/status'), route => route.fulfill({ json: this.status() }))
    await page.route(at('/api/whack/preview.mjpg'), route => route.fulfill({ contentType: 'image/svg+xml', body: SCREEN }))
  }

  /** 最后存下来的那一份。 */
  get saved(): WhackFlowsBodyWire {
    const last = this.puts[this.puts.length - 1]
    if (!last) throw new Error('页面还没有保存过动作和触发条件')
    return last
  }

  private async book(route: Route): Promise<void> {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON() as WhackFlowsBodyWire
      this.puts.push(body)
      this.flows = body.flows
      this.triggers = body.triggers
    }
    await route.fulfill({ json: { ok: true, flows: this.flows, triggers: this.triggers } })
  }

  /** 和真后端回的一样多的字段里，这一页用得到的那些。 */
  private status(): object {
    const idle = {
      ok: true, state: 'idle', error: null, notice: null, device: null, model: null, loop: null, frame: null,
      holes_match: null, session: null, last_session: null, slots: [], reward_showing: false, reward_due: false,
      layout: { points: [], regions: [] }, recent: [], calibration: null, store_error: null,
      flow: null, flow_runs: this.runs, triggers: [],
    }
    if (!this.connected) return idle
    return {
      ...idle,
      state: 'connected',
      device: {
        serial: 'R5CT1234ABC', name: 'SM-X200', label: 'SM-X200（USB）', width: 1280, height: 800, fps: 60, frames: 1234,
        decode_errors: 0, server_version: '3.1', server_source: 'bundled',
      },
      model: { name: 'yolo26.onnx', device: 'cuda', classes: 33 },
      loop: { fps: 30, detect_ms: 12.3, frame_age_ms: 20, frames: 1000, taps: 0, tap_errors: 0, pending: 0, orphan_effects: 0 },
      frame: { width: 1280, height: 800 },
      holes_match: true,
      // 第一个触发条件现在满足，别的不满足
      triggers: this.triggers.map((trigger, index) => ({ id: trigger.id, holds: index === 0, rest_s: 0 })),
    }
  }
}
