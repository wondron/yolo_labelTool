"""Train YOLO26 on the annotation-station dataset.

Use the onnxgpu interpreter (the annotation backend itself does not depend on ultralytics):

  D:\99-tools\anaconda\envs\onnxgpu\python.exe scripts\train_yolo26.py
  D:\99-tools\anaconda\envs\onnxgpu\python.exe scripts\train_yolo26.py --epochs 50 --name myrun
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA = REPO_ROOT / "backend" / "data" / "data.yaml"
DEFAULT_MODEL = Path(r"C:\Users\47202\PROJECT\ultralytics\yolo26n.pt")
DEFAULT_PROJECT = REPO_ROOT / "runs"
DEFAULT_EPOCHS = 100
DEFAULT_IMGSZ = 640
DEFAULT_DEVICE = "0"
DEFAULT_NAME = "train"
PYTHON_EXE = r"D:\99-tools\anaconda\envs\onnxgpu\python.exe"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train a YOLO26 detect model on the local annotation dataset.",
        epilog=f"Example: {PYTHON_EXE} {Path(__file__).resolve()} --epochs 100",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="Ultralytics data.yaml")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL, help="Pretrained .pt weights")
    parser.add_argument("--epochs", type=int, default=DEFAULT_EPOCHS)
    parser.add_argument("--imgsz", type=int, default=DEFAULT_IMGSZ)
    parser.add_argument("--device", default=DEFAULT_DEVICE, help="CUDA index (e.g. 0) or cpu")
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT, help="Ultralytics project directory")
    parser.add_argument("--name", default=DEFAULT_NAME, help="Run name under --project")
    parser.add_argument("--batch", type=int, default=None, help="Override batch size (ultralytics default if omitted)")
    parser.add_argument("--exist-ok", action="store_true", help="Allow overwriting an existing run directory")
    return parser.parse_args(argv)


def require_file(path: Path, kind: str) -> Path:
    path = path.expanduser().resolve()
    if not path.is_file():
        sys.exit(f"ERROR: {kind} not found: {path}")
    return path


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    data = require_file(args.data, "data yaml")
    model_path = require_file(args.model, "model weights")
    if args.epochs < 1:
        sys.exit("ERROR: --epochs must be >= 1")
    if args.imgsz < 1:
        sys.exit("ERROR: --imgsz must be >= 1")

    try:
        from ultralytics import YOLO
    except ImportError:
        sys.exit(
            "ERROR: ultralytics is not importable in this Python.\n"
            f"Use this interpreter: {PYTHON_EXE}\n"
            f"Current executable:   {sys.executable}"
        )

    project = args.project.expanduser().resolve()
    project.mkdir(parents=True, exist_ok=True)

    train_kwargs = {
        "data": str(data),
        "epochs": args.epochs,
        "imgsz": args.imgsz,
        "device": args.device,
        "project": str(project),
        "name": args.name,
        "exist_ok": args.exist_ok,
    }
    if args.batch is not None:
        train_kwargs["batch"] = args.batch

    print(f"Python: {sys.executable}")
    print(f"Model:  {model_path}")
    print(f"Data:   {data}")
    print(f"Output: {project / args.name}")

    model = YOLO(str(model_path))
    model.train(**train_kwargs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
