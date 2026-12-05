# Yolo26-Annotation：训练 / 导出 / 设为默认模型 — 路径策略补丁契约（v0.1）

- 状态：**已冻结**（2026-12-05 P1–P5 已按文中推荐确认，作为实施基准）。本文件是对已冻结训练/导出 API 契约的**路径策略补丁**，不是新 HTTP 资源。
- 不改旧文正文：`/workspace/deliverables/yolo26-train-export-onnx-contract.md`（箱上 v0.1）。仓库 `docs/` 无该旧文副本。本补丁**取代**旧文中下列条款的效力（其余状态机 / 并发 / 日志 / 错误信封仍以旧文为准，除非本文件另有声明）：
  - §0 / §4.1：`defaults.default_project`、`default_model_path`、`default_pretrained_weights` 的**绝对路径**形状
  - §0 / §4.2：`project` / `name` / `exist_ok` 缺省与语义（含「可不传 project、exist_ok=false 可递增」）
  - §4.4：`run_dir` / `best_pt_path` / `last_pt_path` / `onnx_path` / `used_weights_path` 可含绝对路径、可指向 `train2`/`train-N` 的表述
  - §7.1 规则 2–3：导出缺省可「锁定任意 best」或全 `runs/` 下 `find_default_weights` 落到递增目录
  - §11.6：defaults「现算绝对路径、不要缓存过期盘符」——改为现算**仓库根相对、正斜杠**路径
- 仓库：wondron `D:\01-code\Yolo26-Annotation`（machineId `fada9197-1d47-44f2-8e45-fdb157d8e181`）。
- 落笔实核：2026-12-05 15:29–15:40 Asia/Shanghai（UTC+8）。
- 确认冻结：2026-12-05 15:38 Asia/Shanghai（UTC+8）。
- 授权：只写本补丁（仓 `docs/` + 箱 deliverables）；不改应用代码、不 commit / push、不 fan-out、不启停服务、不给用户发消息。不改 `docs/yolo26-video-detect-demo-contract.md`。

---

## 0. 一页结论

1. **唯一训练落点**：`{REPO_ROOT}/runs/train`（Windows 磁盘上即 `runs\train`）。新训练**固定覆盖**该目录，等价脚本 `--project {REPO_ROOT}/runs --name train --exist-ok`。**禁止**再生成 `train-2` / `train-7` / `train2` 等递增目录。
2. **唯一导出落点**：ONNX 写在 `runs/train/weights/`（与所用 `best.pt` 同目录）。正常缺省权重 = `runs/train/weights/best.pt`。
3. **唯一默认模型落点**：`backend/config/model/yolo26.onnx`；设为默认模型时先备份为同目录 `yolo26.onnx.bak`（只留最近一份），再覆盖。
4. **允许路径族**（响应与界面只许出现这两族，仓库根相对、正斜杠）：
   - `runs/train/**`
   - `backend/config/model/**`
5. **磁盘保留**：已有 `runs/train-2`…`train-7`（及同类递增目录）**不删除**；默认训练 / 导出 / 找权重**不再使用**它们；API / UI **不列出**它们。
6. **兼容旧请求**：`project` / `name` / `exist_ok` 仍可出现在 POST body（兼容未改完的前端），服务端**忽略**并按强制值执行，**不因传了旧值而 422**。`defaults` 与 `job` 只反映强制后的相对路径。
7. **破坏性更新（一刀切，无兼容窗）**：响应中路径字段改为仓库根相对 + `/`，**禁止**盘符绝对路径（旧契约曾写绝对路径，以本补丁为准）。

---

## 1. 实核摘要（落笔前）

| 项 | 实核 |
| --- | --- |
| HEAD | `909a53484b42fc0ca2b676cabd3d09912ac934f3`（`909a534` 忽略测试验收证据目录，2026-12-05 00:24:28 -0700） |
| 分支 | `main`…`origin/main [ahead 6]` |
| porcelain（勿碰） | `M backend/app/services/video_detect.py`、`M backend/tests/test_video_detect_http.py`（本刀零改） |
| `docs/` | 已有 `yolo26-video-detect-demo-contract.md`（**不改**） |
| 磁盘 `runs/` | 存在 `train`、`train-2`…`train-7`；`runs/train/weights/` 有 `best.pt` / `last.pt` / `best.onnx` |
| 默认模型 | `backend/config/model/yolo26.onnx`（及 `.bak`）已存在 |
| 引擎 | `DEFAULT_PROJECT = REPO_ROOT/"runs"`；`exist_ok` 默认 false → 递增；`_refresh_artifact_paths` / `find_default_weights` 可落到 `train-N`（51599a7 连字符识别仍在，作兜底） |
| 前端 | `TrainExportPanel` 高级区可改 `name` / `project` / `existOk`；`TrainExportStatus` 已有「设为默认模型」 |
| Schema | `StartTrainRequest` 仍含 `name`/`project`/`exist_ok`；defaults/job 路径现为绝对字符串 |

