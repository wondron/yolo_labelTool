# Yolo26-Annotation：检测并点击（设备屏幕 ONNX + adb input tap）— 数据/接口契约（v0.2）

- 状态：**已冻结**（2026-12-06 v0.2 §5 轴向对齐补丁已按审查意见确认，作为实施基准）。
- v0.1 冻结记录：2026-12-06 O1–O6 已按文中推荐确认；冻结稿 SHA256 `76ddaca6cf39c66f766fa020be779a51d68fb6de7f56e86d598e9e7a392163f1`。
- v0.2 修订原因：测试独立验收 FAIL——现场 preview 稳定 `capture=2560×1600` 且 `wm=1600×2560`（轴向相对转置）；旧 §5.3 仅独立 `scale_x/scale_y`，旧 §5.4「旋转」只覆盖作业过程中尺寸变化与 `same_frame` 警告，**未规定同一帧内 capture 与 wm 轴向不一致时的转置/旋转对齐**。实现按冻结公式编写，不得自行发明转置公式。本刀只补契约，不改应用代码。
- 性质：独立新资源。**不**把现有 `/api/video-detect` 视频成片接口扩成点击作业；**不**改自动标注 / 训练导出 / 视频检测契约正文。点击机制仍为已冻结的 **`adb shell input tap`**（**不**改为对 scrcpy 窗口模拟鼠标）。
- 仓库：用户机 wondron（machineId `fada9197-1d47-44f2-8e45-fdb157d8e181`）`D:\01-code\Yolo26-Annotation`。
- 落笔实核：2026-12-06 01:02 Asia/Shanghai（UTC+8）。HEAD `b5a4d5bfa663daf3ec6a945e5c599a43fca194e4`（`main`，与 `origin/main` 同步）。
- 确认冻结：2026-12-06 01:17 Asia/Shanghai（UTC+8）（v0.1）。
- 确认冻结（v0.2）：2026-12-06 02:28 Asia/Shanghai（UTC+8）。
- v0.2 修订：2026-12-06 Asia/Shanghai（UTC+8）；证据 `_test_evidence/20261205-1054/logs/orientation_capture_vs_wm.json`、`BE-06_real_tap_final.json`。
- v0.2 §5.3.1 再修订：2026-12-06 02:23 Asia/Shanghai（UTC+8）。按审查意见改写同向规则（始终 `rot0`，不因读到 R∈{1,2,3} 再旋转或误报 502）；转置分支与两枚新错误码保持不变。O2 澄清与 O7 已确认并入。**已确认并冻结。**
- 授权：只写本契约（箱 deliverables + 仓库 `docs/`）；不改应用代码、不 commit / push、不自测、不 fan-out、不启停服务、不给用户发消息。

---

## 0. 一页结论

1. **新资源前缀**：`/api/detect-tap`（进程级单作业）。检测源 = adb 已连接安卓设备**当前屏幕截图**；点击 = 服务端 `adb shell input tap`；前端**不得**直接调 adb。
2. **人控流程**：看设备状态 → `preview` 截屏+ONNX 出框 → 用户多选类别 → 用户手动 `run` 开始点击。**禁止**设备一连上就自动点。
3. **默认点击循环** `mode=rescan`：每成功点一个 → 等待间隔 → **重新截屏 → 再检测 → 再点**下一个符合选定类别的框，直到无符合框或达到 `max_taps`。另提供非默认 `mode=same_frame`（按同一帧已检出框依次全点）。
4. **点击位置**：检测框中心。坐标换算以本契约 §5 为 SSOT：capture 与 wm **转置**时按读到的 `R∈{1,3}` 做 90/270 对齐；**同向始终 `rot0`**（即使读到 `R∈{1,2,3}` 也不再加旋转，不报 `COORD_SPACE_MISMATCH`）。预览叠框所用的 `tap_x/tap_y` 与实际 `input tap` **共用同一套公式（含上述轴向规则）**。检测框归一化坐标仍在截图空间，画在 `preview/image` 上；**禁止**用未对齐的独立 scale 直接当 tap。
5. **模型路径**：默认 `backend/config/model/yolo26.onnx`；显式覆盖必须落在已冻结路径族（`runs/train/**` 或 `backend/config/model/**`），否则 422 `PATH_NOT_ALLOWED`；`detail` **不**回显非法盘符路径；响应路径仓库相对 + `/`。
6. **类别**：多选 `class_ids`（int，与 `GET /api/classes` 的 `id` 对齐）。实核当前 0–16 见 §1.3。
7. **并发（本资源侧）**：启动 preview/run 时若本资源活动 → 409 `DETECT_TAP_BUSY`；自动标注活动 → `AUTO_LABEL_BUSY`；训练/导出活动 → `TRAIN_EXPORT_BUSY`；视频检测活动 → `VIDEO_DETECT_BUSY`。对称拒绝见已确认 O1。
8. **导航**：新页面、新 view key（建议 `detect-tap`）；**页面显示名留给前端设计**。本契约只定页面所需状态与接口。

---

## 1. 实核摘要（落笔前）

### 1.1 Git

| 项 | 值 |
| --- | --- |
| HEAD | `b5a4d5bfa663daf3ec6a945e5c599a43fca194e4` |
| 分支 | `main` = `origin/main` |
| porcelain | 干净（无未提交改动） |
| 已入仓契约 | `docs/yolo26-train-export-paths-contract.md`、`docs/yolo26-video-detect-demo-contract.md` |

### 1.2 现网相关能力

