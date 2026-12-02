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
    DONE = "done"  # 已标注；没有框表示画面里没有目标（负样本）
    SKIPPED = "skipped"  # 跳过，不进数据集；已画的框保留


class SplitMode(StrEnum):
    """训练集 / 验证集的划分方式。同一段视频里相邻的帧几乎一样，要避免它们分到两边。"""

    TIME = "time"  # 每段视频靠后的一部分做验证集
    VIDEO = "video"  # 整段视频归训练集或验证集
    RANDOM = "random"  # 逐帧随机