---

## 2. 强制写入落点与可冻结字段

### 2.1 常量（实现必须钉死）

| 逻辑名 | 仓库根相对（wire） | 磁盘（Windows） |
| --- | --- | --- |
| `FIXED_PROJECT` | `runs` | `{REPO_ROOT}\runs` |
| `FIXED_NAME` | `train` | 子目录名 `train` |
| `FIXED_RUN_DIR` | `runs/train` | `{REPO_ROOT}\runs\train` |
| `FIXED_WEIGHTS_DIR` | `runs/train/weights` | `...\runs\train\weights` |
| `FIXED_BEST_PT` | `runs/train/weights/best.pt` | 同上 |
| `FIXED_LAST_PT` | `runs/train/weights/last.pt` | 同上 |
| `FIXED_DEFAULT_ONNX` | `backend/config/model/yolo26.onnx` | `{REPO_ROOT}\backend\config\model\yolo26.onnx` |
| `FIXED_DEFAULT_ONNX_BAK` | `backend/config/model/yolo26.onnx.bak` | 同上 |

训练启动 argv 必须带：`--project <FIXED_PROJECT 绝对>`、`--name train`、`--exist-ok`（覆盖 `runs/train`，不递增）。

### 2.2 POST `/api/train-export/train` 字段处置

| 请求字段 | 旧契约 | 本补丁 |
| --- | --- | --- |
| `project` | 可传；默认 `runs` 绝对 | **忽略**；恒用 `FIXED_PROJECT` |
| `name` | 默认 `train`，可改 | **忽略**；恒用 `train` |
| `exist_ok` | 默认 `false`（可递增） | **忽略**；行为恒等价 `true`（覆盖） |
| `data` / `epochs` / `device` / `imgsz` / `batch` | 不变 | **不变** |
| `model`（预训练 .pt） | 可绝对路径 | 见 §2.5 |

`defaults` 响应：

| 字段 | 本补丁值（示例） |
| --- | --- |
| `default_project` | `runs`（相对，正斜杠） |
| `default_model_path` | `backend/config/model/yolo26.onnx` |
| `default_pretrained_weights` | 见 §2.5 / 已确认 P1：建议不再回绝对盘符；可 `null` 或省略语义上的「仅服务端默认」 |
| `default_data_path` | 仍表示当前 workspace 下 `data.yaml`；**建议**无盘符（workspace 相对或绝对去掉盘符后的形态），见已确认 P2 |

### 2.3 POST `/api/train-export/export`

| 项 | 本补丁 |
| --- | --- |
| 缺省权重（未传 `model`） | **仅** `runs/train/weights/best.pt`（文件存在）。本进程「锁定最近训练 best」若指向该文件则一致；**不得**再扫到 `train-N`。 |
| 缺省失败 | `WEIGHTS_NOT_FOUND` 404；`detail` 中文提示检查 `runs/train/weights/best.pt` 或高级参数指定允许族内路径（如 `last.pt`） |
| 显式 `model` | 必须解析到**允许路径族**内已存在的 `.pt`（§3）；否则 422（见 §5），**不**把非法路径原样写进 `detail`/`job` |
| 成功 ONNX | 落在所选 `.pt` 同目录；正常流程即 `runs/train/weights/*.onnx` |
| `find_default_weights` 全树扫描 | **正常流程禁用**。代码可保留连字符目录识别作异常兜底，但默认策略与 GET/UI **不得**走到递增目录 |

### 2.4 POST `/api/train-export/default-onnx`

沿用现网能力（本补丁只钉路径形状）：

- 目标：`backend/config/model/yolo26.onnx`
- 已有则先写 `backend/config/model/yolo26.onnx.bak`（覆盖旧 bak，不做时间戳多份）
- 请求 `onnx_path`：须指向允许族内已存在 `.onnx`（通常 `runs/train/weights/best.onnx`）
- 响应：`default_model_path` / `backup_path` / `workspace_model_path` 均为**相对**路径（或 workspace 模型路径按 §4 无盘符规则）

### 2.5 预训练权重（输入，非产物）