| 能力 | 现状 | 与本资源关系 |
| --- | --- | --- |
| adb / input tap / 设备截屏 API | **仓库内无实现、无脚本、无路由**（全文检索无业务命中） | 本契约**新建**设备与点击能力；沿用产品口径「USB 或 Wi-Fi adb + `input tap`」 |
| ONNX 检测 | `OnnxDetector`（`backend/app/clients/detector.py`）；`Detection` 为**相对图像宽高的归一化** `x1,y1,x2,y2` ∈ [0,1] | **复用**；标注后端**不得**导入 ultralytics |
| 默认模型 / 置信度 | `AUTO_LABEL_CONFIG.model_path=config/model/yolo26.onnx`（相对 backend → 即仓库 `backend/config/model/yolo26.onnx`）；`confidence=0.25`；`CONFIDENCE_MIN/MAX=0.01/0.99` | 默认同源 |
| 路径族 | 已冻结路径补丁；`PATH_NOT_ALLOWED` 已登记；train-export 已有 `is_allowed_product_path` / `require_allowed_existing` | 本资源**同样强制** |
| 类别 | `GET /api/classes` → `{ok, classes:[{id,name}]}`；SSOT `workspace/classes.txt`（模板/默认见 `backend/data/classes.txt`） | 多选按 **id** |
| 视频成片 | `/api/video-detect*` | **边界**：不复用其上传源/成片；不扩成点击 |
| 导航 view key | `annotate` / `import` / `videos` / `classes` / `auto` / `dataset` / `detect` | 建议新增 `detect-tap`（实现时改 `App.tsx`，本刀不改） |

### 1.3 当前类别实核（`backend/data/classes.txt` / `data.yaml`）

| id | name |
| --- | --- |
| 0 | 老鼠 |
| 1 | 鼹鼠 |
| 2 | 小狗 |
| 3 | 野猪 |
| 4 | 猫头鹰 |
| 5 | 狼人 |
| 6 | 白头鹰 |
| 7 | 牛战士 |
| 8 | 白熊 |
| 9 | 龙龟 |
| 10 | 狮子 |
| 11 | 牛魔王 |
| 12 | 火焰鸟 |
| 13 | 腾蛇 |
| 14 | 龙 |
| 15 | 赚钱 |
| 16 | 被抢 |

说明：运行时以当前 workspace 的 `classes.txt` 为准（用户可增删改）。

### 1.4 本轮勿误伤

- 不改 `video_detect*` 业务代码与已冻结 video-detect 契约正文。
- 不改 train-export / auto-label / paths 契约正文。
- 不改 README、前端、业务代码。

---

## 2. 与现网体例的对齐

| 项 | 对齐方式 |
| --- | --- |
| URL | `/api/...`，**不出** `/api/v1`（实现可挂在 `api/v1` 包内，对外前缀仍无 v1） |
| 字段 | 线协议 **snake_case**；请求体 `extra=forbid` |
| 成功信封 | JSON `{ok:true, ...}` |
| 错误信封 | `{ok:false, error, detail, trace_id}`；`detail` 中文面向页面 |
| 长作业 | 有 `id`、状态机、`log_tail` / `since_line`、DELETE 取消；风格对齐 train-export / video-detect |
| 轮询 | 无 WebSocket；活动时前端建议 **1000ms** GET |
| 模型响应 | 只回 `model_name`（文件名）+ `model_source`；若回路径字段则仓库相对无盘符 |
| Python / ultralytics | 前端不选解释器；后端检测走 ONNX Runtime（现有 `OnnxDetector`），**禁止**依赖 ultralytics |
| adb | **仅后端**调用；前端只打 HTTP |

---

## 3. 路径与方法

| 方法 | 路径 | 成功 HTTP | 作用 |
| --- | --- | --- | --- |
| GET | `/api/detect-tap` | 200 | defaults + device + preview 元数据 + job |
| POST | `/api/detect-tap/preview` | 200 | 截屏 + ONNX 检测；刷新 preview（同步短请求） |
| GET | `/api/detect-tap/preview/image` | 200 | 最近一次 preview 图像（建议 JPEG）；**非** JSON |
| POST | `/api/detect-tap/run` | 202 | 启动点击作业 |
| DELETE | `/api/detect-tap` | 200 | 请求取消点击作业 |

查询：

- GET 状态支持 `since_line`（int ≥0，默认 0），语义同 train-export / video-detect。

作用域：

- **进程级**（与 video-detect / train-export 同级），**不**绑定 workspace 也能 GET device / preview / run（类别名解析：优先当前 workspace `classes.txt`；无 workspace 时用模型 metadata 名，见 §6.3）。
- 临时文件落在 `backend/output/detect-tap/`（须在 ignore 内），**禁止**写入工程区 `images/` / `labels/`。

---

## 4. 默认值与字段

### 4.1 GET `/api/detect-tap` 响应形状

