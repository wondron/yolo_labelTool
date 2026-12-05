# Yolo26-Annotation：测试视频逐帧检测并生成带框展示视频 — 数据/接口契约（v0.1）

- 状态：**已冻结**（本刀），供算法逻辑 / 后端架构 / 前端架构落地；不自报实现 PASS。
- 性质：独立交付。**不**修改 `/workspace/deliverables/yolo26-train-export-onnx-contract.md` 正文，**不**改自动标注现有契约/行为文档正文。
- 仓库：用户机 wondron（machineId `fada9197-1d47-44f2-8e45-fdb157d8e181`）`D:\01-code\Yolo26-Annotation`。
- 实核时间：2026-12-04 约 23:26–23:40 America/Denver（落笔前 Shell 直核）。
- 授权：只写本契约（箱文件 + 仓库 `docs/` 这一份）；不实现 API、不改业务代码、不 commit / push、不 fan-out、不启动服务、不给用户发消息。
- 标注后端继续走现有 ONNX Runtime 检测路径（`OnnxDetector`）；**禁止**为本功能把 ultralytics 引进标注后端进程。

---

## 0. 一页结论

1. **新资源** `/api/video-detect`（前缀 `/api/...`，不是 URL 里的 `/api/v1`）。进程内**全局一个**活动作业；**不**绑定当前 workspace；无保存位置时**不得**因此返回 `WORKSPACE_UNAVAILABLE`。
2. **输入**：本资源上的**专用上传**（作业/运行时临时区）。**不要**复用 `POST /api/videos`（那会写入当前 save dir 并抽帧进工程区）。现网没有「独立测试视频库」；本契约不假装有。
3. **作业**：上传后 `POST /api/video-detect` → **202** 启动；逐帧 ONNX 检测；再合成一条叠加了检测框、类别名、分数的展示视频。`GET` 查进度/日志；`DELETE` 取消。
4. **结果**：只通过 API 播放/下载（相对 URL，**禁止**响应里出现用户机盘符绝对路径）。**禁止**把本次推理框/帧/视频写回当前 save dir 的 `images/`、`labels/` 或其它工程媒体库。
5. **默认模型**：`backend/config/model/yolo26.onnx`（与自动标注配置默认相同）。可请求覆盖为本机另一 ONNX（校验同现网）；响应只回 `model_name`（文件名）与 `model_source`，不回盘符路径。
6. **可暴露参数**（只取现网已有同类）：`confidence`（范围同自动标注 `CONFIDENCE_MIN..MAX`，缺省用配置默认 `0.25`）。**不**暴露 `imgsz`（现网 `OnnxDetector` 从模型元数据读入）。**不**在请求里选 Python 解释器；device 跟现网自动标注一样由配置 `use_gpu` / `device_id` 决定，加载后在 job 里回传 `device`（`GPU`|`CPU`）。
7. **并发（本资源侧已拍）**：启动时若自动标注活动 → 409 `AUTO_LABEL_BUSY`；若训练/导出活动 → 409 `TRAIN_EXPORT_BUSY`；若本资源活动 → 409 `VIDEO_DETECT_BUSY`。  
   **对称拒绝**（自动标注/训练导出启动时是否也要因本作业活动而拒绝）= **改现网旧行为/旧契约**，本刀**不**改那两份正文；列为 §10 待 boboji 决策。推荐：对称拒绝（共用 GPU），实现时再改代码并另开契约补丁。
8. **体例**：snake_case、`ok` 封装、`extra=forbid`、错误 `{ok:false,error,detail,trace_id}`、`X-Trace-Id`。状态机对齐训练/导出：`starting|running|cancelling|finished|cancelled|failed`；job **有** `id`；日志用 `log_tail` + `since_line`（同训练/导出）。取舍见 §2。

---

## 1. 实核范围与保护文件

### 1.1 Git（落笔前）

