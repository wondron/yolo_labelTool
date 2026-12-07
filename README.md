# YOLO26 视频标注

导入视频（可一次多选）→ 自动抽帧 → 在网页上画框，或让 YOLO26 先标一遍、人来确认 → 直接得到 YOLO26 可训练的数据集。

没有数据库：抽出的图片、标注、数据集文件都以普通文件保存在你指定的目录里。前后端结构和页面风格参考 Image-Embedding。

## 启动

后端（在已有的 `onnxgpu` 环境里可以直接跑；新环境先 `pip install -r requirements.txt`）：

```powershell
conda activate onnxgpu
cd backend
python main.py          # http://127.0.0.1:8330，接口文档在 /docs
```

前端：

```powershell
cd frontend
npm.cmd install
npm.cmd run dev         # http://localhost:5174，/api 自动转发到 8330
```

端口特意和 Image-Embedding（8320 / 5173）错开，两个项目可以同时开。

没有登录鉴权，所以前后端都只监听本机。要给局域网用，改 `backend/app/core/config/constant.py` 的 `DEFAULT_HOST` 和 `frontend/vite.config.ts` 的 `host`，并自行限制谁能访问。

## 使用

1. **保存位置**：左下角点「保存位置」，填本机完整路径（如 `D:\datasets\kitchen`），不存在会自动新建。默认在 `backend/data`。
2. **视频导入**：多选或拖入视频，设抽帧间隔（默认每秒一帧），开始上传。抽帧在后台进行，可以先标已抽出的帧。
3. **标注工作台**：右侧加类别，在画面上拖动画框，自动保存。常用快捷键：`W`/`Q` 下一帧/上一帧，`1`～`9` 选类别，`C` 复制上一帧的框，`A` 用模型标注这一帧，`S` 确认模型标的框，`N` 无目标（负样本），`X` 跳过，`Ctrl+Z` 撤销；右下角可将画布全屏（Esc 退出）。完整列表点右上角「?」。
   - **模型标注**（工具栏按钮或 `A`）：用当前模型（「自动标注」页选的那个，置信度和类别对应也用那里上次的；没选过对应的类别按同名对上）检测这一帧，结果**替换**这一帧原有的标注（人标的、跳过的也一样），成为待确认，按 `S` 确认；`Ctrl+Z` 恢复原来的。模型什么都没找到时，这一帧变回未标注。模型加载一次后保留几分钟，逐帧使用不用每次等加载。
4. **自动标注**（可选）：有 YOLO26 模型时让它先标。填模型文件，选模型的类别对应这里的哪个类别（同名的自动对上），勾选视频，开始。标出的框是「待确认」：在标注工作台显示成虚线，都对按 `S`，有错直接改，确认前不进数据集。人标过和跳过的帧不会动。
5. **生成数据集、训练、导出**：选视频和训练/验证集划分方式，生成时会提醒缺少样本的类别。同一页可以直接训练：填轮数和设备，点「生成数据集并训练」（先按当前勾选重新生成，免得用上旧的划分），参数会记在浏览器里。进度、剩余时间和日志显示在页面顶部；去别的页面标注时，右上角也有进度，结束时会提示。训练完成点「导出 ONNX」，导出完成点「用它自动标注」就带着新模型进入自动标注；「设为默认模型」会把它复制成以后默认读取的模型（原来的留一份 .bak）。停止训练会先确认。

同一个视频（按内容识别，改名也算同一个）可以再次上传：只补缺少的帧，已有标注不动。所以换更小的间隔、继续中断的抽帧，都是重新上传一次。上传的副本抽完帧就删除，原视频不受影响。

## 保存位置里有什么

```text
images/<视频>/<视频>_000123.jpg    第 123 帧
labels/<视频>/<视频>_000123.txt    标注：每行「类别编号 中心x 中心y 宽 高」，按图片宽高归一化
labels/<视频>/<视频>_000123.skip   这一帧被跳过，不进数据集
labels/<视频>/<视频>_000123.auto   模型标的、还没有人确认的框：比 txt 多一列置信度，确认后变成 txt
videos/<视频>.json                 视频信息（名称、时长、抽帧间隔……）
classes.txt                        每行一个类别，行号（从 0 开始）就是 YOLO 类别编号
data.yaml  train.txt  val.txt      「生成数据集」写的，不复制图片
auto_label.json                    上次自动标注选的模型、置信度和类别对应，下次自动填上
.cache/                            上传中的文件和缩略图，没有任务在跑时可以删
```

