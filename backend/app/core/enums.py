"""状态取值：接口和前端共用同一套字符串。"""

from __future__ import annotations

from enum import StrEnum


class VideoStatus(StrEnum):
    QUEUED = "queued"  # 等待抽帧
    EXTRACTING = "extracting"  # 正在抽帧
    READY = "ready"  # 抽帧完成
    FAILED = "failed"  # 抽帧失败，原因在 error
    INTERRUPTED = "interrupted"  # 抽帧没做完（后端重启或被中止），重新上传同一个视频会接着抽


class FrameStatus(StrEnum):
    PENDING = "pending"  # 未标注，一定没有框
    SUGGESTED = "suggested"  # 模型标的，等人确认，一定有框；确认前不进数据集
    DONE = "done"  # 已标注；没有框表示画面里没有目标（负样本）
    SKIPPED = "skipped"  # 跳过，不进数据集；已画的框保留


class AutoLabelStatus(StrEnum):
    LOADING = "loading"  # 正在加载模型
    RUNNING = "running"  # 正在逐帧标注
    FINISHED = "finished"
    CANCELLED = "cancelled"  # 被停止，已标的保留
    FAILED = "failed"  # 原因在 error


class SplitMode(StrEnum):
    """训练集 / 验证集的划分方式。同一段视频里相邻的帧几乎一样，要避免它们分到两边。"""

    TIME = "time"  # 每段视频靠后的一部分做验证集
    VIDEO = "video"  # 整段视频归训练集或验证集
    RANDOM = "random"  # 逐帧随机

class TrainExportKind(StrEnum):
    TRAIN = "train"
    EXPORT = "export"


class TrainExportStatus(StrEnum):
    STARTING = "starting"  # 已受理，正在拉起子进程
    RUNNING = "running"
    CANCELLING = "cancelling"  # 已请求取消，正在中止子进程
    FINISHED = "finished"
    CANCELLED = "cancelled"
    FAILED = "failed"


class VideoDetectStatus(StrEnum):
    STARTING = "starting"  # 已受理：解析源、加载 ONNX 等
    RUNNING = "running"  # 逐帧检测与/或封装输出视频
    CANCELLING = "cancelling"  # 已请求取消，正在停下
    FINISHED = "finished"
    CANCELLED = "cancelled"
    FAILED = "failed"


class WhackState(StrEnum):
    """打地鼠页面与设备的连接。"""

    IDLE = "idle"  # 没有连接
    CONNECTING = "connecting"  # 正在启动 scrcpy、加载模型
    CONNECTED = "connected"  # 画面在走、在检测；点不点由 session 决定
    ERROR = "error"  # 连接失败或中途断开，原因在 error


class HoleState(StrEnum):
    """一个洞（或大怪位）的状态机。"""

    EMPTY = "empty"  # 空：没有地鼠，或还没连续出现够久
    CONFIRMED = "confirmed"  # 确认出现：防抖通过，还没点过
    HITTING = "hitting"  # 打击中：已经点过
    ENDED = "ended"  # 结束：地鼠不见了，正在等击杀特效判定结果
    COOLDOWN = "cooldown"  # 冷却：刚判定完，暂不认新地鼠，免得把消失动画当成新的一只


class MoleOutcome(StrEnum):
    KILLED = "killed"  # 打掉：消失前后在它的框里出现了击杀特效（赚钱或被抢）
    ESCAPED = "escaped"  # 自己缩回去：观察完整，等满时间也没有击杀特效
    UNCERTAIN = "uncertain"  # 判断不了，不计入统计；原因在 reason


class ClassRole(StrEnum):
    """模型的每个类别在打地鼠里的作用。"""

    MOLE = "mole"  # 洞里的地鼠，要点
    BOSS = "boss"  # 不固定在洞里的大怪，要点；同一时间只认一只
    SKIP = "skip"  # 占着洞但不能点
    KILL_SELF = "kill_self"  # 击杀特效：自己打掉的（赚钱）
    KILL_OTHER = "kill_other"  # 击杀特效：被别人抢了（被抢）
    IGNORE = "ignore"  # 不参与