| 项 | 实核 |
| --- | --- |
| HEAD | `53a5e81ffa6a4aa35c7e3c111dc1525182f3cd36` |
| 短哈希 / 说明 | `53a5e81` 忽略验收临时文件和本机编辑器设置 |
| 提交时间 | 2026-12-04 23:26:23 -0700（America/Denver） |
| 分支 | `main`，`main...origin/main [ahead 1]` |
| porcelain | **干净**（无已修改/未跟踪业务脏文件） |
| `docs/` | 落笔前**不存在**；本轮允许新建且**只**放入本契约 |

### 1.2 现网相关能力（直核摘要）

| 能力 | 路径/位置 | 与本功能关系 |
| --- | --- | --- |
| 工程区视频导入 | `POST /api/videos`（`application/octet-stream` + `name`/`interval_seconds`） | 写入 workspace，排队抽帧；**不可**作本展示视频输入 |
| 视频列表/删除 | `GET/DELETE /api/videos` | 工程区视频；无成片播放/下载 |
| 帧图 | `GET /api/videos/{key}/frames/{index}/image\|thumb` | 仅 JPEG 帧；无整段视频流 |
| 自动标注 | `GET/POST 202/DELETE /api/auto-label`，`POST /api/auto-label/model` | 状态 `loading\|running\|finished\|cancelled\|failed`；job **无** id；按 workspace；写建议框进工程区 |
| 训练/导出 | `/api/train-export*`（已落地） | `starting\|running\|cancelling|...`；进程级单作业；有 id 与日志截断 |
| 默认 ONNX | `settings.AutoLabelSettings.model_path` → `backend/config/model/yolo26.onnx`；`confidence` 默认 `0.25`；`CONFIDENCE_MIN=0.01` `MAX=0.99` | 本功能默认同源 |
| 检测实现 | `app.clients.detector.OnnxDetector`（onnxruntime） | 输入尺寸来自模型；类别名来自 ONNX metadata |
| 运行时目录 | `backend/output/`（已在 `.gitignore`） | **推荐**作为本功能临时区根（如 `backend/output/video-detect/`） |
| 上传限制 | `VideoSettings.extensions`、`max_video_bytes`（默认 10GiB）等 | 上传校验复用同一套扩展名与大小上限 |

### 1.3 本轮与实现时勿误伤

- 不改已冻结的训练/导出契约正文、不改自动标注既有契约正文。
- 不覆盖/改写无关脏文件；落笔时工作树干净，实现 diff 仍勿顺手改 `README.md`、画布相关文件等。
- 不把本功能产物写入 `backend/data/` 或用户 save dir。

### 1.4 脚本/源码再核说明

本轮已用 Shell 直核：`videos` / `frames` / `auto_label` / `train_export` API 与 schema、`errors.ERROR_CODES`、`OnnxDetector`、`settings`、`.gitignore`、前端导航项。仓库**无**现成「检测展示视频」脚本或路由。合成带框视频的具体编解码实现属算法/后端内部，本契约只定表面。

---

## 2. 与现网体例的对齐和取舍

| 点 | 自动标注 | 训练/导出 | 本契约 | 取舍 |
| --- | --- | --- | --- | --- |
| 资源 | `/api/auto-label` | `/api/train-export` | `/api/video-detect` | 新资源，单活动作业 |
| workspace | 必需 | GET/多数接口必需 | **不依赖** | 不写工程区；切换 save dir 不得丢掉活动作业 |
| 启动 | 202 | 202 | 202 | 对齐 |
| 取消 | DELETE；无任务 no-op | 同 | 同 | 对齐；不承诺立刻删光临时帧 |
| job.id | 无 | 有 | **有** | 结果媒体与日志轮次需要 id |
| 状态 | `loading`… | `starting`/`cancelling`… | **`starting`/`cancelling`…** | 与训练/导出对齐：拉起解码/编码与取消可观察；**不**复用 `loading`，避免与自动标注「加载模型」UI 语义混用（本作业的模型加载归入 `starting`） |
| 进度 | `done`/`total` 帧 | epoch | `current_frame`/`total_frames` | 对标自动标注帧进度，命名更贴视频 |
| 日志 | 无 tail API | `log_tail`+`since_line` | 同训练/导出 | 长作业需要 |
| 输入视频 | workspace `video_keys` | N/A | 本资源 `source_id` | 禁止走工程区 `/api/videos` |
| 响应路径 | 常回绝对 `model_path` | 多绝对路径 | **禁止盘符绝对路径**；用 API 相对 URL + 文件名 | 产品硬约束；本资源不沿用「把 D:\\ 回给前端」 |
| class_map | 必填（映射到工程类别） | N/A | **不暴露** | 展示用模型自带类别名；不写工程类别 |