`<视频>` 是「文件名_内容哈希前 8 位」，两个不同的 `1.mp4` 不会混在一起。

- 没有 txt 是**未标注**；空 txt 是**无目标**（负样本）。标注就是标准的 YOLO txt，可以用脚本或别的工具修改；别处改过的标注，页面不会覆盖，会提示重新加载。
- 类别只能加在最后、改名、删除没用过的最后一个：标注里存的是编号，删中间的会让后面全部错位。
- 整个目录可以直接拷到训练机器上：`train.txt` / `val.txt` 里是相对路径。

## 训练 YOLO26

一般在「生成数据集」页上训练和导出即可（见上面第 5 步），它调用的就是下面 `scripts/` 里的脚本。也可以在装有 ultralytics 的环境里自己运行命令，例如：

```powershell
yolo detect train model=yolo26n.pt data="D:\datasets\kitchen\data.yaml" epochs=100 imgsz=640
```

也可以用本仓库 `scripts/` 里的脚本训练和导出（请用 `onnxgpu` 环境的 Python；标注后端不依赖于 ultralytics）：

```powershell
D:\99-tools\anaconda\envs\onnxgpu\python.exe scripts\train_yolo26.py
D:\99-tools\anaconda\envs\onnxgpu\python.exe scripts\export_onnx.py
```