```json
{
  "ok": true,
  "defaults": {
    "model_source": "default",
    "model_name": "yolo26.onnx",
    "model_path": "backend/config/model/yolo26.onnx",
    "confidence": 0.25,
    "tap_interval_ms": 800,
    "max_taps": 50,
    "mode": "rescan",
    "confidence_min": 0.01,
    "confidence_max": 0.99,
    "tap_interval_ms_min": 100,
    "tap_interval_ms_max": 10000,
    "max_taps_min": 1,
    "max_taps_max": 500
  },
  "device": {
    "adb_available": true,
    "connected": true,
    "serial": "ABCD1234",
    "transport": "usb",
    "state": "device",
    "product": "nabu",
    "model": "Xiaomi Pad …",
    "wm_size_width": 1600,
    "wm_size_height": 2560,
    "wm_density": 280,
    "capture_width": null,
    "capture_height": null,
    "display_rotation": null
  },
  "preview": null,
  "job": null
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `defaults.model_path` | string | 仓库根相对默认 ONNX（正斜杠） |
| `defaults.model_name` | string | 文件名 |
| `defaults.confidence` | float | 来自自动标注配置默认（现网 0.25） |
| `defaults.tap_interval_ms` | int | 两次 tap 之间的等待（毫秒），默认 **800** |
| `defaults.max_taps` | int | 单次作业最多成功点击次数，默认 **50** |
| `defaults.mode` | `"rescan"` | 默认循环模式 |
| `device.*` | 见 §7 | 每次 GET 可 best-effort 刷新；昂贵探测失败时保留上次值并在日志说明 |
| `device.capture_*` | int \| null | 仅在有过成功 preview 后填最近一次截图像素尺寸 |
| `preview` | object \| null | 见 §4.2；进程重启后可为 null |
| `job` | object \| null | 见 §4.4 |

### 4.2 POST `/api/detect-tap/preview`（`extra=forbid`）

| 字段 | 类型 | 默认 | 约束 |
| --- | --- | --- | --- |
| `confidence` | float \| omit | defaults | ∈ `[CONFIDENCE_MIN, CONFIDENCE_MAX]` |
| `model_path` | string \| null | `null` | `null`/省略 → 默认模型。显式路径：必须可解析到允许路径族内现存 `.onnx`；族外 → 422 `PATH_NOT_ALLOWED`（detail 固定中文「只能使用 runs/train 或 backend/config/model 下的文件」，**禁止**回显盘符）；不存在 → 404 `MODEL_NOT_FOUND`；非检测 ONNX → 422 `MODEL_INVALID`；无 onnxruntime → 503 `MODEL_RUNTIME_MISSING` |
| `class_ids` | int[] | omit | omit | 若传：仅用于响应里标记 `selected`；**不**在 preview 阶段过滤掉其它框（便于用户勾选）。非法 id → 422 `VALIDATION_ERROR` |

成功 **200**：

```json
{
  "ok": true,
  "preview": {
    "id": "dtprev_…",
    "created_at": "2026-12-06T01:00:00+08:00",
    "image_url": "/api/detect-tap/preview/image",
    "media_type": "image/jpeg",
    "capture_width": 1600,
    "capture_height": 2560,
    "wm_size_width": 1600,
    "wm_size_height": 2560,
    "display_rotation": 0,
    "coord_transform": "rot0",
    "oriented_width": 1600,
    "oriented_height": 2560,
    "scale_x": 1.0,
    "scale_y": 1.0,
    "model_source": "default",
    "model_name": "yolo26.onnx",
    "confidence": 0.25,
    "detections": [
      {
        "class_id": 0,
        "class_name": "老鼠",
        "confidence": 0.91,
        "x1": 0.10,
        "y1": 0.20,
        "x2": 0.30,
        "y2": 0.50,
        "center_x": 0.20,
        "center_y": 0.35,
        "tap_x": 320,
        "tap_y": 896,
        "selected": true
      }
    ]
  },
  "device": { "...": "同 GET.device，已按本次截屏刷新尺寸字段" }
}
```

规则：

- **同步**完成截屏与检测（预期数秒内）。若点击作业活动中 → 409 `DETECT_TAP_BUSY`。
- 设备不可用错误见 §8（创建 preview 前直接 ErrorResponse）。
- `detections[].x1..y2` / `center_*`：相对**截图像素**的归一化分数（与现网 `Detection` 一致）。
- `tap_x` / `tap_y`：按 §5 / §5.3.1（含轴向对齐）用**本次** capture/wm 尺寸及选定变换算出的整数，供 UI 展示与 `same_frame` 作业使用；与真实 `input tap` **同一公式**。
- `display_rotation`：本次**读到**的显示器旋转 `0|1|2|3`（Android `Surface` 语义：设备自然方向 → 当前显示方向，见 §5.2）。**它不自动等于**本帧套用的 `coord_transform`。未读到则写 `0`。同向下即使 R 非 0，变换仍为 `rot0`（见 §5.3.1）。
- `coord_transform`：本帧**实际套用**的变换名：`rot0` / `rot90` / `rot180` / `rot270`（由 §5.3.1 按尺寸关系选定；**同向始终 `rot0`**，转置为 `rot90` 或 `rot270`；**不必**与 `display_rotation` 数值一一对应）。
- `oriented_width` / `oriented_height`：截图像素经选定变换后的逻辑尺寸（再 scale 到 `wm_size_*`）。同向走 `rot0` 时即 `capture_width` / `capture_height`。
- `scale_x` / `scale_y`：**选定变换之后**的 `wm_size_width/oriented_width`、`wm_size_height/oriented_height`（不再是未对齐时直接 `wm/capture`）。
- `image_url` 为 API 相对路径；图像可含画框叠层（推荐），亦可为原图由前端按 `detections` 自绘——**叠层坐标必须与 detections 同一 capture 空间**。
- 只保留**一份**最新 preview；新 preview 覆盖旧图。

`GET /api/detect-tap/preview/image`：无 preview → 404 `DETECT_TAP_PREVIEW_NOT_FOUND`；成功返回图像字节，`Content-Type` 与 `media_type` 一致。

### 4.3 POST `/api/detect-tap/run`（`extra=forbid`）

| 字段 | 类型 | 默认 | 约束 |
| --- | --- | --- | --- |
| `class_ids` | int[] | （必填） | 非空；元素 ≥0；必须都存在于**当前类别表**（有 workspace → 以其 `classes.txt` 为准，**空表/缺文件不回退**模型 names；无 workspace → 模型 metadata names；见已确认 O2 与 §13.1 O2 澄清）。重复 id 去重保留顺序 |
| `confidence` | float \| omit | defaults | 同 preview |
| `model_path` | string \| null | `null` | 同 preview 路径族规则 |
| `tap_interval_ms` | int \| omit | 800 | ∈ `[100, 10000]` |
| `max_taps` | int \| omit | 50 | ∈ `[1, 500]` |
| `mode` | `"rescan"` \| `"same_frame"` \| omit | `"rescan"` | 见 §6 |
| `preview_id` | string \| omit | 最近 preview | `same_frame` **必填**且必须等于当前 preview.id；`rescan` 可省略（仍建议先 preview） |

**不接受**：Python 解释器路径、adb 路径、绝对盘符模型、工程区图像路径、未知字段、自动开始标志。

成功 **202**：`{ok:true, job: DetectTapJob}`（`status` 为 `starting` 或已 `running`）。

启动前检查顺序（建议）：

1. 本资源活动 → `DETECT_TAP_BUSY`
2. 自动标注活动 → `AUTO_LABEL_BUSY`
3. 训练/导出活动 → `TRAIN_EXPORT_BUSY`
4. 视频检测活动 → `VIDEO_DETECT_BUSY`
5. adb / 设备 / 模型 / class_ids / preview_id（若需）

创建 job 前失败 → 直接 ErrorResponse。已 202 后失败 → `job.status=failed` + `error`。

### 4.4 `DetectTapJob`（线协议）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 本任务唯一 id（建议 UUID / `dtjob_…`） |
| `status` | string | 见 §9 |
| `mode` | `"rescan"` \| `"same_frame"` | 实际模式 |
| `class_ids` | int[] | 选定类别 |
| `class_names` | string[] | 与 class_ids 对齐的展示名（启动时快照） |
| `confidence` | float | 实际阈值 |
| `tap_interval_ms` | int | 实际间隔 |
| `max_taps` | int | 上限 |
| `taps_done` | int | 已成功注入的 tap 次数（单调不减） |
| `taps_attempted` | int | 已尝试次数（含失败注入，可选；若实现成本高可 = taps_done + 失败次数或省略，见 O3） |
| `current_step` | string | 短状态文案：`connecting` / `capturing` / `detecting` / `tapping` / `waiting` / `done` 等 |
| `last_tap` | object \| null | `{class_id, class_name, tap_x, tap_y, confidence}` 最近一次成功点 |
| `model_source` | `"default"` \| `"custom"` | |
| `model_name` | string | 文件名 |
| `preview_id` | string \| null | same_frame 所用；rescan 可为启动时参考 preview |
| `device_serial` | string \| null | 作业绑定的 serial（启动时快照） |
| `error` | string \| null | 失败时中文原因（无盘符路径） |
| `log_tail` | string[] | 最近日志行 |
| `log_line_count` | int | 总行数（截断前计数） |
| `log_truncated` | bool | 是否截断 |
| `started_at` | string \| null | ISO8601 |
| `finished_at` | string \| null | ISO8601 |

进度展示：`taps_done` / `max_taps` + `current_step`。

### 4.5 DELETE `/api/detect-tap`

- 无活动作业：200，`{ok:true, job: null}` 或返回最近终态 job（实现二选一，推荐返回最近 job 快照）。
- 有活动作业：进入 `cancelling` → `cancelled`；200 带 job。
- **不承诺**撤销已发出的 tap。

---

## 5. 坐标空间（SSOT）

### 5.1 三套量

| 名称 | 来源 | 单位 |
| --- | --- | --- |
| 截图像素 | `adb exec-out screencap -p` 解码后的图像 `capture_width × capture_height` | 像素 |
| 检测框 | `OnnxDetector` 输出，归一化到**该截图**宽高 | 分数 ∈ [0,1] |
| 设备 tap | `adb shell input tap X Y` | 整数；与当前默认显示器的 `wm size` 坐标系一致 |

现场证据（Xiaomi Pad `21051182C` / `nabu`，`_test_evidence/20261205-1054`）：同一 preview 可稳定出现 `capture=2560×1600` 且 `wm=1600×2560`（轴向相对转置）。此时**禁止**仅用独立 `scale_x=wm_w/capture_w`、`scale_y=wm_h/capture_h`（旧 v0.1 §5.3）；必须先按本节做旋转对齐，再 scale。预览列出的 `tap_*` 与真实点击共用本公式。

### 5.2 推荐探测命令（实现约束）

1. 解析 `adb devices -l`：取 `state=device` 的一台（多设备策略见 O4）。
2. 截屏：`adb -s {serial} exec-out screencap -p` → PNG 字节；解码得 `capture_width/height`。
3. 尺寸：`adb -s {serial} shell wm size` → 解析 `Physical size: W×H`；若存在 `Override size: W×H`，**tap 空间优先用 Override**；并把采用的值写入 preview/job 的 `wm_size_*`。
4. **显示器旋转（转置时判定 90° vs 270° 的权威来源）**：必须 best-effort 读取 `display_rotation ∈ {0,1,2,3}`，语义对齐 Android `Surface.ROTATION_*`（**逆时针**）：`0`=ROTATION_0，`1`=ROTATION_90，`2`=ROTATION_180，`3`=ROTATION_270。**R 表示「设备自然方向 → 当前显示器方向」，不是「本帧截图相对 wm 还差几次旋转」**；如何选用变换见 §5.3.1（同向始终 `rot0`，不得把 R 无条件套进公式）。推荐探测顺序（前者成功即停）：
   1. `adb -s {serial} shell dumpsys display`：在**默认显示器**段落内解析（大小写不敏感）`mCurrentOrientation=N` / `currentOrientation=N` / `mRotation=N` / `rotation=N`（N 为 0–3 整数）；若多段冲突，取标记为 default / built-in 的那一段；都无法判定则进入下一条。
   2. `adb -s {serial} shell dumpsys window displays`：同上解析 `mRotation` / `rotation`。
   3. `adb -s {serial} shell settings get system user_rotation`：仅当输出为 `0|1|2|3` 时采用；`-1`/空/其它 → 视为未得到。
5. （可选信息）`wm density` → `wm_density`；**不参与** tap 换算（`input tap` 用像素不是 dp）。
6. 点击：`adb -s {serial} shell input tap {tap_x} {tap_y}`。

USB 与 Wi-Fi 调试均走同一 adb 通道；Wi-Fi 时 `serial` 形如 `192.168.x.x:5555`，`transport=tcp`。

### 5.3 换算公式（必须写死；含轴向对齐）

对任一检测框：先取截图中心像素；再按 **§5.3.1** 根据本帧尺寸关系选定 `coord_transform`（**不得**把 `display_rotation` 无条件当作「截图相对 wm 的旋转」）；再按下表映射到逻辑坐标，最后 scale 并 clamp。

`display_rotation`（R）的语义是「设备自然方向 → 当前显示器方向」，不是「截图相对 wm 还差几次旋转」。变换库如下（v0.2 实际选用规则只在 §5.3.1：同向只用 `rot0`，转置只用 `rot90`/`rot270`；`rot180` 列入变换库但不在 v0.2 自动选用）。

```
center_x = (x1 + x2) / 2          # 归一化（截图空间）
center_y = (y1 + y2) / 2
cx_px = center_x * capture_width  # 截图像素
cy_px = center_y * capture_height
cw = capture_width
ch = capture_height
ww = wm_size_width
wh = wm_size_height
R  = display_rotation             # 读到的 0|1|2|3；未读到按 §5.3.1 记 0。选定变换见 §5.3.1，不要写成 if R == …