---

## 3. 路径与方法

以下接口均**不要**注入 `WorkspaceDep`。成功 JSON 一律含 `ok: true`。二进制结果接口除外（见 §3.4）。

| 方法 | 路径 | HTTP | 语义 |
| --- | --- | --- | --- |
| GET | `/api/video-detect` | 200 | `{ok, defaults, source, job}`。`job`=本进程最近一次作业；进程重启后 `null`。`source`=当前保留的测试源（可无作业）。 |
| GET | `/api/video-detect?since_line={int}` | 200 | 同上；`since_line` 只影响 `job` 日志增量（§6）。 |
| POST | `/api/video-detect/source` | 201 | 上传测试视频到运行时临时区，返回 `source`（替换上一个未在用的源，见 §4.2）。 |
| DELETE | `/api/video-detect/source` | 200 | 删除当前保留源（若正被活动作业使用 → 409 `VIDEO_DETECT_BUSY`）。 |
| POST | `/api/video-detect` | 202 | 对已上传 `source_id` 启动检测+合成。 |
| DELETE | `/api/video-detect` | 200 | 取消活动作业；无活动时 no-op，仍返回最近 `job`（可 `null`）。 |
| GET | `/api/video-detect/result` | 200 | **播放**：`FileResponse`/`StreamingResponse`，`Content-Type: video/mp4`（或实际封装类型），建议 `Content-Disposition: inline`。 |
| GET | `/api/video-detect/result/download` | 200 | **下载**：同文件；`Content-Disposition: attachment; filename="..."`（ASCII 回退名 + RFC5987 `filename*` 可选）。 |

**不做**：WebSocket；队列；把结果写入 workspace；把本资源伪装成 `/api/videos` 的别名；返回 `file://` 或 `D:\...`；前端选解释器。

### 3.1 作用域

- 活动作业、保留的 `source`、结果文件：均为**进程内全局**（一台标注后端一份），不是按 workspace。
- 切换/清空 save dir：**不**取消、**不**隐藏本作业；GET 仍返回同一 `job`/`source`。
- 进程重启：内存 job 丢失 → `job=null`；临时文件 best-effort 残留，不保证可恢复（见 §7.3）。

---

## 4. 默认值、上传与字段

### 4.1 GET 响应形状

