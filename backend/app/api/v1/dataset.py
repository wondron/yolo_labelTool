"""生成数据集: data.yaml, train.txt and val.txt."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import StateDep, WorkspaceDep
from app.core import errors
from app.schemas.common import error_statuses
from app.schemas.dataset import BuildDatasetRequest, BuildDatasetResponse, DatasetClassItem, SplitStatsItem
from app.services.build_dataset import SplitStats

router = APIRouter(prefix="/api/dataset", tags=["dataset"])


def _split(stats: SplitStats) -> SplitStatsItem:
    return SplitStatsItem(images=stats.images, backgrounds=stats.backgrounds, boxes=stats.boxes.total())


@router.post(
    "",
    response_model=BuildDatasetResponse,
    summary="Write the YOLO dataset files",
    description=(
        "把所选视频里已标注的帧分成训练集和验证集，在保存目录写入 train.txt、val.txt 和 data.yaml，"
        "不复制图片；重复生成会覆盖这三个文件。已有不是本工具写的 data.yaml 时返回 DATASET_FILE_EXISTS（409）。"
        "训练或导出进行中时返回 TRAIN_EXPORT_BUSY（409）。"
    ),
    responses=error_statuses(404, 409, 503),
)
def build_dataset(state: StateDep, workspace: WorkspaceDep, body: BuildDatasetRequest) -> BuildDatasetResponse:
    if state.train_export.is_busy():
        raise errors.train_export_busy("正在训练或导出，无法生成数据集")
    summary = state.build_dataset.run(workspace, body.video_keys, body.split, body.val_ratio)
    return BuildDatasetResponse(
        yaml_path=str(summary.yaml_path),
        train=_split(summary.train),
        val=_split(summary.val),
        classes=[
            DatasetClassItem(id=index, name=name, train=summary.train.boxes[index], val=summary.val.boxes[index])
            for index, name in enumerate(summary.classes)
        ],
    )