# --- 按 §5.3.1 得到本帧 coord_transform，再映射到定向逻辑坐标 ---
if coord_transform == "rot0":
    ox, oy = cx_px, cy_px
    ow, oh = cw, ch
elif coord_transform == "rot90":  # 90° CCW；仅转置且 R=1
    ox, oy = cy_px, (cw - 1 - cx_px)
    ow, oh = ch, cw
elif coord_transform == "rot180":  # 变换库保留；v0.2 同向不套用，见 §5.3.1 已知限制
    ox, oy = (cw - 1 - cx_px), (ch - 1 - cy_px)
    ow, oh = cw, ch
elif coord_transform == "rot270":  # 270° CCW（即 90° CW）；仅转置且 R=3
    ox, oy = (ch - 1 - cy_px), cx_px
    ow, oh = ch, cw
else:
    → 错误（不应到达）

# --- 尺寸一致性（强制）---
# 选定变换后逻辑画布与 wm 必须同向（宽高比一致，允许整数缩放）。
# 用交叉相乘避免浮点：ow*wh == oh*ww。
if ow <= 0 or oh <= 0 or ww <= 0 or wh <= 0:
    → 502 COORD_SPACE_MISMATCH
if ow * wh != oh * ww:
    → 502 COORD_SPACE_MISMATCH（detail 中文说明 capture/wm/变换不一致，不回显盘符）