```json
{
  "ok": true,
  "defaults": {
    "model_source": "default",
    "model_name": "yolo26.onnx",
    "confidence": 0.25,
    "max_video_bytes": 10737418240,
    "extensions": ["mp4", "mov", "m4v", "avi", "mkv", "webm"]
  },
  "source": null,
  "job": null
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `defaults.model_source` | `"default"` | 常量，表示默认用仓库级自动标注默认 ONNX |
| `defaults.model_name` | string | 默认模型**文件名**（如 `yolo26.onnx`），无目录、无盘符 |
| `defaults.confidence` | float | 来自配置默认（现网 0.25） |
| `defaults.max_video_bytes` | int | 与现网 `VideoSettings.max_video_bytes` 一致 |
| `defaults.extensions` | string[] | 与现网允许扩展名一致（小写、无点） |
| `source` | object \| null | 见 §4.2 |
| `job` | object \| null | 见 §4.4 |

### 4.2 上传 `POST /api/video-detect/source`

对齐现网上传风格（不是 multipart 表单）：

- Body：`application/octet-stream`（原始字节）
- Query：`name`（必填，1..255，扩展名决定是否接受）

成功 **201**：

```json
{
  "ok": true,
  "source": {
    "id": "vdsrc_...",
    "name": "demo.mp4",
    "size_bytes": 1234567,
    "width": 1920,
    "height": 1080,
    "fps": 25.0,
    "duration_seconds": 12.3
  }
}
```

规则：

- 扩展名 / 空文件 / 过大 / 无法解码：分别复用 `UNSUPPORTED_MEDIA_TYPE` 415、`EMPTY_FILE` 400、`FILE_TOO_LARGE` 413、`VIDEO_UNREADABLE` 422；磁盘不足 `INSUFFICIENT_STORAGE` 507。
- 服务端只保留**一份**当前 source（进程级）。新上传成功则删除上一份**未被活动作业占用**的源与其临时文件。
- 活动作业进行中再次上传：允许（为下一轮准备）**或** 409 `VIDEO_DETECT_BUSY`——**本契约拍死为：允许上传替换「下一轮源」，但不得改动活动作业已打开的那份输入**（实现上活动作业应持有自己的目录快照/硬链，上传只更新「当前 source」指针）。若实现成本过高，可退化为活动中上传返回 409；须在实现说明里二选一，默认按「允许上传、作业用快照」。
- **禁止**把文件写入当前 workspace；落在 `backend/output/video-detect/`（或同级 ignored 临时根）下按 `source.id` 分目录。
- 响应**不得**含绝对路径。

`DELETE /api/video-detect/source` → `{ok:true, deleted: "<id>"|"null"}`；无源时 no-op。活动作业仍引用当前源时 → 409 `VIDEO_DETECT_BUSY`。

### 4.3 启动 `POST /api/video-detect`（`extra=forbid`）

| 字段 | 类型 | 默认 | 约束 |
| --- | --- | --- | --- |
| `source_id` | string | （必填） | 必须是当前保留源的 id；否则 404 `VIDEO_DETECT_SOURCE_NOT_FOUND` |
| `confidence` | float \| omit | 配置默认 | 若传则 ∈ `[CONFIDENCE_MIN, CONFIDENCE_MAX]`（0.01..0.99）；越界 422 `VALIDATION_ERROR` |
| `model_path` | string \| null | `null` | 可选覆盖：本机 ONNX 路径（仅服务端使用）。`null`/省略 → 默认模型。不存在 → 404 `MODEL_NOT_FOUND`；非可用 detect ONNX → 422 `MODEL_INVALID`；缺 onnxruntime → 503 `MODEL_RUNTIME_MISSING` |

**不接受**：Python 解释器、`imgsz`、`device`、`class_map`、`video_keys`、工程区路径、未知字段。

成功 **202**：`{ok:true, job: VideoDetectJob}`（`status` 为 `starting` 或已进入 `running`）。

启动前并发检查（顺序建议）：

1. 本资源活动 → `VIDEO_DETECT_BUSY` 409  
2. 自动标注活动（任一 workspace 的 loading|running，按现网 worker 语义）→ `AUTO_LABEL_BUSY` 409  
3. 训练/导出活动（starting|running|cancelling）→ `TRAIN_EXPORT_BUSY` 409  
4. 再校验 source / 模型  

创建 job 前失败 → 直接 `ErrorResponse`（前端 Banner）。已 202 后失败 → `job.status=failed` + `error` 文案。

### 4.4 `VideoDetectJob`（线协议 snake_case）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 作业 id（建议 UUID） |
| `status` | 见 §5 | |
| `current_frame` | int \| null | 已处理帧下标或已完成帧数（实现须固定一种并在日志/摘要一致）；`starting` 早期可为 `null` |
| `total_frames` | int \| null | 总帧数；打开源后应尽快填上 |
| `boxes_total` | int | 累计画出的检测框数（可选展示；无则 0） |
| `error` | string \| null | `failed` 时中文/摘要；不要把内部英文堆栈当协议 |
| `source_id` | string | |
| `source_name` | string | 上传时的文件名 |
| `model_source` | `"default"` \| `"custom"` | |
| `model_name` | string | 文件名 only |
| `confidence` | float | 实际使用的阈值 |
| `device` | string \| null | 模型加载后 `GPU` 或 `CPU`；`starting` 早期可为 `null` |
| `result_ready` | bool | `finished` 且文件仍在则为 true |
| `result_name` | string \| null | 建议下载文件名，如 `demo.detected.mp4` |
| `result_media_type` | string \| null | 通常 `video/mp4` |
| `result_url` | string \| null | **相对** API 路径，固定 `/api/video-detect/result`（有结果时） |
| `download_url` | string \| null | **相对** `/api/video-detect/result/download` |
| `log_tail` | string[] | 正序 |
| `log_line_count` | int | |
| `log_truncated` | bool | |

**禁止**在 job 中返回：`D:\...`、`C:\...`、`file://`、workspace 根路径、临时目录绝对路径。

