# YOLO26 视频标注

导入视频（可一次多选）→ 自动抽帧 → 在网页上画框 → 直接得到 YOLO26 可训练的数据集。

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
3. **标注工作台**：右侧加类别，在画面上拖动画框，自动保存。常用快捷键：`D`/`A` 下一帧/上一帧，`1`～`9` 选类别，`C` 复制上一帧的框，`N` 无目标（负样本），`X` 跳过，`Ctrl+Z` 撤销；完整列表点右上角「?」。
4. **生成数据集**：选视频和训练/验证集划分方式。页面会给出训练命令，并提醒缺少样本的类别。

同一个视频（按内容识别，改名也算同一个）可以再次上传：只补缺少的帧，已有标注不动。所以换更小的间隔、继续中断的抽帧，都是重新上传一次。上传的副本抽完帧就删除，原视频不受影响。

## 保存位置里有什么

```text
images/<视频>/<视频>_000123.jpg    第 123 帧
labels/<视频>/<视频>_000123.txt    标注：每行「类别编号 中心x 中心y 宽 高」，按图片宽高归一化
labels/<视频>/<视频>_000123.skip   这一帧被跳过，不进数据集
videos/<视频>.json                 视频信息（名称、时长、抽帧间隔……）
classes.txt                        每行一个类别，行号（从 0 开始）就是 YOLO 类别编号
data.yaml  train.txt  val.txt      「生成数据集」写的，不复制图片
.cache/                            上传中的文件和缩略图，没有任务在跑时可以删
```

`<视频>` 是「文件名_内容哈希前 8 位」，两个不同的 `1.mp4` 不会混在一起。

- 没有 txt 是**未标注**；空 txt 是**无目标**（负样本）。标注就是标准的 YOLO txt，可以用脚本或别的工具修改；别处改过的标注，页面不会覆盖，会提示重新加载。
- 类别只能加在最后、改名、删除没用过的最后一个：标注里存的是编号，删中间的会让后面全部错位。
- 整个目录可以直接拷到训练机器上：`train.txt` / `val.txt` 里是相对路径。

## 训练 YOLO26

在装有 ultralytics 的环境里运行页面给出的命令，例如：

```powershell
yolo detect train model=yolo26n.pt data="D:\datasets\kitchen\data.yaml" epochs=100 imgsz=640
```

划分方式的区别：视频里相邻的帧几乎一样，随机划分会让它们同时出现在两边，验证精度虚高。默认「按时间」（每段视频末尾做验证集）；视频多时「按视频」更能反映对新视频的效果。

## 配置

`backend/config/param/config.yaml`：默认保存位置、允许的视频格式、单个视频大小和帧数上限、默认抽帧间隔、JPEG 质量。改完重启后端。页面上选过的保存位置记在 `backend/output/save_dir.txt`，优先于配置；删掉它就恢复默认。

## 已知限制

- 只支持矩形框（YOLO 检测）；没有用模型自动预标注。
- 变帧率视频按真实时间抽帧，但帧列表里显示的时间按「帧号 ÷ 标称帧率」估算，会有偏差。
- 浏览器播不了的编码（如部分 HEVC、mp4v）在导入列表里没有预览，不影响上传和抽帧。
- 后端只能开一个进程（抽帧线程和文件锁都在进程内）。

## 测试

```powershell
cd backend;  python -m unittest discover -s tests -t .    # 真实小视频 + 真实接口 + 临时目录
cd frontend; npm.cmd test                                 # 单元测试
cd frontend; npm.cmd run test:e2e                         # 浏览器测试，接口是拦截的，不碰真实数据
```

## 代码结构

```text
backend/
  main.py                      入口
  config/param/config.yaml     配置
  app/
    api/v1/                    接口：workspace videos frames classes dataset
    bootstrap/                 组装应用、启动和退出
    clients/video_reader.py    解码和抽帧（OpenCV）
    core/                      设置、错误码、统一错误格式、追踪号、日志
    repositories/              读写保存目录里的文件
    services/                  导入视频、抽帧、浏览、生成数据集
    workers/extraction.py      后台抽帧线程
  tests/
frontend/src/
  App.tsx                      外壳：侧栏、顶栏、页面切换
  entities/                    每种数据的模型和接口：workspace video frame label-class dataset
  features/                    页面功能：annotate video-import video-library class-config dataset-build save-location
  shared/                      接口客户端、解析、通用组件
```