scale_x = ww / ow
scale_y = wh / oh
tap_x = round(ox * scale_x)
tap_y = round(oy * scale_y)
tap_x = min(max(tap_x, 0), ww - 1)
tap_y = min(max(tap_y, 0), wh - 1)
```

当本帧为**同向**（因而走 `rot0`）且 `cw==ww && ch==wh` 时 scale=1，tap 即截图中心像素取整（与旧常见路径兼容）。

**预览叠框与实际 tap**：UI 用归一化框画在截图上（截图空间）；`detections[].tap_x/tap_y` 与 `rescan`/`same_frame` 真实 `input tap` **必须**走本小节同一实现（同一套 §5.3.1 选定的变换、同一公式）。禁止前端或后端各算一套。

#### 5.3.1 如何选择变换（含 90 vs 270）

`display_rotation`（R）表示「设备自然方向到当前显示器方向」的 Android `Surface` 旋转，**不是**「本帧截图相对 `wm size` 还差几次旋转」。常见情形：设备实际已处于 90°/270°，但 `screencap -p` 已把图像摆正，于是 capture 与 wm **已经同向**。此时若再按 R 套用 `rot90`/`rot270`，或因读到 `R∈{1,3}` 报 `COORD_SPACE_MISMATCH`，会点偏或误报 502。

先按尺寸关系分类（整数像素）：

| 关系 | 判定 |
| --- | --- |
| **同向** | `cw == ww && ch == wh`，或更一般 `cw * wh == ch * ww`（同宽高比、可缩放）且 **非** 转置 |
| **转置** | `cw == wh && ch == ww`（精确轴互换），或更一般 `cw * ww == ch * wh` 且 `cw != ww`（宽高比互为倒数） |
| **其它** | 既不同向也不转置 → 直接 502 `COORD_SPACE_MISMATCH` |

再按下述规则选择 `coord_transform`（必须写死；禁止实现自行发明）：

1. **尺寸关系为转置**（保持原草案）：
   - 必须读到 `R∈{1,3}`，再套用对应变换：`1` → `rot90`，`3` → `rot270`。
   - 读不到合法 R → 502 `DISPLAY_ROTATION_UNAVAILABLE`。
   - 读到 `R∈{0,2}` → 502 `COORD_SPACE_MISMATCH`。
   - **90° vs 270° 不得猜测**：禁止用启发式「随便挑一个」。
2. **尺寸关系为同向**：把本帧截图视为已与 wm 同向（含 `screencap -p` 已摆正的常见情形）。**始终**套用 `rot0` 再 scale。即使读到 `R∈{1,2,3}`，也**不得**再加旋转，也**不得**因此报 `COORD_SPACE_MISMATCH`。响应中 `coord_transform=rot0`；`display_rotation` 仍记录实际读到的值（未读到则写 `0`）。日志须注明「本帧同向，未叠加旋转」。
3. **v0.2 已知限制**：同向且读到 `R=2` 时，若截图其实仍是自然方向的颠倒图，按 `rot0` 点击可能上下/左右颠倒。本刀**不**发明颠倒猜测（不自动改套 `rot180`）。
4. `rescan` 每一轮点击前重截屏、重读 `wm size` 与 `display_rotation`，按新尺寸关系与本小节规则重选变换并重算；`same_frame` 使用该帧 preview 已冻结的变换与 `tap_*`。

### 5.4 作业过程中的旋转 / 密度 / 多屏

- **作业中旋转/分辨率变化**：默认 `rescan` 每次点击后重截屏并重读 `wm size` + `display_rotation`；按新尺寸关系与 §5.3.1 重选变换并重算（同向仍始终 `rot0`）。`same_frame` 不重截，若用户旋转设备可能导致点偏——须在 UI/日志警告；不在 v0.1/v0.2 自动中止（见 O5）。**本节不替代 §5.3.1 对「同一帧内轴向不一致」的硬性对齐。**
- **密度 / 591dpi 等**：只记录 `wm_density`；**换算不用 density**。
- **多显示器**：v0.1/v0.2 仅默认显示器（不传 `input` 的 display id / 不按物理多屏拆）；外接屏不保证。

### 5.5 预览与点击一致

- UI 叠框必须用 preview 的归一化框画在 `preview/image`（或等比例容器）上（框在**截图空间**）。
- 实际 tap 必须用服务端按 §5.3 / §5.3.1 计算的 `tap_x/tap_y`（同向始终 `rot0`；仅转置时用 R 选择 90/270；`rescan` 每轮重算；`same_frame` 用该帧 preview 内预计算值）。
- preview 响应中的 `tap_*`、`scale_*`、`coord_transform`、`oriented_*` 必须与即将用于点击的公式一致，便于对照取证。
- **禁止**前端自行把 CSS 像素直接当 adb 坐标发给后端（后端不接受客户端 tap 坐标字段）。

---

## 6. 点击循环与选框规则

### 6.1 `mode=rescan`（默认）

```
loop:
  截屏 → 检测 → 过滤（class_id ∈ class_ids 且 confidence ≥ 阈值）
  若无候选: 成功结束 finished（taps_done 可为 0..max）
  若 taps_done >= max_taps: finished
  选取一个候选（§6.3）→ input tap → taps_done++
  等待 tap_interval_ms（可取消）