### 4.5 前端对照（camelCase 逻辑模型 ↔ snake_case）

| 逻辑字段 | 线协议 |
| --- | --- |
| `id` | `id` |
| `status` | `status` |
| `currentFrame` | `current_frame` |
| `totalFrames` | `total_frames` |
| `boxesTotal` | `boxes_total` |
| `error` | `error` |
| `sourceId` | `source_id` |
| `sourceName` | `source_name` |
| `modelSource` | `model_source` |
| `modelName` | `model_name` |
| `confidence` | `confidence` |
| `device` | `device` |
| `resultReady` | `result_ready` |
| `resultName` | `result_name` |
| `resultMediaType` | `result_media_type` |
| `resultUrl` | `result_url` |
| `downloadUrl` | `download_url` |
| `log` / 行数组 | `log_tail` + `log_line_count` + `log_truncated` |

页面文案（导航名「检测展示」等）属前端设计，不是本协议字段。

---

## 5. 状态机

```
（无活动）──POST──► starting ──► running ──► finished
                       │            │
                       │            ├─DELETE──► cancelling ──► cancelled
                       │            └─失败──► failed
                       └─启动失败──► failed
                          或创建 job 前 ErrorResponse
```

| 状态 | 活动？ | 含义 |
| --- | --- | --- |
| `starting` | 是 | 已受理：解析源、加载 ONNX 等 |
| `running` | 是 | 逐帧检测与/或封装输出视频 |
| `cancelling` | 是 | 已请求取消，正在停下 |
| `finished` | 否 | 成功；`result_ready=true`（文件仍在时） |
| `cancelled` | 否 | 取消终态；可能无完整结果 |
| `failed` | 否 | 失败；`error` 非空 |

规则：

- 活动 = `starting|running|cancelling`。同一时刻最多一个。
- 终态可被下一次成功 POST **整单替换**；替换前 GET 仍返回最近一次。
- `finished` 时必须能通过 §3.4 取回结果（除非随后被新作业清理）。
- 进度：进入 `running` 后应尽快提供 `total_frames`；`current_frame` 单调不减。合成封装阶段若已检测完，保持 `current_frame == total_frames`，仍为 `running`，直到文件落盘成功再 `finished`。

---

## 6. 轮询与日志

- 无 WebSocket。活动时建议前端 **1000ms** 轮询 GET（与 Workbench / 自动标注 / 训练导出一致）。
- 终态停轮询；保留 job/日志直到被新作业替换或进程重启。
- `since_line`（int，默认 0）、`log_tail`、`log_line_count`、`log_truncated`：语义同训练/导出契约。
- 默认只保留最近 **200** 行；请求不得要求超过 500。
- 不做日志下载/清空/检索 API。

---

## 7. 结果视频、取消与临时文件

### 7.1 结果内容（产品）