默认数据为 `backend\data\data.yaml`，预训练权重为 `C:\Users\47202\PROJECT\ultralytics\yolo26n.pt`，epochs=100、imgsz=640、device=0，训练输出写到仓库根目录的 `runs\`。导出默认使用 `runs` 下最新一次非 smoke 训练的 `best.pt`（可用 `--model` 指定路径），ONNX 写在该权重同一目录。以上参数均可在命令行覆盖。

划分方式的区别：视频里相邻的帧几乎一样，随机划分会让它们同时出现在两边，验证精度虚高。默认「按时间」（每段视频末尾做验证集）；视频多时「按视频」更能反映对新视频的效果。

## 自动标注用的模型

只用 ONNX 格式，由 ONNX Runtime 运行，后端不需要 ultralytics。仓库里不带模型：在「生成数据集」页训练并导出，或者在装有 ultralytics 的环境里自己导出：

```powershell
yolo export model=best.pt format=onnx
```

把导出的文件放到 `backend/config/model/yolo26.onnx`（页面默认读它），或者在页面上填它的完整路径；页面上刚导出的模型和默认模型可以在模型框下面一键换用。要的是目标检测模型，一次一张图（`batch=1`，默认就是）；`nms`、`half`、`dynamic` 怎么选都可以。

一个典型的循环：先手工标一部分 → 训练 → 导出 → 自动标注剩下的帧并逐帧确认 → 用更多的数据再训练。

有 NVIDIA 显卡就用显卡，用不了时自动改用 CPU，页面会提示。

## 打地鼠

用训练好的模型玩 USB 连着的安卓手机或平板上的打地鼠：后端取画面、检测、判断每个洞、点击，并记下每只地鼠打了几下、是自己打掉、被抢还是超时；页面只负责选设备、开始/停止/急停、看带框的实时画面和统计。

**准备**

1. 本机要有 adb（Android platform-tools）和 scrcpy 3.x 的 `scrcpy-server` 文件。装了 scrcpy 并加进 PATH 就都有了；否则在 `config.yaml` 的 `WHACK_CONFIG` 里写 `adb` 和 `scrcpy_server` 的路径。也可以 `pip install scrcpy-core`，只用它自带的 `scrcpy-server.jar`。
2. 手机打开「开发者选项 → USB 调试」，连上电脑后在手机上允许调试。
3. 模型用自动标注的默认模型（`backend/config/model/yolo26.onnx`），连接时也可以换一个。

画面走 scrcpy 的视频流（PyAV 解码，只留最新一帧），点击走 scrcpy 的控制通道，不用 `adb screencap` / `input tap`，所以快且不卡画面。

**使用**

1. 「打地鼠」页：选设备，点「连接」。连上后只检测、不点击，画面上画出洞位、检测框和点击位置。
2. 看洞位对不对。默认是 10 个洞，从上到下 3-4-3 个，从左往右、从上到下编号 1–10（保存洞位时自动按这个顺序重排）。画面比例和标定时不同、或位置不准时：游戏进行中点「自动标定」（收集一段时间地鼠站的位置再聚类），或点「编辑洞位」拖动圆圈后保存。圆心是地鼠框的底边中点。
3. 右侧「参数」里看类别的作用，一般不用改，按类别名自动设好：「小怪打掉」「小怪被抢」是小怪的特效；白熊、龙龟、狮子、牛魔王、火焰鸟、腾蛇是「大怪」，各自的「X打掉」「X奖励」和「白熊被抢」用来判定大怪；「龙」不能点；没列出的类别当小怪。点击间隔、防抖、等特效和等奖励的时间等都在这里改，保存后立即生效。
4. 「开始点击」。多个洞同时有地鼠时轮流点；同一个洞两次点击之间至少隔「同一个洞两次点击的最短间隔」。「停止」做完正在进行的一下再停；「急停」（点击中也可以按 Esc）立即抬起手指、停止并断开设备。
5. 「打地鼠统计」页：每类地鼠打掉要几下的众数、众数占比、样本数，以及平均、中位数、分布；可以只看某一次，也可以只看「打掉」或「被抢」。点一行看分布和每一只的记录（类型投票、时间线、每一下、关键帧）。

「打地鼠」页的「各洞状态」按游戏里的 3-4-3 排布画出每个洞；大怪站着时画成盖住它那三个洞的一块，下面列出三个大怪位置各自的状态和上一只的结果。

**怎么判断**

- 每个洞一个状态机：空 → 确认出现（连续几帧都看到，防抖）→ 打击中 → 等判定（连续几帧看不到，防抖）→ 冷却。大怪按位置跟踪，多一个「已打倒」。
- **小怪**（一个洞一只）：消失前后在它最后的框里出现「小怪打掉」算**打掉**，出现「小怪被抢」算**被抢**；等满时间两样都没有，或洞里换成了别的动物，算**超时**（换成的那只从头算，之后的点击算它的）。
- **大怪**（一只占三个洞）只站在三个位置：1·4·5、2·5·6、3·6·7。左右两个可以同时有大怪，也可以只有一个；中间有大怪时别处不会有（共用洞）。位置记在 `holes.json` 的 `boss_regions`（洞号从 0 起）；不是 10 个洞时没有默认位置，大怪都算在同一个「大怪」里。大怪盖住的洞里的小怪不跟踪。
  - 在它的位置出现「X打掉」就是被打倒了，之后不再点它。等到「X奖励」（奖励总在屏幕中下方，按名字归到同名的大怪）算**打掉**；等满「打倒后最多等奖励」（默认 3 秒，从最后一次看到「X打掉」算起）也没有奖励，或它的位置上出现了别的动物，算**被抢**。打倒到奖励之间常有 1–2 秒什么都没有、或者大怪又露一下，这些不算新的一只。
  - 白熊不同：只认「白熊被抢」算被抢、「白熊奖励」算打掉；两样都没等到记为不确定。
  - 没被打倒就不见了，或它的位置上换成了别的动物，算**超时**。
- 大怪奖励出现时屏幕点不了：这时不点击，还在场的小怪记为不确定，不计入统计。
- 类型按它出现期间所有帧投票；票数占比不够的记为不确定。
- 判断不了的记为**不确定**，不计入统计，原因也记下来：画面中断、多个洞同时清空（换场景）、特效分不清是哪只的、类型投票不明确、没点过却被打掉、有点击没发出去、点满上限、开始时已经在场、停止时还在场、大怪奖励出现时还在场、大怪打倒后既没有奖励也没有被抢的迹象（白熊）。
- 「被抢」的那只里也有别人的点击，下数可能偏少；只想看自己打掉要几下，统计页选「只算打掉」。
- 库里打掉和被抢都是 `outcome = killed`，用 `effect_role` 区分（`kill_self` 打掉、`kill_other` 被抢）；超时是 `escaped`。

**记录**在 `backend/output/whack/`（`WHACK_CONFIG.data_dir`）：`whack.db`（SQLite，由单独的线程写入：`sessions` 每次开始到停止、`mole_events` 每只地鼠、`clicks` 每一下；时间是 `time.perf_counter` 的秒数）、`keyframes/<第几次>/` 关键帧截图、页面上改过的 `config.json` 和 `holes.json`。

**接口**：REST 在 `/api/whack/*`（连接、开始/停止/急停、参数、洞位和自动标定、统计和记录），状态用 WebSocket `/api/whack/ws` 推送（每秒几次），实时画面是 MJPEG `/api/whack/preview.mjpg`（帧率按参数「预览帧率」，10–15 合适）。详见 `/docs`。

## 配置

`backend/config/param/config.yaml`：默认保存位置、允许的视频格式、单个视频大小和帧数上限、默认抽帧间隔、JPEG 质量；自动标注的默认模型、默认置信度、是否用显卡；打地鼠的 adb 和 scrcpy-server 位置、画面尺寸和码率、数据目录（`WHACK_CONFIG`）。改完重启后端。页面上选过的保存位置记在 `backend/output/save_dir.txt`，优先于配置；删掉它就恢复默认。

## 已知限制

- 只支持矩形框（YOLO 检测）。
- 自动标注同一时间只能跑一次；后端重启会中断它，已标出的保留，再点一次开始即可。
- 变帧率视频按真实时间抽帧，但帧列表里显示的时间按「帧号 ÷ 标称帧率」估算，会有偏差。
- 浏览器播不了的编码（如部分 HEVC、mp4v）在导入列表里没有预览，不影响上传和抽帧。
- 后端只能开一个进程（抽帧线程、自动标注线程和文件锁都在进程内）。
- 打地鼠同一时间只连一台设备；只认 scrcpy 3.x 的 scrcpy-server。判断打掉、被抢只看特效和奖励这些类别，不看分数变化（模型里没有分数这一类）。

## 测试

```powershell
cd backend;  python -m unittest discover -s tests -t .    # 真实小视频 + 真实接口 + 临时目录；ONNX 模型是现场生成的小模型
cd frontend; npm.cmd test                                 # 单元测试
cd frontend; npm.cmd run test:e2e                         # 浏览器测试，接口是拦截的，不碰真实数据
```

## 代码结构

```text
backend/
  main.py                      入口
  config/param/config.yaml     配置
  app/
    api/v1/                    接口：workspace videos frames classes auto_label dataset train_export video_detect whack
    bootstrap/                 组装应用、启动和退出
    clients/video_reader.py    解码和抽帧（OpenCV）
    clients/detector.py        运行 YOLO26 模型（ONNX Runtime）
    clients/controller.py      打地鼠对设备的要求：取最新一帧（grab）和点击（tap）
    clients/scrcpy_client.py   按 scrcpy 3.x 协议实现的 Controller：视频流 + 控制通道
    clients/adb.py             找 adb、列设备、推送 scrcpy-server、打开设备上的 socket（不占本机端口）
    core/                      设置、错误码、统一错误格式、追踪号、日志
    repositories/              读写保存目录里的文件
    services/                  导入视频、抽帧、浏览、自动标注、生成数据集、检测展示
    services/whack/            打地鼠：engine（循环和线程）tracker（每洞状态机）scheduler（轮流点）
                               calibrate（自动标定洞位）store（SQLite 写线程和统计）render（预览画面）config
    workers/                   后台线程：extraction（抽帧） auto_label（自动标注）
  tests/
frontend/src/
  App.tsx                      外壳：侧栏、顶栏、页面切换
  entities/                    每种数据的模型和接口：workspace video frame label-class auto-label dataset train-export video-detect whack
  features/                    页面功能：annotate video-import video-library class-config auto-label dataset-build video-detect whack（打地鼠） whack-stats（打地鼠统计） background-jobs（顶栏里的训练、导出、自动标注、打地鼠进度） save-location
  shared/                      接口客户端、解析、通用组件
```