```

### 6.2 `mode=same_frame`（非默认）

- 使用 `preview_id` 对应帧的 detections，按 §6.3 排序后依次 tap；**两次 tap 之间不重截屏、不重检测**。
- 仍遵守 `tap_interval_ms` 与 `max_taps`。
- 适用：「画面静止、想按当前框清点」；默认产品路径不要用它。

### 6.3 候选排序（确定性）

在过滤后的集合中排序：

1. `confidence` 降序
2. `center_y` 升序
3. `center_x` 升序
4. `class_id` 升序

`rescan` 每轮取排序后**第一个**；`same_frame` 按该序依次取，跳过已点过的（按框索引，不按类别去重——同类多个框可点多次）。

### 6.4 禁止自动开点

- 设备连接、preview 成功、页面打开：**都不得**隐式调用 `run`。
- 仅用户触发的 `POST /api/detect-tap/run` 可开始点击。

---

## 7. 设备状态字段

| 字段 | 含义 |
| --- | --- |
| `adb_available` | 本机能解析并执行 adb（PATH 或配置）。false → 相关写操作 503 `ADB_NOT_FOUND` |
| `connected` | 存在 `state=device` 的设备 |
| `serial` | 选用设备序列号；无则 null |
| `transport` | `"usb"` \| `"tcp"` \| `"none"` |
| `state` | `"device"` \| `"unauthorized"` \| `"offline"` \| `"none"` \| 其它 adb 原文（稀有值原样小写） |
| `product` / `model` | 来自 `devices -l` 或 `getprop`；可空 |
| `wm_size_*` / `wm_density` | 见 §5；未探测可为 null |
| `capture_*` | 最近成功截图像素；无 preview 则 null |
| `display_rotation` | 最近一次**读到**的显示器旋转 `0|1|2|3`（语义见 §5.2 / §5.3.1；未读到且已走过同向路径时为 `0`）。尚未 preview 且未单独探测可为 null。该字段记录读数，**不**表示一定套用了对应旋转 |

无设备 / unauthorized 时仍允许 GET（把 state 告诉前端）；`preview`/`run` 则报错。

---

## 8. 错误码

`detail` 中文；**禁止**把用户传入的非法盘符路径或本机 adb 绝对路径原样写入 `detail` / job 字段。

| error | HTTP | 场景 |
| --- | --- | --- |
| `DETECT_TAP_BUSY` | 409 | 本资源活动冲突（再 preview/run 等） |
| `DETECT_TAP_PREVIEW_NOT_FOUND` | 404 | 无 preview / 图像已失效 |
| `ADB_NOT_FOUND` | 503 | 本机未安装或找不到 adb |
| `DEVICE_NOT_FOUND` | 404 | 无已连接设备（`adb devices` 无 `device`） |
| `DEVICE_UNAUTHORIZED` | 403 | 设备 `unauthorized`（未点允许调试） |
| `DEVICE_OFFLINE` | 409 | 设备 offline / 连接丢失（作业中也可导致 failed） |
| `TAP_INJECT_FAILED` | 502 | `input tap` 失败（含小米未开「USB 调试（安全设置）」等注入被拒）；detail 给可操作提示，不回显 shell 原文里的本机路径 |
| `SCREENCAP_FAILED` | 502 | 截屏失败 |
| `DISPLAY_ROTATION_UNAVAILABLE` | 502 | capture 与 wm **轴向转置**（或互为倒数宽高比）但无法读到合法 `display_rotation∈{0,1,2,3}`，因而不能在 90°/270° 间判定；**禁止**猜测 |
| `COORD_SPACE_MISMATCH` | 502 | capture / wm / `display_rotation` 组合自相矛盾（例如尺寸为**转置**却读到 R∈{0,2}；或选定变换后逻辑画布与 wm 宽高比不一致；或既非同向也非转置；或宽高 ≤0）。**同向即使读到 R∈{1,2,3} 也不用本错误码** |
| `AUTO_LABEL_BUSY` | 409 | **复用** |
| `TRAIN_EXPORT_BUSY` | 409 | **复用** |
| `VIDEO_DETECT_BUSY` | 409 | **复用** |
| `PATH_NOT_ALLOWED` | 422 | **复用**：模型路径越出允许族 |
| `MODEL_NOT_FOUND` | 404 | **复用** |
| `MODEL_INVALID` | 422 | **复用** |
| `MODEL_RUNTIME_MISSING` | 503 | **复用** |
| `VALIDATION_ERROR` | 422 | **复用**：字段/extra/class_ids |
| `STORAGE_ERROR` | 500 | **复用**：临时区读写失败 |
| `INTERNAL_ERROR` | 500 | **复用** |

作业中设备断开 / tap 失败：进入 `failed`，`error` 用上表对应中文语义（不必再抛 HTTP）。

---

## 9. 状态机

```
（无活动）──POST /run──► starting ──► running ──► finished
                           │            │
                           │            ├─DELETE──► cancelling ──► cancelled
                           │            └─失败──► failed
                           └─启动失败──► failed 或创建 job 前 ErrorResponse