- 新视频每一帧叠加：检测框、类别名（模型 metadata 名）、分数。
- 尽量保持源分辨率与帧率；若实现必须降级，写入 `log_tail` 说明，不得静默改协议字段。
- 推荐封装：浏览器可播的 H.264 + `video/mp4`。若只能产出其它类型，`result_media_type` 必须如实，且播放接口 Content-Type 一致。

### 7.2 播放 / 下载错误

| 情况 | 码 | HTTP |
| --- | --- | --- |
| 无 job / 未 `finished` / 文件已清理 | `VIDEO_DETECT_RESULT_NOT_FOUND` | 404 |
| 作业 `failed`/`cancelled` 且无完整产物 | 同上 | 404 |
| 读文件 IO 失败 | `STORAGE_ERROR` | 500 |

播放/下载成功时**不是** JSON，不要包 `ok`。

### 7.3 取消与清理

- `DELETE /api/video-detect`：请求中止；进入 `cancelling` → `cancelled`。
- **不承诺**立即删光中间帧/临时 mp4；**不承诺**取消后可播放半成品。
- 新作业启动成功时：允许删除上一份结果与中间文件。
- 进程重启后：不保证恢复 job；临时目录可残留，实现可在启动时 best-effort 清 `backend/output/video-detect/` 的孤儿文件。
- TTL：不在 v0.1 强制；若加，默认建议结果保留到「下一次作业或进程重启」，见开放项 O2。

### 7.4 非目标（写死）

- 不写回工程区标注/媒体库，不生成 `suggested` 帧，不改待确认语义。
- 不替代自动标注，不替代训练/导出。
- 不从 `/api/videos` 列表「点选工程视频」作为输入（避免误写入/误读工程帧）。若未来要「从工程区导出一份副本到临时区再检」，另开契约。

---

## 8. 并发约束

### 8.1 本资源必须实现（不改旧契约正文）

| 场景 | 行为 |
| --- | --- |
| 本资源活动时再 POST `/api/video-detect` | 409 `VIDEO_DETECT_BUSY` |
| 自动标注活动时 POST `/api/video-detect` | 409 `AUTO_LABEL_BUSY`（复用） |
| 训练/导出活动时 POST `/api/video-detect` | 409 `TRAIN_EXPORT_BUSY`（复用） |
| 活动中 DELETE 取消 | 允许 |
| 与「工程区抽帧」`VIDEO_BUSY` | 不直接互锁（不同资源）；本功能也不调用工程抽帧 |

### 8.2 对称拒绝（待决策，见 §10）

是否在 `POST /api/auto-label` / `POST /api/train-export/*` 启动时检查本资源活动并拒绝：

- **推荐**：要对称拒绝（避免双吃 GPU），本资源活动时分别返回 `VIDEO_DETECT_BUSY`（或复用方自己的 BUSY 码 + 中文 detail 写明「正在视频检测展示」）。
- **本刀限制**：把该行为写进自动标注/训练导出，等于改现网与已冻结契约正文 → **禁止在本刀改那两份文档**。等 boboji 拍板后另发补丁契约/实现。

---

## 9. 错误码表

复用现网 `ERROR_CODES` 风格；`detail` 中文给页面用户。

| error | HTTP | 场景 |
| --- | --- | --- |
| `VIDEO_DETECT_BUSY` | 409 | 本资源活动冲突（启动、删源等） |
| `VIDEO_DETECT_SOURCE_NOT_FOUND` | 404 | `source_id` 无效或源已被替换删除 |
| `VIDEO_DETECT_RESULT_NOT_FOUND` | 404 | 播放/下载时无可用结果 |
| `AUTO_LABEL_BUSY` | 409 | **复用**：启动时自动标注活动 |
| `TRAIN_EXPORT_BUSY` | 409 | **复用**：启动时训练/导出活动 |
| `MODEL_NOT_FOUND` | 404 | **复用**：覆盖模型路径不存在 |
| `MODEL_INVALID` | 422 | **复用**：非可用 detect ONNX / 推理失败归类 |
| `MODEL_RUNTIME_MISSING` | 503 | **复用**：无 onnxruntime |
| `EMPTY_FILE` | 400 | **复用**：空上传 |
| `FILE_TOO_LARGE` | 413 | **复用** |
| `UNSUPPORTED_MEDIA_TYPE` | 415 | **复用**：扩展名不支持 |
| `VIDEO_UNREADABLE` | 422 | **复用**：无法解码 |
| `INSUFFICIENT_STORAGE` | 507 | **复用** |
| `STORAGE_ERROR` | 500 | **复用**：临时区/结果读写失败 |
| `VALIDATION_ERROR` | 422 | **复用**：字段非法 / extra 字段 |
| `INTERNAL_ERROR` | 500 | **复用** |

