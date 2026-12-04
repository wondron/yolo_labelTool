"""Export trained YOLO26 weights to ONNX.

Use the onnxgpu interpreter:

  D:\99-tools\anaconda\envs\onnxgpu\python.exe scripts\export_onnx.py
  D:\99-tools\anaconda\envs\onnxgpu\python.exe scripts\export_onnx.py --model D:\path\to\best.pt
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RUNS = REPO_ROOT / "runs"
DEFAULT_IMGSZ = 640
PYTHON_EXE = r"D:\99-tools\anaconda\envs\onnxgpu\python.exe"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export YOLO26 .pt weights to ONNX (written next to the weights file).",
        epilog=f"Example: {PYTHON_EXE} {Path(__file__).resolve()}",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--model",
        type=Path,
        default=None,
        help="Path to .pt weights. Default: newest non-smoke best.pt under --runs",
    )
    parser.add_argument("--runs", type=Path, default=DEFAULT_RUNS, help="Training output root used when --model is omitted")
    parser.add_argument("--imgsz", type=int, default=DEFAULT_IMGSZ)
    parser.add_argument(
        "--simplify",
        action="store_true",
        help="Slim ONNX with onnxslim (official yolo export default). Off by default to avoid auto-installing packages.",
    )
    return parser.parse_args(argv)


def require_file(path: Path, kind: str) -> Path:
    path = path.expanduser().resolve()
    if not path.is_file():
        sys.exit(f"ERROR: {kind} not found: {path}")
    return path


def _is_smoke(path: Path) -> bool:
    return any(part.lower().startswith("smoke") for part in path.parts)


def find_default_weights(runs_dir: Path) -> Path:
    runs_dir = runs_dir.expanduser().resolve()
    if not runs_dir.is_dir():
        sys.exit(f"ERROR: runs directory not found: {runs_dir}. Train first or pass --model.")
    candidates = list(runs_dir.rglob("best.pt"))
    if not candidates:
        sys.exit(
            f"ERROR: no best.pt under {runs_dir}. Train first, or pass --model "
            "(if a run was interrupted, you can point --model at last.pt)."
        )
    non_smoke = [path for path in candidates if not _is_smoke(path)]
    pool = non_smoke or candidates
    chosen = max(pool, key=lambda path: path.stat().st_mtime)
    if _is_smoke(chosen):
        print(f"WARNING: no non-smoke best.pt found; using smoke weights: {chosen}")
    else:
        print(f"Using latest non-smoke best.pt: {chosen}")
    return chosen


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.imgsz < 1:
        sys.exit("ERROR: --imgsz must be >= 1")
    model_path = require_file(args.model if args.model is not None else find_default_weights(args.runs), "model weights")

    if args.simplify and importlib.util.find_spec("onnxslim") is None:
        sys.exit(
            "ERROR: --simplify requires onnxslim in this environment.\n"
            f"Install only into onnxgpu, e.g.: {PYTHON_EXE} -m pip install \"onnxslim>=0.1.82\""
        )

    try:
        from ultralytics import YOLO
    except ImportError:
        sys.exit(
            "ERROR: ultralytics is not importable in this Python.\n"
            f"Use this interpreter: {PYTHON_EXE}\n"
            f"Current executable:   {sys.executable}"
        )

    print(f"Python: {sys.executable}")
    print(f"Model:  {model_path}")
    print(f"ONNX will be written next to the weights file (same directory).")

    exported = YOLO(str(model_path)).export(format="onnx", imgsz=args.imgsz, simplify=args.simplify)
    print(f"Exported: {exported}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