产品口径要求**响应/界面**只出现两族产物路径；预训练 `.pt` 现网默认在仓库外（如 `C:\Users\...\ultralytics\yolo26n.pt`）。

**推荐（已确认 P1）**：

- 请求 `model` 省略/`null` → 服务端用配置/内置默认预训练（路径不出现在 job 的对外路径字段；`used_weights_path` 对训练任务可为 `null`，或仅在权重已位于允许族内时回相对路径）
- 请求显式传入 `model` → 必须落在允许路径族内，否则 422（不回显非法路径）
- 前端隐藏「预训练权重」路径输入；需要换预训练时由运维/算法把文件放进允许族后再选（或后续另开契约）

---

## 3. 允许路径族与校验

### 3.1 族定义

相对 `REPO_ROOT` 规范化后（解析 `..`、统一 `/`）：

1. 前缀 `runs/train/` 或恰好 `runs/train`
2. 前缀 `backend/config/model/` 或恰好 `backend/config/model/...` 下文件

**不在族内**：`runs/train-2/**`、`runs/train7/**`、任意盘符路径、workspace save dir、仓库外预训练目录。

### 3.2 请求侧

- 训练/导出/设默认 中用户显式给出的**权重/ONNX 路径**（若有）：规范化后必须 ∈ 允许族，且文件存在；否则：
  - 不存在且本可合法 → 沿用 `WEIGHTS_NOT_FOUND` / `MODEL_NOT_FOUND`
  - 路径族非法 → **422 `PATH_NOT_ALLOWED`**（本刀新码，见 §5）；`detail` 只写中文说明「只能使用 runs/train 或 backend/config/model 下的文件」，**禁止**把用户传入的盘符路径原样拼进 `detail` 或 job 字段

### 3.3 响应侧（破坏性，一刀切）

下列字段若非 null，必须是允许族内的相对路径（正斜杠），或对本补丁明确豁免的字段（§4）：

- `defaults.default_project` → `runs`
- `defaults.default_model_path` → `backend/config/model/yolo26.onnx`
- `job.run_dir` → `runs/train`
- `job.best_pt_path` / `last_pt_path` / `onnx_path` / `used_weights_path`（当指向产物时）
- `ApplyDefaultOnnxResponse.default_model_path` / `backup_path`

禁止：`D:\...`、`C:\...`、`\\`、`file://`。

---

## 4. 响应路径形状规范

| 规则 | 要求 |
| --- | --- |
| 基准 | 仓库根 `REPO_ROOT`（`BACKEND_DIR.parent`） |
| 分隔符 | 一律 `/` |
| 盘符 | 禁止 |
| 相对 | 不以 `/` 开头；例如 `runs/train/weights/best.pt` |
| 规范化 | 不含 `.` / `..` 段 |
| `default_data_path` / `job.data_path` | **不**强行塞进两族；须无盘符（推荐：若文件在仓库下则仓库相对；若在当前 workspace 下则对 workspace 相对，或返回「逻辑名」）。具体见已确认 P2 |
| 日志 `log_tail` | 脚本可能仍打印绝对路径；不要求改脚本输出。UI 展示产物路径时**只**用 job/defaults 字段，不解析日志里的盘符行当作权威路径 |

---

## 5. 错误码

| error | HTTP | 场景 |
| --- | --- | --- |
| `PATH_NOT_ALLOWED` | 422 | **新码**：显式路径不在允许族内 |
| `WEIGHTS_NOT_FOUND` | 404 | **复用**：`runs/train/weights/best.pt` 缺失等 |
| `MODEL_NOT_FOUND` | 404 | **复用**：设默认时源 ONNX 不存在 |
| `ONNX_INVALID` | 422 | **复用** |
| `VALIDATION_ERROR` | 422 | **复用**：其它字段 |
| `TRAIN_EXPORT_BUSY` / `AUTO_LABEL_BUSY` / … | 同旧文 | 不变 |

不新造「递增目录」专用码：正常流程根本不应再引用它们。

---

## 6. 与现有 API 的兼容说明

| 项 | 兼容策略 |
| --- | --- |
| 路由 / 方法 / 状态机 / 日志 / 并发 | **不变**（仍 `/api/train-export*`） |
| Body 仍含 `project`/`name`/`exist_ok` | **可继续传**；服务端忽略；不 422 |
| Body `extra=forbid` | **不变**（未知字段仍 422） |
| 响应路径绝对 → 相对 | **破坏性一刀切**；前端须改读取（本刀不改前端代码，实现刀改） |
| `exist_ok=false` 递增行为 | **废除**（被本补丁取代） |
| 导出扫全 `runs/` 最新 best | **废除**为默认策略；固定 `runs/train/weights/best.pt` |
| 设为默认模型 bak | **保持**现网「单份 bak」 |
| 51599a7 连字符识别 | 代码可留；**不得**影响 defaults/缺省导出/UI 所列路径 |

