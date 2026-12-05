"""/api/train-export: train YOLO26, export ONNX, apply default model."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import TrainExportKind, TrainExportStatus


class TrainExportDefaultsItem(BaseModel):
    default_data_path: str
    default_project: str
    default_pretrained_weights: str | None = Field(
        None, description="P1: 省略时服务端默认预训练；不回显仓库外绝对路径"
    )
    default_model_path: str


class TrainExportJobItem(BaseModel):
    id: str
    kind: TrainExportKind
    status: TrainExportStatus
    current_epoch: int | None = None
    total_epochs: int | None = None
    metrics_note: str | None = None
    error: str | None = None
    data_path: str | None = None
    run_dir: str | None = None
    best_pt_path: str | None = None
    last_pt_path: str | None = None
    onnx_path: str | None = None
    used_weights_path: str | None = None
    log_tail: list[str]
    log_line_count: int
    log_truncated: bool


class TrainExportStatusResponse(BaseModel):
    ok: bool = True
    defaults: TrainExportDefaultsItem
    job: TrainExportJobItem | None = None


class TrainExportJobResponse(BaseModel):
    ok: bool = True
    job: TrainExportJobItem | None = None


class StartTrainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: Annotated[str, Field(min_length=1, max_length=1000, description="数据集 yaml 路径")]
    epochs: int = Field(100, ge=1)
    device: str = Field("0", min_length=1, max_length=32)
    model: str | None = Field(
        None,
        max_length=1000,
        description="可选；须在 runs/train 或 backend/config/model；省略则用服务端默认预训练",
    )
    imgsz: int = Field(640, ge=1)
    batch: int | None = Field(None, ge=1, description="省略/null = 不传给脚本")
    # Kept for old clients; server ignores and forces runs/train + exist_ok.
    name: str = Field("train", min_length=1, max_length=200)
    project: str | None = Field(None, max_length=1000)
    exist_ok: bool = False


class StartExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str | None = Field(
        None,
        max_length=1000,
        description="可选 .pt；省略则只用 runs/train/weights/best.pt；显式须在允许族内",
    )
    imgsz: int = Field(640, ge=1)
    simplify: bool = False


class ApplyDefaultOnnxRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    onnx_path: Annotated[
        str, Field(min_length=1, max_length=1000, description="源 ONNX；须在允许路径族内")
    ]
    update_workspace_model_path: bool = True


class ApplyDefaultOnnxResponse(BaseModel):
    ok: bool = True
    default_model_path: str
    backup_path: str | None = None
    workspace_model_path: str | None = None