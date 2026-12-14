"""/api/label-check：用模型把已标注的帧再推理一遍，和标注对比（标注质检）。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.core.config.constant import CONFIDENCE_MAX, CONFIDENCE_MIN
from app.core.enums import LabelCheckStatus, LabelDifference, LabelFixAction, LabelFixState
from app.schemas.auto_label import ModelPath
from app.schemas.frames import BoxItem
from app.services.label_check import DEFAULT_IOU, IOU_MAX, IOU_MIN


class LabelCheckChoicesItem(BaseModel):
    model_path: str = Field(..., description="自动标注在这个保存位置上次用的模型；没有就是 config.yaml 里的默认模型")
    confidence: float
    iou: float


class LabelCheckClassItem(BaseModel):
    class_id: int
    labels: int = Field(..., description="比过的标注框里这一类有多少个")
    missing: int = Field(..., description="模型找到了这一类、标注里没有的处数")
    extra: int = Field(..., description="标注了这一类、模型没找到的处数")
    wrong: int = Field(..., description="标注是这一类、模型说是别的类的处数")
    shifted: int = Field(..., description="标注和模型都是这一类、但框没对齐的处数")


class LabelCheckJobItem(BaseModel):
    status: LabelCheckStatus
    device: str | None = Field(..., description="GPU 或 CPU；模型加载完才有")
    model_path: str
    confidence: float
    iou: float
    video_keys: list[str]
    total: int = Field(..., description="要比的帧数：所选视频里已标注的帧")
    done: int = Field(..., description="已看过的帧数")
    differing: int = Field(..., description="其中和模型对不上的帧数")
    open: int = Field(..., description="和模型对不上的帧里，还有差异没处理的帧数（处理：按模型改了、说了不改，"
                                       "或在标注工作台改好了）")
    unreadable: int = Field(..., description="其中图片或标注文件读不出来、没有比的帧数")
    boxes: int = Field(..., description="比过的标注框数")
    skipped_class_ids: list[int] = Field(..., description="模型里没有对应的类别：它们的标注框没有比")
    skipped_boxes: int = Field(..., description="因此没有比的标注框数")
    counts: dict[LabelDifference, int] = Field(..., description="检查时比出来的各种差异各多少处（之后处理了也不变）")
    classes: list[LabelCheckClassItem] = Field(..., description="按类别：检查时比过的标注框和各种差异；只列出现过的类别")
    error: str | None = Field(..., description="status 为 failed 时的原因")
    started_at: str
    finished_at: str | None


class LabelCheckResponse(BaseModel):
    ok: bool = True
    choices: LabelCheckChoicesItem = Field(..., description="页面先填上的设置")
    job: LabelCheckJobItem | None = Field(..., description="最近一次检查；后端重启后为 null")


class StartLabelCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_path: ModelPath
    confidence: float = Field(..., ge=CONFIDENCE_MIN, le=CONFIDENCE_MAX, description="模型低于这个置信度的框不算")
    iou: float = Field(DEFAULT_IOU, ge=IOU_MIN, le=IOU_MAX,
                       description="标注的框和模型的框重叠（IoU）到这个程度才算对上了")
    video_keys: list[Annotated[str, Field(max_length=100)]] = Field(..., min_length=1)


class LabelCheckDifferenceItem(BaseModel):
    id: int = Field(..., description="这一处在这一帧里的编号，处理时用它指这一处；这一帧重新比过也不变")
    state: LabelFixState = Field(
        ..., description="open：还没处理；applied：按模型的把标注改了（可以撤销）；kept：标注没错，不改（可以撤销）")
    kind: LabelDifference = Field(
        ..., description="missing：模型找到了、标注里没有；extra：标注里有、模型没找到；"
                         "class：位置对得上、类别不同；shifted：同一类、有重叠但没对齐")
    label: BoxItem | None = Field(..., description="标注的框；missing 时为 null")
    found: BoxItem | None = Field(..., description="模型的框，带置信度；extra 时为 null")
    iou: float | None = Field(..., description="两个框的重叠；只有一个框时为 null")


class LabelCheckFrameItem(BaseModel):
    video_key: str
    index: int = Field(..., description="帧号")
    score: float = Field(..., description="这一帧差多少：各处差异的分量之和（漏标、类别不同按模型的置信度，"
                                          "多标算 1，没对齐按 1 − IoU）；列表按它从大到小排")
    changed: bool = Field(..., description="检查之后这一帧的标注变过（在结果页上按模型改的，或在别处改的）；"
                                           "differences 是拿模型当时找到的框和现在的标注重新比出来的")
    gone: bool = Field(..., description="这一帧不再是已标注的帧（删掉了、跳过了，或标注文件读不出来）：没有可处理的，"
                                        "differences 为空")
    differences: list[LabelCheckDifferenceItem] = Field(
        ..., description="现在还差着的（open、kept），和按模型改过的（applied）；标注在别处改好了的那几处不再列，"
                         "所以可能是空的")


class ChangeLabelCheckFrameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: LabelFixAction = Field(
        ..., description="apply：按模型的改标注（漏标的加上模型的框，多标的删掉标注的框，类别不同的改成模型说的类别，"
                         "没对齐的换成模型的框）；keep：标注没错，不改；undo：撤销这两种")
    differences: list[Annotated[int, Field(ge=0)]] | None = Field(
        None, min_length=1, max_length=2000,
        description="哪几处（differences[].id）；不给：这一帧里能做这个动作的每一处（apply、keep：没处理的；"
                    "undo：处理过的）")


class LabelCheckFrameResponse(BaseModel):
    ok: bool = True
    frame: LabelCheckFrameItem = Field(..., description="这一帧现在的样子")
    job: LabelCheckJobItem = Field(..., description="这次检查现在的汇总（open 变了）")


class LabelCheckFramesResponse(BaseModel):
    ok: bool = True
    total: int = Field(..., description="符合筛选的帧数")
    offset: int
    open: int = Field(..., description="对不上的帧里，现在还有差异没处理的帧数（不管筛选）。这一页的帧刚重新比过，"
                                       "所以在别处改好了的已经不算在里面；和 job.open 是同一个数，这里的更新")
    frames: list[LabelCheckFrameItem]