```

| 状态 | 活动？ | 含义 |
| --- | --- | --- |
| `starting` | 是 | 已受理：校验设备/模型等 |
| `running` | 是 | 截屏/检测/点击/等待循环中 |
| `cancelling` | 是 | 已请求取消 |
| `finished` | 否 | 正常结束（含「无候选可点」） |
| `cancelled` | 否 | 取消终态 |
| `failed` | 否 | 失败；`error` 非空 |

- 活动 = `starting|running|cancelling`。同一时刻最多一个点击作业。
- preview **不是** job；但与活动 job **互斥**（活动中 preview → 409）。
- 终态可被下一次成功 `run` 整单替换。

### 9.1 日志

- 默认保留最近 **200** 行；`since_line` 语义同既有长作业。
- 可记录：选用 serial、wm/capture 尺寸、尺寸关系（同向/转置）、`display_rotation`、`coord_transform`、oriented 尺寸、scale、每次 tap 的 class/坐标/confidence、重截屏、错误摘要。同向时**必须**注明「本帧同向，未叠加旋转」（即使读到 R 非 0）。
- 日志行若含工具绝对路径，UI **不以日志为权威路径**。

---

## 10. 并发约束

### 10.1 本资源必须实现（不改旧契约正文）

| 场景 | 行为 |
| --- | --- |
| 本资源活动时再 POST preview/run | 409 `DETECT_TAP_BUSY` |
| 自动标注活动时 preview/run | 409 `AUTO_LABEL_BUSY` |
| 训练/导出活动时 preview/run | 409 `TRAIN_EXPORT_BUSY` |
| 视频检测活动时 preview/run | 409 `VIDEO_DETECT_BUSY` |
| 活动中 DELETE 取消 | 允许 |
| 与工程区抽帧 `VIDEO_BUSY` | 不直接互锁 |

### 10.2 对称拒绝（已确认 O1）

是否在 auto-label / train-export / video-detect **启动时**检查本资源活动：

- **推荐**：要对称（避免双吃 GPU / 抢设备）。
- **本刀限制**：写入反向拒绝需改旧契约正文 → **禁止本刀改旧文**；拍板后另开补丁。

---

## 11. 前端页面所需状态（显示名留给设计）

建议 view key：`detect-tap`（实现时写入 `NAVIGATION`，本刀不改代码）。

页面应能：

1. 展示 `device`（连接方式、state、型号、分辨率）。
2. 触发 preview；展示 `preview/image` + 框列表；多选类别（来源 `GET /api/classes`，提交 **id**）。
3. 配置 confidence / interval / max_taps；高级可选 mode（默认隐藏 same_frame 或次要入口）。
4. 仅用户点击「开始点击」才 POST run；展示 taps_done/max_taps、current_step、last_tap、日志；可取消。
5. 不展示盘符；模型覆盖若提供 UI，只能选允许族（或隐藏覆盖、只用默认）。

---

## 12. 明确不做

- 不把 `/api/video-detect` 扩成点击；不写回工程区标注。
- 不在前端调 adb / 不让用户填 adb.exe 盘符。
- 不引入 ultralytics 到标注后端。
- 不默认 `same_frame`；不设备连上自动点。
- 不支持同时操作多台设备（v0.1 单设备，见 O4）。
- 不承诺 root、不接 Appium/scrcpy 控制协议（截屏可用 adb screencap，不强制 scrcpy）。
- 本刀不改旧契约正文、不实现、不自测。

---

## 13. 已确认（推荐即终稿）

下列取舍已于 2026-12-06 按文中推荐确认，推荐即终稿。

| ID | 项 | 推荐 |
| --- | --- | --- |
| **O1** | 其它长作业启动时是否对称拒绝本资源 | **要对称**；另开补丁改 auto-label / train-export / video-detect 启动检查，返回 `DETECT_TAP_BUSY` |
| **O2** | 无 workspace 时 `class_ids` 校验基准 | 有 workspace → `classes.txt`；无 → 允许按模型 metadata names 的 id；UI 仍应在有 workspace 时用 `/api/classes` |
| **O3** | 是否暴露 `taps_attempted` | v0.1 可只做 `taps_done`；失败注入直接 `failed` 不要求累计 attempted |
| **O4** | 多台 adb 设备同时在线 | v0.1：**恰好一台** `device` 才允许 preview/run；0 台 → `DEVICE_NOT_FOUND`；>1 台 → 422 `VALIDATION_ERROR`（detail 提示只留一台或断开其它），后续再加 `serial` 选择器 |
| **O5** | `same_frame` 过程中旋转/分辨率变化 | 不自动 abort；文档+UI 警告；`rescan` 为默认可自愈 |
| **O6** | preview 图像是否服务端画框 | **推荐服务端画框**（与 video-detect 成片一致），前端仍可用 detections 做列表勾选 |

### 13.1 v0.2 已确认补充（不推翻 O1–O6 原确认）

| ID | 项 | 已确认口径 |
| --- | --- | --- |
| **O2 澄清** | workspace 存在但 `classes.txt` 为空或缺失时，`class_ids` 是否回退模型 names | **不回退**。只要判定「有 workspace」，即以该工程类别表为准：文件缺失或空文件 → 视为空表 → 任何 `class_ids` 均 422 `VALIDATION_ERROR`（「类别编号 … 不存在」）。**仅当无 workspace** 时才允许按模型 metadata names。测试「一般」项与此对齐；实现不得在有 workspace 时因空表静默改走模型 names。 |
| **O7** | 同向时是否始终 `rot0` | **已确认并并入 §5.3.1**：尺寸同向时**始终**套用 `rot0` 再 scale（不论是否读到 R，即使 `R∈{1,2,3}` 也不再加旋转、不报 `COORD_SPACE_MISMATCH`）；`display_rotation` 仍记录读数（未读到写 `0`）。转置且不可读 → 必须 `DISPLAY_ROTATION_UNAVAILABLE`，禁止猜 90/270。同向且 `R=2` 时可能颠倒点击为 v0.2 已知限制，本刀不发明颠倒猜测。`dumpsys` 字段名的 OEM 差异按 §5.2 顺序解析即可。 |

---

## 14. 给后端 / 算法实现要点

1. 新建 engine（如 `DetectTapEngine`），进程内单 job；adb 调用超时与取消标志。
2. 复用 `OnnxDetector`；模型路径复用 train-export 的允许族校验（`PATH_NOT_ALLOWED`）。
3. 截屏字节落 `backend/output/detect-tap/`；预览 JPEG 质量控制在可预览清晰度。
4. 小米平板：`TAP_INJECT_FAILED` 的 detail 提示检查「USB 调试（安全设置）」/无线调试授权。
5. 前端不得传 tap 坐标；只传 class_ids 与模式。
6. 坐标：实现必须遵守 §5.3 / §5.3.1；**禁止**在 capture/wm 转置时仅用旧独立 scale；**同向始终 `rot0`**，不得因读到 `R∈{1,2,3}` 再旋转或报 `COORD_SPACE_MISMATCH`；preview 与 tap 共用一处函数。
7. 测试交测试 bot：无设备、unauthorized、假 adb、路径越界不回显盘符、活动中互斥、rescan 重截屏、取消；**另测** capture/wm 转置下 tap 与 `coord_transform`（对比 dumpsys rotation，且不得猜测 90/270）；以及**同向**但 `display_rotation∈{1,3}` 时仍为 `rot0`、不报 502。

---

## 15. 本轮写入

- 仓：`docs/yolo26-detect-and-tap-contract.md`
- 箱：`/workspace/deliverables/yolo26-detect-and-tap-contract.md`
- UTF-8 LF；未 commit / push；未改业务代码与其它契约正文。

### 15.1 变更记录

| 版本 | 时间（Asia/Shanghai） | 说明 |
| --- | --- | --- |
| v0.1 | 2026-12-06 | 首次冻结；O1–O6 确认；SHA256 `76ddaca6cf39c66f766fa020be779a51d68fb6de7f56e86d598e9e7a392163f1` |
| v0.2 | 2026-12-06 | §5 补同一帧 capture↔wm 轴向转置对齐（`display_rotation` 0/1/2/3 公式、错误码、响应字段）；O2 空表不回退澄清 + O7；现已冻结。点击仍为 adb `input tap`。 |
| v0.2（§5.3.1 再修订） | 2026-12-06 02:23 | 按审查意见改写 §5.3.1：同向始终 `rot0`（即使读到 R∈{1,2,3} 也不再旋转、不误报 502）；转置分支与 `DISPLAY_ROTATION_UNAVAILABLE` / `COORD_SPACE_MISMATCH` 保持不变；记录 R=2 同向可能颠倒为已知限制。O2 澄清已确认；O7 并入同向始终 `rot0`。GET 示例补 `device.display_rotation`。现已冻结。 |