**不**对本资源滥用 `WORKSPACE_UNAVAILABLE`。  
**不**新造与 `MODEL_NOT_FOUND` 重复的 DEFAULT_MODEL_* 码。

---

## 10. 待 boboji 决策的开放项

| ID | 项 | 现状 / 不符点 | 推荐 |
| --- | --- | --- | --- |
| **O1** | **对称并发拒绝** | 本资源启动会查自动标注/训练导出；反过来现网**不会**查本资源。写入反向拒绝需改现网代码，且触及已冻结训练/导出契约与自动标注行为说明 | **要对称**；另开补丁契约后再改 `auto_label` / `train_export` 启动路径 |
| O2 | 结果/临时文件 TTL | 现网无同类 TTL | v0.1：保留到下一次作业或进程重启；不强制定时扫 |
| O3 | 活动中再次上传源 | 见 §4.2 默认「允许上传、作业用快照」 | 保持默认；若后端难做快照则改为活动中 409 |
| O4 | 是否允许 `model_path` 覆盖 | 现网自动标注允许绝对路径；本资源响应禁止盘符 | **允许请求覆盖**，响应只回文件名；若 PM 要「仅默认模型」可再收紧为忽略/禁传 `model_path` |
| O5 | 输出非 mp4 时的兼容 | 现网无成片封装先例 | 优先 mp4；否则如实 `result_media_type`，前端用 `<video>` 试播 |

与现网其它不符（已在正文拍死，不阻塞实现）：无测试视频库、无成片下载 API、自动标注无 job id / 无 starting/cancelling、自动标注依赖 workspace 且写回工程区、训练/导出响应含绝对路径——本资源按 §2 单独取舍，不回头改旧资源行为。

---

## 11. 给算法逻辑 / 后端的实现要点

1. **检测**：复用 `OnnxDetector`（或同等 ONNX Runtime 封装）；类别名用模型 metadata；画框文字用 UTF-8 可渲染字体（缺字时降级为 id，并打日志）。
2. **读视频 / 写视频**：OpenCV 或其它已有依赖；不要为了本功能引入 ultralytics。
3. **临时根**：`backend/output/video-detect/{source_id|job_id}/`；确保在 ignore 内。
4. **取消**：协作式检查取消标志于帧循环；封装进程可 terminate；最终离开活动态。
5. **进度**：解码前探测总帧（若容器总帧不可靠，可用「已读帧 / 估计」并在日志说明；`total_frames` 一旦报出不得无故缩小）。
6. **测试要点**（交测试 bot）：无 workspace 也可 GET/上传/启动；启动时模拟自动标注活动 → `AUTO_LABEL_BUSY`；结果 URL 无盘符；工程区 `images/labels` 不被本作业写入；取消后播放 404；重启后 `job=null`。
7. **前端**：新导航页；轮询与任务条可对标训练作业视觉；播放用 `result_url`，不要拼本地路径。改导航会动 `App.tsx`——实现任务需单独授权，本契约不改该文件。

---

## 12. 本轮写入说明

- 箱文件：`/workspace/deliverables/yolo26-video-detect-demo-contract.md`
- 仓库文件：`D:\01-code\Yolo26-Annotation\docs\yolo26-video-detect-demo-contract.md`（新建 `docs/`，仅此文件）
- UTF-8、LF；未 commit / push；未改业务代码与其它文件。
