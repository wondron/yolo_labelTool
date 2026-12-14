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


class LabelCheckStatus(StrEnum):
    LOADING = "loading"  # 正在加载模型
    RUNNING = "running"  # 正在逐帧比对
    FINISHED = "finished"
    CANCELLED = "cancelled"  # 被停止，已比过的保留
    FAILED = "failed"  # 原因在 error


class LabelDifference(StrEnum):
    """标注质检：一帧里标注和模型对不上的一处。"""

    MISSING = "missing"  # 模型找到了、标注里没有：可能漏标
    EXTRA = "extra"  # 标注里有、模型没找到：可能多标，也可能模型还认不出
    CLASS = "class"  # 位置对得上、类别不同：可能标错了类别
    SHIFTED = "shifted"  # 同一类、有重叠但对不齐：框的位置或大小差得多


class LabelFixState(StrEnum):
    """标注质检：比出来的一处差异现在怎么样了。"""

    OPEN = "open"  # 还没处理
    APPLIED = "applied"  # 按模型的把标注改了
    KEPT = "kept"  # 看过了：标注没错，不改


class LabelFixAction(StrEnum):
    """标注质检：在结果页上对一帧的几处差异做什么。"""

    APPLY = "apply"  # 按模型的改标注
    KEEP = "keep"  # 标注没错，不改
    UNDO = "undo"  # 撤销上面两种：改过的改回去，说过不改的重新算没处理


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
    BEATEN = "beaten"  # 大怪已被打倒（出现了「X打掉」）：不再点，等奖励或被抢
    ENDED = "ended"  # 结束：不见了，正在等判定结果（小怪等击杀特效，大怪等打掉、奖励或别的动物）
    COOLDOWN = "cooldown"  # 冷却：刚判定完，暂不认新地鼠，免得把消失动画当成新的一只


class MoleOutcome(StrEnum):
    """库里的结果；「打掉」和「被抢」都是 killed，靠 effect_role 区分（kill_self / kill_other）。"""

    KILLED = "killed"  # 被打掉了：小怪出现「小怪打掉」或「小怪被抢」；大怪出现奖励（打掉），或被打倒后没等到奖励、白熊出现「白熊被抢」（被抢）
    ESCAPED = "escaped"  # 超时：到了这一类的出场时长才不见（不知道出场时长时：不见了也没有打掉的迹象）
    UNCERTAIN = "uncertain"  # 判断不了，不计入统计；原因在 reason


class ClassRole(StrEnum):
    """模型的每个类别在打地鼠里的作用。"""

    MOLE = "mole"  # 洞里的小怪，要点
    BOSS = "boss"  # 大怪：占三个洞，站在几个固定位置之一，要点
    SKIP = "skip"  # 占着洞但不能点
    KILL_SELF = "kill_self"  # 小怪的击杀特效：自己打掉的（小怪打掉）
    KILL_OTHER = "kill_other"  # 小怪的击杀特效：被别人抢了（小怪被抢）
    BOSS_HIT = "boss_hit"  # 大怪被打倒（X打掉）：不再点，等奖励
    BOSS_REWARD = "boss_reward"  # 大怪的奖励（X奖励）：自己打掉的；出现时屏幕点不了，也看不清下面的动物
    BOSS_STOLEN = "boss_stolen"  # 大怪被抢（白熊被抢）：有这一类的大怪只凭它判被抢
    # 随机奖励（钥匙奖励）和奖励页最后的「奖励结算」：不归哪只动物；出现时屏幕点不了，也看不清下面的动物
    BONUS = "bonus"
    IGNORE = "ignore"  # 不参与