---

## 7. 前端（实现约束；本刀不改代码）

1. 隐藏会改变输出落点的高级项：`project`、`name`、`existOk`（及说明「会变成 train2…」的文案）。
2. 隐藏或不再展示仓库外预训练绝对路径输入（配合 §2.5 / P1）。
3. 界面展示的运行目录 / best / onnx / 默认模型：**只**用响应里的相对路径；不要本地再拼盘符。
4. 「设为默认模型」保留；确认框正文用 `defaults.default_model_path` 与 bak 相对路径。
5. 不要提供浏览/选择 `train-N` 的入口。

---

## 8. job 字段在本补丁下的期望值（训练成功例）

```json
{
  "run_dir": "runs/train",
  "best_pt_path": "runs/train/weights/best.pt",
  "last_pt_path": "runs/train/weights/last.pt",
  "onnx_path": null,
  "used_weights_path": null
}
```

导出成功例：

```json
{
  "used_weights_path": "runs/train/weights/best.pt",
  "onnx_path": "runs/train/weights/best.onnx",
  "run_dir": null
}
```

（若导出脚本实际文件名不是 `best.onnx` 而是权重 stem + `.onnx`，以同目录真实文件名为准，但仍须相对且在 `runs/train/weights/` 下。）

---

## 9. 明确不做

- 不删除磁盘上已有递增目录
- 不在 API 返回递增目录列表
- 不改旧 `yolo26-train-export-onnx-contract.md` 正文文件
- 不改 video-detect 契约与本轮脏的 `video_detect*` 文件
- 本刀不改应用代码 / 前端 / README；不 commit / push

---

## 10. 已确认（推荐即终稿）

下列取舍已于 2026-12-05 按文中推荐确认，推荐即终稿。

| ID | 项 | 推荐 |
| --- | --- | --- |
| **P1** | 预训练默认在仓库外，与「响应/界面只两族」冲突 | 省略 `model` 用服务端默认且不回显绝对路径；显式 `model` 必须在允许族；UI 隐藏预训练路径框 |
| **P2** | `data_path` / `default_data_path` 是否也去盘符、用相对形 | 要去盘符；仓库内→仓库相对，否则→对当前 workspace 相对 |
| **P3** | 忽略 `project`/`name`/`exist_ok` 是否改为「传了非强制值就 422」 | **否**，保持忽略以兼容旧前端一版 |
| **P4** | `PATH_NOT_ALLOWED` 新码 vs 复用 `VALIDATION_ERROR` | 用新码，便于前端区分 |
| **P5** | 训练中 Ultralytics 若仍写出旁路目录 | 实现须传 `--exist-ok` 并固定 name；若脚本仍旁路，以 job 权威路径只认 `runs/train`，并打日志；不把旁路路径写入 wire |

与现网/旧契约不符（已由本补丁拍死或上表已确认）：绝对路径 defaults、exist_ok=false 递增、导出 find 到 train-7、前端高级 project/name/existOk、响应可含 `D:\`。

---

## 11. 给后端 / 前端实现要点

1. `start_train`：丢掉请求里的 project/name/exist_ok；强制 argv；`job.run_dir` 预填 `runs/train`（相对）。
2. `_refresh_artifact_paths`：正常只解析 `runs/train`；不要再为 wire 挑选 mtime 最新的 `train-N`。
3. `_resolve_export_weights`：无 model 时只检查 `FIXED_BEST_PT`；有 model 则族内校验。
4. 所有对外 path 字段经统一 `to_wire_path(abs) -> relative`；失败则 null + 日志，禁止把 abs 漏出去。
5. 登记 `PATH_NOT_ALLOWED` 到 `ERROR_CODES`。
6. 前端隐藏高级落点项；接相对路径；回归：连训两次仍只有 `runs/train`，导出 onnx 在 `runs/train/weights/`，设默认只动 `backend/config/model/yolo26.onnx(.bak)`。

---

## 12. 本轮写入

- 仓：`docs/yolo26-train-export-paths-contract.md`
- 箱：`/workspace/deliverables/yolo26-train-export-paths-contract.md`
- UTF-8 LF；未 commit / push；未改旧契约正文与其它文件。
